"""tau/beta: transactional batch execution of ArchiveEngine.delete plans."""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from hellen_axis.psi.contracts.alpha import (
    Actor,
    AxisDefinition,
    AxisKind,
    DeleteMode,
    DomainError,
    Entity,
    EntityId,
    ErrorCode,
    FacetValue,
    Kind,
    KindPolicy,
    MutationMode,
    OnDelete,
    Provenance,
    ReferenceValue,
)
from hellen_storage.psi.contracts.delta import MemoryStorage, StorageResolver

from hellen_agora.delta.public.axis_storage import StorageAdapter
from hellen_agora.psi.contracts.alpha import (
    ArchiveActor,
    ArchiveScope,
    ArchiveTypeManifest,
    CommandContext,
)
from hellen_agora.psi.contracts.beta import ArchiveEngine, ArchiveTypeRegistry

NOW = datetime(2026, 2, 8, tzinfo=UTC)
PROVENANCE = Provenance(actor=Actor.USER, source="test", at=NOW)
ITEM_KIND = Kind("hellen.test.item")
WRITER = CommandContext(
    actor=ArchiveActor.USER,
    scopes=frozenset({ArchiveScope.WRITE, ArchiveScope.APPEND, ArchiveScope.DELETE}),
)

MANIFEST = ArchiveTypeManifest(
    namespace="hellen",
    type_id="test",
    first_party=True,
    object_kinds=("item",),
    axes=(
        AxisDefinition(name="title", kind=AxisKind.TEXT),
        AxisDefinition(
            name="same_null",
            kind=AxisKind.REFERENCE,
            target=ITEM_KIND,
            multi=True,
            on_delete=OnDelete.SET_NULL,
        ),
        AxisDefinition(
            name="cascade_ref",
            kind=AxisKind.REFERENCE,
            target=ITEM_KIND,
            multi=True,
            on_delete=OnDelete.CASCADE,
        ),
    ),
    kind_policies=(
        KindPolicy(
            kind=Kind("item"),
            mutation=MutationMode.MUTABLE,
            delete=DeleteMode.TOMBSTONE,
        ),
    ),
)


def _adapter(storage: Any) -> StorageAdapter:
    return StorageAdapter(storage)


def _engine(
    storage: Any,
    *,
    archive_id: str = "arc-a",
) -> ArchiveEngine:
    return ArchiveEngine(
        ArchiveTypeRegistry([], builtins=[MANIFEST]),
        storage,
        clock=lambda: NOW,
        archive_id=archive_id,
    )


def _entity(
    entity_id: str,
    *,
    archive_id: str = "arc-a",
    refs: dict[str, tuple[str, ...]] | None = None,
    artifacts: dict[str, Any] | None = None,
) -> Entity:
    facets: dict[str, tuple[FacetValue, ...]] = {}
    for axis, targets in (refs or {}).items():
        if targets:
            facets[f"hellen.test.{axis}"] = tuple(
                ReferenceValue(target=EntityId(target)) for target in targets
            )
    return Entity(
        id=EntityId(entity_id),
        kind=ITEM_KIND,
        provenance=PROVENANCE,
        facets=facets,
        artifacts=artifacts or {},
        archive_id=archive_id,
    )


async def _put(engine: ArchiveEngine, *entities: Entity) -> None:
    for entity in entities:
        assert await engine.put(entity, WRITER) == []


def _codes(errors: list[DomainError]) -> list[str]:
    return [error.code.value for error in errors]


