"""tau/beta: cross-archive incoming references in ArchiveEngine.delete."""

from __future__ import annotations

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
    Provenance,
    RefArchiveScope,
    ReferenceValue,
)
from hellen_axis.psi.contracts.alpha import (
    OnDelete as AxisOnDelete,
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

NOW = datetime(2026, 2, 2, tzinfo=UTC)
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

MANIFEST = ArchiveTypeManifest(
    namespace="hellen",
    type_id="test",
    first_party=True,
    object_kinds=("item",),
    axes=(
        AxisDefinition(
            name="cross_retain",
            kind=AxisKind.REFERENCE,
            target=ITEM_KIND,
            ref_archive_scope=RefArchiveScope.ANY,
            on_delete=AxisOnDelete.RETAIN,
        ),
        AxisDefinition(
            name="cross_restrict",
            kind=AxisKind.REFERENCE,
            target=ITEM_KIND,
            ref_archive_scope=RefArchiveScope.ANY,
            on_delete=AxisOnDelete.RESTRICT,
        ),
        AxisDefinition(
            name="cross_null",
            kind=AxisKind.REFERENCE,
            target=ITEM_KIND,
            ref_archive_scope=RefArchiveScope.ANY,
            on_delete=AxisOnDelete.SET_NULL,
        ),
        AxisDefinition(
            name="cross_cascade",
            kind=AxisKind.REFERENCE,
            target=ITEM_KIND,
            ref_archive_scope=RefArchiveScope.ANY,
            on_delete=AxisOnDelete.CASCADE,
        ),
        AxisDefinition(
            name="same_null",
            kind=AxisKind.REFERENCE,
            target=ITEM_KIND,
            ref_archive_scope=RefArchiveScope.ANY,
            on_delete=AxisOnDelete.SET_NULL,
        ),
        AxisDefinition(
            name="same_cascade",
            kind=AxisKind.REFERENCE,
            target=ITEM_KIND,
            ref_archive_scope=RefArchiveScope.ANY,
            on_delete=AxisOnDelete.CASCADE,
        ),
    ),
    kind_policies=(
        KindPolicy(kind=Kind("item"), mutation=MutationMode.MUTABLE, delete=DeleteMode.TOMBSTONE),
    ),
)


def _storage() -> StorageAdapter:
    return StorageAdapter(StorageResolver().make_memory_storage())


def _engine(archive_id: str, storage: StorageAdapter) -> ArchiveEngine:
    return ArchiveEngine(
        ArchiveTypeRegistry([], builtins=[MANIFEST]),
        storage,
        clock=lambda: NOW,
        archive_id=archive_id,
    )


def _entity(
    entity_id: str,
    *,
    archive_id: str,
    refs: dict[str, tuple[tuple[str, str | None], ...]] | None = None,
) -> Entity:
    facets: dict[str, tuple[FacetValue, ...]] = {}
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


def _codes(errors: list[DomainError]) -> list[str]:
    return [error.code.value for error in errors]


async def _put(engine: ArchiveEngine, entity: Entity) -> None:
    assert await engine.put(entity, WRITER) == []


async def _live(engine: ArchiveEngine, entity_id: str) -> Entity | None:
    return await engine.get(EntityId(entity_id))


async def test_cross_archive_retain_allows_deletion_and_keeps_link() -> None:
    storage = _storage()
    target_engine = _engine("arc-a", storage)
    source_engine = _engine("arc-b", storage)
    target = _entity("target", archive_id="arc-a")
    source = _entity(
        "source",
        archive_id="arc-b",
        refs={"cross_retain": (("target", "arc-a"),)},
    )
    await _put(target_engine, target)
    await _put(source_engine, source)
    before_source = await _live(source_engine, "source")

    assert await target_engine.delete(EntityId("target"), WRITER) == []
    assert await _live(target_engine, "target") is None
    assert await _live(source_engine, "source") == before_source
    # Cross-archive link remains observable after target tombstone.
    links = await storage.references_to(EntityId("target"), archive_id="arc-a")
    assert len(links) == 1
    assert links[0].archive_id == "arc-b"
    assert links[0].axis == "hellen.test.cross_retain"


@pytest.mark.parametrize(
    "axis",
    [
        "cross_restrict",
        "cross_null",
        "cross_cascade",
    ],
)
async def test_cross_archive_non_retain_policies_fail_safe(axis: str) -> None:
    storage = _storage()
    target_engine = _engine("arc-a", storage)
    source_engine = _engine("arc-b", storage)
    target = _entity("target", archive_id="arc-a")
    source = _entity(
        "source",
        archive_id="arc-b",
        refs={axis: (("target", "arc-a"),)},
    )
    await _put(target_engine, target)
    await _put(source_engine, source)
    before_target = await _live(target_engine, "target")
    before_source = await _live(source_engine, "source")

    errors = await target_engine.delete(EntityId("target"), WRITER)
    assert _codes(errors) == [ErrorCode.REFERENCE_IN_USE.value]
    assert "cross_archive=" in errors[0].detail
    assert "arc-b/source@hellen.test." + axis in errors[0].detail
    assert await _live(target_engine, "target") == before_target
    assert await _live(source_engine, "source") == before_source
    await target_engine.sync_manifests()
    # No tombstones were written on either side.
    assert await target_engine.list(include_deleted=True) == (before_target,)
    assert await source_engine.list(include_deleted=True) == (before_source,)


async def test_cross_archive_same_raw_id_not_skipped_as_self_reference() -> None:
    storage = _storage()
    target_engine = _engine("arc-a", storage)
    source_engine = _engine("arc-b", storage)
    target = _entity("same", archive_id="arc-a")
    cross_restrict = _entity(
        "same",
        archive_id="arc-b",
        refs={"cross_restrict": (("same", "arc-a"),)},
    )
    await _put(target_engine, target)
    await _put(source_engine, cross_restrict)
    before_target = await _live(target_engine, "same")
    before_source = await _live(source_engine, "same")

    errors = await target_engine.delete(EntityId("same"), WRITER)
    assert _codes(errors) == [ErrorCode.REFERENCE_IN_USE.value]
    assert "arc-b/same@hellen.test.cross_restrict" in errors[0].detail
    assert await _live(target_engine, "same") == before_target
    assert await _live(source_engine, "same") == before_source

    retain_storage = _storage()
    retain_target_engine = _engine("arc-a", retain_storage)
    retain_source_engine = _engine("arc-b", retain_storage)
    retain_target = _entity("same", archive_id="arc-a")
    retain_source = _entity(
        "same",
        archive_id="arc-b",
        refs={"cross_retain": (("same", "arc-a"),)},
    )
    await _put(retain_target_engine, retain_target)
    await _put(retain_source_engine, retain_source)
    assert await retain_target_engine.delete(EntityId("same"), WRITER) == []
    assert await _live(retain_target_engine, "same") is None
    loaded_retain_source = await _live(retain_source_engine, "same")
    assert loaded_retain_source is not None
    assert loaded_retain_source.archive_id == "arc-b"
    assert loaded_retain_source.facets == retain_source.facets


async def test_mixed_same_and_cross_retain_set_null_allows_deletion() -> None:
    storage = _storage()
    target_engine = _engine("arc-a", storage)
    source_engine = _engine("arc-b", storage)
    target = _entity("target", archive_id="arc-a")
    same_source = _entity(
        "same-source",
        archive_id="arc-a",
        refs={"same_null": (("target", None),)},
    )
    cross_source = _entity(
        "cross-source",
        archive_id="arc-b",
        refs={"cross_retain": (("target", "arc-a"),)},
    )
    await _put(target_engine, target)
    await _put(target_engine, same_source)
    await _put(source_engine, cross_source)
    before_cross = await _live(source_engine, "cross-source")

    assert await target_engine.delete(EntityId("target"), WRITER) == []
    assert await _live(target_engine, "target") is None
    updated_same = await _live(target_engine, "same-source")
    assert updated_same is not None
    assert "hellen.test.same_null" not in updated_same.facets
    assert await _live(source_engine, "cross-source") == before_cross


@pytest.mark.parametrize("cross_axis", ["cross_restrict", "cross_null", "cross_cascade"])
async def test_mixed_same_and_cross_block_preflights_no_partial_changes(
    cross_axis: str,
) -> None:
    storage = _storage()
    target_engine = _engine("arc-a", storage)
    source_engine = _engine("arc-b", storage)
    target = _entity("target", archive_id="arc-a")
    same_source = _entity(
        "same-source",
        archive_id="arc-a",
        refs={"same_null": (("target", None),)},
    )
    cross_source = _entity(
        "cross-source",
        archive_id="arc-b",
        refs={cross_axis: (("target", "arc-a"),)},
    )
    await _put(target_engine, target)
    await _put(target_engine, same_source)
    await _put(source_engine, cross_source)
    before_target = await _live(target_engine, "target")
    before_same = await _live(target_engine, "same-source")
    before_cross = await _live(source_engine, "cross-source")
    assert before_target is not None
    assert before_same is not None
    assert before_cross is not None

    errors = await target_engine.delete(EntityId("target"), WRITER)
    assert _codes(errors) == [ErrorCode.REFERENCE_IN_USE.value]
    assert await _live(target_engine, "target") == before_target
    assert await _live(target_engine, "same-source") == before_same
    assert await _live(source_engine, "cross-source") == before_cross
    assert await target_engine.list() == tuple(
        sorted((before_target, before_same), key=lambda item: str(item.id))
    )
    assert await source_engine.list() == (before_cross,)


async def test_cross_archive_restrict_on_cascade_child_blocks_preflight() -> None:
    storage = _storage()
    target_engine = _engine("arc-a", storage)
    source_engine = _engine("arc-b", storage)
    target = _entity("target", archive_id="arc-a")
    child = _entity(
        "child",
        archive_id="arc-a",
        refs={"same_cascade": (("target", None),)},
    )
    cross = _entity(
        "cross",
        archive_id="arc-b",
        refs={"cross_restrict": (("child", "arc-a"),)},
    )
    await _put(target_engine, target)
    await _put(target_engine, child)
    await _put(source_engine, cross)
    before_target = await _live(target_engine, "target")
    before_child = await _live(target_engine, "child")
    before_cross = await _live(source_engine, "cross")

    errors = await target_engine.delete(EntityId("target"), WRITER)
    assert _codes(errors) == [ErrorCode.REFERENCE_IN_USE.value]
    assert "arc-b/cross@hellen.test.cross_restrict" in errors[0].detail
    assert await _live(target_engine, "target") == before_target
    assert await _live(target_engine, "child") == before_child
    assert await _live(source_engine, "cross") == before_cross
    await target_engine.sync_manifests()
    all_target = await target_engine.list(include_deleted=True)
    assert sorted(str(item.id) for item in all_target) == ["child", "target"]
    assert all(item.deleted_at is None for item in all_target)


async def test_cross_archive_deleted_source_does_not_block_retain_or_restrict() -> None:
    for axis in ("cross_retain", "cross_restrict"):
        storage = _storage()
        target_engine = _engine("arc-a", storage)
        source_engine = _engine("arc-b", storage)
        target = _entity("target", archive_id="arc-a")
        source = _entity(
            "source",
            archive_id="arc-b",
            refs={axis: (("target", "arc-a"),)},
        )
        await _put(target_engine, target)
        await _put(source_engine, source)
        assert await source_engine.delete(EntityId("source"), WRITER) == []
        assert await target_engine.delete(EntityId("target"), WRITER) == []
        assert await _live(target_engine, "target") is None
        # Deleted cross-archive source stays tombstoned; target is also tombstoned.
        source_tombstones = await source_engine.list(include_deleted=True)
        assert len(source_tombstones) == 1
        assert source_tombstones[0].deleted_at == NOW
        target_tombstones = await target_engine.list(include_deleted=True)
        assert len(target_tombstones) == 1
        assert target_tombstones[0].deleted_at == NOW
