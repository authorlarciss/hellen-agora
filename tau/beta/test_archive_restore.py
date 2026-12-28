"""tau/beta: ArchiveEngine.restore tombstone lifecycle and isolation."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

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
    RESTORE_SCOPE,
    ArchiveEngine,
    ArchiveTypeRegistry,
)

NOW = datetime(2026, 2, 1, tzinfo=UTC)
PROVENANCE = Provenance(actor=Actor.USER, source="test", at=NOW)
ITEM_KIND = Kind("hellen.test.item")
IMMUTABLE_KIND = Kind("hellen.test.immutable")
APPEND_KIND = Kind("hellen.test.append")

MANIFEST = ArchiveTypeManifest(
    namespace="hellen",
    type_id="test",
    first_party=True,
    object_kinds=("item", "immutable", "append"),
    axes=(
        AxisDefinition(
            name="ref_retain",
            kind=AxisKind.REFERENCE,
            target=ITEM_KIND,
            on_delete=OnDelete.RETAIN,
        ),
    ),
    kind_policies=(
        KindPolicy(kind=Kind("item"), mutation=MutationMode.MUTABLE, delete=DeleteMode.TOMBSTONE),
        KindPolicy(
            kind=Kind("immutable"),
            mutation=MutationMode.IMMUTABLE,
            delete=DeleteMode.TOMBSTONE,
        ),
        KindPolicy(
            kind=Kind("append"),
            mutation=MutationMode.APPEND_ONLY,
            delete=DeleteMode.TOMBSTONE,
        ),
    ),
)
WAITER = CommandContext(
    actor=ArchiveActor.USER,
    scopes=frozenset({ArchiveScope.WRITE, ArchiveScope.APPEND}),
)
DELETER = CommandContext(
    actor=ArchiveActor.USER,
    scopes=frozenset({ArchiveScope.WRITE, ArchiveScope.DELETE}),
)
DELETE_ONLY = CommandContext(
    actor=ArchiveActor.USER,
    scopes=frozenset({ArchiveScope.DELETE}),
)


def _engine(archive_id: str = "legacy", storage: object | None = None) -> ArchiveEngine:
    registry = ArchiveTypeRegistry([], builtins=[MANIFEST])
    actual_storage = storage or StorageAdapter(StorageResolver().make_memory_storage())
    return ArchiveEngine(
        registry,
        actual_storage,  # type: ignore[arg-type]
        clock=lambda: NOW,
        archive_id=archive_id,
    )


def _entity(
    entity_id: str,
    *,
    kind: Kind = ITEM_KIND,
    archive_id: str = "legacy",
    refs: tuple[str, ...] = (),
) -> Entity:
    facets: dict[str, tuple[FacetValue, ...]] = {}
    if refs:
        facets["hellen.test.ref_retain"] = tuple(
            ReferenceValue(target=EntityId(target)) for target in refs
        )
    return Entity(
        id=EntityId(entity_id),
        kind=kind,
        provenance=PROVENANCE,
        facets=facets,
        archive_id=archive_id,
    )


def _codes(result: Entity | list[DomainError]) -> list[str]:
    return [error.code.value for error in _errors(result)]


def _errors(result: Entity | list[DomainError]) -> list[DomainError]:
    assert isinstance(result, list)
    return result


async def _tombstone(engine: ArchiveEngine, entity: Entity) -> Entity:
    if await engine.get(entity.id) is None:
        assert await engine.put(entity, WAITER) == []
    assert await engine.delete(entity.id, DELETER) == []
    tombstones = [item for item in await engine.list(include_deleted=True) if item.id == entity.id]
    assert len(tombstones) == 1
    tombstone = tombstones[0]
    assert tombstone.deleted_at == NOW
    assert await engine.get(entity.id) is None
    return tombstone


async def test_restore_tombstone_preserves_fields_refs_and_bumps_rev() -> None:
    engine = _engine()
    other = _entity("other")
    target = _entity("target", refs=("other",))
    source = _entity("source", refs=("target",))
    await engine.put(other, WAITER)
    await engine.put(target, WAITER)
    await engine.put(source, WAITER)
    tombstone = await _tombstone(engine, target)
    before_source = await engine.get(EntityId("source"))
    assert before_source is not None
    assert await engine.get(EntityId("target")) is None
    assert "target" not in [str(item.id) for item in await engine.list()]

    restored = await engine.restore(EntityId("target"), WAITER)
    assert isinstance(restored, Entity)
    assert restored.id == EntityId("target")
    assert restored.archive_id == "legacy"
    assert restored.kind == ITEM_KIND
    assert restored.deleted_at is None
    assert restored.provenance == tombstone.provenance
    assert restored.capabilities == tombstone.capabilities
    assert restored.facets == tombstone.facets
    assert "hellen.test.ref_retain" in restored.facets
    assert restored.rev == tombstone.rev + 1
    assert await engine.get(EntityId("target")) == restored
    # Source reference survives the tombstone/restore cycle.
    assert await engine.get(EntityId("source")) == before_source
    links = await engine.references_to(EntityId("target"))
    assert [str(link.entity_id) for link in links] == ["source"]
    # Restoring an already visible entity is rejected without changes.
    second = await engine.restore(EntityId("target"), WAITER)
    assert _codes(second) == [ErrorCode.CONFLICT.value]
    assert await engine.get(EntityId("target")) == restored


async def test_restore_missing_and_active_entities() -> None:
    engine = _engine()
    missing = await engine.restore(EntityId("missing"), WAITER)
    assert _codes(missing) == [ErrorCode.CONFLICT.value]
    assert "does not exist" in _errors(missing)[0].detail

    active = _entity("active")
    assert await engine.put(active, WAITER) == []
    before = await engine.get(EntityId("active"))
    result = await engine.restore(EntityId("active"), WAITER)
    assert _codes(result) == [ErrorCode.CONFLICT.value]
    assert "already active" in _errors(result)[0].detail
    assert await engine.get(EntityId("active")) == before


async def test_restore_requires_write_scope() -> None:
    engine = _engine()
    target = _entity("target")
    tombstone = await _tombstone(engine, target)
    with pytest.raises(ArchivePermissionError):
        await engine.restore(EntityId("target"), DELETE_ONLY)
    assert RESTORE_SCOPE is ArchiveScope.WRITE
    # Tombstone remains untouched after permission failure.
    still = [
        item for item in await engine.list(include_deleted=True) if item.id == EntityId("target")
    ]
    assert still == [tombstone]


async def test_restore_rev_cas_conflict_and_expectation() -> None:
    engine = _engine()
    target = _entity("target")
    tombstone = await _tombstone(engine, target)

    stale = await engine.restore(
        EntityId("target"),
        WAITER,
        expected_rev=tombstone.rev - 1,
    )
    assert _codes(stale) == [ErrorCode.CONFLICT.value]
    assert "rev conflict" in _errors(stale)[0].detail
    assert [
        item for item in await engine.list(include_deleted=True) if item.id == EntityId("target")
    ] == [tombstone]

    invalid = await engine.restore(
        EntityId("target"),
        WAITER,
        expected_rev=True,
    )
    assert _codes(invalid) == [ErrorCode.CONFLICT.value]

    restored = await engine.restore(
        EntityId("target"),
        WAITER,
        expected_rev=tombstone.rev,
    )
    assert isinstance(restored, Entity)
    assert restored.rev == tombstone.rev + 1


async def test_restore_archive_isolation_with_same_entity_id() -> None:
    storage = StorageAdapter(StorageResolver().make_memory_storage())
    engine_a = _engine("arc-a", storage)
    engine_b = _engine("arc-b", storage)

    target_a = _entity("same", archive_id="arc-a")
    target_b = _entity("same", archive_id="arc-b")
    assert await engine_a.put(target_a, WAITER) == []
    tombstone_b = await _tombstone(engine_b, target_b)

    # A sees only its live copy; B's tombstone cannot be restored through A.
    live_a = await engine_a.get(EntityId("same"))
    assert live_a is not None and live_a.archive_id == "arc-a"
    result_a = await engine_a.restore(EntityId("same"), WAITER)
    assert _codes(result_a) == [ErrorCode.CONFLICT.value]
    assert "already active" in _errors(result_a)[0].detail
    assert await engine_b.get(EntityId("same")) is None
    assert [
        item for item in await engine_b.list(include_deleted=True) if item.id == EntityId("same")
    ] == [tombstone_b]
    assert await engine_a.get(EntityId("same")) == live_a

    # Archive A has no tombstone for an id that only exists as tombstone in B.
    tombstone_only_b = await _tombstone(
        engine_b,
        _entity("only-b", archive_id="arc-b"),
    )
    missing_a = await engine_a.restore(EntityId("only-b"), WAITER)
    assert _codes(missing_a) == [ErrorCode.CONFLICT.value]
    assert "does not exist" in _errors(missing_a)[0].detail
    assert await engine_b.get(EntityId("only-b")) is None
    assert [
        item for item in await engine_b.list(include_deleted=True) if item.id == EntityId("only-b")
    ] == [tombstone_only_b]

    restored_b = await engine_b.restore(EntityId("only-b"), WAITER)
    assert isinstance(restored_b, Entity)
    assert restored_b.archive_id == "arc-b"
    assert await engine_a.get(EntityId("only-b")) is None


async def test_restore_rejects_foreign_archive_entity_from_storage() -> None:
    class ForeignListStorage(StorageAdapter):
        async def list(
            self,
            include_deleted: bool = False,
            archive_id: str | None = "legacy",
        ) -> tuple[Entity, ...]:
            entities = await super().list(
                include_deleted=include_deleted,
                archive_id=archive_id,
            )
            return tuple(replace(entity, archive_id="foreign-archive") for entity in entities)

    storage = ForeignListStorage(StorageResolver().make_memory_storage())
    writer_engine = _engine("legacy", StorageAdapter(storage._storage))  # noqa: SLF001
    tombstone = await _tombstone(writer_engine, _entity("target"))
    foreign_engine = _engine("legacy", storage)
    result = await foreign_engine.restore(EntityId("target"), WAITER)
    assert _codes(result) == [ErrorCode.CONFLICT.value]
    assert "foreign archive" in _errors(result)[0].detail
    created = [
        item
        for item in await writer_engine.list(include_deleted=True)
        if item.id == EntityId("target")
    ]
    assert created == [tombstone]


async def test_restore_rejects_invalid_kind_or_disabled_type() -> None:
    engine = _engine()
    registry = engine.registry
    target = _entity("target")
    await _tombstone(engine, target)

    registry.disable("hellen.test")
    disabled = await engine.restore(EntityId("target"), WAITER)
    assert _codes(disabled) == [ErrorCode.CONFLICT.value]
    assert "cannot be restored" in _errors(disabled)[0].detail
    assert await engine.get(EntityId("target")) is None

    registry.enable("hellen.test")
    restored = await engine.restore(EntityId("target"), WAITER)
    assert isinstance(restored, Entity)

    # Unknown kind tombstone in composite storage fails manifest validation.
    registry2 = ArchiveTypeRegistry([], builtins=[MANIFEST])
    storage = StorageAdapter(StorageResolver().make_memory_storage())
    foreign_engine = ArchiveEngine(
        registry2,
        storage,
        clock=lambda: NOW,
    )
    await foreign_engine.sync_manifests()
    unknown = Entity(
        id=EntityId("unknown"),
        kind=Kind("hellen.test.unknown"),
        provenance=PROVENANCE,
        deleted_at=NOW,
    )
    assert await storage.put(unknown) == []
    invalid_kind = await foreign_engine.restore(EntityId("unknown"), WAITER)
    assert _codes(invalid_kind) == [ErrorCode.CONFLICT.value]
    assert "cannot be restored" in _errors(invalid_kind)[0].detail
    still = await storage.list(include_deleted=True, archive_id="legacy")
    stored_unknown = [item for item in still if item.id == EntityId("unknown")]
    assert len(stored_unknown) == 1
    assert stored_unknown[0].kind == unknown.kind
    assert stored_unknown[0].deleted_at == unknown.deleted_at


@pytest.mark.parametrize(
    ("kind", "code"),
    (
        (IMMUTABLE_KIND, ErrorCode.IMMUTABLE_OBJECT),
        (APPEND_KIND, ErrorCode.APPEND_ONLY_OBJECT),
    ),
)
async def test_restore_respects_kind_mutation_policy(
    kind: Kind,
    code: ErrorCode,
) -> None:
    engine = _engine()
    target = _entity("target", kind=kind)
    tombstone = await _tombstone(engine, target)
    result = await engine.restore(EntityId("target"), WAITER)
    assert _codes(result) == [code.value]
    assert [
        item for item in await engine.list(include_deleted=True) if item.id == EntityId("target")
    ] == [tombstone]
    assert await engine.get(EntityId("target")) is None
