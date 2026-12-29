"""Archive catalog repository/service (ADR-0012/0013 Phase B).

Cards are ``hellen.archive.archive_card`` entities stored in the reserved
system catalog archive; they are not children of the archives they describe,
and the catalog is non-recursive (there is no card for the catalog archive).
"""

from __future__ import annotations

import builtins
import contextlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, cast

from hellen_alphabet.psi.contracts.alpha import Actor, Capability, Provenance
from hellen_axis.psi.contracts.alpha import (
    DEFAULT_ARCHIVE_ID,
    CategoricalValue,
    DateValue,
    DomainError,
    Entity,
    EntityId,
    ErrorCode,
    Kind,
    MeasurableValue,
    Query,
    QueryResult,
    ReferenceLink,
    StorageSchema,
    TextValue,
)
from hellen_storage.psi.contracts.alpha import IStorageEngine
from hellen_storage.psi.contracts.delta import StorageResolver

from hellen_agora.beta.public.archive_engine import ArchiveEngine, ArchiveStorage
from hellen_agora.beta.public.archive_registry import (
    ArchiveTypeRegistry,
    UnknownArchiveTypeError,
)
from hellen_agora.psi.contracts.alpha import (
    ARCHIVE_CARD_KIND,
    ARCHIVE_CATALOG_MANIFEST,
    ARCHIVE_CATALOG_TYPE,
    CATALOG_ARCHIVE_ID,
    ArchiveActor,
    ArchiveCard,
    ArchiveCardStatus,
    ArchiveId,
    ArchivePermissionError,
    ArchiveScope,
    ArchiveValidationError,
    CommandContext,
    ObjectRef,
    is_reserved_archive_id,
)

_CATALOG_SOURCE = "hellen.archive.catalog"
_CATALOG_ARCHIVE_SCOPE = str(CATALOG_ARCHIVE_ID)
_AXIS_PREFIX = "hellen.archive."
_DEFAULT_SORT = "updated_at"
_MISSING = object()
_SORT_ALIASES = {
    "archive_id": "archive_id",
    "archive": "archive_id",
    "id": "archive_id",
    "title": "title",
    "owner": "owner",
    "status": "status",
    "favorite": "favorite",
    "type": "type_id",
    "type_id": "type_id",
    "primary_type_id": "type_id",
    "type_version": "type_version",
    "config_rev": "config_rev",
    "updated": "updated_at",
    "updated_at": "updated_at",
    "created": "created_at",
    "created_at": "created_at",
    "last_opened": "last_opened_at",
    "last_opened_at": "last_opened_at",
    "object_count": "object_count",
    "storage_bytes": "storage_bytes",
}
_SYSTEM_CONTEXT = CommandContext(
    actor=ArchiveActor.USER,
    scopes=frozenset(
        {
            ArchiveScope.READ,
            ArchiveScope.WRITE,
            ArchiveScope.APPEND,
            ArchiveScope.DELETE,
        }
    ),
)


class ArchiveCatalogError(ArchiveValidationError):
    """Base error for archive catalog service operations."""


class ArchiveCatalogConflictError(ArchiveCatalogError):
    """Duplicate archive_id or optimistic rev/CAS conflict."""


class ArchiveCatalogNotFoundError(ArchiveCatalogError):
    """Archive card does not exist in the catalog."""


