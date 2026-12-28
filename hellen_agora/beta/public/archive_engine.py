"""Базовый archive engine: manifest/KindPolicy validation и storage фасад."""

from __future__ import annotations

import builtins
from collections.abc import Callable, Sequence
from dataclasses import fields, replace
from datetime import UTC, datetime
from typing import Protocol

from hellen_axis.psi.contracts.alpha import (
    DEFAULT_ARCHIVE_ID,
    AxisDefinition,
    DomainError,
    Entity,
    EntityId,
    ErrorCode,
    Kind,
    Query,
    QueryResult,
    ReferenceLink,
    StorageSchema,
    validate_archive_id,
)

from hellen_agora.beta.public.archive_registry import ArchiveTypeRegistry
from hellen_agora.psi.contracts.alpha import (
    ArchiveId,
    ArchivePermissionError,
    ArchiveScope,
    ArchiveTypeManifest,
    ArchiveValidationError,
    CommandContext,
)


class ArchiveStorage(Protocol):
    """Порт storage для archive engine.

    Реализация — адаптер к `hellen_axis.IStorageEngine`; engine не знает
    конкретный backend и не содержит доменных special cases.
    """

    async def put(
        self,
        entity: Entity,
        *,
        expected_rev: int | None = None,
        archive_id: str | None = None,
    ) -> list[DomainError]: ...

    async def get(
        self, entity_id: EntityId, archive_id: str = DEFAULT_ARCHIVE_ID
    ) -> Entity | None: ...

    async def fetch_many(
        self, ids: Sequence[EntityId], archive_id: str = DEFAULT_ARCHIVE_ID
    ) -> tuple[Entity, ...]: ...

    async def delete(self, entity_id: EntityId, archive_id: str = DEFAULT_ARCHIVE_ID) -> bool: ...

    async def exists(self, entity_id: EntityId, archive_id: str = DEFAULT_ARCHIVE_ID) -> bool: ...

    async def list(
        self,
        include_deleted: bool = False,
        archive_id: str | None = DEFAULT_ARCHIVE_ID,
    ) -> tuple[Entity, ...]: ...

    async def count(self, archive_id: str | None = DEFAULT_ARCHIVE_ID) -> int: ...

    async def query(self, query: Query, *, archive_id: str | None = None) -> QueryResult: ...

    async def references_to(
        self,
        entity_id: EntityId,
        axes: Sequence[str] | None = None,
        *,
        include_deleted: bool = False,
        archive_id: str = DEFAULT_ARCHIVE_ID,
    ) -> tuple[ReferenceLink, ...]: ...

    async def get_schema(self) -> StorageSchema: ...

    async def set_schema(self, schema: StorageSchema) -> builtins.list[DomainError]: ...


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _archive_scope(value: str | ArchiveId) -> str:
    try:
        return str(ArchiveId.parse(value))
    except ValueError as error:
        raise ArchiveValidationError(f"invalid archive_id: {error}") from error


def _axis_non_value_fields_equal(
    existing: AxisDefinition,
    candidate: AxisDefinition,
) -> bool:
    """Compare every AxisDefinition field except categorical values."""
    for item in fields(AxisDefinition):
        if item.name == "values":
            continue
        if getattr(existing, item.name) != getattr(candidate, item.name):
            return False
    return True


def _axis_additive_evolution(
    existing: AxisDefinition,
    candidate: AxisDefinition,
) -> bool:
    """Return True for safe additive vocabulary growth.

    All axis semantics (name/kind/strict/multi/target/required/searchable/
    sortable/description/display/unit) must stay identical and every existing
    categorical value must remain present in the updated manifest axis.
    Existing values may be extended with additional vocabulary values.
    """
    if existing == candidate:
        return False
    if not _axis_non_value_fields_equal(existing, candidate):
        return False
    return set(existing.values).issubset(set(candidate.values))


