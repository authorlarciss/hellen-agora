"""tau/beta: global core.parent DAG validation and schema integration."""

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
    RefArchiveScope,
    ReferenceValue,
    StorageSchema,
    TextValue,
)
from hellen_storage.psi.contracts.delta import StorageResolver

from hellen_agora.delta.public.axis_storage import StorageAdapter
from hellen_agora.psi.contracts.alpha import (
    CORE_AXES,
    CORE_AXIS_NAMES,
    CORE_PARENT,
    CORE_PARENT_AXIS,
    CORE_PARENT_AXIS_NAME,
    ArchiveActor,
    ArchiveScope,
    ArchiveTypeManifest,
    ArchiveValidationError,
    CommandContext,
)
from hellen_agora.psi.contracts.beta import (
    MAX_PARENT_DEPTH,
    MAX_PARENT_NODES,
    PARENT_CYCLE_CODE,
    PARENT_CYCLE_ERROR_CODE,
    PARENT_MAX_DEPTH,
    PARENT_MAX_NODES,
    ArchiveEngine,
    ArchiveTypeRegistry,
)

NOW = datetime(2026, 2, 3, tzinfo=UTC)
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


def _manifest(*, cascade_axis: bool = False) -> ArchiveTypeManifest:
    axes = [
        AxisDefinition(name="title", kind=AxisKind.TEXT),
    ]
    if cascade_axis:
        axes.append(
            AxisDefinition(
                name="cascade_ref",
                kind=AxisKind.REFERENCE,
                target=ITEM_KIND,
                on_delete=OnDelete.CASCADE,
            )
        )
    return ArchiveTypeManifest(
        namespace="hellen",
        type_id="test",
        first_party=True,
        object_kinds=("item",),
        axes=tuple(axes),
        kind_policies=(
            KindPolicy(
                kind=Kind("item"),
                mutation=MutationMode.MUTABLE,
                delete=DeleteMode.TOMBSTONE,
            ),
        ),
    )


def _engine(
    *,
    storage: StorageAdapter | None = None,
    archive_id: str = "legacy",
    registry: ArchiveTypeRegistry | None = None,
    parent_max_nodes: int | None = None,
    parent_max_depth: int | None = None,
    max_parent_nodes: int | None = None,
    max_parent_depth: int | None = None,
) -> ArchiveEngine:
    actual_storage = storage or StorageAdapter(StorageResolver().make_memory_storage())
    actual_registry = registry or ArchiveTypeRegistry([], builtins=[_manifest()])
    return ArchiveEngine(
        actual_registry,
        actual_storage,
        clock=lambda: NOW,
        archive_id=archive_id,
        parent_max_nodes=parent_max_nodes,
        parent_max_depth=parent_max_depth,
        max_parent_nodes=max_parent_nodes,
        max_parent_depth=max_parent_depth,
    )


def _entity(
    entity_id: str,
    *,
    parents: tuple[str, ...] = (),
    archive_id: str = "legacy",
    refs: dict[str, tuple[str, ...]] | None = None,
    parents_archives: tuple[str | None, ...] | None = None,
    title: str | None = None,
) -> Entity:
    facets: dict[str, tuple[FacetValue, ...]] = {}
    if parents:
        if parents_archives is not None:
            assert len(parents_archives) == len(parents)
            values = tuple(
                ReferenceValue(target=EntityId(parent), archive_id=parent_archive)
                for parent, parent_archive in zip(parents, parents_archives, strict=True)
            )
        else:
            values = tuple(ReferenceValue(target=EntityId(parent)) for parent in parents)
        facets[CORE_PARENT_AXIS_NAME] = values
    for axis, targets in (refs or {}).items():
        if targets:
            facets[f"hellen.test.{axis}"] = tuple(
                ReferenceValue(target=EntityId(target)) for target in targets
            )
    if title is not None:
        facets["hellen.test.title"] = (TextValue(value=title),)
    return Entity(
        id=EntityId(entity_id),
        kind=ITEM_KIND,
        provenance=PROVENANCE,
        facets=facets,
        archive_id=archive_id,
    )