class _StorageAdapter:
    """Minimal archive-aware ArchiveStorage adapter over IStorageEngine."""

    def __init__(self, storage: IStorageEngine) -> None:
        self._storage = storage

    async def put(
        self,
        entity: Entity,
        *,
        expected_rev: int | None = None,
        archive_id: str | None = None,
    ) -> list[DomainError]:
        if archive_id is not None and entity.archive_id != archive_id:
            entity = replace(entity, archive_id=archive_id)
        return await self._storage.upsert(entity, expected_rev=expected_rev)

    async def get(self, entity_id: EntityId, archive_id: str = DEFAULT_ARCHIVE_ID) -> Entity | None:
        return await self._storage.get(entity_id, archive_id=archive_id)

    async def fetch_many(
        self, ids: Sequence[EntityId], archive_id: str = DEFAULT_ARCHIVE_ID
    ) -> tuple[Entity, ...]:
        return await self._storage.fetch_many(ids, archive_id=archive_id)

    async def put_many(
        self,
        entities: Sequence[Entity],
        *,
        expected_revs: Sequence[int | None] | None = None,
    ) -> list[DomainError]:
        batch = list(entities)
        if expected_revs is not None and len(expected_revs) != len(batch):
            return [
                DomainError(
                    code=ErrorCode.CONFLICT,
                    detail="expected_revs length must match entities length",
                )
            ]
        expectations = list(expected_revs) if expected_revs is not None else [None] * len(batch)
        originals: dict[tuple[str, EntityId], Entity | None] = {}
        if batch:
            by_archive: set[str] = {entity.archive_id for entity in batch}
            for archive_id in sorted(by_archive):
                listed = await self._storage.list_entities(
                    include_deleted=True,
                    archive_id=archive_id,
                )
                for item in listed:
                    originals[(archive_id, item.id)] = item
            for key in [(entity.archive_id, entity.id) for entity in batch]:
                originals.setdefault(key, None)
        for entity, expected in zip(batch, expectations, strict=True):
            if expected is None:
                continue
            if isinstance(expected, bool) or not isinstance(expected, int) or expected < 0:
                return [
                    DomainError(
                        code=ErrorCode.CONFLICT,
                        detail="expected_rev must be a non-negative integer",
                        entity_id=entity.id,
                    )
                ]
            current = originals.get((entity.archive_id, entity.id))
            current_rev = current.rev if current is not None else 0
            if current_rev != expected:
                return [
                    DomainError(
                        code=ErrorCode.CONFLICT,
                        detail=(f"revision mismatch: expected {expected}, current {current_rev}"),
                        entity_id=entity.id,
                    )
                ]
        bulk = getattr(self._storage, "bulk_upsert", None)
        if callable(bulk):
            try:
                result = await cast(Any, bulk)(batch)
            except Exception as error:
                return [
                    DomainError(
                        code=ErrorCode.CONFLICT,
                        detail=f"bulk_upsert failed: {type(error).__name__}: {error}",
                    )
                ]
            return cast(list[DomainError], result)
        applied: list[tuple[Entity, Entity | None]] = []
        for entity, expected in zip(batch, expectations, strict=True):
            errors = await self.put(entity, expected_rev=expected)
            if errors:
                for previous, original in reversed(applied):
                    with contextlib.suppress(Exception):
                        archive = previous.archive_id
                        listed = await self._storage.list_entities(
                            include_deleted=True,
                            archive_id=archive,
                        )
                        current = next(
                            (item for item in listed if item.id == previous.id),
                            None,
                        )
                        if original is None:
                            if current is not None:
                                await self._storage.delete(
                                    previous.id,
                                    archive_id=archive,
                                )
                        elif current is not None:
                            await self._storage.upsert(
                                original,
                                expected_rev=current.rev,
                            )
                return errors
            applied.append((entity, originals.get((entity.archive_id, entity.id))))
        return []

    upsert_many = put_many

    async def delete(
        self,
        entity_id: EntityId,
        archive_id: str = DEFAULT_ARCHIVE_ID,
        *,
        expected_rev: int | None = None,
    ) -> bool:
        if expected_rev is not None:
            entities = await self._storage.list_entities(
                include_deleted=True,
                archive_id=archive_id,
            )
            current = next((item for item in entities if item.id == entity_id), None)
            if current is None or current.rev != expected_rev:
                return False
        return await self._storage.delete(entity_id, archive_id=archive_id)

    async def exists(self, entity_id: EntityId, archive_id: str = DEFAULT_ARCHIVE_ID) -> bool:
        return await self._storage.exists(entity_id, archive_id=archive_id)

    async def list(
        self,
        include_deleted: bool = False,
        archive_id: str | None = DEFAULT_ARCHIVE_ID,
    ) -> tuple[Entity, ...]:
        return await self._storage.list_entities(
            include_deleted=include_deleted,
            archive_id=archive_id,
        )

    async def count(self, archive_id: str | None = DEFAULT_ARCHIVE_ID) -> int:
        return await self._storage.count(archive_id=archive_id)

    async def query(self, query: Query, *, archive_id: str | None = None) -> QueryResult:
        return await self._storage.query(query, archive_id=archive_id)

    async def references_to(
        self,
        entity_id: EntityId,
        axes: Sequence[str] | None = None,
        *,
        include_deleted: bool = False,
        archive_id: str = DEFAULT_ARCHIVE_ID,
    ) -> tuple[ReferenceLink, ...]:
        method = getattr(self._storage, "references_to", None)
        if callable(method):
            result = await cast(Any, method)(
                entity_id,
                axes,
                include_deleted=include_deleted,
                archive_id=archive_id,
            )
            return cast(tuple[ReferenceLink, ...], result)
        return ()

    async def get_schema(self) -> StorageSchema:
        return await self._storage.get_schema()

    async def set_schema(self, schema: StorageSchema) -> builtins.list[DomainError]:
        return await self._storage.set_schema(schema)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _to_ms(value: datetime) -> int:
    return int(value.astimezone(UTC).timestamp() * 1000)


def _from_ms(value: int) -> datetime:
    return datetime.fromtimestamp(value / 1000, tz=UTC)


def _card_status(card: ArchiveCard) -> ArchiveCardStatus:
    return cast(ArchiveCardStatus, card.status)


def _card_datetime(value: Any) -> datetime:
    return cast(datetime, value)


