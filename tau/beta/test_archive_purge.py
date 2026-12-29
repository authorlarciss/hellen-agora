"""tau/beta: ArchiveEngine.purge tombstone hard-delete GC first slice."""

from __future__ import annotations

from datetime import UTC, datetime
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
    RefArchiveScope,
    RefClass,
    ReferenceValue,
    TextValue,
)
from hellen_storage.psi.contracts.delta import StorageResolver

from hellen_agora.delta.public.axis_storage import StorageAdapter
from hellen_agora.psi.contracts.alpha import (
    ArchiveActor,
    ArchivePermissionError,
    ArchiveScope,
    ArchiveTypeManifest,
    CommandContext,
)
from hellen_agora.psi.contracts.beta import (
    PURGE_SCOPE,
    ArchiveEngine,
    ArchiveTypeRegistry,
)

NOW = datetime(2026, 2, 6, tzinfo=UTC)
PROVENANCE = Provenance(actor=Actor.USER, source="test", at=NOW)
ITEM_KIND = Kind("hellen.test.item")
WRITER = CommandContext(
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
DELETE_ONLY = CommandContext(
    actor=ArchiveActor.USER,
    scopes=frozenset({ArchiveScope.DELETE}),
)
NO_DELETE = CommandContext(
    actor=ArchiveActor.USER,
    scopes=frozenset({ArchiveScope.READ, ArchiveScope.WRITE}),
)

MANIFEST = ArchiveTypeManifest(
    namespace="hellen",
    type_id="test",
    first_party=True,
    object_kinds=("item",),
    axes=(
        AxisDefinition(name="title", kind=AxisKind.TEXT),
        AxisDefinition(
            name="ref_retain",
            kind=AxisKind.REFERENCE,
            target=ITEM_KIND,
            on_delete=OnDelete.RETAIN,
        ),
        AxisDefinition(
            name="cross_ref",
            kind=AxisKind.REFERENCE,
            target=ITEM_KIND,
            ref_class=RefClass.SOFT,
            ref_archive_scope=RefArchiveScope.ANY,
            on_delete=OnDelete.RETAIN,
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


def _storage() -> StorageAdapter:
    return StorageAdapter(StorageResolver().make_memory_storage())


def _engine(
    storage: StorageAdapter,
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
    title: str = "Item",
    refs: dict[str, tuple[tuple[str, str | None], ...]] | None = None,
) -> Entity:
    facets: dict[str, tuple[FacetValue, ...]] = {
        "hellen.test.title": (TextValue(value=title),),
    }
    for axis, targets in (refs or {}).items():
        if targets:
            facets[f"hellen.test.{axis}"] = tuple(
                ReferenceValue(
                    target=EntityId(target),
                    archive_id=target_archive,
                )
                for target, target_archive in targets
            )
    return Entity(
        id=EntityId(entity_id),
        kind=ITEM_KIND,
        provenance=PROVENANCE,
        facets=facets,
        archive_id=archive_id,
    )


async def _put(engine: ArchiveEngine, entity: Entity) -> None:
    assert await engine.put(entity, WRITER) == []


async def _tombstone(engine: ArchiveEngine, entity: Entity) -> Entity:
    if await engine.get(entity.id) is None:
        await _put(engine, entity)
    assert await engine.delete(entity.id, WRITER) == []
    tombstones = [item for item in await engine.list(include_deleted=True) if item.id == entity.id]
    assert len(tombstones) == 1
    assert tombstones[0].deleted_at == NOW
    return tombstones[0]


def _codes(result: bool | Entity | list[DomainError]) -> list[str]:
    assert isinstance(result, list)
    return [error.code.value for error in result]


def _errors(result: bool | list[DomainError]) -> list[DomainError]:
    assert isinstance(result, list)
    return result


async def test_purge_tombstone_without_refs_hard_deletes_and_restore_missing() -> None:
    storage = _storage()
    engine = _engine(storage)
    tombstone = await _tombstone(engine, _entity("gone"))

    assert PURGE_SCOPE is ArchiveScope.DELETE
    assert await engine.purge(EntityId("gone"), WRITER) is True
    assert await engine.get(EntityId("gone")) is None
    assert await engine.list(include_deleted=True) == ()
    assert await storage.list(include_deleted=True, archive_id="arc-a") == ()
    # Restore/re-purge after hard delete see missing entity.
    restore_result = await engine.restore(EntityId("gone"), WRITER)
    assert _codes(restore_result) == [ErrorCode.CONFLICT.value]
    again = await engine.purge(EntityId("gone"), WRITER)
    assert _codes(again) == [ErrorCode.CONFLICT.value]
    assert "does not exist" in _errors(again)[0].detail
    assert tombstone.rev == 2


async def test_purge_visible_missing_and_invalid_expected_rev() -> None:
    storage = _storage()
    engine = _engine(storage)
    live = _entity("live")
    await _put(engine, live)
    before = await engine.get(live.id)

    visible = await engine.purge(live.id, WRITER)
    assert _codes(visible) == [ErrorCode.CONFLICT.value]
    assert "visible" in _errors(visible)[0].detail
    assert await engine.get(live.id) == before
    assert await engine.list(include_deleted=True) == (before,)

    missing = await engine.purge(EntityId("missing"), WRITER)
    assert _codes(missing) == [ErrorCode.CONFLICT.value]
    assert "does not exist" in _errors(missing)[0].detail

    tombstone = await _tombstone(engine, _entity("target"))
    stale = await engine.purge(EntityId("target"), WRITER, expected_rev=tombstone.rev - 1)
    assert _codes(stale) == [ErrorCode.CONFLICT.value]
    assert "rev conflict" in _errors(stale)[0].detail
    still = [item for item in await engine.list(include_deleted=True) if item.id == tombstone.id]
    assert still == [tombstone]

    invalid_bool = await engine.purge(EntityId("target"), WRITER, expected_rev=True)
    assert _codes(invalid_bool) == [ErrorCode.CONFLICT.value]
    invalid_neg = await engine.purge(EntityId("target"), WRITER, expected_rev=-1)
    assert _codes(invalid_neg) == [ErrorCode.CONFLICT.value]
    assert await engine.purge(EntityId("target"), WRITER, expected_rev=tombstone.rev) is True
    assert await engine.list(include_deleted=True) == (before,)


async def test_purge_requires_delete_scope() -> None:
    engine = _engine(_storage())
    tombstone = await _tombstone(engine, _entity("target"))
    with pytest.raises(ArchivePermissionError):
        await engine.purge(EntityId("target"), NO_DELETE)
    still = [item for item in await engine.list(include_deleted=True) if item.id == tombstone.id]
    assert still == [tombstone]


async def test_purge_blocks_on_any_same_archive_incoming_reference() -> None:
    engine = _engine(_storage())
    target = await _tombstone(engine, _entity("target"))
    source = _entity("source", refs={"ref_retain": (("target", None),)})
    await _put(engine, source)
    before_source = await engine.get(source.id)

    result = await engine.purge(EntityId("target"), WRITER)
    assert _codes(result) == [ErrorCode.REFERENCE_IN_USE.value]
    errors = _errors(result)
    assert errors[0].entity_id == EntityId("target")
    assert "source" in errors[0].detail
    assert "hellen.test.ref_retain" in errors[0].detail
    still = [item for item in await engine.list(include_deleted=True) if item.id == target.id]
    assert still == [target]
    assert await engine.get(source.id) == before_source


async def test_purge_blocks_on_deleted_source_reference_include_deleted() -> None:
    engine = _engine(_storage())
    await _put(engine, _entity("target3"))
    await _put(engine, _entity("source3", refs={"ref_retain": (("target3", None),)}))
    assert await engine.delete(EntityId("target3"), WRITER) == []
    assert await engine.delete(EntityId("source3"), WRITER) == []
    tombstones = await engine.list(include_deleted=True)
    target3_tombstone = [item for item in tombstones if str(item.id) == "target3"]
    source3_tombstone = [item for item in tombstones if str(item.id) == "source3"]
    assert len(target3_tombstone) == 1
    assert len(source3_tombstone) == 1

    result = await engine.purge(EntityId("target3"), WRITER)
    assert _codes(result) == [ErrorCode.REFERENCE_IN_USE.value]
    assert "arc-a/source3" in _errors(result)[0].detail
    current = [
        item for item in await engine.list(include_deleted=True) if str(item.id) == "target3"
    ]
    assert current == target3_tombstone
    still_source = [
        item for item in await engine.list(include_deleted=True) if str(item.id) == "source3"
    ]
    assert still_source == source3_tombstone


async def test_purge_blocks_on_cross_archive_incoming_reference() -> None:
    storage = _storage()
    engine_a = _engine(storage, archive_id="arc-a")
    engine_b = _engine(storage, archive_id="arc-b")
    await _put(engine_a, _entity("target", archive_id="arc-a"))
    source = _entity(
        "source",
        archive_id="arc-b",
        refs={"cross_ref": (("target", "arc-a"),)},
    )
    await _put(engine_b, source)
    before_source = await engine_b.get(source.id)
    # Cross retain allows tombstone target, but purge is fail-closed on ANY link.
    assert await engine_a.delete(EntityId("target"), WRITER) == []
    tombstone = [
        item for item in await engine_a.list(include_deleted=True) if str(item.id) == "target"
    ]
    assert len(tombstone) == 1

    result = await engine_a.purge(EntityId("target"), WRITER)
    assert _codes(result) == [ErrorCode.REFERENCE_IN_USE.value]
    assert "arc-b/source@hellen.test.cross_ref" in _errors(result)[0].detail
    current = [
        item for item in await engine_a.list(include_deleted=True) if str(item.id) == "target"
    ]
    assert current == tombstone
    assert await engine_b.get(source.id) == before_source


async def test_purge_archive_isolation_same_raw_id() -> None:
    storage = _storage()
    engine_a = _engine(storage, archive_id="arc-a")
    engine_b = _engine(storage, archive_id="arc-b")
    tomb_a = await _tombstone(engine_a, _entity("same", archive_id="arc-a"))
    tomb_b = await _tombstone(engine_b, _entity("same", archive_id="arc-b"))
    assert tomb_a.archive_id == "arc-a"
    assert tomb_b.archive_id == "arc-b"

    # Missing in arc-a for a tombstone existing only in arc-b.
    only_b = await _tombstone(engine_b, _entity("only-b", archive_id="arc-b"))
    assert _codes(await engine_a.purge(EntityId("only-b"), WRITER)) == [ErrorCode.CONFLICT.value]
    assert [item for item in await engine_b.list(include_deleted=True) if item.id == only_b.id] == [
        only_b
    ]

    assert await engine_a.purge(EntityId("same"), WRITER) is True
    assert await engine_a.list(include_deleted=True) == ()
    assert [
        item for item in await engine_b.list(include_deleted=True) if item.id == EntityId("same")
    ] == [tomb_b]
    assert await engine_b.purge(EntityId("same"), WRITER) is True
    assert await engine_b.list(include_deleted=True) == (only_b,)


async def test_purge_outgoing_refs_do_not_block_and_expected_rev_forwarded() -> None:
    class SpyStorage(StorageAdapter):
        def __init__(self, storage: Any) -> None:
            super().__init__(storage)
            self.delete_calls: list[tuple[EntityId, str, int | None]] = []

        async def delete(
            self,
            entity_id: EntityId,
            archive_id: str = "legacy",
            *,
            expected_rev: int | None = None,
        ) -> bool:
            self.delete_calls.append((entity_id, archive_id, expected_rev))
            return await super().delete(
                entity_id,
                archive_id=archive_id,
                expected_rev=expected_rev,
            )

    raw = StorageResolver().make_memory_storage()
    storage = SpyStorage(raw)
    engine = _engine(storage)
    await _put(engine, _entity("other"))
    target = _entity("target", refs={"ref_retain": (("other", None),)})
    tombstone = await _tombstone(engine, target)
    assert await engine.purge(EntityId("target"), WRITER) is True
    assert storage.delete_calls == [(EntityId("target"), "arc-a", tombstone.rev)]
    assert await engine.get(EntityId("other")) is not None
    assert await engine.list(include_deleted=True) == (await engine.get(EntityId("other")),)

    # Storage without expected_rev delete parameter still works via preflight.
    class LegacyDeleteStorage(StorageAdapter):
        def __init__(self, storage: Any) -> None:
            super().__init__(storage)
            self.delete_calls: list[tuple[EntityId, str]] = []

        async def delete(  # type: ignore[override]
            self, entity_id: EntityId, archive_id: str = "legacy"
        ) -> bool:
            self.delete_calls.append((entity_id, archive_id))
            return await super().delete(entity_id, archive_id=archive_id)

    legacy_raw = StorageResolver().make_memory_storage()
    legacy = LegacyDeleteStorage(legacy_raw)
    legacy_engine = _engine(legacy)
    legacy_tombstone = await _tombstone(legacy_engine, _entity("legacy-gone"))
    stale = await legacy_engine.purge(
        EntityId("legacy-gone"),
        WRITER,
        expected_rev=legacy_tombstone.rev - 1,
    )
    assert _codes(stale) == [ErrorCode.CONFLICT.value]
    assert legacy.delete_calls == []
    assert await legacy_engine.purge(EntityId("legacy-gone"), WRITER) is True
    assert legacy.delete_calls == [(EntityId("legacy-gone"), "arc-a")]


async def test_purge_contract_export_and_delete_only_context() -> None:
    engine = _engine(_storage())
    await _tombstone(engine, _entity("target"))
    # DELETE-only context is sufficient for purge; WRITE is not required.
    assert await engine.purge(EntityId("target"), DELETE_ONLY) is True

    from hellen_agora.psi.contracts.beta import ArchiveEngine as ContractArchiveEngine

    assert ContractArchiveEngine.purge is ArchiveEngine.purge
    assert callable(ContractArchiveEngine.purge)
    assert PURGE_SCOPE is ArchiveScope.DELETE
