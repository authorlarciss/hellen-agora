"""tau/beta: conservative artifact GC first slice."""

from __future__ import annotations

import contextlib
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from hellen_axis.psi.contracts.alpha import (
    Actor,
    Artifact,
    ArtifactRef,
    AxisDefinition,
    AxisKind,
    DeleteMode,
    DomainError,
    Entity,
    EntityId,
    ErrorCode,
    Kind,
    KindPolicy,
    MutationMode,
    Provenance,
    StorageSchema,
    TextValue,
    make_artifact,
)
from hellen_storage.psi.contracts.alpha import IStorageEngine
from hellen_storage.psi.contracts.delta import StorageResolver

from hellen_agora.psi.contracts.beta import (
    ArchiveArtifactGC,
    ArtifactGarbageCollector,
    ArtifactGC,
    ArtifactGCError,
    ArtifactGCReport,
    collect_artifact_garbage,
    run_artifact_gc,
)

NOW = datetime(2026, 2, 7, tzinfo=UTC)
PROVENANCE = Provenance(actor=Actor.USER, source="test", at=NOW)
ITEM_KIND = Kind("hellen.test.item")

SCHEMA = StorageSchema(
    axes=(AxisDefinition(name="hellen.test.title", kind=AxisKind.TEXT),),
    kind_policies=(
        KindPolicy(
            kind=Kind("item"),
            mutation=MutationMode.MUTABLE,
            delete=DeleteMode.TOMBSTONE,
        ),
    ),
)


def _storage(kind: str, tmp_path: Path) -> tuple[IStorageEngine, Path | None]:
    resolver = StorageResolver()
    if kind == "memory":
        return resolver.make_memory_storage(SCHEMA), None
    if kind == "json":
        path = tmp_path / "json-gc"
        return resolver.make_json_storage(path, schema=SCHEMA), path
    path = tmp_path / "gc.sqlite"
    return resolver.make_sqlite_storage(path, schema=SCHEMA), path


def _reopen(kind: str, path: Path | None, storage: IStorageEngine) -> IStorageEngine:
    resolver = StorageResolver()
    if kind == "json":
        assert path is not None
        return resolver.make_json_storage(path)
    assert kind == "sqlite"
    assert path is not None
    close = getattr(storage, "close", None)
    if callable(close):
        close()
    return resolver.make_sqlite_storage(path)


def _artifact_ref(artifact: Artifact) -> ArtifactRef:
    return ArtifactRef(
        content_hash=artifact.content_hash,
        media_type=artifact.media_type,
        size=artifact.size,
    )


def _entity(
    entity_id: str,
    *,
    archive_id: str = "arc-a",
    artifacts: dict[str, ArtifactRef] | None = None,
    title: str = "Item",
) -> Entity:
    return Entity(
        id=EntityId(entity_id),
        kind=ITEM_KIND,
        provenance=PROVENANCE,
        facets={"hellen.test.title": (TextValue(value=title),)},
        artifacts=artifacts or {},
        archive_id=archive_id,
    )


async def _seed(storage: IStorageEngine) -> dict[str, Artifact]:
    art_live = make_artifact(b"live-artifact", "text/plain")
    art_tomb = make_artifact(b"tombstone-artifact", "text/plain")
    art_multi = make_artifact(b"multi-archive-artifact", "application/octet-stream")
    art_unref = make_artifact(b"unreferenced-artifact", "text/plain")
    for artifact in (art_live, art_tomb, art_multi, art_unref):
        assert await storage.put_artifact(artifact) == []

    live = _entity("live", artifacts={"doc": _artifact_ref(art_live)})
    tomb = _entity("tomb", archive_id="arc-b", artifacts={"doc": _artifact_ref(art_tomb)})
    same_a = _entity("same", archive_id="arc-a", artifacts={"doc": _artifact_ref(art_multi)})
    same_b = _entity("same", archive_id="arc-b", artifacts={"doc": _artifact_ref(art_multi)})
    for entity in (live, tomb, same_a, same_b):
        assert await storage.upsert(entity) == []
    tombstone = replace(tomb, deleted_at=NOW)
    assert await storage.upsert(tombstone) == []
    assert await storage.get(EntityId("tomb"), archive_id="arc-b") is None
    return {
        "live": art_live,
        "tomb": art_tomb,
        "multi": art_multi,
        "unref": art_unref,
    }