def _codes(errors: list[DomainError]) -> list[str]:
    return [error.code.value for error in errors]


async def _put(engine: ArchiveEngine, entity: Entity) -> None:
    assert await engine.put(entity, WRITER) == []


async def _get(engine: ArchiveEngine, entity_id: str) -> Entity | None:
    return await engine.get(EntityId(entity_id))


def test_core_parent_exports_and_axis_definition() -> None:
    assert CORE_PARENT_AXIS_NAME == "core.parent"
    assert CORE_PARENT is CORE_PARENT_AXIS
    assert CORE_AXES == (CORE_PARENT_AXIS,)
    assert frozenset({"core.parent"}) == CORE_AXIS_NAMES
    assert CORE_PARENT_AXIS.name == "core.parent"
    assert CORE_PARENT_AXIS.kind is AxisKind.REFERENCE
    assert CORE_PARENT_AXIS.multi is True
    assert CORE_PARENT_AXIS.target is None
    assert CORE_PARENT_AXIS.on_delete is OnDelete.RESTRICT
    assert CORE_PARENT_AXIS.required is False
    assert CORE_PARENT_AXIS.ref_archive_scope is RefArchiveScope.ANY
    assert PARENT_CYCLE_ERROR_CODE is ErrorCode.CONFLICT
    assert PARENT_CYCLE_CODE is PARENT_CYCLE_ERROR_CODE
    assert PARENT_MAX_NODES == MAX_PARENT_NODES == 256
    assert PARENT_MAX_DEPTH == MAX_PARENT_DEPTH == 32


async def test_core_parent_added_to_all_manifests_and_legacy_schema_additive() -> None:
    old_axis = AxisDefinition(name="hellen.test.title", kind=AxisKind.TEXT)
    old_policy = KindPolicy(
        kind=Kind("hellen.test.item"),
        mutation=MutationMode.MUTABLE,
        delete=DeleteMode.TOMBSTONE,
    )
    old_schema = StorageSchema(version=5, axes=(old_axis,), kind_policies=(old_policy,))
    storage = StorageAdapter(StorageResolver().make_memory_storage(old_schema))
    engine = _engine(storage=storage)
    changed = await engine.sync_manifests()
    assert changed == ["core.parent"]
    schema = await storage.get_schema()
    assert schema.version == 6
    assert schema.axis(old_axis.name) == old_axis
    assert schema.policy("hellen.test.item") == old_policy
    core_axis = schema.axis("core.parent")
    assert core_axis == CORE_PARENT_AXIS
    assert core_axis is not None
    assert core_axis.kind is AxisKind.REFERENCE
    assert core_axis.multi is True
    assert core_axis.target is None
    assert core_axis.on_delete is OnDelete.RESTRICT
    # Second forced sync is a no-op.
    assert await engine.sync_manifests(force=True) == []

    # Even with no manifests, global core parent axis is synced.
    empty_engine = _engine(registry=ArchiveTypeRegistry([]))
    assert await empty_engine.sync_manifests() == ["core.parent"]
    assert (await empty_engine.storage.get_schema()).axis("core.parent") == CORE_PARENT_AXIS


