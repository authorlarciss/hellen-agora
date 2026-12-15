"""Базовый archive engine: фасад над archive.type registry и storage."""

from __future__ import annotations

from typing import Protocol

from hellen_axis.psi.contracts.alpha import DomainError, Entity, EntityId, Query, QueryResult

from hellen_agora.beta.public.archive_registry import ArchiveTypeRegistry
from hellen_agora.psi.contracts.alpha import ArchiveTypeManifest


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


class ArchiveEngine:
    """Минимальный archive engine.

    Пока это generic-фасад: registry типов + запись/чтение abstract objects
    через storage. Валидация kind/axis и actor-права придут в следующих
    срезах Agora.
    """

    def __init__(self, registry: ArchiveTypeRegistry, storage: ArchiveStorage) -> None:
        self._registry = registry
        self._storage = storage

    @property
    def types(self) -> tuple[ArchiveTypeManifest, ...]:
        return self._registry.available

    def type(self, canonical_type: str) -> ArchiveTypeManifest:
        return self._registry.get(canonical_type)

    async def put(self, entity: Entity, *, expected_rev: int | None = None) -> list[DomainError]:
        return await self._storage.put(entity, expected_rev=expected_rev)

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


__all__ = ["ArchiveEngine", "ArchiveStorage"]
