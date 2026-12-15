"""Базовый archive engine: manifest/KindPolicy validation и storage фасад."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Protocol

from hellen_axis.psi.contracts.alpha import (
    DomainError,
    Entity,
    EntityId,
    ErrorCode,
    Kind,
    Query,
    QueryResult,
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


def _utc_now() -> datetime:
    return datetime.now(UTC)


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
        self._validate_entity(entity)
        return await self._storage.put(entity, expected_rev=expected_rev)

    async def append(self, entity: Entity, context: CommandContext) -> list[DomainError]:
        _require(context, ArchiveScope.APPEND)
        self._validate_entity(entity)
        return await self._storage.put(entity, expected_rev=0)

    async def delete(self, entity_id: EntityId, context: CommandContext) -> list[DomainError]:
        _require(context, ArchiveScope.DELETE)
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
        return await self._storage.query(query)


def _require(context: CommandContext, scope: ArchiveScope) -> None:
    if not isinstance(context, CommandContext):
        raise ArchivePermissionError("command context is required")
    if not context.allows(scope):
        raise ArchivePermissionError(f"actor {context.actor.value!r} lacks scope {scope.value!r}")


__all__ = ["ArchiveEngine", "ArchiveStorage"]
