"""tau/beta: archive engine — manifest validation, actors, KindPolicy."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from hellen_axis.psi.contracts.alpha import (
    Actor,
    AxisDefinition,
    AxisKind,
    DeleteMode,
    Entity,
    EntityId,
    ErrorCode,
    Kind,
    KindPolicy,
    MutationMode,
    Provenance,
    StorageSchema,
    TextValue,
)
from hellen_storage.psi.contracts.delta import StorageResolver

from hellen_agora.delta.public.axis_storage import StorageAdapter
from hellen_agora.psi.contracts.alpha import (
    ArchiveActor,
    ArchivePermissionError,
    ArchiveScope,
    ArchiveTypeManifest,
    ArchiveValidationError,
    CommandContext,
)
from hellen_agora.psi.contracts.beta import ArchiveEngine, ArchiveTypeRegistry

PROVENANCE = Provenance(actor=Actor.USER, source="test", at=datetime(2026, 1, 1, tzinfo=UTC))


def context(actor: ArchiveActor, *scopes: ArchiveScope) -> CommandContext:
    return CommandContext(actor=actor, scopes=frozenset(scopes))


def engine_with_schema() -> tuple[ArchiveEngine, ArchiveTypeRegistry]:
    manifest = ArchiveTypeManifest(
        namespace="hellen",
        type_id="agent",
        first_party=True,
        object_kinds=("note", "turn"),
        axis_ids=("title",),
    )
    registry = ArchiveTypeRegistry([], builtins=[manifest])
    schema = StorageSchema(
        axes=(AxisDefinition(name="hellen.agent.title", kind=AxisKind.TEXT),),
        kind_policies=(
            KindPolicy(
                kind=Kind("hellen.agent.turn"),
                mutation=MutationMode.APPEND_ONLY,
                delete=DeleteMode.FORBID,
            ),
        ),
    )
    storage = StorageAdapter(StorageResolver().make_memory_storage(schema))
    return ArchiveEngine(
        registry, storage, clock=lambda: datetime(2026, 2, 1, tzinfo=UTC)
    ), registry


def note(entity_id: str = "e-1", *, kind: str = "hellen.agent.note") -> Entity:
    return Entity(
        id=EntityId(entity_id),
        kind=Kind(kind),
        provenance=PROVENANCE,
        facets={"hellen.agent.title": (TextValue(value="Title"),)},
    )


async def test_engine_manifest_and_storage() -> None:
    engine, _ = engine_with_schema()
    assert [item.canonical_type for item in engine.types] == ["hellen.agent"]
    assert engine.type("hellen.agent").canonical_kind("note") == "hellen.agent.note"

    item = note()
    assert await engine.put(item, context(ArchiveActor.USER, ArchiveScope.WRITE)) == []
    stored = await engine.get(EntityId("e-1"))
    assert stored is not None and stored.rev == 1
    assert stored.facets == item.facets
    assert await engine.count() == 1
    assert await engine.fetch_many((EntityId("e-1"),)) == (stored,)


async def test_engine_rejects_manifest_axis_violations() -> None:
    engine, _ = engine_with_schema()
    writer = context(ArchiveActor.USER, ArchiveScope.WRITE)

    with pytest.raises(ArchiveValidationError):
        await engine.put(note(kind="hellen.agent.unknown"), writer)
    with pytest.raises(ArchiveValidationError):
        await engine.put(note(kind="acme.agent.note"), writer)

    bad_axis = Entity(
        id=EntityId("bad-axis"),
        kind=Kind("hellen.agent.note"),
        provenance=PROVENANCE,
        facets={"hellen.agent.unknown": (TextValue(value="x"),)},
    )
    with pytest.raises(ArchiveValidationError):
        await engine.put(bad_axis, writer)
    unnamespaced = Entity(
        id=EntityId("bad-axis-2"),
        kind=Kind("hellen.agent.note"),
        provenance=PROVENANCE,
        facets={"title": (TextValue(value="x"),)},
    )
    with pytest.raises(ArchiveValidationError):
        await engine.put(unnamespaced, writer)


async def test_engine_requires_scopes() -> None:
    engine, _ = engine_with_schema()
    with pytest.raises(ArchivePermissionError):
        await engine.put(note(), context(ArchiveActor.USER))
    with pytest.raises(ArchivePermissionError):
        await engine.append(note(), context(ArchiveActor.USER, ArchiveScope.WRITE))
    with pytest.raises(ArchivePermissionError):
        await engine.delete(EntityId("e-1"), context(ArchiveActor.USER, ArchiveScope.WRITE))


async def test_append_and_kind_policy() -> None:
    engine, _ = engine_with_schema()
    writer = context(ArchiveActor.AGENT, ArchiveScope.APPEND, ArchiveScope.WRITE)
    turn = note("t-1", kind="hellen.agent.turn")
    assert await engine.append(turn, writer) == []

    # существующий append-only turn нельзя перезаписать
    errors = await engine.put(turn, writer)
    assert [error.code for error in errors] == [ErrorCode.APPEND_ONLY_OBJECT]

    # append поверх существующего — conflict, а не тихая перезапись
    errors = await engine.append(turn, writer)
    assert [error.code for error in errors] == [ErrorCode.CONFLICT]


async def test_delete_uses_delete_policy() -> None:
    engine, _ = engine_with_schema()
    writer = context(ArchiveActor.USER, ArchiveScope.WRITE, ArchiveScope.DELETE)
    assert await engine.put(note("n-1"), writer) == []
    assert await engine.delete(EntityId("n-1"), writer) == []
    assert await engine.get(EntityId("n-1")) is None

    turn = note("t-1", kind="hellen.agent.turn")
    assert await engine.put(turn, writer) == []
    errors = await engine.delete(EntityId("t-1"), writer)
    assert [error.code for error in errors] == [ErrorCode.DELETE_FORBIDDEN]

    missing = await engine.delete(EntityId("missing"), writer)
    assert [error.code for error in missing] == [ErrorCode.CONFLICT]


async def test_disabled_type_blocks_writes() -> None:
    engine, registry = engine_with_schema()
    registry.disable("hellen.agent")
    with pytest.raises(ArchiveValidationError):
        await engine.put(note(), context(ArchiveActor.USER, ArchiveScope.WRITE))


async def test_manifest_axes_and_policies_are_applied_to_storage() -> None:
    manifest = ArchiveTypeManifest(
        namespace="hellen",
        type_id="agent",
        first_party=True,
        object_kinds=("note", "turn"),
        axes=(AxisDefinition(name="title", kind=AxisKind.TEXT),),
        kind_policies=(
            KindPolicy(
                kind=Kind("turn"),
                mutation=MutationMode.APPEND_ONLY,
                delete=DeleteMode.FORBID,
            ),
        ),
    )
    registry = ArchiveTypeRegistry([], builtins=[manifest])
    storage = StorageAdapter(StorageResolver().make_memory_storage())
    engine = ArchiveEngine(registry, storage, clock=lambda: datetime(2026, 2, 1, tzinfo=UTC))
    changed = await engine.sync_manifests()
    assert changed == ["core.parent", "hellen.agent.title", "hellen.agent.turn"]

    schema = await storage.get_schema()
    assert schema.axis("hellen.agent.title") is not None
    assert schema.policy("hellen.agent.turn").mutation is MutationMode.APPEND_ONLY
    assert schema.policy("hellen.agent.turn").delete is DeleteMode.FORBID

    writer = context(ArchiveActor.USER, ArchiveScope.WRITE, ArchiveScope.APPEND)
    turn = note("t-1", kind="hellen.agent.turn")
    assert await engine.append(turn, writer) == []
    errors = await engine.put(turn, writer)
    assert [error.code for error in errors] == [ErrorCode.APPEND_ONLY_OBJECT]
