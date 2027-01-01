"""Базовый archive engine: manifest/KindPolicy validation и storage фасад."""

from __future__ import annotations

import builtins
import contextlib
import inspect
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, fields, replace
from datetime import UTC, datetime
from typing import Protocol

from hellen_axis.psi.contracts.alpha import (
    DEFAULT_ARCHIVE_ID,
    AxisDefinition,
    AxisKind,
    DeleteMode,
    DomainError,
    Entity,
    EntityId,
    ErrorCode,
    Kind,
    MutationMode,
    OnDelete,
    Query,
    QueryResult,
    RefArchiveScope,
    ReferenceLink,
    ReferenceValue,
    StorageSchema,
    validate_archive_id,
)

from hellen_agora.beta.public.archive_registry import ArchiveTypeRegistry
from hellen_agora.psi.contracts.alpha import (
    CORE_AXES,
    CORE_AXIS_NAMES,
    CORE_PARENT_AXIS_NAME,
    ArchiveId,
    ArchivePermissionError,
    ArchiveScope,
    ArchiveTypeManifest,
    ArchiveValidationError,
    CommandContext,
    ObjectRef,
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

    async def put_many(
        self,
        entities: Sequence[Entity],
        *,
        expected_revs: Sequence[int | None] | None = None,
    ) -> list[DomainError]: ...

    async def upsert_many(
        self,
        entities: Sequence[Entity],
        *,
        expected_revs: Sequence[int | None] | None = None,
    ) -> list[DomainError]: ...

    async def delete(
        self,
        entity_id: EntityId,
        archive_id: str = DEFAULT_ARCHIVE_ID,
        *,
        expected_rev: int | None = None,
    ) -> bool: ...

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


def _resolve_limit(
    primary: int | None,
    alias: int | None,
    *,
    name: str,
) -> int | None:
    if primary is not None and alias is not None and primary != alias:
        raise ValueError(f"conflicting {name} values")
    value = primary if primary is not None else alias
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer or None")
    return value


def _effective_limit(
    configured: int | None,
    canonical: int,
    alias: int,
    default: int,
) -> int:
    if configured is not None:
        return configured
    if canonical != default:
        return canonical
    if alias != default:
        return alias
    return default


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


def _core_axis_additive_evolution(
    existing: AxisDefinition,
    candidate: AxisDefinition,
) -> bool:
    """Only the legacy core.parent SAME -> ANY scope widening is additive."""
    if existing == candidate:
        return False
    for item in fields(AxisDefinition):
        if item.name in {"ref_archive_scope", "description"}:
            continue
        if getattr(existing, item.name) != getattr(candidate, item.name):
            return False
    return (
        existing.ref_archive_scope is RefArchiveScope.SAME
        and candidate.ref_archive_scope is RefArchiveScope.ANY
    )


#: Default cascade safety limits (nodes include the initial delete target).
CASCADE_MAX_NODES = 256
CASCADE_MAX_DEPTH = 32
MAX_CASCADE_NODES = CASCADE_MAX_NODES
MAX_CASCADE_DEPTH = CASCADE_MAX_DEPTH
DEFAULT_CASCADE_MAX_NODES = CASCADE_MAX_NODES
DEFAULT_CASCADE_MAX_DEPTH = CASCADE_MAX_DEPTH

#: Scope required by ArchiveEngine.restore (restore is an un-delete write).
RESTORE_SCOPE = ArchiveScope.WRITE

#: Scope required by ArchiveEngine.purge (hard-delete GC).
PURGE_SCOPE = ArchiveScope.DELETE

#: Fixed DomainError code used by parent DAG validation (there is no axis
#: ErrorCode variant yet; detail/axis identify the cycle).
PARENT_CYCLE_ERROR_CODE = ErrorCode.CONFLICT
PARENT_CYCLE_CODE = PARENT_CYCLE_ERROR_CODE

#: Default bounded parent-DAG traversal limits.
PARENT_MAX_NODES = 256
PARENT_MAX_DEPTH = 32
MAX_PARENT_NODES = PARENT_MAX_NODES
MAX_PARENT_DEPTH = PARENT_MAX_DEPTH
DEFAULT_PARENT_MAX_NODES = PARENT_MAX_NODES
DEFAULT_PARENT_MAX_DEPTH = PARENT_MAX_DEPTH


@dataclass(slots=True)
class _DeletePlan:
    target: Entity
    tombstones: tuple[Entity, ...]
    updates: tuple[tuple[Entity, Entity], ...]
    deleted_at: datetime


class ArchiveEngine:
    """Generic archive engine поверх registry и storage.

    Manifest/kind/axis validation и actor scopes — здесь. KindPolicy
    (mutation/delete) применяет storage (axis contract 11); engine не
    дублирует его правила.

    ``delete`` enforces incoming-reference ``on_delete`` policies from the
    storage schema (``restrict`` default, ``cascade``, ``set_null``,
    ``retain``). Policies are evaluated for every visible same-archive
    ``ReferenceValue`` link regardless of ``ref_class``: soft references are
    included and follow their axis policy; the recommended soft policy is
    ``retain``.

    Cross-archive incoming links (``ReferenceLink.archive_id`` differs from
    the target archive) are handled fail-safely: ``retain`` allows target
    deletion and keeps the source link untouched; ``restrict``,
    ``set_null`` and ``cascade`` all reject deletion with
    ``ErrorCode.REFERENCE_IN_USE`` and no writes (cross-archive mutation is
    never executed automatically). ACL/visibility checks for cross-archive
    sources are not applied here.
    """

    def __init__(
        self,
        registry: ArchiveTypeRegistry,
        storage: ArchiveStorage,
        *,
        clock: Callable[[], datetime] | None = None,
        archive_id: str | ArchiveId = DEFAULT_ARCHIVE_ID,
        cascade_max_nodes: int | None = None,
        cascade_max_depth: int | None = None,
        max_cascade_nodes: int | None = None,
        max_cascade_depth: int | None = None,
        parent_max_nodes: int | None = None,
        parent_max_depth: int | None = None,
        max_parent_nodes: int | None = None,
        max_parent_depth: int | None = None,
    ) -> None:
        self._registry = registry
        self._storage = storage
        self._clock = clock or _utc_now
        self._archive_id = _archive_scope(archive_id)
        self._manifests_synced = False
        self._synced_dynamic_revision = -1
        nodes_limit = _resolve_limit(
            cascade_max_nodes,
            max_cascade_nodes,
            name="cascade_max_nodes",
        )
        depth_limit = _resolve_limit(
            cascade_max_depth,
            max_cascade_depth,
            name="cascade_max_depth",
        )
        self._cascade_max_nodes = nodes_limit
        self._cascade_max_depth = depth_limit
        self._parent_max_nodes = _resolve_limit(
            parent_max_nodes,
            max_parent_nodes,
            name="parent_max_nodes",
        )
        self._parent_max_depth = _resolve_limit(
            parent_max_depth,
            max_parent_depth,
            name="parent_max_depth",
        )

    @property
    def cascade_max_nodes(self) -> int:
        return self._cascade_max_nodes if self._cascade_max_nodes is not None else CASCADE_MAX_NODES

    @property
    def cascade_max_depth(self) -> int:
        return self._cascade_max_depth if self._cascade_max_depth is not None else CASCADE_MAX_DEPTH

    @property
    def parent_max_nodes(self) -> int:
        return (
            self._parent_max_nodes
            if self._parent_max_nodes is not None
            else (
                MAX_PARENT_NODES
                if MAX_PARENT_NODES != DEFAULT_PARENT_MAX_NODES
                else PARENT_MAX_NODES
            )
        )

    @property
    def parent_max_depth(self) -> int:
        return (
            self._parent_max_depth
            if self._parent_max_depth is not None
            else (
                MAX_PARENT_DEPTH
                if MAX_PARENT_DEPTH != DEFAULT_PARENT_MAX_DEPTH
                else PARENT_MAX_DEPTH
            )
        )

    max_parent_nodes = parent_max_nodes
    max_parent_depth = parent_max_depth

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
        resolved = self._registry.resolve_dynamic_kind(str(kind))
        if resolved is not None:
            return resolved[0]
        raise ArchiveValidationError(
            f"kind {str(kind)!r} is not declared by an active archive type"
        )

    async def sync_manifests(self, *, force: bool = False) -> builtins.list[str]:
        """Перенести оси/политики active manifests в StorageSchema.

        Возвращает список изменённых canonical axis/kind ids. Старые
        manifest без axes/kind_policies ничего не меняют.
        """
        if (
            self._manifests_synced
            and not force
            and self._synced_dynamic_revision == self._registry.dynamic_revision
        ):
            return []
        current = await self._storage.get_schema()
        axes_by_name = {axis.name: axis for axis in current.user_axes}
        policies_by_kind = {str(policy.kind): policy for policy in current.kind_policies}
        changed: list[str] = []

        for core_axis in CORE_AXES:
            existing_core = axes_by_name.get(core_axis.name)
            if existing_core is None:
                axes_by_name[core_axis.name] = core_axis
                changed.append(core_axis.name)
            elif existing_core != core_axis:
                if _core_axis_additive_evolution(existing_core, core_axis):
                    axes_by_name[core_axis.name] = core_axis
                    changed.append(core_axis.name)
                else:
                    raise ArchiveValidationError(
                        f"core axis {core_axis.name!r} conflicts with existing storage schema"
                    )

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
            if manifest.dynamic_kinds:
                for spec in self._registry.dynamic_specs(manifest.canonical_type):
                    canonical_kind = spec.canonical_kind(manifest.canonical_type)
                    for axis in spec.canonical_axes(canonical_kind):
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
                    for policy in spec.canonical_kind_policies(canonical_kind):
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
        self._synced_dynamic_revision = self._registry.dynamic_revision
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
        resolved = self._registry.resolve_dynamic_kind(str(entity.kind))
        if resolved is not None:
            manifest, _spec = resolved
            dynamic_namespace = f"{str(entity.kind)}."
            declared_dynamic = {
                axis.name for axis in self._registry.effective_axes(str(entity.kind))
            }
            for axis in entity.facets:
                if axis in CORE_AXIS_NAMES:
                    continue
                if not axis.startswith(dynamic_namespace):
                    raise ArchiveValidationError(
                        f"axis {axis!r} is outside dynamic kind namespace {str(entity.kind)!r}"
                    )
                if declared_dynamic and axis not in declared_dynamic:
                    raise ArchiveValidationError(
                        f"axis {axis!r} is not declared by dynamic kind {str(entity.kind)!r}"
                    )
            return manifest
        manifest = self._manifest_for_kind(entity.kind)
        declared_axes = set(manifest.canonical_axis_ids)
        for axis in entity.facets:
            if axis in CORE_AXIS_NAMES:
                continue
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
        """Validate entity + core.parent DAG, then write via storage.

        Parent DAG violations (self-parent or direct/indirect/multi-parent
        cycles) are returned as DomainError lists with fixed
        ``PARENT_CYCLE_ERROR_CODE`` (CONFLICT), axis ``core.parent`` and a
        detail path; nothing is written. Multiple parents/roots are allowed.
        Missing/foreign/wrong parent values are left to storage validation
        (DANGLING_REFERENCE / REFERENCE_SCOPE_VIOLATION / TYPE_MISMATCH).
        """
        _require(context, ArchiveScope.WRITE)
        await self.sync_manifests()
        self._validate_entity(entity)
        parent_errors = await self._validate_parent_dag(entity)
        if parent_errors:
            return parent_errors
        return await self._storage.put(entity, expected_rev=expected_rev)

    async def append(self, entity: Entity, context: CommandContext) -> list[DomainError]:
        _require(context, ArchiveScope.APPEND)
        await self.sync_manifests()
        self._validate_entity(entity)
        parent_errors = await self._validate_parent_dag(entity)
        if parent_errors:
            return parent_errors
        return await self._storage.put(entity, expected_rev=0)

    def _parent_keys(self, entity: Entity) -> tuple[tuple[str, EntityId], ...]:
        values = entity.facets.get(CORE_PARENT_AXIS_NAME, ())
        parents: list[tuple[str, EntityId]] = []
        for value in values:
            if not isinstance(value, ReferenceValue):
                continue
            parent_archive = value.archive_id if value.archive_id is not None else entity.archive_id
            parents.append((parent_archive, value.target))
        return tuple(sorted(set(parents), key=lambda item: (item[0], str(item[1]))))

    @staticmethod
    def _format_parent_key(key: tuple[str, EntityId]) -> str:
        return f"{key[0]}/{key[1]}"

    async def _validate_parent_dag(self, entity: Entity) -> list[DomainError]:
        root_parents = self._parent_keys(entity)
        if not root_parents:
            return []
        self_key = (self._archive_id, entity.id)
        if self_key in root_parents:
            formatted = self._format_parent_key(self_key)
            return [
                DomainError(
                    code=PARENT_CYCLE_ERROR_CODE,
                    detail=(f"self-parent is forbidden: {formatted} -> {formatted}"),
                    axis=CORE_PARENT_AXIS_NAME,
                    entity_id=entity.id,
                )
            ]
        archive_cache: dict[str, dict[EntityId, Entity]] = {}

        async def entities_for(archive_id: str) -> dict[EntityId, Entity]:
            cached = archive_cache.get(archive_id)
            if cached is None:
                listed = await self._storage.list(
                    include_deleted=True,
                    archive_id=archive_id,
                )
                cached = {item.id: item for item in listed if item.archive_id == archive_id}
                archive_cache[archive_id] = cached
            return cached

        visited: set[tuple[str, EntityId]] = set()
        stack: list[tuple[tuple[str, EntityId], int, tuple[tuple[str, EntityId], ...]]] = [
            (parent_key, 1, (self_key, parent_key)) for parent_key in reversed(root_parents)
        ]
        max_nodes = self.parent_max_nodes
        max_depth = self.parent_max_depth
        while stack:
            node_key, depth, path = stack.pop()
            if node_key == self_key:
                return [
                    DomainError(
                        code=PARENT_CYCLE_ERROR_CODE,
                        detail=(
                            "parent cycle is forbidden: "
                            + " -> ".join(self._format_parent_key(item) for item in path)
                        ),
                        axis=CORE_PARENT_AXIS_NAME,
                        entity_id=entity.id,
                    )
                ]
            if node_key in visited:
                continue
            if depth > max_depth:
                return [
                    DomainError(
                        code=PARENT_CYCLE_ERROR_CODE,
                        detail=(f"parent traversal exceeds max depth {max_depth}"),
                        axis=CORE_PARENT_AXIS_NAME,
                        entity_id=entity.id,
                    )
                ]
            if len(visited) >= max_nodes:
                return [
                    DomainError(
                        code=PARENT_CYCLE_ERROR_CODE,
                        detail=(f"parent traversal exceeds max nodes {max_nodes}"),
                        axis=CORE_PARENT_AXIS_NAME,
                        entity_id=entity.id,
                    )
                ]
            visited.add(node_key)
            node_archive, node_id = node_key
            parent_entity = (await entities_for(node_archive)).get(node_id)
            if parent_entity is None:
                # Missing parent is reported by storage validation.
                continue
            for parent_key in reversed(self._parent_keys(parent_entity)):
                if parent_key == self_key:
                    return [
                        DomainError(
                            code=PARENT_CYCLE_ERROR_CODE,
                            detail=(
                                "parent cycle is forbidden: "
                                + " -> ".join(
                                    self._format_parent_key(item) for item in (*path, parent_key)
                                )
                            ),
                            axis=CORE_PARENT_AXIS_NAME,
                            entity_id=entity.id,
                        )
                    ]
                if parent_key not in visited:
                    stack.append((parent_key, depth + 1, (*path, parent_key)))
        return []

    async def delete(self, entity_id: EntityId, context: CommandContext) -> list[DomainError]:
        """Tombstone an entity after enforcing incoming-reference policies.

        Incoming visible links in the current archive are resolved with
        ``storage.references_to`` and checked against the schema axis
        ``on_delete`` policy. ``restrict`` always wins over other policies.
        ``set_null`` preflights ``required`` axes and immutable/append-only
        source kinds before writing; ``cascade`` preflights delete policies,
        is cycle-safe and bounded by ``cascade_max_nodes`` /
        ``cascade_max_depth``. Soft links participate by their axis policy.
        """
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
        schema = await self._storage.get_schema()
        plan, errors = await self._build_delete_plan(entity_id, existing, schema)
        if errors:
            return errors
        assert plan is not None
        return await self._execute_delete_plan(plan)

    async def restore(
        self,
        entity_id: EntityId,
        context: CommandContext,
        expected_rev: int | None = None,
    ) -> Entity | list[DomainError]:
        """Restore a tombstone in the engine archive.

        Contract: requires ``ArchiveScope.WRITE`` (``RESTORE_SCOPE``); a
        permission failure raises ``ArchivePermissionError``. On success
        returns the updated live ``Entity`` with the same archive_id, kind,
        facets/references and provenance (storage bumps ``rev`` via CAS).
        Invalid state returns a non-empty ``list[DomainError]`` and changes
        nothing: missing entity (CONFLICT), already visible/active (CONFLICT),
        foreign archive/kind/entity validation failure (CONFLICT), rev CAS
        conflict (CONFLICT), or storage domain errors (e.g. IMMUTABLE_OBJECT,
        APPEND_ONLY_OBJECT, DANGLING_REFERENCE). Restore is a single-entity
        operation; parent/cascade behavior belongs to explicit archive commands.
        """
        _require(context, RESTORE_SCOPE)
        await self.sync_manifests()
        entities = await self._storage.list(
            include_deleted=True,
            archive_id=self._archive_id,
        )
        matching = [entity for entity in entities if entity.id == entity_id]
        if not matching:
            return [
                DomainError(
                    code=ErrorCode.CONFLICT,
                    detail="entity does not exist",
                    entity_id=entity_id,
                )
            ]
        # Composite storage has one entity per (archive_id, id); validate scope
        # even if a foreign storage adapter returned an unscoped list.
        checked: list[Entity] = []
        for entity in matching:
            try:
                checked.append(self._check_entity_archive(entity))
            except ArchiveValidationError as error:
                return [
                    DomainError(
                        code=ErrorCode.CONFLICT,
                        detail=f"foreign archive entity cannot be restored: {error}",
                        entity_id=entity_id,
                    )
                ]
        live = [entity for entity in checked if entity.deleted_at is None]
        if live:
            return [
                DomainError(
                    code=ErrorCode.CONFLICT,
                    detail="entity is already active and visible; not a tombstone",
                    entity_id=entity_id,
                )
            ]
        tombstone = checked[0]
        if len(checked) > 1:
            return [
                DomainError(
                    code=ErrorCode.CONFLICT,
                    detail="multiple archive entries match entity id",
                    entity_id=entity_id,
                )
            ]
        try:
            self._validate_entity(tombstone)
        except ArchiveValidationError as error:
            return [
                DomainError(
                    code=ErrorCode.CONFLICT,
                    detail=f"tombstone cannot be restored: {error}",
                    entity_id=entity_id,
                )
            ]
        if expected_rev is not None:
            if (
                isinstance(expected_rev, bool)
                or not isinstance(expected_rev, int)
                or expected_rev < 0
            ):
                return [
                    DomainError(
                        code=ErrorCode.CONFLICT,
                        detail="expected_rev must be a non-negative integer",
                        entity_id=entity_id,
                    )
                ]
            if tombstone.rev != expected_rev:
                return [
                    DomainError(
                        code=ErrorCode.CONFLICT,
                        detail=(
                            f"rev conflict for entity {str(entity_id)!r}: "
                            f"expected {expected_rev}, current {tombstone.rev}"
                        ),
                        entity_id=entity_id,
                    )
                ]
        restored = replace(tombstone, deleted_at=None)
        errors = await self._storage.put(
            restored,
            expected_rev=expected_rev if expected_rev is not None else tombstone.rev,
        )
        if errors:
            return errors
        stored = await self._storage.get(entity_id, archive_id=self._archive_id)
        if stored is None:
            return [
                DomainError(
                    code=ErrorCode.CONFLICT,
                    detail="restored entity disappeared after write",
                    entity_id=entity_id,
                )
            ]
        try:
            return self._check_entity_archive(stored)
        except ArchiveValidationError as error:
            return [
                DomainError(
                    code=ErrorCode.CONFLICT,
                    detail=f"restored entity has foreign archive: {error}",
                    entity_id=entity_id,
                )
            ]

    async def purge(
        self,
        entity_id: EntityId,
        context: CommandContext,
        expected_rev: int | None = None,
    ) -> bool | list[DomainError]:
        """Hard-delete a tombstone (explicit GC first slice).

        Contract: requires ``ArchiveScope.DELETE`` (``PURGE_SCOPE``); a
        permission failure raises ``ArchivePermissionError``. Success returns
        ``True`` after storage hard delete. Invalid state returns a non-empty
        ``list[DomainError]`` and changes nothing: missing or visible/live
        entity (CONFLICT), stale ``expected_rev`` (CONFLICT), any incoming
        reference in ``references_to(include_deleted=True, archive scope)``
        including cross-archive and deleted-source links (fail-closed
        ``REFERENCE_IN_USE``), or storage delete failure (CONFLICT).
        ``expected_rev`` defaults to the tombstone revision; storage.delete is
        called with ``expected_rev`` when its signature supports it, otherwise
        the engine preflights the revision. Outgoing references do not block;
        artifacts are not GCed here.
        """
        _require(context, PURGE_SCOPE)
        await self.sync_manifests()
        entities = await self._storage.list(
            include_deleted=True,
            archive_id=self._archive_id,
        )
        matching = [entity for entity in entities if entity.id == entity_id]
        if not matching:
            return [
                DomainError(
                    code=ErrorCode.CONFLICT,
                    detail="entity does not exist",
                    entity_id=entity_id,
                )
            ]
        checked: list[Entity] = []
        for entity in matching:
            try:
                checked.append(self._check_entity_archive(entity))
            except ArchiveValidationError as error:
                return [
                    DomainError(
                        code=ErrorCode.CONFLICT,
                        detail=f"foreign archive entity cannot be purged: {error}",
                        entity_id=entity_id,
                    )
                ]
        if len(checked) > 1:
            return [
                DomainError(
                    code=ErrorCode.CONFLICT,
                    detail="multiple archive entries match entity id",
                    entity_id=entity_id,
                )
            ]
        tombstone = checked[0]
        if tombstone.deleted_at is None:
            return [
                DomainError(
                    code=ErrorCode.CONFLICT,
                    detail="entity is visible; only tombstones can be purged",
                    entity_id=entity_id,
                )
            ]
        if expected_rev is not None:
            if (
                isinstance(expected_rev, bool)
                or not isinstance(expected_rev, int)
                or expected_rev < 0
            ):
                return [
                    DomainError(
                        code=ErrorCode.CONFLICT,
                        detail="expected_rev must be a non-negative integer",
                        entity_id=entity_id,
                    )
                ]
            if tombstone.rev != expected_rev:
                return [
                    DomainError(
                        code=ErrorCode.CONFLICT,
                        detail=(
                            f"rev conflict for entity {str(entity_id)!r}: "
                            f"expected {expected_rev}, current {tombstone.rev}"
                        ),
                        entity_id=entity_id,
                    )
                ]
        links = await self._storage.references_to(
            entity_id,
            include_deleted=True,
            archive_id=self._archive_id,
        )
        if links:
            axes = sorted({link.axis for link in links})
            sources = sorted({f"{link.archive_id}/{link.entity_id}@{link.axis}" for link in links})
            return [
                DomainError(
                    code=ErrorCode.REFERENCE_IN_USE,
                    detail=(
                        "incoming references block purge (including deleted and "
                        f"cross-archive sources): sources={sources}, axes={axes}"
                    ),
                    axis=axes[0] if len(axes) == 1 else None,
                    entity_id=entity_id,
                )
            ]
        expected = expected_rev if expected_rev is not None else tombstone.rev
        deleted = await self._delete_storage_entity(entity_id, expected_rev=expected)
        if not deleted:
            return [
                DomainError(
                    code=ErrorCode.CONFLICT,
                    detail=("hard delete failed (concurrent change or entity disappeared)"),
                    entity_id=entity_id,
                )
            ]
        return True

    async def _delete_storage_entity(
        self,
        entity_id: EntityId,
        *,
        expected_rev: int | None,
    ) -> bool:
        method = self._storage.delete
        supports_expected = False
        with contextlib.suppress(TypeError, ValueError):
            parameters = inspect.signature(method).parameters
            supports_expected = "expected_rev" in parameters or any(
                item.kind is inspect.Parameter.VAR_KEYWORD for item in parameters.values()
            )
        if supports_expected:
            return bool(
                await self._storage.delete(
                    entity_id,
                    archive_id=self._archive_id,
                    expected_rev=expected_rev,
                )
            )
        return bool(await self._storage.delete(entity_id, archive_id=self._archive_id))

    async def _incoming_links(
        self,
        entity_id: EntityId,
        schema: StorageSchema,
        source_cache: dict[EntityId, Entity | None],
    ) -> list[tuple[ReferenceLink, Entity | None, AxisDefinition | None]]:
        links = await self._storage.references_to(
            entity_id,
            include_deleted=False,
            archive_id=self._archive_id,
        )
        resolved: list[tuple[ReferenceLink, Entity | None, AxisDefinition | None]] = []
        for link in sorted(
            links,
            key=lambda item: (item.archive_id, item.axis, str(item.entity_id)),
        ):
            axis = schema.axis(link.axis)
            if link.archive_id != self._archive_id:
                # Cross-archive source: no source fetch / ACL check here; the
                # caller applies fail-safe policy by axis.on_delete.
                resolved.append((link, None, axis))
                continue
            if link.entity_id == entity_id:
                continue
            if link.entity_id not in source_cache:
                source_cache[link.entity_id] = await self._storage.get(
                    link.entity_id,
                    archive_id=self._archive_id,
                )
            source = source_cache[link.entity_id]
            if source is None or source.deleted_at is not None:
                continue
            self._check_entity_archive(source)
            resolved.append((link, source, axis))
        return resolved

    async def _build_delete_plan(
        self,
        target_id: EntityId,
        target: Entity,
        schema: StorageSchema,
    ) -> tuple[_DeletePlan | None, list[DomainError]]:
        deleted_at = self._clock()
        queue: deque[tuple[EntityId, int]] = deque([(target_id, 0)])
        nodes: dict[EntityId, Entity] = {target_id: target}
        depths: dict[EntityId, int] = {target_id: 0}
        source_cache: dict[EntityId, Entity | None] = {target_id: target}
        restrict_links: list[tuple[EntityId, ReferenceLink, Entity]] = []
        cross_block_links: list[tuple[EntityId, ReferenceLink]] = []
        set_null_links: list[tuple[EntityId, ReferenceLink, Entity, AxisDefinition]] = []
        limit_error: str | None = None

        while queue:
            node_id, depth = queue.popleft()
            incoming = await self._incoming_links(node_id, schema, source_cache)
            for link, source, axis in incoming:
                policy = axis.on_delete if axis is not None else OnDelete.RESTRICT
                if axis is None or axis.kind is not AxisKind.REFERENCE:
                    policy = OnDelete.RESTRICT
                if link.archive_id != self._archive_id:
                    if policy is OnDelete.RETAIN:
                        # Cross-archive retain: leave source untouched; target
                        # may be tombstoned and the reference stays observable.
                        continue
                    # Cross-archive restrict/set_null/cascade are fail-safe:
                    # never mutate another archive automatically.
                    cross_block_links.append((node_id, link))
                    continue
                assert source is not None
                if policy is OnDelete.RESTRICT:
                    restrict_links.append((node_id, link, source))
                    continue
                if policy is OnDelete.CASCADE:
                    if source.id in nodes:
                        continue
                    next_depth = depth + 1
                    if next_depth > self.cascade_max_depth:
                        limit_error = f"cascade exceeds max depth {self.cascade_max_depth}"
                        continue
                    if len(nodes) >= self.cascade_max_nodes:
                        limit_error = f"cascade exceeds max nodes {self.cascade_max_nodes}"
                        continue
                    nodes[source.id] = source
                    depths[source.id] = next_depth
                    queue.append((source.id, next_depth))
                    continue
                if policy is OnDelete.SET_NULL:
                    assert axis is not None
                    set_null_links.append((node_id, link, source, axis))
                # RETAIN: keep source untouched, only tombstone the target.

        if restrict_links or cross_block_links:
            all_axes = sorted(
                {link.axis for _, link, _ in restrict_links}
                | {link.axis for _, link in cross_block_links}
            )
            blocked_entries: list[tuple[str, str, str, str]] = [
                (str(node_id), "same", link.axis, str(source.id))
                for node_id, link, source in restrict_links
            ] + [
                (str(node_id), "cross", link.axis, f"{link.archive_id}/{link.entity_id}")
                for node_id, link in cross_block_links
            ]
            blocked_entries.sort()
            blocked_id = EntityId(blocked_entries[0][0]) if blocked_entries else target_id
            same_sources = sorted({str(source.id) for _, _, source in restrict_links})
            cross_sources = sorted(
                {f"{link.archive_id}/{link.entity_id}@{link.axis}" for _, link in cross_block_links}
            )
            detail = (
                "incoming references block deletion: "
                f"target={str(blocked_id)!r}, sources={same_sources}, axes={all_axes}"
            )
            if cross_sources:
                detail += f", cross_archive={cross_sources}"
            return None, [
                DomainError(
                    code=ErrorCode.REFERENCE_IN_USE,
                    detail=detail,
                    axis=all_axes[0] if len(all_axes) == 1 else None,
                    entity_id=blocked_id,
                )
            ]

        if limit_error is not None:
            return None, [
                DomainError(
                    code=ErrorCode.CONFLICT,
                    detail=limit_error,
                    entity_id=target_id,
                )
            ]

        # Preflight delete policies for target and every cascade node before writes.
        for node_id, node in nodes.items():
            if schema.policy(node.kind).delete is DeleteMode.FORBID:
                return None, [
                    DomainError(
                        code=ErrorCode.DELETE_FORBIDDEN,
                        detail=(
                            f"kind {str(node.kind)!r} does not allow deletion"
                            + (" (cascade)" if node_id != target_id else "")
                        ),
                        entity_id=node_id,
                    )
                ]

        # Preflight set_null mutations; combine multiple axes for one source.
        originals: dict[EntityId, Entity] = {}
        working: dict[EntityId, Entity] = {}
        for node_id, link, source, axis in set_null_links:
            if source.id in nodes:
                # Cascade already tombstones this source; no field update needed.
                continue
            if axis.required:
                return None, [
                    DomainError(
                        code=ErrorCode.REFERENCE_IN_USE,
                        detail=(
                            f"set_null is forbidden for required reference axis "
                            f"{link.axis!r} (source {str(source.id)!r})"
                        ),
                        axis=link.axis,
                        entity_id=source.id,
                    )
                ]
            mutation = schema.policy(source.kind).mutation
            if mutation is MutationMode.IMMUTABLE:
                return None, [
                    DomainError(
                        code=ErrorCode.IMMUTABLE_OBJECT,
                        detail=(
                            f"set_null would modify immutable source {str(source.id)!r} "
                            f"via axis {link.axis!r}"
                        ),
                        axis=link.axis,
                        entity_id=source.id,
                    )
                ]
            if mutation is MutationMode.APPEND_ONLY:
                return None, [
                    DomainError(
                        code=ErrorCode.APPEND_ONLY_OBJECT,
                        detail=(
                            f"set_null would modify append-only source {str(source.id)!r} "
                            f"via axis {link.axis!r}"
                        ),
                        axis=link.axis,
                        entity_id=source.id,
                    )
                ]
            current = working.get(source.id, source)
            facets = dict(current.facets)
            values = facets.get(link.axis)
            if values is None:
                continue
            remaining = tuple(
                value
                for value in values
                if not (isinstance(value, ReferenceValue) and value.target == node_id)
            )
            if len(remaining) == len(values):
                continue
            originals.setdefault(source.id, source)
            if remaining:
                facets[link.axis] = remaining
            else:
                facets.pop(link.axis, None)
            working[source.id] = replace(current, facets=facets)

        updates = tuple(
            (originals[source_id], working[source_id])
            for source_id in sorted(working, key=str)
            if source_id in originals
        )
        tombstones = tuple(
            nodes[node_id] for node_id in sorted(nodes, key=str) if node_id != target_id
        )
        return _DeletePlan(
            target=target,
            tombstones=tombstones,
            updates=updates,
            deleted_at=deleted_at,
        ), []

    async def _rollback_applied(self, originals: list[Entity]) -> None:
        for original in reversed(originals):
            with contextlib.suppress(Exception):
                current = await self._storage.get(
                    original.id,
                    archive_id=self._archive_id,
                )
                if current is None:
                    continue
                await self._storage.put(original, expected_rev=current.rev)

    async def _validate_batch_revs(
        self,
        entries: list[tuple[Entity, int]],
    ) -> list[DomainError]:
        current_entities = await self._storage.list(
            include_deleted=True,
            archive_id=self._archive_id,
        )
        current_by_id = {
            entity.id: entity
            for entity in current_entities
            if entity.archive_id == self._archive_id
        }
        for entity, expected in entries:
            current = current_by_id.get(entity.id)
            if current is None or current.rev != expected:
                current_rev = current.rev if current is not None else None
                return [
                    DomainError(
                        code=ErrorCode.CONFLICT,
                        detail=(
                            f"rev conflict for entity {str(entity.id)!r}: "
                            f"expected {expected}, current {current_rev}"
                        ),
                        entity_id=entity.id,
                    )
                ]
        return []

    async def _rollback_batch_if_needed(self, originals: list[Entity]) -> None:
        try:
            current_entities = await self._storage.list(
                include_deleted=True,
                archive_id=self._archive_id,
            )
        except Exception:
            return
        current_by_id = {
            entity.id: entity
            for entity in current_entities
            if entity.archive_id == self._archive_id
        }
        for original in reversed(originals):
            current = current_by_id.get(original.id)
            if current is None or current == original:
                continue
            with contextlib.suppress(Exception):
                await self._storage.put(original, expected_rev=current.rev)

    async def _execute_delete_plan(self, plan: _DeletePlan) -> list[DomainError]:
        entries: list[tuple[Entity, int]] = [
            (updated, original.rev) for original, updated in plan.updates
        ]
        originals: list[Entity] = [original for original, _ in plan.updates]
        for original in plan.tombstones:
            entries.append((replace(original, deleted_at=plan.deleted_at), original.rev))
            originals.append(original)
        entries.append((replace(plan.target, deleted_at=plan.deleted_at), plan.target.rev))
        originals.append(plan.target)

        cas_errors = await self._validate_batch_revs(entries)
        if cas_errors:
            return cas_errors
        batch_method = getattr(self._storage, "put_many", None)
        if not callable(batch_method):
            batch_method = getattr(self._storage, "upsert_many", None)
        if callable(batch_method):
            batch_entities = tuple(entity for entity, _ in entries)
            expected_revs = tuple(expected for _, expected in entries)
            supports_expected = False
            with contextlib.suppress(TypeError, ValueError):
                parameters = inspect.signature(batch_method).parameters
                supports_expected = "expected_revs" in parameters or any(
                    item.kind is inspect.Parameter.VAR_KEYWORD for item in parameters.values()
                )
            try:
                if supports_expected:
                    result = await batch_method(
                        batch_entities,
                        expected_revs=expected_revs,
                    )
                else:
                    result = await batch_method(batch_entities)
                errors = list(result)
            except Exception as error:
                errors = [
                    DomainError(
                        code=ErrorCode.CONFLICT,
                        detail=(f"batch delete failed: {type(error).__name__}: {error}"),
                    )
                ]
            if errors:
                await self._rollback_batch_if_needed(originals)
                return errors
            return []

        # Sequential fallback for storages without put_many/upsert_many.
        applied: list[Entity] = []
        for entity, original_rev in entries:
            original = next(item for item in originals if item.id == entity.id)
            errors = await self._storage.put(entity, expected_rev=original_rev)
            if errors:
                await self._rollback_applied(applied)
                return errors
            applied.append(original)
        return []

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

    async def query_refs(self, query: Query) -> tuple[ObjectRef, ...]:
        """Return canonical ObjectRefs for a Query window.

        Contract: uses ``QueryResult.keys`` ``(archive_id, id)`` in the
        exact query-window order, fetches entities with archive-scoped
        ``fetch_many``, and builds ``ObjectRef(archive_id, entity.kind,
        entity.id)``. Legacy results with empty ``keys`` fall back to
        ``ids`` using this engine's archive scope. Foreign-archive keys,
        missing/tombstoned entities, entities from a foreign archive and
        malformed/invalid entities are skipped (fail-closed; no foreign fetch
        or cross-archive leak). Pagination/window order is preserved.
        """
        result = await self.query(query)
        if result.keys:
            ordered_keys: list[tuple[str, EntityId]] = []
            for raw_archive, entity_id in result.keys:
                archive = str(raw_archive)
                if archive != self._archive_id:
                    # Foreign key in a result from a misbehaving/legacy
                    # backend: skip, never fetch or return foreign objects.
                    continue
                ordered_keys.append((archive, entity_id))
        else:
            # Legacy Fallback: ids only, scoped to this engine archive.
            ordered_keys = [(self._archive_id, entity_id) for entity_id in result.ids]
        if not ordered_keys:
            return ()
        ids = tuple(dict.fromkeys(entity_id for _, entity_id in ordered_keys))
        entities = await self._storage.fetch_many(
            ids,
            archive_id=self._archive_id,
        )
        by_id: dict[EntityId, Entity] = {}
        for entity in entities:
            if entity.archive_id != self._archive_id:
                continue
            if entity.deleted_at is not None:
                continue
            by_id[entity.id] = entity
        refs: list[ObjectRef] = []
        for archive, entity_id in ordered_keys:
            found = by_id.get(entity_id)
            if found is None:
                continue
            try:
                refs.append(
                    ObjectRef(
                        archive_id=ArchiveId(archive),
                        kind=found.kind,
                        object_id=found.id,
                    )
                )
            except (TypeError, ValueError):
                continue
        return tuple(refs)

    query_objects = query_refs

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


__all__ = [
    "CASCADE_MAX_DEPTH",
    "CASCADE_MAX_NODES",
    "DEFAULT_CASCADE_MAX_DEPTH",
    "DEFAULT_CASCADE_MAX_NODES",
    "MAX_CASCADE_DEPTH",
    "DEFAULT_PARENT_MAX_DEPTH",
    "DEFAULT_PARENT_MAX_NODES",
    "MAX_CASCADE_NODES",
    "MAX_PARENT_DEPTH",
    "MAX_PARENT_NODES",
    "PARENT_CYCLE_CODE",
    "PARENT_CYCLE_ERROR_CODE",
    "PARENT_MAX_DEPTH",
    "PARENT_MAX_NODES",
    "PURGE_SCOPE",
    "RESTORE_SCOPE",
    "ArchiveEngine",
    "ArchiveStorage",
]
