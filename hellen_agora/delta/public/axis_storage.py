"""Адаптер archive storage к hellen-storage IStorageEngine (archive-aware)."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import replace
from typing import Any, cast

from hellen_axis.psi.contracts.alpha import (
    DEFAULT_ARCHIVE_ID,
    DomainError,
    Entity,
    EntityId,
    Query,
    QueryResult,
    ReferenceLink,
    StorageSchema,
)
from hellen_storage.psi.contracts.alpha import IStorageEngine


class StorageAdapter:
    """Передаёт archive-scoped операции archive engine в `IStorageEngine`."""

    def __init__(self, storage: IStorageEngine) -> None:
        self._storage = storage

    async def put(
        self,
        entity: Entity,
        *,
        expected_rev: int | None = None,
        archive_id: str | None = None,
    ) -> list[DomainError]:
        # Entity.archive_id is part of the composite storage key; an explicit
        # archive_id override is normalized into the entity before upsert.
        if archive_id is not None and entity.archive_id != archive_id:
            entity = replace(entity, archive_id=archive_id)
        return await self._storage.upsert(entity, expected_rev=expected_rev)

    async def get(self, entity_id: EntityId, archive_id: str = DEFAULT_ARCHIVE_ID) -> Entity | None:
        return await self._storage.get(entity_id, archive_id=archive_id)

    async def fetch_many(
        self, ids: Sequence[EntityId], archive_id: str = DEFAULT_ARCHIVE_ID
    ) -> tuple[Entity, ...]:
        return await self._storage.fetch_many(ids, archive_id=archive_id)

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


AxisStorageAdapter = StorageAdapter

__all__ = ["AxisStorageAdapter", "StorageAdapter"]