def _card_facets(card: ArchiveCard) -> dict[str, tuple[Any, ...]]:
    facets: dict[str, tuple[Any, ...]] = {
        _AXIS_PREFIX + "title": (TextValue(value=card.title),),
        _AXIS_PREFIX + "type_id": (TextValue(value=card.primary_type_id),),
        _AXIS_PREFIX + "type_version": (TextValue(value=card.type_version),),
        _AXIS_PREFIX + "config_rev": (MeasurableValue(value=float(card.config_rev)),),
        _AXIS_PREFIX + "owner": (TextValue(value=card.owner),),
        _AXIS_PREFIX + "favorite": (CategoricalValue(value="true" if card.favorite else "false"),),
        _AXIS_PREFIX + "status": (CategoricalValue(value=_card_status(card).value),),
        _AXIS_PREFIX + "created_at": (DateValue(value=_to_ms(_card_datetime(card.created_at))),),
        _AXIS_PREFIX + "updated_at": (DateValue(value=_to_ms(_card_datetime(card.updated_at))),),
        _AXIS_PREFIX + "object_count": (MeasurableValue(value=float(card.object_count)),),
        _AXIS_PREFIX + "storage_bytes": (MeasurableValue(value=float(card.storage_bytes)),),
    }
    if card.description:
        facets[_AXIS_PREFIX + "description"] = (TextValue(value=card.description),)
    if card.tags:
        facets[_AXIS_PREFIX + "tags"] = tuple(TextValue(value=tag) for tag in card.tags)
    if card.icon is not None:
        facets[_AXIS_PREFIX + "icon"] = (TextValue(value=card.icon),)
    if card.color is not None:
        facets[_AXIS_PREFIX + "color"] = (TextValue(value=card.color),)
    if card.last_opened_at is not None:
        facets[_AXIS_PREFIX + "last_opened_at"] = (
            DateValue(value=_to_ms(_card_datetime(card.last_opened_at))),
        )
    return facets


def _first_text(
    entity: Entity,
    axis: str,
    default: str | None | object = _MISSING,
) -> str | None:
    for value in entity.facets.get(axis, ()):
        if isinstance(value, TextValue):
            return value.value
    if default is not _MISSING:
        return cast(str | None, default)
    raise ArchiveCatalogError(f"card entity {entity.id!r} is missing text axis {axis!r}")


def _first_measurable(entity: Entity, axis: str, default: int = 0) -> int:
    for value in entity.facets.get(axis, ()):
        if isinstance(value, MeasurableValue):
            return int(round(value.value))
    return default


def _first_date(entity: Entity, axis: str) -> datetime | None:
    for value in entity.facets.get(axis, ()):
        if isinstance(value, DateValue):
            return _from_ms(value.value)
    return None


def _first_categorical(entity: Entity, axis: str) -> str | None:
    for value in entity.facets.get(axis, ()):
        if isinstance(value, CategoricalValue):
            return value.value
    return None


def _card_from_entity(entity: Entity) -> ArchiveCard:
    if entity.kind != ARCHIVE_CARD_KIND:
        raise ArchiveCatalogError(
            f"entity {entity.id!r} has kind {str(entity.kind)!r}, not archive_card"
        )
    title = _first_text(entity, _AXIS_PREFIX + "title")
    primary_type = _first_text(entity, _AXIS_PREFIX + "type_id")
    assert title is not None and primary_type is not None
    description = _first_text(entity, _AXIS_PREFIX + "description", "")
    type_version = _first_text(entity, _AXIS_PREFIX + "type_version", "1") or "1"
    owner = _first_text(entity, _AXIS_PREFIX + "owner", "local") or "local"
    tags = tuple(
        value.value
        for value in entity.facets.get(_AXIS_PREFIX + "tags", ())
        if isinstance(value, TextValue)
    )
    favorite = _first_categorical(entity, _AXIS_PREFIX + "favorite") == "true"
    status_raw = _first_categorical(entity, _AXIS_PREFIX + "status") or "active"
    status = ArchiveCardStatus(status_raw)
    created_at = _first_date(entity, _AXIS_PREFIX + "created_at") or entity.provenance.at
    updated_at = _first_date(entity, _AXIS_PREFIX + "updated_at") or created_at
    last_opened_at = _first_date(entity, _AXIS_PREFIX + "last_opened_at")
    return ArchiveCard(
        archive_id=ArchiveId(str(entity.id)),
        title=title,
        description=description or "",
        primary_type_id=primary_type,
        type_version=type_version,
        config_rev=_first_measurable(entity, _AXIS_PREFIX + "config_rev"),
        owner=owner,
        tags=tags,
        favorite=favorite,
        icon=_first_text(entity, _AXIS_PREFIX + "icon", None),
        color=_first_text(entity, _AXIS_PREFIX + "color", None),
        status=status,
        created_at=created_at,
        updated_at=updated_at,
        last_opened_at=last_opened_at,
        object_count=_first_measurable(entity, _AXIS_PREFIX + "object_count"),
        storage_bytes=_first_measurable(entity, _AXIS_PREFIX + "storage_bytes"),
    )


