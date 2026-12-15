"""Адаптер archive storage к hellen-storage IStorageEngine."""

from __future__ import annotations

import builtins

from hellen_axis.psi.contracts.alpha import (
    DomainError,
    Entity,
    EntityId,
    Query,
    QueryResult,
    StorageSchema,
)
from hellen_storage.psi.contracts.alpha import IStorageEngine


class StorageAdapter:
    """Передаёт операции archive engine в `IStorageEngine` без изменений."""

    def __init__(self, storage: IStorageEngine) -> None:
        self._storage = storage

    async def put(self, entity: Entity, *, expected_rev: int | None = None) -> list[DomainError]:
        return await self._storage.upsert(entity, expected_rev=expected_rev)

    async def get(self, entity_id: EntityId) -> Entity | None:
        return await self._storage.get(entity_id)

    async def fetch_many(self, ids: tuple[EntityId, ...]) -> tuple[Entity, ...]:
        return await self._storage.fetch_many(ids)

    async def list(self, include_deleted: bool = False) -> tuple[Entity, ...]:
        return await self._storage.list_entities(include_deleted=include_deleted)

    async def count(self) -> int:
        return await self._storage.count()

    async def query(self, query: Query) -> QueryResult:
        return await self._storage.query(query)

    async def get_schema(self) -> StorageSchema:
        return await self._storage.get_schema()

    async def set_schema(self, schema: StorageSchema) -> builtins.list[DomainError]:
        return await self._storage.set_schema(schema)


AxisStorageAdapter = StorageAdapter

__all__ = ["AxisStorageAdapter", "StorageAdapter"]