async def test_roots_and_multiple_parents_are_allowed() -> None:
    engine = _engine()
    r1 = _entity("r1")
    r2 = _entity("r2")
    child = _entity("child", parents=("r1", "r2"), title="Child")
    await _put(engine, r1)
    await _put(engine, r2)
    await _put(engine, child)
    loaded = await _get(engine, "child")
    assert loaded is not None
    assert loaded.facets["core.parent"] == (
        ReferenceValue(target=EntityId("r1")),
        ReferenceValue(target=EntityId("r2")),
    )
    # r1 has incoming parent link from child (core.parent restrict).
    links = await engine.references_to(EntityId("r1"))
    assert len(links) == 1
    assert links[0].axis == "core.parent"
    assert links[0].entity_id == EntityId("child")

    # Multiple paths to shared ancestors are still a DAG, not a cycle.
    a = _entity("a", parents=("r1",))
    b = _entity("b", parents=("r1", "r2"))
    c = _entity("c", parents=("a", "b"))
    await _put(engine, a)
    await _put(engine, b)
    await _put(engine, c)
    assert await _get(engine, "c") is not None


async def test_self_parent_rejected_on_put_append_and_update() -> None:
    engine = _engine()
    self_parent = _entity("self", parents=("self",))
    errors = await engine.put(self_parent, WRITER)
    assert _codes(errors) == [PARENT_CYCLE_ERROR_CODE.value]
    assert errors[0].axis == "core.parent"
    assert errors[0].entity_id == EntityId("self")
    assert "self-parent" in errors[0].detail
    assert await _get(engine, "self") is None

    errors = await engine.append(self_parent, WRITER)
    assert _codes(errors) == [PARENT_CYCLE_ERROR_CODE.value]
    assert await _get(engine, "self") is None

    root = _entity("root", title="Root")
    await _put(engine, root)
    before_root = await _get(engine, "root")
    update = _entity("root", parents=("root",), title="Root")
    errors = await engine.put(update, WRITER)
    assert _codes(errors) == [PARENT_CYCLE_ERROR_CODE.value]
    assert await _get(engine, "root") == before_root


async def test_indirect_and_multi_parent_cycles_rejected_without_changes() -> None:
    engine = _engine()
    r1 = _entity("r1", title="R1")
    r2 = _entity("r2", title="R2")
    a = _entity("a", parents=("r1", "r2"), title="A")
    b = _entity("b", parents=("a",), title="B")
    await _put(engine, r1)
    await _put(engine, r2)
    await _put(engine, a)
    await _put(engine, b)
    before_r1 = await _get(engine, "r1")
    before_a = await _get(engine, "a")
    before_b = await _get(engine, "b")

    # Indirect cycle via multi-parent a: r1 -> b -> a -> r1.
    cycle_update = _entity("r1", parents=("b",), title="R1")
    errors = await engine.put(cycle_update, WRITER)
    assert _codes(errors) == [PARENT_CYCLE_ERROR_CODE.value]
    assert errors[0].axis == "core.parent"
    assert errors[0].entity_id == EntityId("r1")
    assert "cycle" in errors[0].detail
    assert "r1" in errors[0].detail and "b" in errors[0].detail
    assert await _get(engine, "r1") == before_r1
    assert await _get(engine, "a") == before_a
    assert await _get(engine, "b") == before_b

    # Multi-parent cycle: r2 gets both b (through a -> r2) and a.
    cycle_multi = _entity("r2", parents=("a", "b"), title="R2")
    errors = await engine.put(cycle_multi, WRITER)
    assert _codes(errors) == [PARENT_CYCLE_ERROR_CODE.value]
    assert await _get(engine, "r2") is not None
    assert (await _get(engine, "r2")).facets.get("core.parent") is None  # type: ignore[union-attr]


