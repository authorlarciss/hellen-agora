"""Базовый archive engine: manifest/KindPolicy validation и storage фасад."""

from __future__ import annotations

import builtins
from collections.abc import Callable
from dataclasses import fields, replace
from datetime import UTC, datetime
from typing import Protocol

from hellen_axis.psi.contracts.alpha import (
    AxisDefinition,
    DomainError,
    Entity,
    EntityId,
    ErrorCode,
    Kind,
    Query,
    QueryResult,
    StorageSchema,
)

from hellen_agora.beta.public.archive_registry import ArchiveTypeRegistry
from hellen_agora.psi.contracts.alpha import (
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
        self, entity: Entity, *, expected_rev: int | None = None
    ) -> list[DomainError]: ...

    async def get(self, entity_id: EntityId) -> Entity | None: ...

    async def fetch_many(self, ids: tuple[EntityId, ...]) -> tuple[Entity, ...]: ...

    async def list(self, include_deleted: bool = False) -> tuple[Entity, ...]: ...

    async def count(self) -> int: ...

    async def query(self, query: Query) -> QueryResult: ...

    async def get_schema(self) -> StorageSchema: ...

    async def set_schema(self, schema: StorageSchema) -> builtins.list[DomainError]: ...


def _utc_now() -> datetime:
    return datetime.now(UTC)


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
    ) -> None:
        self._registry = registry
        self._storage = storage
        self._clock = clock or _utc_now
        self._manifests_synced = False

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

    def _validate_entity(self, entity: Entity) -> ArchiveTypeManifest:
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
        existing = await self._storage.get(entity_id)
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
        return await self._storage.get(entity_id)

    async def fetch_many(self, ids: tuple[EntityId, ...]) -> tuple[Entity, ...]:
        return await self._storage.fetch_many(ids)

    async def list(self, include_deleted: bool = False) -> tuple[Entity, ...]:
        return await self._storage.list(include_deleted=include_deleted)

    async def count(self) -> int:
        return await self._storage.count()

    async def query(self, query: Query) -> QueryResult:
        await self.sync_manifests()
        return await self._storage.query(query)


def _require(context: CommandContext, scope: ArchiveScope) -> None:
    if not isinstance(context, CommandContext):
        raise ArchivePermissionError("command context is required")
    if not context.allows(scope):
        raise ArchivePermissionError(f"actor {context.actor.value!r} lacks scope {scope.value!r}")


__all__ = ["ArchiveEngine", "ArchiveStorage"]
