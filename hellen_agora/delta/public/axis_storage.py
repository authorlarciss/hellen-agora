"""Адаптер archive storage к hellen-storage IStorageEngine (archive-aware)."""

from __future__ import annotations

import builtins
import contextlib
from collections.abc import Sequence
from dataclasses import replace
from typing import Any, cast

from hellen_axis.psi.contracts.alpha import (
    DEFAULT_ARCHIVE_ID,
    DomainError,
    Entity,
    EntityId,
    ErrorCode,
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
        # Preflight CAS even for bulk_upsert backends (bulk_upsert has no
        # expected_rev parameter), and collect originals for rollback fallback.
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

        # Sequential fallback with best-effort rollback on failure.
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
            applied.append(
                (
                    entity,
                    originals.get((entity.archive_id, entity.id)),
                )
            )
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


AxisStorageAdapter = StorageAdapter

__all__ = ["AxisStorageAdapter", "StorageAdapter"]