async def test_parent_missing_wrong_type_and_cross_archive_validation() -> None:
    engine = _engine()
    missing = _entity("missing-child", parents=("missing-parent",))
    errors = await engine.put(missing, WRITER)
    assert _codes(errors) == [ErrorCode.DANGLING_REFERENCE.value]
    assert await _get(engine, "missing-child") is None

    wrong = Entity(
        id=EntityId("wrong-type"),
        kind=ITEM_KIND,
        provenance=PROVENANCE,
        facets={"core.parent": (TextValue(value="not-a-reference"),)},
    )
    errors = await engine.put(wrong, WRITER)
    assert _codes(errors) == [ErrorCode.TYPE_MISMATCH.value]
    assert await _get(engine, "wrong-type") is None

    storage = StorageAdapter(StorageResolver().make_memory_storage())
    parent_engine = _engine(storage=storage, archive_id="arc-a")
    child_engine = _engine(storage=storage, archive_id="arc-b")
    await _put(parent_engine, _entity("parent", archive_id="arc-a"))
    cross = _entity(
        "child",
        archive_id="arc-b",
        parents=("parent",),
        parents_archives=("arc-a",),
    )
    # core.parent is ANY: explicit cross-archive parent is allowed.
    assert await child_engine.put(cross, WRITER) == []
    loaded_cross = await _get(child_engine, "child")
    assert loaded_cross is not None
    assert loaded_cross.facets["core.parent"] == (
        ReferenceValue(target=EntityId("parent"), archive_id="arc-a"),
    )

    # Same-archive shorthand still cannot reach parent in another archive.
    shorthand = _entity("shorthand", archive_id="arc-b", parents=("parent",))
    errors = await child_engine.put(shorthand, WRITER)
    assert _codes(errors) == [ErrorCode.DANGLING_REFERENCE.value]
    assert await _get(child_engine, "shorthand") is None


async def test_parent_refs_restrict_delete_allow_child_delete_and_restore() -> None:
    engine = _engine()
    parent = _entity("parent", title="Parent")
    child = _entity("child", parents=("parent",), title="Child")
    await _put(engine, parent)
    await _put(engine, child)

    # core.parent is hard + restrict: deleting parent is blocked.
    errors = await engine.delete(EntityId("parent"), WRITER)
    assert _codes(errors) == [ErrorCode.REFERENCE_IN_USE.value]
    assert await _get(engine, "parent") is not None
    assert await _get(engine, "child") is not None

    # Deleting child (outgoing parent refs) is allowed; restore preserves core.parent.
    assert await engine.delete(EntityId("child"), WRITER) == []
    assert await _get(engine, "child") is None
    restored = await engine.restore(EntityId("child"), WRITER)
    assert isinstance(restored, Entity)
    assert restored.facets["core.parent"] == (ReferenceValue(target=EntityId("parent")),)
    assert await _get(engine, "parent") is not None

    # Restored child again blocks parent deletion until child is deleted.
    errors = await engine.delete(EntityId("parent"), WRITER)
    assert _codes(errors) == [ErrorCode.REFERENCE_IN_USE.value]
    assert await engine.delete(EntityId("child"), WRITER) == []
    assert await engine.delete(EntityId("parent"), WRITER) == []
    assert await _get(engine, "parent") is None


async def test_parent_refs_do_not_break_cascade_delete_and_restore() -> None:
    registry = ArchiveTypeRegistry([], builtins=[_manifest(cascade_axis=True)])
    engine = _engine(registry=registry)
    root = _entity("root", title="Root")
    target = _entity("target", title="Target")
    child = _entity(
        "child",
        parents=("root",),
        refs={"cascade_ref": ("target",)},
        title="Child",
    )
    await _put(engine, root)
    await _put(engine, target)
    await _put(engine, child)

    assert await engine.delete(EntityId("target"), WRITER) == []
    assert await _get(engine, "target") is None
    assert await _get(engine, "child") is None
    assert await _get(engine, "root") is not None
    restored = await engine.restore(EntityId("child"), WRITER)
    assert isinstance(restored, Entity)
    assert restored.facets["core.parent"] == (ReferenceValue(target=EntityId("root")),)
    assert "hellen.test.cascade_ref" in restored.facets
    assert await _get(engine, "root") is not None