async def test_delete_plan_uses_single_put_many_batch_with_updates_cascade_target() -> None:
    class SpyStorage(StorageAdapter):
        def __init__(self, storage: Any) -> None:
            super().__init__(storage)
            self.put_many_calls: list[tuple[tuple[str, ...], tuple[int | None, ...]]] = []
            self.put_calls: list[str] = []

        async def put_many(
            self,
            entities: Any,
            *,
            expected_revs: Any = None,
        ) -> list[DomainError]:
            batch = list(entities)
            self.put_many_calls.append(
                (
                    tuple(str(item.id) for item in batch),
                    tuple(expected_revs or ()),
                )
            )
            return await super().put_many(batch, expected_revs=expected_revs)

        async def put(self, entity: Entity, **kwargs: Any) -> list[DomainError]:
            self.put_calls.append(str(entity.id))
            return await super().put(entity, **kwargs)

    raw = StorageResolver().make_memory_storage()
    storage = SpyStorage(raw)
    engine = _engine(storage)
    target = _entity("target")
    null_source = _entity("null-source", refs={"same_null": ("target",)})
    cascade_source = _entity("cascade-source", refs={"cascade_ref": ("target",)})
    cascade_child = _entity("cascade-child", refs={"cascade_ref": ("cascade-source",)})
    await _put(engine, target, null_source, cascade_source, cascade_child)
    before = {str(entity.id): entity for entity in await engine.list(include_deleted=True)}
    storage.put_calls.clear()

    assert await engine.delete(EntityId("target"), WRITER) == []
    assert len(storage.put_many_calls) == 1
    assert storage.put_calls == []
    ids, expected_revs = storage.put_many_calls[0]
    assert ids == (
        "null-source",
        "cascade-child",
        "cascade-source",
        "target",
    )
    assert expected_revs == (
        before["null-source"].rev,
        before["cascade-child"].rev,
        before["cascade-source"].rev,
        before["target"].rev,
    )
    assert await engine.get(EntityId("target")) is None
    assert await engine.get(EntityId("null-source")) is not None
    null_loaded = await engine.get(EntityId("null-source"))
    assert null_loaded is not None
    assert "hellen.test.same_null" not in null_loaded.facets
    for gone in ("cascade-source", "cascade-child", "target"):
        assert await engine.get(EntityId(gone)) is None
    tombstones = await engine.list(include_deleted=True)
    assert sorted(str(item.id) for item in tombstones) == [
        "cascade-child",
        "cascade-source",
        "null-source",
        "target",
    ]
    assert all(item.deleted_at == NOW for item in tombstones if str(item.id) != "null-source")


async def test_delete_batch_error_returns_errors_without_partial_changes() -> None:
    class RejectBatchStorage(StorageAdapter):
        def __init__(self, storage: Any) -> None:
            super().__init__(storage)
            self.calls: list[tuple[str, ...]] = []

        async def put_many(
            self,
            entities: Any,
            *,
            expected_revs: Any = None,
        ) -> list[DomainError]:
            del expected_revs
            self.calls.append(tuple(str(item.id) for item in entities))
            return [
                DomainError(
                    code=ErrorCode.CONFLICT,
                    detail="injected batch failure",
                )
            ]

    raw = StorageResolver().make_memory_storage()
    storage = RejectBatchStorage(raw)
    engine = _engine(storage)
    target = _entity("target")
    null_source = _entity("null-source", refs={"same_null": ("target",)})
    cascade_source = _entity("cascade-source", refs={"cascade_ref": ("target",)})
    await _put(engine, target, null_source, cascade_source)
    before = {str(entity.id): entity for entity in await engine.list(include_deleted=True)}
    errors = await engine.delete(EntityId("target"), WRITER)
    assert _codes(errors) == [ErrorCode.CONFLICT.value]
    assert "injected batch failure" in errors[0].detail
    assert storage.calls == [
        ("null-source", "cascade-source", "target"),
    ]
    after = {str(entity.id): entity for entity in await engine.list(include_deleted=True)}
    assert after == before
    assert await engine.get(EntityId("target")) is not None