class ArchiveEngine:
    """Generic archive engine поверх registry и storage.

    Manifest/kind/axis validation и actor scopes — здесь. KindPolicy
    (mutation/delete) применяет storage (axis contract 11); engine не
    дублирует его правила.
    """

    def __init__(
        self,
        registry: ArchiveTypeRegistry,
        storage: ArchiveStorage,
        *,
        clock: Callable[[], datetime] | None = None,
        archive_id: str | ArchiveId = DEFAULT_ARCHIVE_ID,
    ) -> None:
        self._registry = registry
        self._storage = storage
        self._clock = clock or _utc_now
        self._archive_id = _archive_scope(archive_id)
        self._manifests_synced = False

    @property
    def archive_id(self) -> str:
        return self._archive_id

    @property
    def archive_ref(self) -> ArchiveId:
        return ArchiveId(self._archive_id)

    archive_scope = archive_id

    @property
    def registry(self) -> ArchiveTypeRegistry:
        return self._registry

    @property
    def storage(self) -> ArchiveStorage:
        return self._storage

    @property
    def clock(self) -> Callable[[], datetime]:
        return self._clock

    @property
    def types(self) -> tuple[ArchiveTypeManifest, ...]:
        return self._registry.available

    def type(self, canonical_type: str) -> ArchiveTypeManifest:
        return self._registry.get(canonical_type)

    def _manifest_for_kind(self, kind: Kind) -> ArchiveTypeManifest:
        for manifest in self._registry.available:
            if str(kind) in manifest.canonical_kind_ids:
                return manifest
        raise ArchiveValidationError(
            f"kind {str(kind)!r} is not declared by an active archive type"
        )

    async def sync_manifests(self, *, force: bool = False) -> builtins.list[str]:
        """Перенести оси/политики active manifests в StorageSchema.

        Возвращает список изменённых canonical axis/kind ids. Старые
        manifest без axes/kind_policies ничего не меняют.
        """
        if self._manifests_synced and not force:
            return []
        current = await self._storage.get_schema()
        axes_by_name = {axis.name: axis for axis in current.user_axes}
        policies_by_kind = {str(policy.kind): policy for policy in current.kind_policies}
        changed: list[str] = []

        for manifest in self._registry.available:
            for axis in manifest.canonical_axes:
                existing_axis = axes_by_name.get(axis.name)
                if existing_axis is None:
                    axes_by_name[axis.name] = axis
                    changed.append(axis.name)
                elif existing_axis != axis:
                    if _axis_additive_evolution(existing_axis, axis):
                        axes_by_name[axis.name] = axis
                        changed.append(axis.name)
                    else:
                        raise ArchiveValidationError(
                            f"axis {axis.name!r} conflicts with existing storage schema"
                        )
            for policy in manifest.canonical_kind_policies:
                kind = str(policy.kind)
                existing_policy = policies_by_kind.get(kind)
                if existing_policy is None:
                    policies_by_kind[kind] = policy
                    changed.append(kind)
                elif existing_policy != policy:
                    raise ArchiveValidationError(
                        f"kind policy {kind!r} conflicts with existing storage schema"
                    )

        if changed:
            schema = StorageSchema(
                version=current.version + 1,
                axes=tuple(axes_by_name.values()),
                kind_policies=tuple(policies_by_kind.values()),
            )
            errors = await self._storage.set_schema(schema)
            if errors:
                detail = "; ".join(str(error) for error in errors)
                raise ArchiveValidationError(f"cannot apply archive manifests: {detail}")
        self._manifests_synced = True
        return changed

    def _check_entity_archive(self, entity: Entity) -> Entity:
        try:
            actual = validate_archive_id(entity.archive_id)
        except ValueError as error:
            raise ArchiveValidationError(f"invalid entity archive_id: {error}") from error
        if actual != self._archive_id:
            raise ArchiveValidationError(
                f"entity {entity.id!r} belongs to archive {actual!r}, "
                f"engine archive scope is {self._archive_id!r}"
            )
        return entity

    def _validate_entity(self, entity: Entity) -> ArchiveTypeManifest:
        self._check_entity_archive(entity)
        manifest = self._manifest_for_kind(entity.kind)
        declared_axes = set(manifest.canonical_axis_ids)
        for axis in entity.facets:
            if not axis.startswith(f"{manifest.canonical_type}."):
                raise ArchiveValidationError(
                    f"axis {axis!r} is outside archive type namespace {manifest.canonical_type!r}"
                )
            if declared_axes and axis not in declared_axes:
                raise ArchiveValidationError(
                    f"axis {axis!r} is not declared by archive type {manifest.canonical_type!r}"
                )
        return manifest

    async def put(
        self,
        entity: Entity,
        context: CommandContext,
        *,
        expected_rev: int | None = None,
    ) -> list[DomainError]:
        _require(context, ArchiveScope.WRITE)
        await self.sync_manifests()
        self._validate_entity(entity)
        return await self._storage.put(entity, expected_rev=expected_rev)

    async def append(self, entity: Entity, context: CommandContext) -> list[DomainError]:
        _require(context, ArchiveScope.APPEND)
        await self.sync_manifests()
        self._validate_entity(entity)
        return await self._storage.put(entity, expected_rev=0)

    async def delete(self, entity_id: EntityId, context: CommandContext) -> list[DomainError]:
        _require(context, ArchiveScope.DELETE)
        await self.sync_manifests()
        existing = await self._storage.get(entity_id, archive_id=self._archive_id)
        if existing is None:
            return [
                DomainError(
                    code=ErrorCode.CONFLICT,
                    detail="entity does not exist",
                    entity_id=entity_id,
                )
            ]
        self._validate_entity(existing)
        tombstone = replace(existing, deleted_at=self._clock())
        return await self._storage.put(tombstone, expected_rev=existing.rev)

    async def get(self, entity_id: EntityId) -> Entity | None:
        entity = await self._storage.get(entity_id, archive_id=self._archive_id)
        if entity is None:
            return None
        return self._check_entity_archive(entity)

    async def fetch_many(self, ids: tuple[EntityId, ...]) -> tuple[Entity, ...]:
        entities = await self._storage.fetch_many(ids, archive_id=self._archive_id)
        return tuple(self._check_entity_archive(entity) for entity in entities)

    async def list(self, include_deleted: bool = False) -> tuple[Entity, ...]:
        entities = await self._storage.list(
            include_deleted=include_deleted,
            archive_id=self._archive_id,
        )
        return tuple(self._check_entity_archive(entity) for entity in entities)

    async def count(self) -> int:
        return await self._storage.count(archive_id=self._archive_id)

    async def query(self, query: Query) -> QueryResult:
        await self.sync_manifests()
        return await self._storage.query(query, archive_id=self._archive_id)

    async def references_to(
        self,
        entity_id: EntityId,
        axes: Sequence[str] | None = None,
        *,
        include_deleted: bool = False,
    ) -> tuple[ReferenceLink, ...]:
        return await self._storage.references_to(
            entity_id,
            axes,
            include_deleted=include_deleted,
            archive_id=self._archive_id,
        )


def _require(context: CommandContext, scope: ArchiveScope) -> None:
    if not isinstance(context, CommandContext):
        raise ArchivePermissionError("command context is required")
    if not context.allows(scope):
        raise ArchivePermissionError(f"actor {context.actor.value!r} lacks scope {scope.value!r}")


__all__ = ["ArchiveEngine", "ArchiveStorage"]
