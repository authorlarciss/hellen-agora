"""tau/beta: ArchiveEngine.delete enforces reference on_delete policies."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import pytest
from hellen_axis.psi.contracts.alpha import (
    Actor,
    AxisDefinition,
    AxisKind,
    DeleteMode,
    Entity,
    EntityId,
    ErrorCode,
    FacetValue,
    Kind,
    KindPolicy,
    MutationMode,
    OnDelete,
    Provenance,
    RefClass,
    ReferenceValue,
)
from hellen_storage.psi.contracts.delta import StorageResolver

from hellen_agora.delta.public.axis_storage import StorageAdapter
from hellen_agora.psi.contracts.alpha import (
    ArchiveActor,
    ArchiveScope,
    ArchiveTypeManifest,
    CommandContext,
)
from hellen_agora.psi.contracts.beta import ArchiveEngine, ArchiveTypeRegistry

NOW = datetime(2026, 2, 1, tzinfo=UTC)
PROVENANCE = Provenance(actor=Actor.USER, source="test", at=NOW)
WRITER = CommandContext(
    actor=ArchiveActor.USER,
    scopes=frozenset({ArchiveScope.WRITE, ArchiveScope.APPEND, ArchiveScope.DELETE}),
)
ITEM_KIND = Kind("hellen.test.item")
FORBID_KIND = Kind("hellen.test.forbid")
IMMUTABLE_KIND = Kind("hellen.test.immutable")
APPEND_KIND = Kind("hellen.test.append")

MANIFEST = ArchiveTypeManifest(
    namespace="hellen",
    type_id="test",
    first_party=True,
    object_kinds=("item", "forbid", "immutable", "append"),
    axes=(
        AxisDefinition(
            name="ref_restrict",
            kind=AxisKind.REFERENCE,
            target=ITEM_KIND,
            on_delete=OnDelete.RESTRICT,
        ),
        AxisDefinition(
            name="ref_retain",
            kind=AxisKind.REFERENCE,
            target=ITEM_KIND,
            on_delete=OnDelete.RETAIN,
        ),
        AxisDefinition(
            name="ref_null",
            kind=AxisKind.REFERENCE,
            target=ITEM_KIND,
            on_delete=OnDelete.SET_NULL,
        ),
        AxisDefinition(
            name="ref_null_multi",
            kind=AxisKind.REFERENCE,
            target=ITEM_KIND,
            multi=True,
            on_delete=OnDelete.SET_NULL,
        ),
        AxisDefinition(
            name="ref_required",
            kind=AxisKind.REFERENCE,
            target=ITEM_KIND,
            required=True,
            on_delete=OnDelete.SET_NULL,
        ),
        AxisDefinition(
            name="ref_cascade",
            kind=AxisKind.REFERENCE,
            target=ITEM_KIND,
            multi=True,
            on_delete=OnDelete.CASCADE,
        ),
        AxisDefinition(
            name="ref_soft_retain",
            kind=AxisKind.REFERENCE,
            target=ITEM_KIND,
            ref_class=RefClass.SOFT,
            on_delete=OnDelete.RETAIN,
        ),
        AxisDefinition(
            name="ref_soft_restrict",
            kind=AxisKind.REFERENCE,
            target=ITEM_KIND,
            ref_class=RefClass.SOFT,
            on_delete=OnDelete.RESTRICT,
        ),
    ),
    kind_policies=(
        KindPolicy(kind=Kind("item"), mutation=MutationMode.MUTABLE, delete=DeleteMode.TOMBSTONE),
        KindPolicy(
            kind=Kind("forbid"),
            mutation=MutationMode.MUTABLE,
            delete=DeleteMode.FORBID,
        ),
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


def _engine(
    *,
    cascade_max_nodes: int | None = None,
    cascade_max_depth: int | None = None,
    max_cascade_nodes: int | None = None,
    max_cascade_depth: int | None = None,
) -> ArchiveEngine:
    registry = ArchiveTypeRegistry([], builtins=[MANIFEST])
    storage = StorageAdapter(StorageResolver().make_memory_storage())
    return ArchiveEngine(
        registry,
        storage,
        clock=lambda: NOW,
        cascade_max_nodes=cascade_max_nodes,
        cascade_max_depth=cascade_max_depth,
        max_cascade_nodes=max_cascade_nodes,
        max_cascade_depth=max_cascade_depth,
    )


def _entity(
    entity_id: str,
    *,
    kind: Kind = ITEM_KIND,
    refs: dict[str, tuple[str, ...]] | None = None,
) -> Entity:
    facets: dict[str, tuple[FacetValue, ...]] = {}
    for axis, targets in (refs or {}).items():
        if targets:
            facets[f"hellen.test.{axis}"] = tuple(
                ReferenceValue(target=EntityId(target)) for target in targets
            )
    return Entity(
        id=EntityId(entity_id),
        kind=kind,
        provenance=PROVENANCE,
        facets=facets,
    )


async def _put(engine: ArchiveEngine, *entities: Entity) -> None:
    for entity in entities:
        assert await engine.put(entity, WRITER) == []


async def _live_ids(engine: ArchiveEngine) -> list[str]:
    return sorted(str(entity.id) for entity in await engine.list())


async def _all_ids(engine: ArchiveEngine) -> list[str]:
    return sorted(str(entity.id) for entity in await engine.list(include_deleted=True))


def _codes(errors: Sequence[Any]) -> list[str]:
    return [str(error.code) for error in errors]


async def test_restrict_blocks_delete_and_changes_nothing() -> None:
    engine = _engine()
    target = _entity("target")
    source = _entity("source", refs={"ref_restrict": ("target",)})
    await _put(engine, target, source)
    before_target = await engine.get(EntityId("target"))
    before_source = await engine.get(EntityId("source"))

    errors = await engine.delete(EntityId("target"), WRITER)
    assert _codes(errors) == [ErrorCode.REFERENCE_IN_USE.value]
    assert await engine.get(EntityId("target")) == before_target
    assert await engine.get(EntityId("source")) == before_source
    assert await _live_ids(engine) == ["source", "target"]
    assert await engine.list(include_deleted=True) == await engine.list()


async def test_restrict_has_priority_over_retain_and_set_null() -> None:
    engine = _engine()
    target = _entity("target")
    source = _entity(
        "source",
        refs={
            "ref_retain": ("target",),
            "ref_null": ("target",),
            "ref_restrict": ("target",),
        },
    )
    await _put(engine, target, source)
    before_source = await engine.get(EntityId("source"))

    errors = await engine.delete(EntityId("target"), WRITER)
    assert _codes(errors) == [ErrorCode.REFERENCE_IN_USE.value]
    assert await engine.get(EntityId("target")) is not None
    assert await engine.get(EntityId("source")) == before_source
    assert "hellen.test.ref_null" in before_source.facets  # type: ignore[union-attr]


async def test_deleted_restrict_source_is_not_visible_and_does_not_block() -> None:
    engine = _engine()
    target = _entity("target")
    source = _entity("source", refs={"ref_restrict": ("target",)})
    await _put(engine, target, source)

    assert await engine.delete(EntityId("source"), WRITER) == []
    assert await engine.get(EntityId("source")) is None
    assert await engine.delete(EntityId("target"), WRITER) == []
    assert await engine.get(EntityId("target")) is None
    tombstones = await engine.list(include_deleted=True)
    assert sorted(str(entity.id) for entity in tombstones) == ["source", "target"]
    assert all(entity.deleted_at == NOW for entity in tombstones)


async def test_retain_tombstones_target_and_keeps_source_link() -> None:
    engine = _engine()
    target = _entity("target")
    source = _entity("source", refs={"ref_retain": ("target",)})
    await _put(engine, target, source)
    before_source = await engine.get(EntityId("source"))

    assert await engine.delete(EntityId("target"), WRITER) == []
    assert await engine.get(EntityId("target")) is None
    assert await engine.get(EntityId("source")) == before_source
    assert "hellen.test.ref_retain" in before_source.facets  # type: ignore[union-attr]
    target_tombstone = next(
        entity
        for entity in await engine.list(include_deleted=True)
        if entity.id == EntityId("target")
    )
    assert target_tombstone.deleted_at == NOW
    links = await engine.references_to(EntityId("target"), include_deleted=True)
    assert [str(link.entity_id) for link in links] == ["source"]


async def test_set_null_removes_facet_and_tombstones_target() -> None:
    engine = _engine()
    target = _entity("target")
    other = _entity("other")
    source = _entity("source", refs={"ref_null": ("target",)})
    multi = _entity(
        "multi",
        refs={"ref_null_multi": ("target", "other")},
    )
    await _put(engine, target, other, source, multi)
    before_multi = await engine.get(EntityId("multi"))
    before_target_rev = (await engine.get(EntityId("target"))).rev  # type: ignore[union-attr]

    assert await engine.delete(EntityId("target"), WRITER) == []
    assert await engine.get(EntityId("target")) is None
    updated_source = await engine.get(EntityId("source"))
    assert updated_source is not None
    assert "hellen.test.ref_null" not in updated_source.facets
    updated_multi = await engine.get(EntityId("multi"))
    assert updated_multi is not None
    assert before_multi is not None
    values = updated_multi.facets["hellen.test.ref_null_multi"]
    assert len(values) == 1
    assert isinstance(values[0], ReferenceValue)
    assert values[0].target == EntityId("other")
    assert updated_multi.rev == before_multi.rev + 1
    assert await engine.get(EntityId("other")) is not None
    target_tombstone = next(
        entity
        for entity in await engine.list(include_deleted=True)
        if entity.id == EntityId("target")
    )
    assert target_tombstone.deleted_at == NOW
    assert target_tombstone.rev == before_target_rev + 1


async def test_set_null_retain_combination_updates_only_set_null_source() -> None:
    engine = _engine()
    target = _entity("target")
    null_source = _entity("null-source", refs={"ref_null": ("target",)})
    retain_source = _entity("retain-source", refs={"ref_retain": ("target",)})
    await _put(engine, target, null_source, retain_source)
    before_retain = await engine.get(EntityId("retain-source"))

    assert await engine.delete(EntityId("target"), WRITER) == []
    updated_null = await engine.get(EntityId("null-source"))
    assert updated_null is not None
    assert "hellen.test.ref_null" not in updated_null.facets
    assert await engine.get(EntityId("retain-source")) == before_retain
    assert await engine.get(EntityId("target")) is None


async def test_set_null_required_axis_is_rejected_without_changes() -> None:
    engine = _engine()
    target = _entity("target")
    good = _entity("good", refs={"ref_null": ("target",)})
    required = _entity("required", refs={"ref_required": ("target",)})
    await _put(engine, target, good, required)
    before_good = await engine.get(EntityId("good"))
    before_required = await engine.get(EntityId("required"))

    errors = await engine.delete(EntityId("target"), WRITER)
    assert _codes(errors) == [ErrorCode.REFERENCE_IN_USE.value]
    assert errors[0].axis == "hellen.test.ref_required"
    assert errors[0].entity_id == EntityId("required")
    assert await engine.get(EntityId("target")) is not None
    assert await engine.get(EntityId("good")) == before_good
    assert await engine.get(EntityId("required")) == before_required
    assert await _live_ids(engine) == ["good", "required", "target"]


async def test_set_null_immutable_and_append_only_sources_rejected_without_changes() -> None:
    for kind, code in (
        (IMMUTABLE_KIND, ErrorCode.IMMUTABLE_OBJECT),
        (APPEND_KIND, ErrorCode.APPEND_ONLY_OBJECT),
    ):
        engine = _engine()
        target = _entity("target")
        good = _entity("good", refs={"ref_null": ("target",)})
        immutable = _entity(
            "immutable",
            kind=kind,
            refs={"ref_null": ("target",)},
        )
        await _put(engine, target, good, immutable)
        before_good = await engine.get(EntityId("good"))
        before_immutable = await engine.get(EntityId("immutable"))

        errors = await engine.delete(EntityId("target"), WRITER)
        assert _codes(errors) == [code.value]
        assert await engine.get(EntityId("target")) is not None
        assert await engine.get(EntityId("good")) == before_good
        assert await engine.get(EntityId("immutable")) == before_immutable


async def test_cascade_tombstones_all_sources_and_target_last() -> None:
    engine = _engine()
    target = _entity("target")
    child = _entity("child", refs={"ref_cascade": ("target",)})
    grandchild = _entity("grandchild", refs={"ref_cascade": ("child",)})
    sibling = _entity("sibling", refs={"ref_cascade": ("target",)})
    await _put(engine, target, child, grandchild, sibling)

    assert await engine.delete(EntityId("target"), WRITER) == []
    assert await _live_ids(engine) == []
    tombstones = await engine.list(include_deleted=True)
    assert sorted(str(entity.id) for entity in tombstones) == [
        "child",
        "grandchild",
        "sibling",
        "target",
    ]
    assert all(entity.deleted_at == NOW for entity in tombstones)
    # Source tombstones keep their outgoing references for restore/audit.
    child_tombstone = next(entity for entity in tombstones if entity.id == EntityId("child"))
    assert "hellen.test.ref_cascade" in child_tombstone.facets


async def test_cascade_cycle_is_cycle_safe() -> None:
    engine = _engine()
    target = _entity("target")
    a = _entity("a", refs={"ref_cascade": ("target",)})
    b = _entity("b", refs={"ref_cascade": ("a",)})
    await _put(engine, target, a, b)
    # Add the back-edge a -> b after both endpoints exist (hard refs need live target).
    updated_a = _entity("a", refs={"ref_cascade": ("target", "b")})
    assert await engine.put(updated_a, WRITER) == []

    assert await engine.delete(EntityId("target"), WRITER) == []
    tombstones = await engine.list(include_deleted=True)
    assert sorted(str(entity.id) for entity in tombstones) == ["a", "b", "target"]
    assert all(entity.deleted_at == NOW for entity in tombstones)


async def test_cascade_respects_delete_forbid_preflight() -> None:
    engine = _engine()
    target = _entity("target")
    forbidden = _entity(
        "forbidden",
        kind=FORBID_KIND,
        refs={"ref_cascade": ("target",)},
    )
    await _put(engine, target, forbidden)
    before_forbidden = await engine.get(EntityId("forbidden"))

    errors = await engine.delete(EntityId("target"), WRITER)
    assert _codes(errors) == [ErrorCode.DELETE_FORBIDDEN.value]
    assert errors[0].entity_id == EntityId("forbidden")
    assert await engine.get(EntityId("target")) is not None
    assert await engine.get(EntityId("forbidden")) == before_forbidden
    assert await _all_ids(engine) == ["forbidden", "target"]
    assert all(entity.deleted_at is None for entity in await engine.list())


async def test_cascade_restrict_in_chain_wins_and_nothing_changes() -> None:
    engine = _engine()
    target = _entity("target")
    child = _entity("child", refs={"ref_cascade": ("target",)})
    blocker = _entity("blocker", refs={"ref_restrict": ("child",)})
    await _put(engine, target, child, blocker)
    before_child = await engine.get(EntityId("child"))
    before_blocker = await engine.get(EntityId("blocker"))

    errors = await engine.delete(EntityId("target"), WRITER)
    assert _codes(errors) == [ErrorCode.REFERENCE_IN_USE.value]
    assert errors[0].entity_id == EntityId("child")
    assert await engine.get(EntityId("target")) is not None
    assert await engine.get(EntityId("child")) == before_child
    assert await engine.get(EntityId("blocker")) == before_blocker
    assert await _all_ids(engine) == ["blocker", "child", "target"]
    assert all(entity.deleted_at is None for entity in await engine.list())


async def test_cascade_limits_max_nodes_and_depth_preflight() -> None:
    engine = _engine(cascade_max_depth=2)
    target = _entity("target")
    n1 = _entity("n1", refs={"ref_cascade": ("target",)})
    n2 = _entity("n2", refs={"ref_cascade": ("n1",)})
    n3 = _entity("n3", refs={"ref_cascade": ("n2",)})
    await _put(engine, target, n1, n2, n3)

    errors = await engine.delete(EntityId("target"), WRITER)
    assert _codes(errors) == [ErrorCode.CONFLICT.value]
    assert all(entity.deleted_at is None for entity in await engine.list())
    assert await _live_ids(engine) == ["n1", "n2", "n3", "target"]

    nodes_engine = _engine(max_cascade_nodes=2)
    target2 = _entity("target2")
    n1b = _entity("n1b", refs={"ref_cascade": ("target2",)})
    n2b = _entity("n2b", refs={"ref_cascade": ("n1b",)})
    await _put(nodes_engine, target2, n1b, n2b)
    errors = await nodes_engine.delete(EntityId("target2"), WRITER)
    assert _codes(errors) == [ErrorCode.CONFLICT.value]
    assert await _live_ids(nodes_engine) == ["n1b", "n2b", "target2"]


async def test_cascade_restrict_priority_over_cascade_link() -> None:
    engine = _engine()
    target = _entity("target")
    cascade_source = _entity("cascade-source", refs={"ref_cascade": ("target",)})
    restrict_source = _entity("restrict-source", refs={"ref_restrict": ("target",)})
    await _put(engine, target, cascade_source, restrict_source)

    errors = await engine.delete(EntityId("target"), WRITER)
    assert _codes(errors) == [ErrorCode.REFERENCE_IN_USE.value]
    assert await _live_ids(engine) == ["cascade-source", "restrict-source", "target"]
    assert all(entity.deleted_at is None for entity in await engine.list())


async def test_soft_references_follow_axis_policy() -> None:
    engine = _engine()
    target = _entity("target")
    retain = _entity("retain", refs={"ref_soft_retain": ("target",)})
    await _put(engine, target, retain)
    before_retain = await engine.get(EntityId("retain"))
    assert await engine.delete(EntityId("target"), WRITER) == []
    assert await engine.get(EntityId("retain")) == before_retain
    assert await engine.get(EntityId("target")) is None

    engine2 = _engine()
    target2 = _entity("target2")
    restrict = _entity("restrict", refs={"ref_soft_restrict": ("target2",)})
    await _put(engine2, target2, restrict)
    errors = await engine2.delete(EntityId("target2"), WRITER)
    assert _codes(errors) == [ErrorCode.REFERENCE_IN_USE.value]
    assert await engine2.get(EntityId("target2")) is not None
    assert await engine2.get(EntityId("restrict")) is not None


def test_cascade_limit_arguments_validation() -> None:
    engine = _engine()
    assert engine.cascade_max_nodes == 256
    assert engine.cascade_max_depth == 32
    custom = _engine(cascade_max_nodes=5, cascade_max_depth=3)
    assert custom.cascade_max_nodes == 5
    assert custom.cascade_max_depth == 3
    with pytest.raises(ValueError):
        _engine(cascade_max_nodes=0)
    with pytest.raises(ValueError):
        _engine(max_cascade_depth=False)
    with pytest.raises(ValueError):
        _engine(cascade_max_nodes=2, max_cascade_nodes=3)
