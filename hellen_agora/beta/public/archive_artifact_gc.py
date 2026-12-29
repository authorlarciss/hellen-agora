"""Conservative artifact GC first slice for hellen-agora.

Scans entities across all archives (including tombstones), collects
``entity.artifacts[*].content_hash`` references, compares with
``storage.list_artifacts()`` and deletes only unreferenced artifacts when
``dry_run=False`` is explicitly requested.

``ArtifactRef`` has no creation timestamp, so ``min_age`` cannot be evaluated
with the current storage contract. When ``min_age`` is set, unreferenced
artifacts are conservatively kept (no deletion) and the report marks
``age_unavailable=True``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from hellen_axis.psi.contracts.alpha import (
    ArtifactRef,
    DomainError,
    Entity,
    ErrorCode,
)

from hellen_agora.psi.contracts.alpha import ArchiveValidationError


class ArtifactGCError(ArchiveValidationError):
    """Invalid GC configuration or scan failure."""

    code = "artifact_gc_error"


@dataclass(frozen=True, slots=True)
class ArtifactGCReport:
    """GC result report.

    Semantics: ``scanned`` = stored artifacts inspected; ``referenced`` =
    stored artifacts retained because any entity (including tombstone) in any
    archive references them; ``unreferenced`` = stored artifacts with no
    references; ``deleted`` = successfully hard-deleted; ``kept`` = stored
    artifacts still present after the run (``scanned - deleted``; includes
    referenced, dry-run candidates, failed deletes and age-retained items);
    ``failed`` = delete_artifact errors; ``missing_references`` = referenced
    hashes absent from ``list_artifacts()`` (dead/dangling refs).
    """

    scanned: int
    referenced: int
    unreferenced: int
    deleted: int
    kept: int
    failed: int
    dry_run: bool = True
    entities_scanned: int = 0
    missing_references: int = 0
    age_unavailable: bool = False
    deleted_hashes: tuple[str, ...] = ()
    kept_hashes: tuple[str, ...] = ()
    failed_errors: tuple[tuple[str, tuple[DomainError, ...]], ...] = ()

    @property
    def scanned_artifacts(self) -> int:
        return self.scanned

    @property
    def scanned_entities(self) -> int:
        return self.entities_scanned

    @property
    def missing(self) -> int:
        return self.missing_references

    @property
    def failures(self) -> dict[str, tuple[DomainError, ...]]:
        return dict(self.failed_errors)

    def to_dict(self) -> dict[str, Any]:
        failed = [
            {
                "content_hash": content_hash,
                "errors": [
                    {
                        "code": error.code.value,
                        "detail": error.detail,
                        "axis": error.axis,
                        "entity_id": str(error.entity_id) if error.entity_id is not None else None,
                    }
                    for error in errors
                ],
            }
            for content_hash, errors in self.failed_errors
        ]
        return {
            "scanned": self.scanned,
            "referenced": self.referenced,
            "unreferenced": self.unreferenced,
            "deleted": self.deleted,
            "kept": self.kept,
            "failed": self.failed,
            "dry_run": self.dry_run,
            "entities_scanned": self.entities_scanned,
            "missing_references": self.missing_references,
            "age_unavailable": self.age_unavailable,
            "deleted_hashes": list(self.deleted_hashes),
            "kept_hashes": list(self.kept_hashes),
            "failed_errors": failed,
        }

    def __getitem__(self, key: str) -> Any:
        return self.to_dict()[key]


def _resolve_storage(source: Any) -> Any:
    candidate = source
    for _ in range(4):
        if hasattr(candidate, "list_entities") and hasattr(candidate, "list_artifacts"):
            return candidate
        if hasattr(candidate, "storage"):
            next_candidate = candidate.storage
            if next_candidate is not candidate:
                candidate = next_candidate
                continue
        if hasattr(candidate, "_storage"):
            next_candidate = candidate._storage  # noqa: SLF001
            if next_candidate is not candidate:
                candidate = next_candidate
                continue
        break
    raise ArtifactGCError(
        "ArtifactGarbageCollector requires an IStorageEngine-compatible storage "
        "(list_entities/list_artifacts/delete_artifact)"
    )


def _validate_min_age(min_age: timedelta | float | int | None) -> timedelta | None:
    if min_age is None:
        return None
    if isinstance(min_age, timedelta):
        value = min_age
    elif isinstance(min_age, bool) or not isinstance(min_age, int | float):
        raise ArtifactGCError("min_age must be a timedelta, seconds number or None")
    else:
        value = timedelta(seconds=float(min_age))
    if value.total_seconds() < 0:
        raise ArtifactGCError("min_age must be non-negative")
    return value


class ArtifactGarbageCollector:
    """Conservative garbage collector for stored artifacts.

    Deletion only happens when ``dry_run=False`` is explicitly provided
    (either to ``collect()`` or to the constructor). ``min_age`` is accepted
    for forward compatibility, but age is unavailable because ``ArtifactRef``
    has no timestamp; when set, the collector keeps all unreferenced artifacts
    (age-unavailable fail-closed) and sets ``report.age_unavailable=True``.
    """

    MIN_AGE_SUPPORTED = False

    def __init__(
        self,
        storage: Any,
        *,
        dry_run: bool = True,
        min_age: timedelta | float | int | None = None,
    ) -> None:
        if not isinstance(dry_run, bool):
            raise ArtifactGCError("dry_run must be a boolean")
        self._storage = _resolve_storage(storage)
        self._dry_run = dry_run
        self._min_age = _validate_min_age(min_age)

    @property
    def storage(self) -> Any:
        return self._storage

    @property
    def dry_run(self) -> bool:
        return self._dry_run

    @property
    def min_age(self) -> timedelta | None:
        return self._min_age

    async def collect(self, dry_run: bool | None = None) -> ArtifactGCReport:
        effective_dry_run = self._dry_run if dry_run is None else dry_run
        if not isinstance(effective_dry_run, bool):
            raise ArtifactGCError("dry_run must be a boolean")

        entities: tuple[Entity, ...] = await self._storage.list_entities(
            include_deleted=True,
            archive_id=None,
        )
        referenced: set[str] = set()
        dead_refs = 0
        for entity in entities:
            artifacts = getattr(entity, "artifacts", None) or {}
            if not isinstance(artifacts, Mapping):
                continue
            for reference in artifacts.values():
                content_hash = getattr(reference, "content_hash", None)
                if isinstance(content_hash, str) and content_hash:
                    referenced.add(content_hash)
                else:
                    dead_refs += 1

        stored_refs: dict[str, ArtifactRef] = {}
        for reference in await self._storage.list_artifacts():
            if isinstance(reference, ArtifactRef):
                stored_refs.setdefault(reference.content_hash, reference)
            else:
                content_hash = getattr(reference, "content_hash", None)
                if isinstance(content_hash, str) and content_hash:
                    stored_refs.setdefault(content_hash, reference)

        stored_hashes = set(stored_refs)
        kept_hashes: list[str] = []
        deleted_hashes: list[str] = []
        failed_errors: list[tuple[str, tuple[DomainError, ...]]] = []
        stored_referenced = stored_hashes & referenced
        unreferenced_hashes = sorted(stored_hashes - referenced)
        missing_references = len(referenced - stored_hashes) + dead_refs
        age_unavailable = self._min_age is not None

        for content_hash in sorted(stored_hashes):
            if content_hash in referenced:
                kept_hashes.append(content_hash)
                continue
            if effective_dry_run or age_unavailable:
                kept_hashes.append(content_hash)
                continue
            try:
                errors = await self._storage.delete_artifact(content_hash)
            except Exception as error:  # conservatively report backend failure
                errors = [
                    DomainError(
                        code=ErrorCode.CONFLICT,
                        detail=f"delete_artifact failed: {type(error).__name__}: {error}",
                    )
                ]
            if errors:
                failed_errors.append((content_hash, tuple(errors)))
                kept_hashes.append(content_hash)
            else:
                deleted_hashes.append(content_hash)

        scanned = len(stored_hashes)
        deleted = len(deleted_hashes)
        failed = len(failed_errors)
        kept = max(0, scanned - deleted)
        return ArtifactGCReport(
            scanned=scanned,
            referenced=len(stored_referenced),
            unreferenced=len(unreferenced_hashes),
            deleted=deleted,
            kept=kept,
            failed=failed,
            dry_run=effective_dry_run,
            entities_scanned=len(entities),
            missing_references=missing_references,
            age_unavailable=age_unavailable,
            deleted_hashes=tuple(sorted(deleted_hashes)),
            kept_hashes=tuple(sorted(kept_hashes)),
            failed_errors=tuple(sorted(failed_errors)),
        )

    run = collect
    gc = collect
    collect_garbage = collect
    sweep = collect


ArchiveArtifactGC = ArtifactGarbageCollector
ArtifactGC = ArtifactGarbageCollector


async def collect_artifact_garbage(
    storage: Any,
    dry_run: bool | None = None,
    *,
    min_age: timedelta | float | int | None = None,
) -> ArtifactGCReport:
    collector = ArtifactGarbageCollector(storage, min_age=min_age)
    return await collector.collect(dry_run=dry_run)


run_artifact_gc = collect_artifact_garbage


__all__ = [
    "ArchiveArtifactGC",
    "ArtifactGC",
    "ArtifactGCError",
    "ArtifactGCReport",
    "ArtifactGarbageCollector",
    "collect_artifact_garbage",
    "run_artifact_gc",
]