async def test_parent_traversal_limits_and_arguments() -> None:
    chain_engine = _engine(parent_max_depth=1)
    r = _entity("r")
    n1 = _entity("n1", parents=("r",))
    n2 = _entity("n2", parents=("n1",))
    n3 = _entity("n3", parents=("n2",))
    await _put(chain_engine, r)
    await _put(chain_engine, n1)
    # Adding n2 with depth=1 limit traverses n1 -> r (depth 2), rejected.
    errors = await chain_engine.put(n2, WRITER)
    assert _codes(errors) == [PARENT_CYCLE_ERROR_CODE.value]
    assert "max depth" in errors[0].detail
    assert await _get(chain_engine, "n2") is None
    del n3

    nodes_engine = _engine(max_parent_nodes=1)
    nodes_root = _entity("root")
    nodes_a = _entity("a", parents=("root",))
    await _put(nodes_engine, nodes_root)
    await _put(nodes_engine, nodes_a)
    nodes_b = _entity("b", parents=("a",))
    errors = await nodes_engine.put(nodes_b, WRITER)
    assert _codes(errors) == [PARENT_CYCLE_ERROR_CODE.value]
    assert "max nodes" in errors[0].detail
    assert await _get(nodes_engine, "b") is None

    engine = _engine()
    assert engine.parent_max_nodes == 256
    assert engine.parent_max_depth == 32
    custom = _engine(parent_max_nodes=5, parent_max_depth=3)
    assert custom.parent_max_nodes == 5
    assert custom.parent_max_depth == 3
    assert custom.max_parent_nodes == 5
    assert custom.max_parent_depth == 3
    with pytest.raises(ValueError):
        _engine(parent_max_nodes=0)
    with pytest.raises(ValueError):
        _engine(parent_max_nodes=2, max_parent_nodes=3)


async def test_core_parent_is_allowed_outside_type_namespace_without_manifest_axis() -> None:
    manifest = ArchiveTypeManifest(
        namespace="hellen",
        type_id="bare",
        first_party=True,
        object_kinds=("item",),
        kind_policies=(
            KindPolicy(
                kind=Kind("item"),
                mutation=MutationMode.MUTABLE,
                delete=DeleteMode.TOMBSTONE,
            ),
        ),
    )
    registry = ArchiveTypeRegistry([], builtins=[manifest])
    storage = StorageAdapter(StorageResolver().make_memory_storage())
    engine = ArchiveEngine(registry, storage, clock=lambda: NOW)
    entity = Entity(
        id=EntityId("bare-1"),
        kind=Kind("hellen.bare.item"),
        provenance=PROVENANCE,
        facets={"core.parent": (ReferenceValue(target=EntityId("bare-root")),)},
    )
    await _put(
        engine,
        Entity(
            id=EntityId("bare-root"),
            kind=Kind("hellen.bare.item"),
            provenance=PROVENANCE,
        ),
    )
    await _put(engine, entity)
    assert await _get(engine, "bare-1") is not None

    # Regular unknown axes still fail validation.
    bad = Entity(
        id=EntityId("bad-axis"),
        kind=Kind("hellen.bare.item"),
        provenance=PROVENANCE,
        facets={"other.axis": (TextValue(value="x"),)},
    )
    with pytest.raises(ArchiveValidationError):
        await engine.put(bad, WRITER)