async def test_gc_dry_run_default_and_real_delete_report() -> None:
    storage = StorageResolver().make_memory_storage(SCHEMA)
    artifacts = await _seed(storage)
    collector = ArtifactGarbageCollector(storage)
    assert collector.dry_run is True
    assert collector.min_age is None
    assert ArchiveArtifactGC is ArtifactGC is ArtifactGarbageCollector

    # Default collect() must not delete anything.
    dry = await collector.collect()
    assert isinstance(dry, ArtifactGCReport)
    assert dry.dry_run is True
    assert dry.scanned == 4
    assert dry.referenced == 3
    assert dry.unreferenced == 1
    assert dry.deleted == 0
    assert dry.kept == 4
    assert dry.failed == 0
    assert dry.entities_scanned == 4
    assert dry.missing_references == 0
    assert dry.age_unavailable is False
    assert dry.deleted_hashes == ()
    assert set(dry.kept_hashes) == {
        artifacts["live"].content_hash,
        artifacts["tomb"].content_hash,
        artifacts["multi"].content_hash,
        artifacts["unref"].content_hash,
    }
    assert dry["deleted"] == 0
    assert dry.to_dict()["unreferenced"] == 1
    assert len(await storage.list_artifacts()) == 4

    # Explicit dry_run=False removes only the unreferenced artifact.
    real = await collector.collect(dry_run=False)
    assert real.dry_run is False
    assert real.scanned == 4
    assert real.referenced == 3
    assert real.unreferenced == 1
    assert real.deleted == 1
    assert real.kept == 3
    assert real.failed == 0
    assert real.deleted_hashes == (artifacts["unref"].content_hash,)
    assert await storage.get_artifact(artifacts["unref"].content_hash) is None
    for name in ("live", "tomb", "multi"):
        assert await storage.get_artifact(artifacts[name].content_hash) is not None
    remaining = {ref.content_hash for ref in await storage.list_artifacts()}
    assert remaining == {
        artifacts["live"].content_hash,
        artifacts["tomb"].content_hash,
        artifacts["multi"].content_hash,
    }
    # Tombstone still exists and still references its artifact.
    all_entities = await storage.list_entities(include_deleted=True, archive_id=None)
    tombstone = next(item for item in all_entities if str(item.id) == "tomb")
    assert tombstone.deleted_at == NOW
    assert tombstone.artifacts["doc"].content_hash == artifacts["tomb"].content_hash

    # Second run is idempotent.
    again = await collector.collect(dry_run=False)
    assert again.scanned == 3
    assert again.deleted == 0
    assert again.referenced == 3
    assert again.kept == 3


@pytest.mark.parametrize("kind", ["memory", "json", "sqlite"])
async def test_gc_delete_and_reopen_backends(kind: str, tmp_path: Path) -> None:
    storage, path = _storage(kind, tmp_path)
    try:
        artifacts = await _seed(storage)
        collector = ArtifactGarbageCollector(storage)
        report = await collector.collect(dry_run=False)
        assert report.deleted == 1
        assert report.deleted_hashes == (artifacts["unref"].content_hash,)
        assert await storage.get_artifact(artifacts["unref"].content_hash) is None
        assert await storage.get_artifact(artifacts["live"].content_hash) is not None

        if kind != "memory":
            reopened = _reopen(kind, path, storage)
            try:
                storage = reopened
                assert await reopened.get_artifact(artifacts["unref"].content_hash) is None
                assert await reopened.get_artifact(artifacts["tomb"].content_hash) is not None
                remaining = {ref.content_hash for ref in await reopened.list_artifacts()}
                assert artifacts["unref"].content_hash not in remaining
                assert artifacts["live"].content_hash in remaining
                assert artifacts["tomb"].content_hash in remaining
                assert artifacts["multi"].content_hash in remaining
                entities = await reopened.list_entities(
                    include_deleted=True,
                    archive_id=None,
                )
                assert len(entities) == 4
                tomb = next(item for item in entities if str(item.id) == "tomb")
                assert tomb.deleted_at == NOW
                assert tomb.artifacts["doc"].content_hash == artifacts["tomb"].content_hash
                # Running GC after reopen keeps referenced tombstone artifact.
                after = await ArtifactGarbageCollector(reopened).collect(dry_run=False)
                assert after.deleted == 0
                assert after.referenced == 3
            finally:
                close = getattr(reopened, "close", None)
                if callable(close):
                    close()
    finally:
        close = getattr(storage, "close", None)
        if kind == "sqlite" and callable(close):
            with contextlib.suppress(Exception):
                close()


async def test_gc_constructor_dry_run_false_is_explicit_delete() -> None:
    storage = StorageResolver().make_memory_storage(SCHEMA)
    artifacts = await _seed(storage)
    collector = ArtifactGarbageCollector(storage, dry_run=False)
    assert collector.dry_run is False
    report = await collector.collect()
    assert report.dry_run is False
    assert report.deleted == 1
    assert await storage.get_artifact(artifacts["unref"].content_hash) is None


