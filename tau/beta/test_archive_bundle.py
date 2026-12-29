"""tau/beta: ArchiveBundle export/import/relocation first slice."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from hellen_axis.psi.contracts.alpha import (
    Actor,
    Artifact,
    ArtifactRef,
    AxisDefinition,
    AxisKind,
    DeleteMode,
    Entity,
    EntityId,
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
    make_artifact,
)
from hellen_storage.psi.contracts.delta import StorageResolver
from hellen_storage.psi.contracts.iota import artifact_to_data, entity_to_data, schema_to_data

from hellen_agora.delta.public.axis_storage import StorageAdapter
from hellen_agora.psi.contracts.alpha import (
    ArchiveActor,
    ArchiveScope,
    ArchiveTypeManifest,
    CommandContext,
)
from hellen_agora.psi.contracts.beta import (
    ARCHIVE_BUNDLE_FORMAT,
    ARCHIVE_BUNDLE_VERSION,
    ArchiveBundle,
    ArchiveBundleError,
    ArchiveBundleExporter,
    ArchiveBundleExportError,
    ArchiveBundleImporter,
    ArchiveBundleImportError,
    ArchiveBundleImportResult,
    ArchiveEngine,
    ArchiveTypeRegistry,
    export_archive_bundle,
    export_archive_bundle_json,
    import_archive_bundle,
)

NOW = datetime(2026, 2, 4, tzinfo=UTC)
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
        AxisDefinition(name="title", kind=AxisKind.TEXT),
        AxisDefinition(
            name="same_ref",
            kind=AxisKind.REFERENCE,
            target=ITEM_KIND,
            multi=True,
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


def _engine(
    storage: Any,
    *,
    archive_id: str = "arc-a",
) -> ArchiveEngine:
    return ArchiveEngine(
        ArchiveTypeRegistry([], builtins=[MANIFEST]),
        StorageAdapter(storage),
        clock=lambda: NOW,
        archive_id=archive_id,
    )


def _entity(
    entity_id: str,
    *,
    archive_id: str = "arc-a",
    title: str,
    facets: dict[str, tuple[FacetValue, ...]] | None = None,
    artifacts: dict[str, ArtifactRef] | None = None,
) -> Entity:
    all_facets: dict[str, tuple[FacetValue, ...]] = {
        "hellen.test.title": (TextValue(value=title),),
    }
    if facets:
        all_facets.update(facets)
    return Entity(
        id=EntityId(entity_id),
        kind=ITEM_KIND,
        provenance=PROVENANCE,
        facets=all_facets,
        artifacts=artifacts or {},
        archive_id=archive_id,
    )


async def _seed_source() -> tuple[Any, dict[str, Any]]:
    storage = StorageResolver().make_memory_storage()
    engine = _engine(storage)
    assert await engine.sync_manifests() is not None
    artifact = make_artifact(b"hello artifact bytes", "text/plain")
    assert await storage.put_artifact(artifact) == []

    root = _entity("root", title="Root")
    child = _entity(
        "child",
        title="Child",
        facets={
            "core.parent": (ReferenceValue(target=EntityId("root")),),
            "hellen.test.same_ref": (
                ReferenceValue(target=EntityId("root")),
                ReferenceValue(target=EntityId("root"), archive_id="arc-a"),
            ),
            "hellen.test.cross_ref": (
                ReferenceValue(
                    target=EntityId("external-target"),
                    archive_id="external-archive",
                ),
            ),
        },
    )
    artifact_entity = _entity(
        "with-artifact",
        title="With artifact",
        artifacts={
            "doc": ArtifactRef(
                content_hash=artifact.content_hash,
                media_type=artifact.media_type,
                size=artifact.size,
            )
        },
    )
    gone = _entity("gone", title="Gone")
    for entity in (root, child, artifact_entity, gone):
        assert await engine.put(entity, WRITER) == []
    assert await engine.delete(EntityId("gone"), WRITER) == []
    return storage, {"artifact": artifact}


async def test_export_is_json_safe_and_includes_tombstones_refs_artifacts() -> None:
    storage, seed = await _seed_source()
    bundle = await ArchiveBundle(storage).export("arc-a")
    assert bundle["format"] == ARCHIVE_BUNDLE_FORMAT
    assert bundle["version"] == ARCHIVE_BUNDLE_VERSION
    assert bundle["archive_id"] == "arc-a"
    assert set(bundle) >= {"format", "version", "archive_id", "schema", "entities", "artifacts"}
    assert len(bundle["entities"]) == 4
    assert len(bundle["artifacts"]) == 1
    # JSON-safe dict and str roundtrip.
    encoded = json.dumps(bundle, allow_nan=False)
    assert json.loads(encoded) == bundle
    as_text = await ArchiveBundle(storage).export_json("arc-a")
    assert json.loads(as_text) == bundle
    # Tombstone is present in canonical codec.
    tombstones = [item for item in bundle["entities"] if item["deleted_at"] is not None]
    assert len(tombstones) == 1
    assert tombstones[0]["id"] == "gone"
    # References and artifact metadata are in canonical entity codec.
    child = next(item for item in bundle["entities"] if item["id"] == "child")
    refs = child["facets"]["hellen.test.same_ref"]
    assert len(refs) == 2
    assert all(ref["kind"] == "reference" and ref["target"] == "root" for ref in refs)
    cross = child["facets"]["hellen.test.cross_ref"][0]
    assert cross["archive_id"] == "external-archive"
    artifact_entry = bundle["artifacts"][0]
    assert artifact_entry["content_hash"] == seed["artifact"].content_hash
    assert artifact_entry["media_type"] == "text/plain"
    assert artifact_entry["size"] == len(seed["artifact"].data)
    assert isinstance(artifact_entry["data"], str)
    # Contract aliases/functions are exported and equivalent.
    assert ArchiveBundleExporter is ArchiveBundle
    assert ArchiveBundleImporter is ArchiveBundle
    assert ArchiveBundleExportError is ArchiveBundleError
    assert ArchiveBundleImportError is ArchiveBundleError
    exported = await export_archive_bundle(storage, "arc-a")
    assert exported == bundle
    assert json.loads(await export_archive_bundle_json(storage, "arc-a")) == bundle


async def test_import_roundtrip_remaps_ids_preserves_refs_tombstones_artifacts() -> None:
    source_storage, seed = await _seed_source()
    bundle = await ArchiveBundle(source_storage).export("arc-a")
    target_storage = StorageResolver().make_memory_storage()
    importer = ArchiveBundle(target_storage)
    result = await importer.import_bundle(bundle, "arc-b")
    assert isinstance(result, ArchiveBundleImportResult)
    assert result.archive_id == "arc-b"
    assert result.source_archive_id == "arc-a"
    assert result.entity_count == 4
    assert result.tombstone_count == 1
    assert result.artifact_count == 1
    assert result.remapped_reference_count == 3
    assert result.preserved_external_reference_count == 1
    assert result["archive_id"] == "arc-b"
    assert result.to_dict()["entity_count"] == 4
    assert len(result.entities) == 4

    imported = await target_storage.list_entities(include_deleted=True, archive_id="arc-b")
    assert [str(item.id) for item in imported] == ["child", "gone", "root", "with-artifact"]
    assert all(item.archive_id == "arc-b" for item in imported)
    by_id = {str(item.id): item for item in imported}
    assert await target_storage.get(EntityId("gone"), archive_id="arc-b") is None
    assert by_id["gone"].deleted_at == NOW

    child = by_id["child"]
    assert child.facets["hellen.test.title"][0].value == "Child"  # type: ignore[union-attr]
    same_refs = child.facets["hellen.test.same_ref"]
    assert len(same_refs) == 2
    assert all(
        isinstance(ref, ReferenceValue) and ref.archive_id == "arc-b" and ref.target == "root"
        for ref in same_refs
    )
    parent_ref = child.facets["core.parent"][0]
    assert isinstance(parent_ref, ReferenceValue)
    assert parent_ref.archive_id == "arc-b"
    assert parent_ref.target == "root"
    cross_ref = child.facets["hellen.test.cross_ref"][0]
    assert isinstance(cross_ref, ReferenceValue)
    assert cross_ref.archive_id == "external-archive"
    assert cross_ref.target == "external-target"

    artifact_entity = by_id["with-artifact"]
    ref = artifact_entity.artifacts["doc"]
    assert ref.content_hash == seed["artifact"].content_hash
    assert ref.media_type == "text/plain"
    assert ref.size == len(seed["artifact"].data)
    imported_artifact = await target_storage.get_artifact(seed["artifact"].content_hash)
    assert imported_artifact is not None
    assert imported_artifact.data == seed["artifact"].data
    assert imported_artifact.media_type == "text/plain"
    # Source archive is not modified by export/import.
    source_entities = await source_storage.list_entities(
        include_deleted=True,
        archive_id="arc-a",
    )
    assert len(source_entities) == 4
    # Imported schema includes core.parent and bundle axes.
    schema = await target_storage.get_schema()
    assert schema.axis("core.parent") is not None
    assert schema.axis("hellen.test.title") is not None


async def test_import_from_json_string_and_reopen_json_storage(tmp_path: Path) -> None:
    source_storage, seed = await _seed_source()
    payload = await ArchiveBundle(source_storage).export_json("arc-a")
    target_path = tmp_path / "bundle-target"
    target_storage = StorageResolver().make_json_storage(target_path)
    result = await ArchiveBundle(target_storage).import_json(payload, "arc-json")
    assert result.archive_id == "arc-json"
    assert result.entity_count == 4

    reopened = StorageResolver().make_json_storage(target_path)
    entities = await reopened.list_entities(include_deleted=True, archive_id="arc-json")
    assert len(entities) == 4
    assert all(item.archive_id == "arc-json" for item in entities)
    gone = next(item for item in entities if str(item.id) == "gone")
    assert gone.deleted_at == NOW
    artifact = await reopened.get_artifact(seed["artifact"].content_hash)
    assert artifact is not None and artifact.data == seed["artifact"].data
    schema = await reopened.get_schema()
    assert schema.axis("core.parent") is not None


async def test_duplicate_target_and_duplicate_entity_ids_fail_without_changes() -> None:
    source_storage, _ = await _seed_source()
    bundle = await ArchiveBundle(source_storage).export("arc-a")

    target_storage = StorageResolver().make_memory_storage()
    importer = ArchiveBundle(target_storage)
    await importer.import_bundle(bundle, "arc-target")
    before_entities = await target_storage.list_entities(
        include_deleted=True,
        archive_id="arc-target",
    )
    before_schema = await target_storage.get_schema()
    with pytest.raises(ArchiveBundleError, match="not empty"):
        await importer.import_bundle(bundle, "arc-target")
    after_entities = await target_storage.list_entities(
        include_deleted=True,
        archive_id="arc-target",
    )
    assert after_entities == before_entities
    assert await target_storage.get_schema() == before_schema

    # Same source archive target is also non-empty and rejected.
    with pytest.raises(ArchiveBundleError, match="not empty"):
        await ArchiveBundle(source_storage).import_bundle(bundle, "arc-a")

    duplicate_bundle = json.loads(json.dumps(bundle))
    duplicate_bundle["entities"].append(dict(duplicate_bundle["entities"][0]))
    fresh = StorageResolver().make_memory_storage()
    with pytest.raises(ArchiveBundleError, match="duplicate entity id"):
        await ArchiveBundle(fresh).import_bundle(duplicate_bundle, "arc-fresh")
    assert await fresh.list_entities(include_deleted=True, archive_id="arc-fresh") == ()
    assert await fresh.list_artifacts() == ()
    assert (await fresh.get_schema()).user_axes == ()


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        (
            lambda b: b.update({"format": "unknown-format"}),
            "unsupported bundle format",
        ),
        (
            lambda b: b.update({"version": 99}),
            "unsupported bundle version",
        ),
        (
            lambda b: b.pop("archive_id"),
            "invalid bundle archive_id",
        ),
        (
            lambda b: b["entities"][0].update({"archive_id": "other-archive"}),
            "belongs to archive",
        ),
        (
            lambda b: b["entities"][0].pop("provenance"),
            "invalid bundle entity",
        ),
        (
            lambda b: b["artifacts"].append(dict(b["artifacts"][0])),
            "duplicate artifact content_hash",
        ),
        (
            lambda b: b["artifacts"][0].update({"data": "!!!"}),
            "invalid artifact",
        ),
        (
            lambda b: b["artifacts"][0].update({"size": 1}),
            "size mismatch",
        ),
        (
            lambda b: b["artifacts"].clear(),
            "referenced artifact",
        ),
    ],
)
async def test_invalid_bundles_rejected_preflight(
    mutate: Any,
    match: str,
) -> None:
    source_storage, _ = await _seed_source()
    bundle = await ArchiveBundle(source_storage).export("arc-a")
    bad = json.loads(json.dumps(bundle))
    mutate(bad)
    target = StorageResolver().make_memory_storage()
    with pytest.raises(ArchiveBundleError, match=match):
        await ArchiveBundle(target).import_bundle(bad, "arc-bad")
    assert await target.list_entities(include_deleted=True, archive_id="arc-bad") == ()
    assert await target.list_artifacts() == ()
    assert (await target.get_schema()).user_axes == ()


async def test_invalid_json_bundle_rejected() -> None:
    target = StorageResolver().make_memory_storage()
    with pytest.raises(ArchiveBundleError, match="invalid bundle JSON"):
        await ArchiveBundle(target).import_json("{not-json", "arc-b")
    with pytest.raises(ArchiveBundleError, match="bundle must be"):
        await ArchiveBundle(target).import_bundle([], "arc-b")  # type: ignore[arg-type]


async def test_invalid_bundle_parent_cycle_rejected() -> None:
    source_storage, _ = await _seed_source()
    bundle = await ArchiveBundle(source_storage).export("arc-a")
    schema = bundle["schema"]
    a = Entity(
        id=EntityId("a"),
        kind=ITEM_KIND,
        provenance=PROVENANCE,
        facets={"core.parent": (ReferenceValue(target=EntityId("b")),)},
        archive_id="arc-a",
    )
    b_entity = Entity(
        id=EntityId("b"),
        kind=ITEM_KIND,
        provenance=PROVENANCE,
        facets={"core.parent": (ReferenceValue(target=EntityId("a")),)},
        archive_id="arc-a",
    )
    cycle_bundle = {
        "format": ARCHIVE_BUNDLE_FORMAT,
        "version": ARCHIVE_BUNDLE_VERSION,
        "archive_id": "arc-a",
        "schema": schema,
        "entities": [entity_to_data(a), entity_to_data(b_entity)],
        "artifacts": [],
    }
    target = StorageResolver().make_memory_storage()
    with pytest.raises(ArchiveBundleError, match="core.parent cycle"):
        await ArchiveBundle(target).import_bundle(cycle_bundle, "arc-cycle")
    assert await target.list_entities(include_deleted=True, archive_id="arc-cycle") == ()
    # Self-parent cycle too.
    self_p = Entity(
        id=EntityId("self"),
        kind=ITEM_KIND,
        provenance=PROVENANCE,
        facets={"core.parent": (ReferenceValue(target=EntityId("self")),)},
        archive_id="arc-a",
    )
    self_bundle = {
        **cycle_bundle,
        "entities": [entity_to_data(self_p)],
    }
    with pytest.raises(ArchiveBundleError, match="self-parent"):
        await ArchiveBundle(target).import_bundle(self_bundle, "arc-self")


async def test_partial_change_preflight_artifact_collision_and_cleanup_on_bulk_failure() -> None:
    source_storage, seed = await _seed_source()
    bundle = await ArchiveBundle(source_storage).export("arc-a")
    artifact = seed["artifact"]

    # Artifact metadata collision: reject before schema/artifacts/entities writes.
    collision_storage = StorageResolver().make_memory_storage()
    wrong_artifact = Artifact(
        content_hash=artifact.content_hash,
        media_type="application/octet-stream",
        data=artifact.data,
    )
    assert await collision_storage.put_artifact(wrong_artifact) == []
    with pytest.raises(ArchiveBundleError, match="artifact collision"):
        await ArchiveBundle(collision_storage).import_bundle(bundle, "arc-collision")
    assert (
        await collision_storage.list_entities(
            include_deleted=True,
            archive_id="arc-collision",
        )
        == ()
    )
    stored = await collision_storage.get_artifact(artifact.content_hash)
    assert stored is not None and stored.media_type == "application/octet-stream"
    assert (await collision_storage.get_schema()).user_axes == ()

    # Trigger entity bulk_upsert validation failure after artifact/schema writes:
    # missing hard core.parent target must clean up artifact/entities/schema.
    bad_parent = Entity(
        id=EntityId("bad-parent"),
        kind=ITEM_KIND,
        provenance=PROVENANCE,
        facets={
            "core.parent": (ReferenceValue(target=EntityId("missing-parent")),),
        },
        artifacts={
            "doc": ArtifactRef(
                content_hash=artifact.content_hash,
                media_type=artifact.media_type,
                size=artifact.size,
            )
        },
        archive_id="arc-a",
    )
    cleanup_bundle = {
        "format": ARCHIVE_BUNDLE_FORMAT,
        "version": ARCHIVE_BUNDLE_VERSION,
        "archive_id": "arc-a",
        "schema": schema_to_data(await source_storage.get_schema()),
        "entities": [entity_to_data(bad_parent)],
        "artifacts": [artifact_to_data(artifact)],
    }
    cleanup_storage = StorageResolver().make_memory_storage()
    original_schema = await cleanup_storage.get_schema()
    with pytest.raises(ArchiveBundleError, match="entity import failed"):
        await ArchiveBundle(cleanup_storage).import_bundle(cleanup_bundle, "arc-cleanup")
    assert (
        await cleanup_storage.list_entities(
            include_deleted=True,
            archive_id="arc-cleanup",
        )
        == ()
    )
    assert await cleanup_storage.get_artifact(artifact.content_hash) is None
    assert await cleanup_storage.list_artifacts() == ()
    assert await cleanup_storage.get_schema() == original_schema


async def test_module_functions_aliases_and_configurable_target() -> None:
    storage, _ = await _seed_source()
    bundle = await export_archive_bundle(storage, "arc-a")
    target = StorageResolver().make_memory_storage()
    result = await import_archive_bundle(target, bundle, archive_id="arc-alias")
    assert result.archive_id == "arc-alias"
    assert result.source_archive_id == "arc-a"
    assert sorted(str(e.id) for e in await target.list_entities(archive_id="arc-alias")) == [
        "child",
        "root",
        "with-artifact",
    ]
    assert await target.get(EntityId("gone"), archive_id="arc-alias") is None

    # Conflicting target arguments rejected.
    with pytest.raises(ArchiveBundleError, match="conflicting"):
        await ArchiveBundle(StorageResolver().make_memory_storage()).import_bundle(
            bundle,
            "arc-one",
            archive_id="arc-two",
        )
    with pytest.raises(ArchiveBundleError, match="invalid target archive_id"):
        await ArchiveBundle(StorageResolver().make_memory_storage()).import_bundle(
            bundle,
            "bad/archive",
        )