async def test_core_parent_legacy_same_schema_evolves_additively_to_any() -> None:
    old_core = replace(CORE_PARENT_AXIS, ref_archive_scope=RefArchiveScope.SAME)
    old_policy = KindPolicy(
        kind=Kind("hellen.test.item"),
        mutation=MutationMode.MUTABLE,
        delete=DeleteMode.TOMBSTONE,
    )
    old_schema = StorageSchema(
        version=4,
        axes=(old_core, AxisDefinition(name="hellen.test.title", kind=AxisKind.TEXT)),
        kind_policies=(old_policy,),
    )
    raw = StorageResolver().make_memory_storage(old_schema)
    storage = StorageAdapter(raw)
    root = _entity("root")
    child = _entity("child", parents=("root",))
    assert await storage.put(root) == []
    assert await storage.put(child) == []
    engine = ArchiveEngine(
        ArchiveTypeRegistry([], builtins=[_manifest()]),
        storage,
        clock=lambda: NOW,
    )
    changed = await engine.sync_manifests()
    assert changed == ["core.parent"]
    schema = await storage.get_schema()
    assert schema.version == 5
    assert schema.axis("core.parent") == CORE_PARENT_AXIS
    assert schema.axis("core.parent").ref_archive_scope is RefArchiveScope.ANY  # type: ignore[union-attr]
    # Existing same-archive data remains valid/readable under widened ANY axis.
    loaded = await _get(engine, "child")
    assert loaded is not None
    assert loaded.facets["core.parent"] == (ReferenceValue(target=EntityId("root")),)
    assert await engine.sync_manifests(force=True) == []

    # Any other difference (not SAME -> ANY scope) is a conflict, fail-closed.
    for bad_core in (
        replace(CORE_PARENT_AXIS, ref_archive_scope=RefArchiveScope.SAME, target=ITEM_KIND),
        replace(CORE_PARENT_AXIS, ref_archive_scope=RefArchiveScope.SAME, multi=False),
        replace(
            CORE_PARENT_AXIS,
            ref_archive_scope=RefArchiveScope.SAME,
            on_delete=OnDelete.CASCADE,
        ),
        replace(CORE_PARENT_AXIS, ref_archive_scope=RefArchiveScope.SAME, required=True),
    ):
        bad_schema = StorageSchema(version=2, axes=(bad_core,))
        bad_engine = _engine(
            storage=StorageAdapter(StorageResolver().make_memory_storage(bad_schema))
        )
        with pytest.raises(ArchiveValidationError, match="conflicts with existing storage schema"):
            await bad_engine.sync_manifests()
        assert (await bad_engine.storage.get_schema()) == bad_schema


async def test_cross_archive_cycle_rejected_and_same_raw_id_not_self() -> None:
    storage = StorageAdapter(StorageResolver().make_memory_storage())
    engine_a = _engine(storage=storage, archive_id="arc-a")
    engine_b = _engine(storage=storage, archive_id="arc-b")
    parent_b = _entity("parent", archive_id="arc-b", title="Parent B")
    await _put(engine_b, parent_b)
    child_a = _entity(
        "child",
        archive_id="arc-a",
        parents=("parent",),
        parents_archives=("arc-b",),
        title="Child A",
    )
    await _put(engine_a, child_a)

    # Adding a back-edge parent -> child across archives closes a cycle.
    cycle_parent = _entity(
        "parent",
        archive_id="arc-b",
        parents=("child",),
        parents_archives=("arc-a",),
        title="Parent B",
    )
    before_parent = await _get(engine_b, "parent")
    before_child = await _get(engine_a, "child")
    errors = await engine_b.put(cycle_parent, WRITER)
    assert _codes(errors) == [PARENT_CYCLE_ERROR_CODE.value]
    assert errors[0].axis == "core.parent"
    assert errors[0].entity_id == EntityId("parent")
    assert "arc-a/child" in errors[0].detail
    assert "arc-b/parent" in errors[0].detail
    assert await _get(engine_b, "parent") == before_parent
    assert await _get(engine_a, "child") == before_child

    # Same raw id in a different archive is not a self-parent.
    engine_c = _engine(storage=storage, archive_id="arc-c")
    root_c = _entity("same", archive_id="arc-c", title="Root C")
    await _put(engine_c, root_c)
    child_a_same = _entity(
        "same",
        archive_id="arc-a",
        parents=("same",),
        parents_archives=("arc-c",),
        title="Same raw id A",
    )
    await _put(engine_a, child_a_same)
    loaded = await _get(engine_a, "same")
    assert loaded is not None
    assert loaded.archive_id == "arc-a"
    assert loaded.facets["core.parent"] == (
        ReferenceValue(target=EntityId("same"), archive_id="arc-c"),
    )


