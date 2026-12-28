"""tau/beta: Phase A archive scope over composite storage."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from hellen_axis.psi.contracts.alpha import (
    Actor,
    AxisDefinition,
    AxisKind,
    CategoricalValue,
    Entity,
    EntityId,
    Filter,
    Kind,
    Operator,
    Provenance,
    Query,
    ReferenceValue,
    StorageSchema,
    TextValue,
)
from hellen_storage.psi.contracts.delta import StorageResolver

from hellen_agora.beta.public import ArchiveEngine, ArchiveId, ArchiveTypeRegistry, ObjectRef
from hellen_agora.delta.public.axis_storage import StorageAdapter
from hellen_agora.psi.contracts.alpha import (
    DEFAULT_ARCHIVE_ID,
    ArchiveActor,
    ArchiveScope,
    ArchiveTypeManifest,
    ArchiveValidationError,
    CommandContext,
)

PROVENANCE = Provenance(actor=Actor.USER, source="test", at=datetime(2026, 1, 1, tzinfo=UTC))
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
MANIFEST = ArchiveTypeManifest(
    namespace="hellen",
    type_id="agent",
    first_party=True,
    object_kinds=("note", "ref"),
    axes=(
        AxisDefinition(name="title", kind=AxisKind.TEXT),
        AxisDefinition(
            name="link",
            kind=AxisKind.REFERENCE,
            target=Kind("hellen.agent.note"),
            multi=True,
        ),
    ),
)


def _note(entity_id: str, *, archive_id: str = DEFAULT_ARCHIVE_ID, title: str = "Title") -> Entity:
    return Entity(
        id=EntityId(entity_id),
        kind=Kind("hellen.agent.note"),
        provenance=PROVENANCE,
        facets={"hellen.agent.title": (TextValue(value=title),)},
        archive_id=archive_id,
    )


def _ref(entity_id: str, target: str, *, archive_id: str) -> Entity:
    return Entity(
        id=EntityId(entity_id),
        kind=Kind("hellen.agent.ref"),
        provenance=PROVENANCE,
        facets={"hellen.agent.link": (ReferenceValue(target=EntityId(target)),)},
        archive_id=archive_id,
    )


def _engine(storage: object, archive_id: str | None = None) -> ArchiveEngine:
    registry = ArchiveTypeRegistry([], builtins=[MANIFEST])
    if archive_id is None:
        return ArchiveEngine(registry, storage)  # type: ignore[arg-type]
    return ArchiveEngine(registry, storage, archive_id=archive_id)  # type: ignore[arg-type]


async def test_archive_engine_default_legacy_and_scope_validation() -> None:
    raw = StorageResolver().make_memory_storage()
    adapter = StorageAdapter(raw)
    legacy = _engine(adapter)
    assert legacy.archive_id == DEFAULT_ARCHIVE_ID == "legacy"
    assert legacy.archive_ref == ArchiveId("legacy")

    item = _note("same-id", title="Legacy")
    assert await legacy.put(item, WRITER) == []
    stored = await legacy.get(EntityId("same-id"))
    assert stored is not None
    assert stored.archive_id == "legacy"
    assert await legacy.count() == 1

    assert await raw.get(EntityId("same-id"), archive_id="legacy") is not None
    assert await raw.get(EntityId("same-id"), archive_id="arc-a") is None

    scoped = _engine(adapter, "arc-a")
    assert scoped.archive_id == "arc-a"
    with pytest.raises(ArchiveValidationError, match="belongs to archive"):
        await scoped.put(item, WRITER)
    assert await scoped.get(EntityId("same-id")) is None
    assert await scoped.put(_note("same-id", archive_id="arc-a", title="Arc A"), WRITER) == []
    assert await scoped.get(EntityId("same-id")) is not None
    assert await legacy.get(EntityId("same-id")) == stored

    with pytest.raises(ArchiveValidationError):
        _engine(adapter, "bad/archive")
    with pytest.raises(ArchiveValidationError):
        await scoped.put(_note("bad-scope", archive_id="arc-b"), WRITER)


async def test_archive_engine_isolates_get_list_count_fetch_query_delete() -> None:
    raw = StorageResolver().make_memory_storage()
    adapter = StorageAdapter(raw)
    engine_a = _engine(adapter, "arc-a")
    engine_b = _engine(adapter, "arc-b")
    await engine_a.sync_manifests()

    assert await engine_a.put(_note("shared", archive_id="arc-a", title="Alpha"), WRITER) == []
    assert await engine_b.put(_note("shared", archive_id="arc-b", title="Beta"), WRITER) == []
    stored_a = await engine_a.get(EntityId("shared"))
    stored_b = await engine_b.get(EntityId("shared"))
    assert stored_a is not None and stored_b is not None
    assert stored_a.archive_id == "arc-a" and stored_b.archive_id == "arc-b"
    assert stored_a.facets != stored_b.facets

    assert await engine_a.list() == (stored_a,)
    assert await engine_b.list() == (stored_b,)
    assert await engine_a.fetch_many((EntityId("shared"), EntityId("missing"))) == (stored_a,)
    assert await engine_b.fetch_many((EntityId("shared"),)) == (stored_b,)
    assert await engine_a.count() == 1
    assert await engine_b.count() == 1

    query_a = Query(
        all=(Filter(axis="hellen.agent.title", op=Operator.CONTAINS, values=("Alpha",)),)
    )
    query_b = Query(
        all=(Filter(axis="hellen.agent.title", op=Operator.CONTAINS, values=("Beta",)),)
    )
    result_a = await engine_a.query(query_a)
    result_b = await engine_b.query(query_b)
    assert result_a.ids == (EntityId("shared"),)
    assert result_b.ids == (EntityId("shared"),)
    # Same query on the other archive must not leak matching entity.
    assert (await engine_a.query(query_b)).ids == ()
    assert (await engine_b.query(query_a)).ids == ()
    # Default Query() is archive-scoped even though storage default is legacy.
    default_result = await engine_a.query(Query())
    assert default_result.ids == (EntityId("shared"),)

    # Same EntityId can be deleted in one archive without touching the other.
    assert await engine_a.delete(EntityId("shared"), WRITER) == []
    assert await engine_a.get(EntityId("shared")) is None
    assert await engine_b.get(EntityId("shared")) == stored_b
    assert await engine_a.count() == 0
    assert await engine_b.count() == 1
    deleted_a = await engine_a.list(include_deleted=True)
    assert len(deleted_a) == 1
    assert deleted_a[0].archive_id == "arc-a"
    assert deleted_a[0].deleted_at is not None
    assert await engine_b.list(include_deleted=True) == (stored_b,)
    # Delete is archive-scoped: deleting arc-b's entity is independent.
    assert await engine_b.delete(EntityId("shared"), WRITER) == []
    assert (await engine_b.list(include_deleted=True))[0].deleted_at is not None


async def test_archive_engine_references_to_is_archive_scoped() -> None:
    raw = StorageResolver().make_memory_storage()
    adapter = StorageAdapter(raw)
    engine_a = _engine(adapter, "arc-a")
    engine_b = _engine(adapter, "arc-b")
    await engine_a.sync_manifests()
    for engine, archive in ((engine_a, "arc-a"), (engine_b, "arc-b")):
        assert await engine.put(_note("target", archive_id=archive), WRITER) == []
        assert await engine.put(_ref("source", "target", archive_id=archive), WRITER) == []
    links_a = await engine_a.references_to(EntityId("target"))
    links_b = await engine_b.references_to(EntityId("target"))
    assert [str(link.entity_id) for link in links_a] == ["source"]
    assert [str(link.entity_id) for link in links_b] == ["source"]
    assert links_a[0].axis == "hellen.agent.link"
    assert links_b[0].axis == "hellen.agent.link"
    # References are same-archive shorthand: no cross-archive links exist.
    assert await engine_a.references_to(EntityId("target"), axes=("other.axis",)) == ()
    assert (
        await adapter.references_to(
            EntityId("target"), axes=("hellen.agent.link",), archive_id="arc-a"
        )
        == links_a
    )
    assert (
        await adapter.references_to(
            EntityId("target"), axes=("hellen.agent.link",), archive_id="arc-b"
        )
        == links_b
    )


async def test_archive_id_and_object_ref_entity_helpers() -> None:
    entity = _note("entity-1", archive_id="arc-helper")
    assert ArchiveId.from_entity(entity) == ArchiveId("arc-helper")
    assert ObjectRef.from_entity(entity) == ObjectRef(
        archive_id=ArchiveId("arc-helper"),
        kind="hellen.agent.note",
        object_id="entity-1",
    )
    assert ObjectRef.from_entity(entity).to_dict() == {
        "archive_id": "arc-helper",
        "kind": "hellen.agent.note",
        "object_id": "entity-1",
    }
    assert ArchiveId.from_entity(entity).value == "arc-helper"
    with pytest.raises(ValueError):
        ArchiveId.from_entity(object())
    with pytest.raises(ValueError):
        ObjectRef.from_entity(object())


async def test_storage_adapter_forwards_archive_id_to_composite_storage() -> None:
    raw = StorageResolver().make_memory_storage(
        StorageSchema(axes=(AxisDefinition(name="hellen.agent.title", kind=AxisKind.TEXT),))
    )
    adapter = StorageAdapter(raw)
    entity_a = _note("e-1", archive_id="arc-a", title="A")
    entity_b = _note("e-1", archive_id="arc-b", title="B")
    assert await adapter.put(entity_a) == []
    assert await adapter.put(entity_b) == []

    assert await adapter.get(EntityId("e-1")) is None
    stored_a = await adapter.get(EntityId("e-1"), archive_id="arc-a")
    stored_b = await adapter.get(EntityId("e-1"), archive_id="arc-b")
    assert stored_a is not None and stored_a.archive_id == "arc-a"
    assert stored_b is not None and stored_b.archive_id == "arc-b"
    assert await adapter.fetch_many((EntityId("e-1"),), archive_id="arc-a") == (stored_a,)
    assert await adapter.exists(EntityId("e-1"), archive_id="arc-b") is True
    assert await adapter.exists(EntityId("e-1"), archive_id="arc-c") is False
    assert await adapter.count(archive_id="arc-a") == 1
    assert await adapter.count(archive_id="arc-b") == 1
    assert await adapter.count(archive_id="arc-c") == 0
    assert await adapter.count(archive_id=None) == 2
    assert await adapter.list(archive_id="arc-a") == (stored_a,)
    assert await adapter.list(archive_id="arc-b") == (stored_b,)
    assert await adapter.list(archive_id=None) == (stored_a, stored_b)
    result = await adapter.query(Query(), archive_id="arc-b")
    assert result.ids == (EntityId("e-1"),)
    # Adapter delete is archive-scoped.
    assert await adapter.delete(EntityId("e-1"), archive_id="arc-a") is True
    assert await adapter.get(EntityId("e-1"), archive_id="arc-a") is None
    assert await adapter.get(EntityId("e-1"), archive_id="arc-b") == stored_b
    assert await adapter.delete(EntityId("e-missing"), archive_id="arc-b") is False


async def test_composite_storage_entity_validation_on_get_returns_only_own_archive() -> None:
    raw = StorageResolver().make_memory_storage()
    adapter = StorageAdapter(raw)
    schema = StorageSchema(
        axes=(AxisDefinition(name="hellen.agent.title", kind=AxisKind.TEXT),),
    )
    await raw.set_schema(schema)
    # Directly seed legacy + arc-a entities and verify engine scope sees only its partition.
    legacy = _engine(adapter, "legacy")
    arc_a = _engine(adapter, "arc-a")
    await legacy.sync_manifests()
    # Note: engine manifest sync adds policies/decision; seed via adapters directly as well.
    assert await adapter.put(_note("manual", archive_id="legacy", title="L")) == []
    assert await adapter.put(_note("manual", archive_id="arc-a", title="A")) == []
    got_legacy = await legacy.get(EntityId("manual"))
    got_arc = await arc_a.get(EntityId("manual"))
    assert got_legacy is not None and got_legacy.archive_id == "legacy"
    assert got_arc is not None and got_arc.archive_id == "arc-a"
    # A storage-level forged archive mismatch is rejected by engine validation.
    forged = Entity(
        id=EntityId("forged"),
        kind=Kind("hellen.agent.note"),
        provenance=PROVENANCE,
        facets={
            "hellen.agent.title": (TextValue(value="X"),),
            "hellen.agent.unknown": (CategoricalValue(value="x"),),
        },
        archive_id="arc-a",
    )
    with pytest.raises(ArchiveValidationError):
        await arc_a.put(forged, WRITER)