def _truncate_ms(value: datetime) -> datetime:
    return value.replace(microsecond=(value.microsecond // 1000) * 1000)


def _normalize_card(card: ArchiveCard) -> ArchiveCard:
    created = _truncate_ms(_card_datetime(card.created_at))
    updated = max(created, _truncate_ms(_card_datetime(card.updated_at)))
    last_opened = (
        _truncate_ms(_card_datetime(card.last_opened_at))
        if card.last_opened_at is not None
        else None
    )
    return ArchiveCard(
        archive_id=card.archive_id,
        title=card.title,
        description=card.description,
        primary_type_id=card.primary_type_id,
        type_version=card.type_version,
        config_rev=card.config_rev,
        owner=card.owner,
        tags=card.tags,
        favorite=card.favorite,
        icon=card.icon,
        color=card.color,
        status=_card_status(card),
        created_at=created,
        updated_at=updated,
        last_opened_at=last_opened,
        object_count=card.object_count,
        storage_bytes=card.storage_bytes,
    )


def _entity_from_card(card: ArchiveCard, existing: Entity | None = None) -> Entity:
    provenance = (
        existing.provenance
        if existing is not None
        else Provenance(
            actor=Actor.USER,
            source=_CATALOG_SOURCE,
            at=_card_datetime(card.created_at),
        )
    )
    capabilities = (
        existing.capabilities if existing is not None else frozenset({Capability.EDITABLE})
    )
    return Entity(
        id=EntityId(str(card.archive_id)),
        kind=ARCHIVE_CARD_KIND,
        provenance=provenance,
        capabilities=capabilities,
        facets=_card_facets(card),
        archive_id=_CATALOG_ARCHIVE_SCOPE,
    )


def _coerce_datetime(value: datetime | str, *, what: str) -> datetime:
    if isinstance(value, str):
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError as error:
            raise ValueError(f"{what} must be an ISO-8601 datetime") from error
    elif isinstance(value, datetime):
        parsed = value
    else:
        raise ValueError(f"{what} must be a datetime")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{what} must be timezone-aware")
    return parsed.astimezone(UTC)


def _validate_nonnegative_int(value: Any, *, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{what} must be a non-negative integer")
    return value


def _ensure_catalog_manifest(
    engine: ArchiveEngine,
    registry: ArchiveTypeRegistry | None,
    clock: Callable[[], datetime],
) -> ArchiveEngine:
    manifests: dict[str, Any] = {item.canonical_type: item for item in engine.types}
    if registry is not None:
        for item in registry.available:
            manifests[item.canonical_type] = item
    try:
        engine.type(ARCHIVE_CATALOG_TYPE)
        has_manifest = True
    except UnknownArchiveTypeError:
        has_manifest = False
    if not has_manifest:
        manifests[ARCHIVE_CATALOG_TYPE] = ARCHIVE_CATALOG_MANIFEST
    if has_manifest and registry is None and engine.archive_id == _CATALOG_ARCHIVE_SCOPE:
        return engine
    combined = ArchiveTypeRegistry(builtins=tuple(manifests.values()))
    return ArchiveEngine(
        combined,
        engine.storage,
        clock=clock,
        archive_id=_CATALOG_ARCHIVE_SCOPE,
    )


class ArchiveCatalog:
    """Repository/service for archive catalog cards over ArchiveEngine."""

    CATALOG_ARCHIVE_ID = CATALOG_ARCHIVE_ID
    RESERVED_ARCHIVE_ID = CATALOG_ARCHIVE_ID
    CARD_KIND = ARCHIVE_CARD_KIND
    MANIFEST = ARCHIVE_CATALOG_MANIFEST

    def __init__(
        self,
        engine: ArchiveEngine | IStorageEngine | None = None,
        *,
        storage: IStorageEngine | None = None,
        registry: ArchiveTypeRegistry | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if isinstance(engine, ArchiveEngine):
            if storage is not None:
                raise ValueError("pass either engine or storage, not both")
            base_engine: ArchiveEngine | None = engine
            resolved_storage: IStorageEngine | None = None
        else:
            if engine is not None and storage is not None:
                raise ValueError("pass either engine or storage, not both")
            base_engine = None
            resolved_storage = storage if storage is not None else engine
        if base_engine is not None:
            resolved_clock = clock or base_engine.clock
            self._engine = _ensure_catalog_manifest(base_engine, registry, resolved_clock)
        else:
            resolved_clock = clock or _utc_now
            if resolved_storage is None:
                resolved_storage = StorageResolver().make_memory_storage()
            manifests = list(registry.available) if registry is not None else []
            type_ids = {item.canonical_type for item in manifests}
            if ARCHIVE_CATALOG_TYPE not in type_ids:
                manifests.append(ARCHIVE_CATALOG_MANIFEST)
            actual_registry = ArchiveTypeRegistry(builtins=tuple(manifests))
            self._engine = ArchiveEngine(
                actual_registry,
                _StorageAdapter(resolved_storage),
                clock=resolved_clock,
                archive_id=_CATALOG_ARCHIVE_SCOPE,
            )
        self._clock = resolved_clock
        self._manifests_synced = False

    @property
    def engine(self) -> ArchiveEngine:
        return self._engine

    @property
    def storage(self) -> ArchiveStorage:
        return self._engine.storage

    @property
    def manifest(self) -> Any:
        return ARCHIVE_CATALOG_MANIFEST

    @property
    def archive_id(self) -> ArchiveId:
        return CATALOG_ARCHIVE_ID

    @property
    def catalog_archive_id(self) -> str:
        return _CATALOG_ARCHIVE_SCOPE

    @property
    def object_kind(self) -> Kind:
        return ARCHIVE_CARD_KIND

    @classmethod
    def object_ref(cls, archive_id: ArchiveId | ObjectRef | str | ArchiveCard) -> ObjectRef:
        resolved = cls._resolve_archive_id(archive_id)
        return ObjectRef(
            archive_id=CATALOG_ARCHIVE_ID,
            kind=ARCHIVE_CARD_KIND,
            object_id=str(resolved),
        )

    card_ref = object_ref
    entry_ref = object_ref
    ref = object_ref

    @staticmethod
    def is_catalog_ref(ref: ObjectRef) -> bool:
        return (
            ref.archive_id == CATALOG_ARCHIVE_ID
            and ref.kind == ARCHIVE_CARD_KIND
            and not is_reserved_archive_id(ref.object_id)
        )

    async def _ready(self) -> None:
        if not self._manifests_synced:
            await self._engine.sync_manifests()
            self._manifests_synced = True

    @staticmethod
    def _resolve_archive_id(
        value: ArchiveId | ObjectRef | str | ArchiveCard,
    ) -> ArchiveId:
        if isinstance(value, ArchiveCard):
            return ArchiveId.parse(value.archive_id)
        if isinstance(value, ObjectRef):
            if value.archive_id != CATALOG_ARCHIVE_ID or value.kind != ARCHIVE_CARD_KIND:
                raise ArchiveCatalogError(
                    "ObjectRef does not point at a reserved catalog archive_card"
                )
            archive_id = ArchiveId(value.object_id)
        else:
            archive_id = ArchiveId.parse(value)
        return archive_id

    def _reject_reserved(self, archive_id: ArchiveId) -> None:
        if is_reserved_archive_id(archive_id):
            raise ArchiveCatalogConflictError(
                f"archive_id {str(archive_id)!r} is reserved for the system catalog archive"
            )

    def _write_context(self, context: CommandContext | None) -> CommandContext:
        if context is None:
            return _SYSTEM_CONTEXT
        if not isinstance(context, CommandContext):
            raise ArchivePermissionError("command context is required")
        context.require(ArchiveScope.WRITE)
        return context

    def _read_context(self, context: CommandContext | None) -> None:
        if context is None:
            return
        if not isinstance(context, CommandContext):
            raise ArchivePermissionError("command context is required")
        context.require(ArchiveScope.READ)

    def _check_rev(self, entity: Entity, expected_rev: int | None) -> None:
        if expected_rev is None:
            return
        if isinstance(expected_rev, bool) or not isinstance(expected_rev, int) or expected_rev < 0:
            raise ValueError("expected_rev must be a non-negative integer")
        if entity.rev != expected_rev:
            raise ArchiveCatalogConflictError(
                f"rev conflict for archive_card {str(entity.id)!r}: "
                f"expected {expected_rev}, current {entity.rev}"
            )

    def _raise_storage_errors(self, errors: list[DomainError], *, action: str) -> None:
        if not errors:
            return
        if any(error.code is ErrorCode.CONFLICT for error in errors):
            raise ArchiveCatalogConflictError(f"{action} conflict: " + "; ".join(map(str, errors)))
        raise ArchiveCatalogError(f"{action} failed: " + "; ".join(map(str, errors)))

    async def _get_entity(
        self, archive_id: ArchiveId | ObjectRef | str | ArchiveCard
    ) -> Entity | None:
        resolved = self._resolve_archive_id(archive_id)
        if is_reserved_archive_id(resolved):
            return None
        entity = await self._engine.get(EntityId(str(resolved)))
        if entity is None or entity.deleted_at is not None:
            return None
        if entity.kind != ARCHIVE_CARD_KIND:
            return None
        return entity

    async def _load(
        self, archive_id: ArchiveId | ObjectRef | str | ArchiveCard
    ) -> tuple[Entity, ArchiveCard]:
        resolved = self._resolve_archive_id(archive_id)
        self._reject_reserved(resolved)
        entity = await self._get_entity(resolved)
        if entity is None:
            raise ArchiveCatalogNotFoundError(f"archive card {str(resolved)!r} not found")
        return entity, _card_from_entity(entity)

    async def _store(
        self,
        card: ArchiveCard,
        existing: Entity | None,
        *,
        expected_rev: int | None,
        context: CommandContext | None,
        action: str,
    ) -> ArchiveCard:
        normalized = _normalize_card(card)
        entity = _entity_from_card(normalized, existing)
        errors = await self._engine.put(
            entity,
            self._write_context(context),
            expected_rev=expected_rev,
        )
        self._raise_storage_errors(errors, action=action)
        return normalized

    async def create(
        self,
        card: ArchiveCard | Mapping[str, Any] | None = None,
        *,
        expected_rev: int | None = None,
        context: CommandContext | None = None,
        **fields: Any,
    ) -> ArchiveCard:
        await self._ready()
        if card is None:
            data = dict(fields)
            data.setdefault("created_at", self._clock())
            card_obj = ArchiveCard(**data)
        elif isinstance(card, Mapping):
            merged = dict(card)
            merged.update(fields)
            card_obj = ArchiveCard.from_dict(merged)
        else:
            card_obj = card.with_updates(**fields) if fields else card
        self._reject_reserved(ArchiveId.parse(card_obj.archive_id))
        if expected_rev is not None and expected_rev != 0:
            raise ArchiveCatalogConflictError(
                "new archive_card must be created with expected_rev=0"
            )
        if await self._get_entity(card_obj.archive_id) is not None:
            raise ArchiveCatalogConflictError(
                f"archive card for {str(card_obj.archive_id)!r} already exists"
            )
        return await self._store(
            card_obj,
            None,
            expected_rev=0,
            context=context,
            action="create archive_card",
        )

    async def get(
        self,
        archive_id: ArchiveId | ObjectRef | str | ArchiveCard,
        *,
        context: CommandContext | None = None,
    ) -> ArchiveCard | None:
        await self._ready()
        self._read_context(context)
        entity = await self._get_entity(archive_id)
        if entity is None:
            return None
        return _card_from_entity(entity)

    get_card = get

    async def get_with_rev(
        self,
        archive_id: ArchiveId | ObjectRef | str | ArchiveCard,
    ) -> tuple[ArchiveCard, int] | None:
        await self._ready()
        entity = await self._get_entity(archive_id)
        if entity is None:
            return None
        return _card_from_entity(entity), entity.rev

    async def rev(self, archive_id: ArchiveId | ObjectRef | str | ArchiveCard) -> int | None:
        entry = await self.get_with_rev(archive_id)
        return None if entry is None else entry[1]

    get_entry = get_with_rev

    async def get_rev(self, archive_id: ArchiveId | ObjectRef | str | ArchiveCard) -> int | None:
        return await self.rev(archive_id)

    async def list(
        self,
        *,
        owner: str | None = None,
        status: ArchiveCardStatus | str | Sequence[ArchiveCardStatus | str] | None = None,
        favorite: bool | None = None,
        type_id: str | None = None,
        primary_type_id: str | None = None,
        type: str | None = None,
        title: str | None = None,
        title_contains: str | None = None,
        updated_after: datetime | str | None = None,
        updated_before: datetime | str | None = None,
        updated_from: datetime | str | None = None,
        updated_to: datetime | str | None = None,
        updated_since: datetime | str | None = None,
        updated_until: datetime | str | None = None,
        updated: datetime | str | None = None,
        updated_at_from: datetime | str | None = None,
        updated_at_to: datetime | str | None = None,
        include_deleted: bool = False,
        sort_by: str | None = None,
        sort: str | None = None,
        order_by: str | None = None,
        descending: bool | None = None,
        reverse: bool | None = None,
        ascending: bool | None = None,
        order: str | None = None,
        limit: int | None = None,
        offset: int = 0,
        filters: Mapping[str, Any] | None = None,
        context: CommandContext | None = None,
    ) -> tuple[ArchiveCard, ...]:
        await self._ready()
        self._read_context(context)
        if filters is not None:
            owner = owner if owner is not None else filters.get("owner")
            status = status if status is not None else filters.get("status")
            favorite = favorite if favorite is not None else filters.get("favorite")
            type_id = (
                type_id if type_id is not None else filters.get("type_id", filters.get("type"))
            )
            primary_type_id = (
                primary_type_id if primary_type_id is not None else filters.get("primary_type_id")
            )
            title = title if title is not None else filters.get("title")
            if title_contains is None:
                title_contains = filters.get("title_contains")
            updated_after = (
                updated_after if updated_after is not None else filters.get("updated_after")
            )
            updated_before = (
                updated_before if updated_before is not None else filters.get("updated_before")
            )
            if include_deleted is False and "include_deleted" in filters:
                include_deleted = bool(filters["include_deleted"])
        if type is not None:
            if type_id is None and primary_type_id is None:
                type_id = type
            elif type_id not in (None, type) or primary_type_id not in (None, type):
                raise ValueError("conflicting type filters")
        if type_id is not None and primary_type_id is not None and type_id != primary_type_id:
            raise ValueError("conflicting type_id and primary_type_id filters")
        resolved_type = type_id if type_id is not None else primary_type_id
        if favorite is not None and not isinstance(favorite, bool):
            raise ValueError("favorite filter must be bool")
        if title is not None and title_contains is not None:
            raise ValueError("pass either title or title_contains")
        title_query = title if title is not None else title_contains

        statuses: set[str] | None = None
        if status is not None:
            if isinstance(status, (str, ArchiveCardStatus)):
                statuses = {ArchiveCardStatus(status).value}
            else:
                statuses = {ArchiveCardStatus(item).value for item in status}
            if not statuses:
                raise ValueError("status filter must not be empty")
        elif not include_deleted:
            statuses = {
                ArchiveCardStatus.ACTIVE.value,
                ArchiveCardStatus.ARCHIVED.value,
            }

        after_raw = next(
            (
                item
                for item in (
                    updated_after,
                    updated_from,
                    updated_since,
                    updated,
                    updated_at_from,
                )
                if item is not None
            ),
            None,
        )
        before_raw = next(
            (
                item
                for item in (updated_before, updated_to, updated_until, updated_at_to)
                if item is not None
            ),
            None,
        )
        after = _coerce_datetime(after_raw, what="updated_after") if after_raw is not None else None
        before = (
            _coerce_datetime(before_raw, what="updated_before") if before_raw is not None else None
        )

        explicit_sort = sort_by or sort or order_by
        if explicit_sort is None and order is not None and order not in ("asc", "desc"):
            explicit_sort = order
        normalized_sort = explicit_sort or _DEFAULT_SORT
        if order in ("asc", "desc") and descending is None:
            descending = order == "desc"
        if reverse is not None:
            descending = reverse
        if ascending is not None:
            descending = not ascending
        if descending is None:
            descending = not bool(explicit_sort)
        if not isinstance(descending, bool):
            raise ValueError("descending must be a bool")
        sort_field = _SORT_ALIASES.get(normalized_sort)
        if sort_field is None:
            raise ValueError(f"unknown archive card sort field {normalized_sort!r}")

        entities = await self._engine.list(include_deleted=False)
        cards: list[ArchiveCard] = []
        for entity in entities:
            if entity.kind != ARCHIVE_CARD_KIND:
                continue
            if is_reserved_archive_id(str(entity.id)):
                continue
            card = _card_from_entity(entity)
            if owner is not None and card.owner != owner:
                continue
            if statuses is not None and _card_status(card).value not in statuses:
                continue
            if favorite is not None and card.favorite is not favorite:
                continue
            if resolved_type is not None and card.primary_type_id != resolved_type:
                continue
            if title_query is not None and title_query.casefold() not in card.title.casefold():
                continue
            updated_at = _card_datetime(card.updated_at)
            if after is not None and updated_at < after:
                continue
            if before is not None and updated_at > before:
                continue
            cards.append(card)

        cards.sort(key=lambda card: str(card.archive_id))
        cards.sort(key=self._sort_key(sort_field), reverse=descending)
        if offset < 0 or isinstance(offset, bool):
            raise ValueError("offset must be a non-negative integer")
        if limit is not None:
            if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
                raise ValueError("limit must be a non-negative integer or None")
            cards = cards[offset : offset + limit]
        elif offset:
            cards = cards[offset:]
        return tuple(cards)

    list_cards = list

    @staticmethod
    def _sort_key(field: str) -> Callable[[ArchiveCard], Any]:
        if field == "archive_id":
            return lambda card: str(card.archive_id)
        if field == "title":
            return lambda card: card.title.casefold()
        if field == "owner":
            return lambda card: card.owner
        if field == "status":
            return lambda card: _card_status(card).value
        if field == "favorite":
            return lambda card: card.favorite
        if field == "type_id":
            return lambda card: card.primary_type_id
        if field == "type_version":
            return lambda card: card.type_version
        if field == "config_rev":
            return lambda card: card.config_rev
        if field == "updated_at":
            return lambda card: _card_datetime(card.updated_at)
        if field == "created_at":
            return lambda card: _card_datetime(card.created_at)
        if field == "last_opened_at":
            epoch = datetime.min.replace(tzinfo=UTC)
            return lambda card: (
                _card_datetime(card.last_opened_at) if card.last_opened_at else epoch
            )
        if field == "object_count":
            return lambda card: card.object_count
        if field == "storage_bytes":
            return lambda card: card.storage_bytes
        raise ValueError(f"unsupported sort field {field!r}")

    async def update(
        self,
        card_or_id: ArchiveCard | Mapping[str, Any] | ArchiveId | ObjectRef | str | None = None,
        *,
        card: ArchiveCard | Mapping[str, Any] | None = None,
        expected_rev: int | None = None,
        context: CommandContext | None = None,
        **changes: Any,
    ) -> ArchiveCard:
        await self._ready()
        if card is not None:
            parsed = ArchiveCard.parse(card) if isinstance(card, Mapping) else card
            if card_or_id is not None:
                given_id = self._resolve_archive_id(card_or_id)  # type: ignore[arg-type]
                if given_id != parsed.archive_id:
                    raise ArchiveCatalogConflictError("archive_id cannot be changed")
            if changes:
                parsed = parsed.with_updates(**changes)
            archive_id = parsed.archive_id
            updated_card: ArchiveCard | None = parsed
        elif isinstance(card_or_id, ArchiveCard):
            parsed = card_or_id
            if changes:
                parsed = parsed.with_updates(**changes)
            archive_id = parsed.archive_id
            updated_card = parsed
        elif isinstance(card_or_id, Mapping):
            parsed = ArchiveCard.from_dict(card_or_id)
            if changes:
                parsed = parsed.with_updates(**changes)
            archive_id = parsed.archive_id
            updated_card = parsed
        elif card_or_id is not None:
            archive_id = self._resolve_archive_id(card_or_id)
            updated_card = None
        else:
            raise ValueError("update requires archive_id or ArchiveCard")
        self._reject_reserved(ArchiveId.parse(archive_id))
        entity, existing_card = await self._load(archive_id)
        self._check_rev(entity, expected_rev)
        if updated_card is None:
            change_data = dict(changes)
            if "updated_at" not in change_data:
                change_data["updated_at"] = self._clock()
            updated_card = existing_card.with_updates(**change_data)
        else:
            if updated_card.archive_id != existing_card.archive_id:
                raise ArchiveCatalogConflictError("archive_id cannot be changed")
            if updated_card.created_at != existing_card.created_at:
                raise ArchiveCatalogConflictError("created_at is immutable")
        return await self._store(
            updated_card,
            entity,
            expected_rev=expected_rev if expected_rev is not None else entity.rev,
            context=context,
            action="update archive_card",
        )

    async def delete(
        self,
        archive_id: ArchiveId | ObjectRef | str,
        *,
        expected_rev: int | None = None,
        context: CommandContext | None = None,
        updated_at: datetime | str | None = None,
    ) -> ArchiveCard:
        await self._ready()
        entity, existing = await self._load(archive_id)
        self._check_rev(entity, expected_rev)
        new_updated = (
            _coerce_datetime(updated_at, what="updated_at")
            if updated_at is not None
            else self._clock()
        )
        card = existing.with_status(ArchiveCardStatus.DELETED, updated_at=new_updated)
        return await self._store(
            card,
            entity,
            expected_rev=expected_rev if expected_rev is not None else entity.rev,
            context=context,
            action="delete archive_card",
        )

    async def restore(
        self,
        archive_id: ArchiveId | ObjectRef | str,
        *,
        expected_rev: int | None = None,
        context: CommandContext | None = None,
        updated_at: datetime | str | None = None,
    ) -> ArchiveCard:
        await self._ready()
        entity, existing = await self._load(archive_id)
        self._check_rev(entity, expected_rev)
        new_updated = (
            _coerce_datetime(updated_at, what="updated_at")
            if updated_at is not None
            else self._clock()
        )
        card = existing.with_status(ArchiveCardStatus.ACTIVE, updated_at=new_updated)
        return await self._store(
            card,
            entity,
            expected_rev=expected_rev if expected_rev is not None else entity.rev,
            context=context,
            action="restore archive_card",
        )

    async def update_stats(
        self,
        archive_id: ArchiveId | ObjectRef | str,
        object_count: int | None = None,
        storage_bytes: int | None = None,
        *,
        expected_rev: int | None = None,
        context: CommandContext | None = None,
        updated_at: datetime | str | None = None,
    ) -> ArchiveCard:
        await self._ready()
        entity, existing = await self._load(archive_id)
        self._check_rev(entity, expected_rev)
        if object_count is not None:
            object_count = _validate_nonnegative_int(object_count, what="object_count")
        if storage_bytes is not None:
            storage_bytes = _validate_nonnegative_int(storage_bytes, what="storage_bytes")
        new_updated = (
            _coerce_datetime(updated_at, what="updated_at")
            if updated_at is not None
            else self._clock()
        )
        card = existing.with_stats(
            object_count=object_count if object_count is not None else existing.object_count,
            storage_bytes=storage_bytes if storage_bytes is not None else existing.storage_bytes,
            updated_at=new_updated,
        )
        return await self._store(
            card,
            entity,
            expected_rev=expected_rev if expected_rev is not None else entity.rev,
            context=context,
            action="update archive card stats",
        )

    async def with_status(
        self,
        archive_id: ArchiveId | ObjectRef | str,
        status: ArchiveCardStatus | str,
        *,
        expected_rev: int | None = None,
        context: CommandContext | None = None,
        updated_at: datetime | str | None = None,
    ) -> ArchiveCard:
        await self._ready()
        entity, existing = await self._load(archive_id)
        self._check_rev(entity, expected_rev)
        new_updated = (
            _coerce_datetime(updated_at, what="updated_at")
            if updated_at is not None
            else self._clock()
        )
        card = existing.with_status(status, updated_at=new_updated)
        return await self._store(
            card,
            entity,
            expected_rev=expected_rev if expected_rev is not None else entity.rev,
            context=context,
            action="change archive card status",
        )

    async def set_status(
        self,
        archive_id: ArchiveId | ObjectRef | str,
        status: ArchiveCardStatus | str,
        *,
        expected_rev: int | None = None,
        context: CommandContext | None = None,
        updated_at: datetime | str | None = None,
    ) -> ArchiveCard:
        return await self.with_status(
            archive_id,
            status,
            expected_rev=expected_rev,
            context=context,
            updated_at=updated_at,
        )


__all__ = [
    "ArchiveCatalog",
    "ArchiveCatalogConflictError",
    "ArchiveCatalogError",
    "ArchiveCatalogNotFoundError",
]