async def test_cross_archive_parent_chain_and_limits() -> None:
    storage = StorageAdapter(StorageResolver().make_memory_storage())
    engine_c = _engine(storage=storage, archive_id="arc-c")
    engine_b = _engine(storage=storage, archive_id="arc-b")
    engine_a = _engine(storage=storage, archive_id="arc-a")
    root = _entity("root", archive_id="arc-c", title="Root")
    n1 = _entity(
        "n1",
        archive_id="arc-b",
        parents=("root",),
        parents_archives=("arc-c",),
        title="N1",
    )
    n2 = _entity(
        "n2",
        archive_id="arc-a",
        parents=("n1",),
        parents_archives=("arc-b",),
        title="N2",
    )
    await _put(engine_c, root)
    await _put(engine_b, n1)
    # Valid cross-archive chain root(c) <- n1(b) <- n2(a).
    await _put(engine_a, n2)
    assert await _get(engine_a, "n2") is not None

    limited_depth = _engine(
        storage=storage,
        archive_id="arc-a",
        parent_max_depth=1,
    )
    n2_depth = _entity(
        "n2-depth",
        archive_id="arc-a",
        parents=("n1",),
        parents_archives=("arc-b",),
        title="N2 depth",
    )
    errors = await limited_depth.put(n2_depth, WRITER)
    assert _codes(errors) == [PARENT_CYCLE_ERROR_CODE.value]
    assert "max depth" in errors[0].detail
    assert await _get(limited_depth, "n2-depth") is None

    limited_nodes = _engine(
        storage=storage,
        archive_id="arc-a",
        max_parent_nodes=1,
    )
    n2_nodes = _entity(
        "n2-nodes",
        archive_id="arc-a",
        parents=("n1",),
        parents_archives=("arc-b",),
        title="N2 nodes",
    )
    errors = await limited_nodes.put(n2_nodes, WRITER)
    assert _codes(errors) == [PARENT_CYCLE_CODE.value]
    assert "max nodes" in errors[0].detail
    assert await _get(limited_nodes, "n2-nodes") is None


async def test_cross_archive_parent_refs_delete_and_restore() -> None:
    storage = StorageAdapter(StorageResolver().make_memory_storage())
    engine_a = _engine(storage=storage, archive_id="arc-a")
    engine_b = _engine(storage=storage, archive_id="arc-b")
    parent_b = _entity("parent", archive_id="arc-b", title="Parent")
    child_a = _entity(
        "child",
        archive_id="arc-a",
        parents=("parent",),
        parents_archives=("arc-b",),
        title="Child",
    )
    await _put(engine_b, parent_b)
    await _put(engine_a, child_a)

    # Cross-archive core.parent is restrict/fail-safe: deleting parent blocked.
    errors = await engine_b.delete(EntityId("parent"), WRITER)
    assert _codes(errors) == [ErrorCode.REFERENCE_IN_USE.value]
    assert "arc-a/child" in errors[0].detail
    assert await _get(engine_b, "parent") is not None
    assert await _get(engine_a, "child") is not None

    # Deleting child (outgoing parent ref) succeeds; restore preserves cross parent.
    assert await engine_a.delete(EntityId("child"), WRITER) == []
    assert await _get(engine_a, "child") is None
    restored = await engine_a.restore(EntityId("child"), WRITER)
    assert isinstance(restored, Entity)
    assert restored.facets["core.parent"] == (
        ReferenceValue(target=EntityId("parent"), archive_id="arc-b"),
    )
    errors = await engine_b.delete(EntityId("parent"), WRITER)
    assert _codes(errors) == [ErrorCode.REFERENCE_IN_USE.value]
    assert await engine_a.delete(EntityId("child"), WRITER) == []
    assert await engine_b.delete(EntityId("parent"), WRITER) == []
    assert await _get(engine_b, "parent") is None