async def test_delete_partial_batch_error_engine_rollback_restores_originals() -> None:
    class PartialBatchStorage(StorageAdapter):
        def __init__(self, storage: Any) -> None:
            super().__init__(storage)
            self.applied_partial = False

        async def put_many(
            self,
            entities: Any,
            *,
            expected_revs: Any = None,
        ) -> list[DomainError]:
            batch = list(entities)
            expected = list(expected_revs or ())
            # Simulate a non-atomic backend applying the first mutation then failing.
            first = await super().put_many(
                batch[:1],
                expected_revs=expected[:1],
            )
            assert first == []
            self.applied_partial = True
            return [
                DomainError(
                    code=ErrorCode.CONFLICT,
                    detail="partial batch failure",
                )
            ]

    raw = StorageResolver().make_memory_storage()
    storage = PartialBatchStorage(raw)
    engine = _engine(storage)
    target = _entity("target")
    null_source = _entity("null-source", refs={"same_null": ("target",)})
    await _put(engine, target, null_source)
    before_target = await engine.get(EntityId("target"))
    before_source = await engine.get(EntityId("null-source"))
    errors = await engine.delete(EntityId("target"), WRITER)
    assert _codes(errors) == [ErrorCode.CONFLICT.value]
    assert storage.applied_partial is True
    restored_target = await engine.get(EntityId("target"))
    restored_source = await engine.get(EntityId("null-source"))
    assert restored_target is not None
    assert restored_source is not None
    assert restored_target.facets == before_target.facets  # type: ignore[union-attr]
    assert restored_source.facets == before_source.facets  # type: ignore[union-attr]
    assert restored_target.deleted_at is None
    assert restored_source.facets.get("hellen.test.same_null") is not None


async def test_adapter_put_many_cas_and_alias() -> None:
    raw = StorageResolver().make_memory_storage()
    adapter = _adapter(raw)
    e1 = _entity("e1")
    e2 = _entity("e2")
    assert await adapter.put_many((e1, e2), expected_revs=(0, 0)) == []
    stored1 = await adapter.get(EntityId("e1"), archive_id="arc-a")
    stored2 = await adapter.get(EntityId("e2"), archive_id="arc-a")
    assert stored1 is not None and stored2 is not None

    # Stale CAS rejects whole batch without writes.
    changed = _entity("e1")
    new_entity = _entity("e3")
    stale = await adapter.put_many(
        (changed, new_entity),
        expected_revs=(stored1.rev - 1, 0),
    )
    assert _codes(stale) == [ErrorCode.CONFLICT.value]
    assert await adapter.get(EntityId("e3"), archive_id="arc-a") is None
    assert await adapter.get(EntityId("e1"), archive_id="arc-a") == stored1

    # Alias upsert_many works and accepts current revs.
    updated = _entity("e1")
    assert (
        await adapter.upsert_many(
            (updated,),
            expected_revs=(stored1.rev,),
        )
        == []
    )
    updated_stored = await adapter.get(EntityId("e1"), archive_id="arc-a")
    assert updated_stored is not None and updated_stored.rev == stored1.rev + 1

    # Length mismatch rejected preflight.
    mismatch = await adapter.put_many((e1, e2), expected_revs=(1,))
    assert _codes(mismatch) == [ErrorCode.CONFLICT.value]


async def test_adapter_bulk_failure_is_atomic_for_memory_json_sqlite(
    tmp_path: Path,
) -> None:
    schema = None
    for backend in ("memory", "json", "sqlite"):
        resolver = StorageResolver()
        if backend == "memory":
            raw = resolver.make_memory_storage(schema)
            path = None
        elif backend == "json":
            path = tmp_path / "json-batch"
            raw = resolver.make_json_storage(path, schema=schema)
        else:
            path = tmp_path / "batch.sqlite"
            raw = resolver.make_sqlite_storage(path, schema=schema)
        adapter = _adapter(raw)
        good = _entity("good")
        bad = _entity("bad", refs={"same_null": ("missing-target",)})
        # Missing hard target only fails in storage validation/bulk phase;
        # adapter put_many delegates bulk_upsert and keeps batch atomic.
        errors = await adapter.put_many((good, bad), expected_revs=(0, 0))
        assert errors
        assert await adapter.get(EntityId("good"), archive_id="arc-a") is None
        assert await adapter.get(EntityId("bad"), archive_id="arc-a") is None
        if backend == "sqlite":
            close = getattr(raw, "close", None)
            if callable(close):
                close()
        del path