async def test_gc_min_age_is_conservative_age_unavailable() -> None:
    storage = StorageResolver().make_memory_storage(SCHEMA)
    artifacts = await _seed(storage)
    assert ArtifactGarbageCollector.MIN_AGE_SUPPORTED is False
    collector = ArtifactGarbageCollector(storage, min_age=timedelta(days=1))
    assert collector.min_age == timedelta(days=1)
    report = await collector.collect(dry_run=False)
    assert report.age_unavailable is True
    assert report.deleted == 0
    assert report.kept == 4
    assert report.unreferenced == 1
    assert report.dry_run is False
    assert await storage.get_artifact(artifacts["unref"].content_hash) is not None

    with pytest.raises(ArtifactGCError):
        ArtifactGarbageCollector(storage, min_age=-1)
    with pytest.raises(ArtifactGCError):
        ArtifactGarbageCollector(storage, dry_run="no")  # type: ignore[arg-type]
    with pytest.raises(ArtifactGCError):
        await collector.collect(dry_run="no")  # type: ignore[arg-type]


async def test_gc_delete_artifact_errors_are_reported_and_others_continue() -> None:
    raw = StorageResolver().make_memory_storage(SCHEMA)
    artifacts = await _seed(raw)
    failing_hash = artifacts["unref"].content_hash
    other_unref = make_artifact(b"other-unref", "text/plain")
    assert await raw.put_artifact(other_unref) == []

    class FailingStorage:
        def __init__(self, storage: IStorageEngine, fail_hash: str) -> None:
            self._storage = storage
            self._fail_hash = fail_hash
            self.calls: list[str] = []

        async def list_entities(
            self,
            include_deleted: bool = False,
            archive_id: str | None = "legacy",
        ) -> tuple[Entity, ...]:
            return await self._storage.list_entities(
                include_deleted=include_deleted,
                archive_id=archive_id,
            )

        async def list_artifacts(self) -> tuple[ArtifactRef, ...]:
            return await self._storage.list_artifacts()

        async def delete_artifact(self, content_hash: str) -> list[DomainError]:
            self.calls.append(content_hash)
            if content_hash == self._fail_hash:
                return [
                    DomainError(
                        code=ErrorCode.ARTIFACT_IN_USE,
                        detail="simulated delete failure",
                    )
                ]
            return await self._storage.delete_artifact(content_hash)

    failing = FailingStorage(raw, failing_hash)
    report = await ArtifactGarbageCollector(failing).collect(dry_run=False)
    assert report.scanned == 5
    assert report.referenced == 3
    assert report.unreferenced == 2
    assert report.deleted == 1
    assert report.failed == 1
    assert report.kept == 4
    assert report.deleted_hashes == (other_unref.content_hash,)
    assert report.failures[failing_hash][0].code is ErrorCode.ARTIFACT_IN_USE
    assert report.to_dict()["failed_errors"][0]["content_hash"] == failing_hash
    assert await raw.get_artifact(other_unref.content_hash) is None
    assert await raw.get_artifact(failing_hash) is not None
    assert set(failing.calls) == {failing_hash, other_unref.content_hash}


async def test_gc_missing_and_dead_references_conservative() -> None:
    stored = make_artifact(b"stored", "text/plain")
    dead_hash = "f" * 64

    class MissingRefStorage:
        async def list_entities(
            self,
            include_deleted: bool = False,
            archive_id: str | None = "legacy",
        ) -> tuple[Entity, ...]:
            del include_deleted, archive_id
            return (
                _entity(
                    "entity",
                    artifacts={
                        "stored": ArtifactRef(
                            content_hash=stored.content_hash,
                            media_type=stored.media_type,
                            size=stored.size,
                        ),
                        "dead": ArtifactRef(
                            content_hash=dead_hash,
                            media_type="text/plain",
                            size=1,
                        ),
                    },
                ),
            )

        async def list_artifacts(self) -> tuple[ArtifactRef, ...]:
            return (
                ArtifactRef(
                    content_hash=stored.content_hash,
                    media_type=stored.media_type,
                    size=stored.size,
                ),
            )

        async def delete_artifact(self, content_hash: str) -> list[DomainError]:
            raise AssertionError(f"must not delete referenced/dead artifact {content_hash}")

    report = await ArtifactGarbageCollector(MissingRefStorage()).collect(dry_run=False)
    assert report.scanned == 1
    assert report.referenced == 1
    assert report.unreferenced == 0
    assert report.deleted == 0
    assert report.kept == 1
    assert report.missing_references == 1
    assert report.missing == 1


async def test_gc_module_functions_and_contract_exports() -> None:
    storage = StorageResolver().make_memory_storage(SCHEMA)
    artifacts = await _seed(storage)
    dry = await collect_artifact_garbage(storage)
    assert dry.dry_run is True
    assert dry.deleted == 0
    assert await storage.get_artifact(artifacts["unref"].content_hash) is not None

    real = await run_artifact_gc(storage, dry_run=False)
    assert real.deleted == 1
    assert await storage.get_artifact(artifacts["unref"].content_hash) is None

    from hellen_agora.beta.public import ArtifactGarbageCollector as PublicGC

    assert PublicGC is ArtifactGarbageCollector
    from hellen_agora.psi.contracts.beta import ArtifactGCReport as ContractReport

    assert ContractReport is ArtifactGCReport