async def test_adapter_sequential_fallback_rolls_back_on_failure() -> None:
    class FailingMemory(MemoryStorage):
        bulk_upsert = None  # type: ignore[assignment]

        async def upsert(
            self,
            entity: Entity,
            *,
            expected_rev: int | None = None,
        ) -> list[DomainError]:
            if str(entity.id) == "bad":
                return [
                    DomainError(
                        code=ErrorCode.CONFLICT,
                        detail="injected sequential failure",
                        entity_id=entity.id,
                    )
                ]
            return await super().upsert(entity, expected_rev=expected_rev)

    raw = FailingMemory()
    adapter = _adapter(raw)
    good = _entity("good")
    bad = _entity("bad")
    errors = await adapter.put_many((good, bad), expected_revs=(0, 0))
    assert _codes(errors) == [ErrorCode.CONFLICT.value]
    assert await raw.get(EntityId("good"), archive_id="arc-a") is None
    assert await raw.get(EntityId("bad"), archive_id="arc-a") is None


@pytest.mark.parametrize("backend", ["memory", "json", "sqlite"])
async def test_delete_batch_backends_and_reopen(backend: str, tmp_path: Path) -> None:
    resolver = StorageResolver()
    if backend == "memory":
        raw = resolver.make_memory_storage()
        path: Path | None = None
    elif backend == "json":
        path = tmp_path / "json-delete"
        raw = resolver.make_json_storage(path)
    else:
        path = tmp_path / "delete.sqlite"
        raw = resolver.make_sqlite_storage(path)
    try:
        engine = _engine(_adapter(raw))
        target = _entity("target")
        null_source = _entity("null-source", refs={"same_null": ("target",)})
        cascade_source = _entity("cascade-source", refs={"cascade_ref": ("target",)})
        await _put(engine, target, null_source, cascade_source)
        assert await engine.delete(EntityId("target"), WRITER) == []
        assert await engine.get(EntityId("target")) is None
        assert await engine.get(EntityId("cascade-source")) is None
        null_loaded = await engine.get(EntityId("null-source"))
        assert null_loaded is not None
        assert "hellen.test.same_null" not in null_loaded.facets
        tombstones = await engine.list(include_deleted=True)
        assert sorted(str(item.id) for item in tombstones) == [
            "cascade-source",
            "null-source",
            "target",
        ]
        if backend != "memory":
            assert path is not None
            close = getattr(raw, "close", None)
            if callable(close):
                close()
            if backend == "json":
                reopened_raw = resolver.make_json_storage(path)
            else:
                reopened_raw = resolver.make_sqlite_storage(path)
            try:
                reopened = _engine(_adapter(reopened_raw))
                entity_tombstones = await reopened.list(include_deleted=True)
                assert sorted(str(item.id) for item in entity_tombstones) == [
                    "cascade-source",
                    "null-source",
                    "target",
                ]
                reopened_null = await reopened.get(EntityId("null-source"))
                assert reopened_null is not None
                assert "hellen.test.same_null" not in reopened_null.facets
                # Cascade reference validation persisted in tombstones.
                cascade = next(
                    item for item in entity_tombstones if str(item.id) == "cascade-source"
                )
                assert cascade.facets["hellen.test.cascade_ref"] == (
                    ReferenceValue(target=EntityId("target")),
                )
            finally:
                close_reopened = getattr(reopened_raw, "close", None)
                if callable(close_reopened):
                    close_reopened()
    finally:
        close_raw = getattr(raw, "close", None)
        if backend == "sqlite" and callable(close_raw):
            with contextlib.suppress(Exception):
                close_raw()
