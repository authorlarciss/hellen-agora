"""ArchiveBundle: first-slice archive export/import/relocation.

Bundle format is JSON-safe (canonical storage codec for entities/schema and
base64 artifact bytes). Import targets a fresh archive_id, remaps entity
archive_id and same-archive ReferenceValue.archive_id to the target while
preserving external-archive references. Target archive must be empty;
duplicate IDs/artifacts, invalid bundles, missing referenced artifacts,
parent-DAG cycles and schema incompatibilities are rejected preflight.
Artifacts/schema/entities are written best-effort with cleanup on failure.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, cast

from hellen_axis.psi.contracts.alpha import (
    DEFAULT_ARCHIVE_ID,
    Artifact,
    ArtifactRef,
    DomainError,
    Entity,
    EntityId,
    ReferenceValue,
    StorageSchema,
)
from hellen_storage.psi.contracts.iota import (
    artifact_from_data,
    artifact_to_data,
    entity_from_data,
    entity_to_data,
    schema_from_data,
    schema_to_data,
)

from hellen_agora.psi.contracts.alpha import (
    CORE_PARENT_AXIS_NAME,
    ArchiveId,
    ArchiveValidationError,
)

ARCHIVE_BUNDLE_FORMAT = "hellen.archive.bundle"
ARCHIVE_BUNDLE_VERSION = 1
BUNDLE_FORMAT = ARCHIVE_BUNDLE_FORMAT
BUNDLE_VERSION = ARCHIVE_BUNDLE_VERSION
_MISSING = object()
_ACCEPTED_FORMATS = frozenset({ARCHIVE_BUNDLE_FORMAT, "hellen-archive-bundle"})


class ArchiveBundleError(ArchiveValidationError):
    """Invalid/colliding bundle or failed import preflight/execution."""

    code = "archive_bundle_error"

    def __init__(
        self,
        message: str,
        *,
        errors: Sequence[DomainError] = (),
    ) -> None:
        super().__init__(message)
        self.errors = tuple(errors)


ArchiveBundleImportError = ArchiveBundleError
ArchiveBundleExportError = ArchiveBundleError


@dataclass(frozen=True, slots=True)
class ArchiveBundleImportResult:
    """Summary of a successful archive bundle import."""

    archive_id: str
    source_archive_id: str
    entity_count: int
    tombstone_count: int
    artifact_count: int
    remapped_reference_count: int = 0
    preserved_external_reference_count: int = 0
    entities: tuple[Entity, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "archive_id": self.archive_id,
            "source_archive_id": self.source_archive_id,
            "entity_count": self.entity_count,
            "tombstone_count": self.tombstone_count,
            "artifact_count": self.artifact_count,
            "remapped_reference_count": self.remapped_reference_count,
            "preserved_external_reference_count": self.preserved_external_reference_count,
        }

    def __getitem__(self, key: str) -> Any:
        return self.to_dict()[key]


@dataclass(frozen=True, slots=True)
class _BundleArtifact:
    content_hash: str
    media_type: str
    size: int
    artifact: Artifact | None = None
    ref: ArtifactRef | None = None

    @property
    def adopt_only(self) -> bool:
        return self.artifact is None


def _resolve_storage(source: Any) -> Any:
    candidate = source
    for _ in range(4):
        if hasattr(candidate, "list_entities") and hasattr(candidate, "get_artifact"):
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
    raise ArchiveBundleError(
        "ArchiveBundle requires an IStorageEngine-compatible storage "
        "(list_entities/get_artifact/put_artifact/bulk_upsert)"
    )


def _as_archive_id(value: ArchiveId | str, *, what: str) -> str:
    try:
        return str(ArchiveId.parse(value))
    except ValueError as error:
        raise ArchiveBundleError(f"invalid {what}: {error}") from error


def _json_safe(value: Any) -> bool:
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError):
        return False
    return True


class ArchiveBundle:
    """Export/import repository for one archive bundle.

    Typical contract::

        bundle = await ArchiveBundle(storage).export("arc-a")
        await ArchiveBundle(target_storage).import_bundle(bundle, "arc-b")

    Export includes all entities (including tombstones), canonical schema and
    entity codec data, and bytes/metadata of artifacts referenced by those
    entities. Import remaps same-archive ReferenceValue.archive_id (``None`` or
    source archive) to the target archive; external archive references are
    preserved as-is.
    """

    FORMAT = ARCHIVE_BUNDLE_FORMAT
    VERSION = ARCHIVE_BUNDLE_VERSION

    def __init__(self, storage: Any) -> None:
        self._storage = _resolve_storage(storage)

    @property
    def storage(self) -> Any:
        return self._storage

    async def export(
        self,
        archive_id: ArchiveId | str = DEFAULT_ARCHIVE_ID,
    ) -> dict[str, Any]:
        """Export archive as a JSON-safe dict."""
        source = _as_archive_id(archive_id, what="source archive_id")
        entities = sorted(
            await self._storage.list_entities(
                include_deleted=True,
                archive_id=source,
            ),
            key=lambda entity: str(entity.id),
        )
        schema = await self._storage.get_schema()
        artifact_refs: dict[str, ArtifactRef] = {}
        for entity in entities:
            for ref in entity.artifacts.values():
                existing = artifact_refs.get(ref.content_hash)
                if existing is not None and (
                    existing.media_type != ref.media_type or existing.size != ref.size
                ):
                    raise ArchiveBundleError(
                        f"conflicting artifact metadata for {ref.content_hash!r}"
                    )
                artifact_refs.setdefault(ref.content_hash, ref)

        artifacts_payload: list[dict[str, Any]] = []
        for content_hash in sorted(artifact_refs):
            ref = artifact_refs[content_hash]
            artifact = await self._storage.get_artifact(content_hash)
            if artifact is not None:
                entry = artifact_to_data(artifact)
                entry["size"] = artifact.size
                artifacts_payload.append(entry)
            else:
                # Adopted/metadata-only artifact: preserve metadata for import
                # as adopt_artifact when bytes are unavailable.
                artifacts_payload.append(
                    {
                        "content_hash": content_hash,
                        "media_type": ref.media_type,
                        "size": ref.size,
                        "data": None,
                    }
                )

        bundle: dict[str, Any] = {
            "format": ARCHIVE_BUNDLE_FORMAT,
            "version": ARCHIVE_BUNDLE_VERSION,
            "archive_id": source,
            "schema": schema_to_data(schema),
            "entities": [entity_to_data(entity) for entity in entities],
            "artifacts": artifacts_payload,
        }
        if not _json_safe(bundle):
            raise ArchiveBundleError("exported bundle is not JSON-safe")
        return bundle

    export_bundle = export
    export_archive = export
    to_dict = export
    export_dict = export

    async def export_json(
        self,
        archive_id: ArchiveId | str = DEFAULT_ARCHIVE_ID,
    ) -> str:
        bundle = await self.export(archive_id)
        return json.dumps(
            bundle,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )

    dumps = export_json
    export_str = export_json
    export_to_json = export_json
    to_json = export_json

    def _parse_artifacts(
        self,
        raw_artifacts: Any,
    ) -> tuple[list[_BundleArtifact], dict[str, _BundleArtifact]]:
        if raw_artifacts is None:
            items: list[Any] = []
        elif isinstance(raw_artifacts, Mapping):
            items = []
            for key in sorted(raw_artifacts):
                value = raw_artifacts[key]
                if not isinstance(value, Mapping):
                    raise ArchiveBundleError(f"artifact {key!r} must be an object")
                entry = dict(value)
                entry.setdefault("content_hash", key)
                items.append(entry)
        elif isinstance(raw_artifacts, list):
            items = list(raw_artifacts)
        else:
            raise ArchiveBundleError("bundle artifacts must be a list or mapping")

        parsed_list: list[_BundleArtifact] = []
        parsed: dict[str, _BundleArtifact] = {}
        for item in items:
            if not isinstance(item, Mapping):
                raise ArchiveBundleError("artifact entry must be an object")
            entry = dict(item)
            content_hash = entry.get("content_hash")
            media_type = entry.get("media_type")
            if not isinstance(content_hash, str) or not content_hash:
                raise ArchiveBundleError("artifact entry requires content_hash")
            if not isinstance(media_type, str) or not media_type.strip():
                raise ArchiveBundleError(f"artifact {content_hash!r} requires media_type")
            if content_hash in parsed:
                raise ArchiveBundleError(f"duplicate artifact content_hash {content_hash!r}")
            data_raw = entry.get("data", _MISSING)
            size_raw = entry.get("size", _MISSING)
            if data_raw is None:
                if size_raw is _MISSING:
                    raise ArchiveBundleError(
                        f"metadata-only artifact {content_hash!r} requires size"
                    )
                try:
                    ref = ArtifactRef(
                        content_hash=content_hash,
                        media_type=media_type,
                        size=size_raw,
                    )
                except (TypeError, ValueError) as error:
                    raise ArchiveBundleError(
                        f"invalid artifact metadata {content_hash!r}: {error}"
                    ) from error
                parsed_item = _BundleArtifact(
                    content_hash=content_hash,
                    media_type=media_type,
                    size=ref.size,
                    ref=ref,
                )
            elif isinstance(data_raw, str):
                try:
                    artifact = artifact_from_data(entry)
                except (TypeError, ValueError) as error:
                    raise ArchiveBundleError(
                        f"invalid artifact {content_hash!r}: {error}"
                    ) from error
                size = artifact.size
                if size_raw is not _MISSING:
                    if isinstance(size_raw, bool) or not isinstance(size_raw, int):
                        raise ArchiveBundleError(
                            f"artifact {content_hash!r} size must be an integer"
                        )
                    if size_raw != size:
                        raise ArchiveBundleError(
                            f"artifact {content_hash!r} size mismatch: "
                            f"declared {size_raw}, bytes {size}"
                        )
                parsed_item = _BundleArtifact(
                    content_hash=content_hash,
                    media_type=media_type,
                    size=size,
                    artifact=artifact,
                    ref=ArtifactRef(
                        content_hash=content_hash,
                        media_type=media_type,
                        size=size,
                    ),
                )
            else:
                raise ArchiveBundleError(
                    f"artifact {content_hash!r} data must be base64 string or null"
                )
            parsed_list.append(parsed_item)
            parsed[content_hash] = parsed_item
        return parsed_list, parsed

    @staticmethod
    def _remap_entity(
        entity: Entity,
        *,
        source_archive: str,
        target_archive: str,
    ) -> tuple[Entity, int, int]:
        remapped = 0
        preserved_external = 0
        facets: dict[str, tuple[Any, ...]] = {}
        for axis, values in entity.facets.items():
            new_values: list[Any] = []
            for value in values:
                if isinstance(value, ReferenceValue):
                    if value.archive_id is None or value.archive_id == source_archive:
                        new_values.append(
                            ReferenceValue(
                                target=value.target,
                                archive_id=target_archive,
                            )
                        )
                        if value.archive_id != target_archive:
                            remapped += 1
                    else:
                        new_values.append(value)
                        preserved_external += 1
                else:
                    new_values.append(value)
            facets[axis] = tuple(new_values)
        return (
            replace(entity, archive_id=target_archive, facets=facets),
            remapped,
            preserved_external,
        )

    @staticmethod
    def _validate_parent_cycles(entities: Sequence[Entity], target_archive: str) -> None:
        graph: dict[EntityId, tuple[EntityId, ...]] = {}
        for entity in entities:
            parents: list[EntityId] = []
            for value in entity.facets.get(CORE_PARENT_AXIS_NAME, ()):
                if not isinstance(value, ReferenceValue):
                    continue
                if value.archive_id is None or value.archive_id == target_archive:
                    parents.append(value.target)
            unique = tuple(sorted(set(parents), key=str))
            if entity.id in unique:
                raise ArchiveBundleError(f"invalid bundle: self-parent cycle on {str(entity.id)!r}")
            graph[entity.id] = unique
        visited: set[EntityId] = set()
        active: set[EntityId] = set()

        def visit(node: EntityId, path: tuple[EntityId, ...], depth: int) -> None:
            if node in active:
                raise ArchiveBundleError(
                    "invalid bundle: core.parent cycle: "
                    + " -> ".join(str(item) for item in (*path, node))
                )
            if node in visited or node not in graph:
                return
            if depth > 256 or len(visited) > 4096:
                raise ArchiveBundleError("invalid bundle: parent traversal limit exceeded")
            active.add(node)
            path = (*path, node)
            for parent in graph[node]:
                visit(parent, path, depth + 1)
            active.remove(node)
            visited.add(node)

        for entity_id in sorted(graph, key=str):
            visit(entity_id, (), 0)

    async def import_bundle(
        self,
        bundle: Mapping[str, Any] | str,
        target_archive_id: ArchiveId | str | None = None,
        *,
        archive_id: ArchiveId | str | None = None,
    ) -> ArchiveBundleImportResult:
        """Import exported bundle into a fresh target archive."""
        if (
            target_archive_id is not None
            and archive_id is not None
            and _as_archive_id(target_archive_id, what="target archive_id")
            != _as_archive_id(archive_id, what="archive_id")
        ):
            raise ArchiveBundleError("conflicting target_archive_id/archive_id")
        target_raw = target_archive_id if target_archive_id is not None else archive_id

        if isinstance(bundle, str):
            try:
                loaded = json.loads(bundle)
            except json.JSONDecodeError as error:
                raise ArchiveBundleError(f"invalid bundle JSON: {error}") from error
        elif isinstance(bundle, Mapping):
            loaded = dict(bundle)
        else:
            raise ArchiveBundleError("bundle must be a mapping or JSON string")
        if not isinstance(loaded, Mapping):
            raise ArchiveBundleError("bundle JSON must be an object")
        payload = cast(dict[str, Any], dict(loaded))

        raw_format = payload.get("format", ARCHIVE_BUNDLE_FORMAT)
        if not isinstance(raw_format, str) or raw_format not in _ACCEPTED_FORMATS:
            raise ArchiveBundleError(f"unsupported bundle format {raw_format!r}")
        raw_version = payload.get("version", ARCHIVE_BUNDLE_VERSION)
        if (
            isinstance(raw_version, bool)
            or not isinstance(raw_version, int)
            or raw_version != ARCHIVE_BUNDLE_VERSION
        ):
            raise ArchiveBundleError(f"unsupported bundle version {raw_version!r}")

        source_archive = _as_archive_id(
            payload.get("archive_id", _MISSING),
            what="bundle archive_id",
        )
        raw_schema = payload.get("schema")
        if raw_schema is not None and not isinstance(raw_schema, Mapping):
            raise ArchiveBundleError("bundle schema must be an object")
        bundle_schema: StorageSchema | None = None
        if isinstance(raw_schema, Mapping):
            try:
                bundle_schema = schema_from_data(dict(raw_schema))
            except (TypeError, ValueError) as error:
                raise ArchiveBundleError(f"invalid bundle schema: {error}") from error

        target = (
            _as_archive_id(target_raw, what="target archive_id")
            if target_raw is not None
            else source_archive
        )

        raw_entities = payload.get("entities", _MISSING)
        if not isinstance(raw_entities, list):
            raise ArchiveBundleError("bundle entities must be a list")
        entities: list[Entity] = []
        seen_ids: set[EntityId] = set()
        remapped_count = 0
        external_count = 0
        for index, raw_entity in enumerate(raw_entities):
            if not isinstance(raw_entity, Mapping):
                raise ArchiveBundleError(f"bundle entity #{index} must be an object")
            try:
                entity = entity_from_data(dict(raw_entity))
            except (TypeError, ValueError, KeyError) as error:
                raise ArchiveBundleError(f"invalid bundle entity #{index}: {error}") from error
            if entity.archive_id != source_archive:
                raise ArchiveBundleError(
                    f"bundle entity {str(entity.id)!r} belongs to archive "
                    f"{entity.archive_id!r}, expected {source_archive!r}"
                )
            if entity.id in seen_ids:
                raise ArchiveBundleError(f"duplicate entity id in bundle: {str(entity.id)!r}")
            seen_ids.add(entity.id)
            remapped_entity, remapped, external = self._remap_entity(
                entity,
                source_archive=source_archive,
                target_archive=target,
            )
            remapped_count += remapped
            external_count += external
            entities.append(remapped_entity)

        parsed_artifacts, artifact_index = self._parse_artifacts(payload.get("artifacts", []))

        # Validate entity artifact references against bundle/source metadata.
        referenced_hashes: set[str] = set()
        for entity in entities:
            for ref in entity.artifacts.values():
                referenced_hashes.add(ref.content_hash)
                bundle_artifact = artifact_index.get(ref.content_hash)
                if bundle_artifact is not None and (
                    bundle_artifact.media_type != ref.media_type or bundle_artifact.size != ref.size
                ):
                    raise ArchiveBundleError(f"artifact metadata mismatch for {ref.content_hash!r}")

        self._validate_parent_cycles(entities, target)

        # Target must be empty (duplicate target/collision preflight).
        target_existing = await self._storage.list_entities(
            include_deleted=True,
            archive_id=target,
        )
        if target_existing:
            raise ArchiveBundleError(
                f"target archive {target!r} is not empty ({len(target_existing)} existing entities)"
            )

        current_schema = await self._storage.get_schema()
        effective_schema = current_schema
        apply_bundle_schema = False
        if bundle_schema is not None:
            if not current_schema.user_axes and not current_schema.kind_policies:
                effective_schema = bundle_schema
                apply_bundle_schema = True
            else:
                effective_schema = current_schema
        for entity in entities:
            for axis in entity.facets:
                if effective_schema.axis(axis) is None:
                    raise ArchiveBundleError(
                        f"invalid bundle/target schema: axis {axis!r} is not declared"
                    )

        # Preflight artifacts against existing storage metadata.
        existing_refs = {ref.content_hash: ref for ref in await self._storage.list_artifacts()}
        for content_hash in sorted(referenced_hashes):
            bundle_artifact = artifact_index.get(content_hash)
            if bundle_artifact is None and content_hash not in existing_refs:
                raise ArchiveBundleError(
                    f"invalid bundle: referenced artifact {content_hash!r} is missing"
                )
        for item in parsed_artifacts:
            existing_ref = existing_refs.get(item.content_hash)
            if existing_ref is not None and (
                existing_ref.media_type != item.media_type or existing_ref.size != item.size
            ):
                raise ArchiveBundleError(
                    f"artifact collision for {item.content_hash!r}: existing metadata differs"
                )

        imported_schema = False
        added_artifacts: list[str] = []
        cleanup_entities = False
        try:
            if apply_bundle_schema and bundle_schema is not None:
                errors = await self._storage.set_schema(bundle_schema)
                if errors:
                    raise ArchiveBundleError(
                        "target schema rejected bundle schema",
                        errors=errors,
                    )
                imported_schema = True
            for item in parsed_artifacts:
                if item.content_hash in existing_refs:
                    existing_artifact = await self._storage.get_artifact(item.content_hash)
                    if existing_artifact is not None or item.adopt_only:
                        continue
                if item.adopt_only:
                    assert item.ref is not None
                    errors = await self._storage.adopt_artifact(item.ref)
                else:
                    assert item.artifact is not None
                    errors = await self._storage.put_artifact(item.artifact)
                if errors:
                    raise ArchiveBundleError(
                        f"artifact import failed for {item.content_hash!r}",
                        errors=errors,
                    )
                added_artifacts.append(item.content_hash)
            cleanup_entities = True
            errors = await self._storage.bulk_upsert(entities)
            if errors:
                raise ArchiveBundleError("entity import failed", errors=errors)
        except Exception as error:
            # Best-effort rollback of artifacts/entities/schema.
            if cleanup_entities:
                for entity in entities:
                    with contextlib.suppress(Exception):
                        await self._storage.delete(entity.id, archive_id=target)
            for content_hash in reversed(added_artifacts):
                with contextlib.suppress(Exception):
                    await self._storage.delete_artifact(content_hash)
            if imported_schema:
                with contextlib.suppress(Exception):
                    await self._storage.set_schema(current_schema)
            if isinstance(error, ArchiveBundleError):
                raise
            raise ArchiveBundleError(f"archive import failed: {error}") from error

        tombstones = sum(1 for entity in entities if entity.deleted_at is not None)
        return ArchiveBundleImportResult(
            archive_id=target,
            source_archive_id=source_archive,
            entity_count=len(entities),
            tombstone_count=tombstones,
            artifact_count=len(added_artifacts),
            remapped_reference_count=remapped_count,
            preserved_external_reference_count=external_count,
            entities=tuple(entities),
        )

    import_archive = import_bundle
    import_json = import_bundle
    restore = import_bundle


ArchiveBundleExporter = ArchiveBundle
ArchiveBundleImporter = ArchiveBundle
ArchiveExporter = ArchiveBundle
ArchiveImporter = ArchiveBundle


async def export_archive_bundle(
    storage: Any,
    archive_id: ArchiveId | str = DEFAULT_ARCHIVE_ID,
) -> dict[str, Any]:
    return await ArchiveBundle(storage).export(archive_id)


async def export_archive_bundle_json(
    storage: Any,
    archive_id: ArchiveId | str = DEFAULT_ARCHIVE_ID,
) -> str:
    return await ArchiveBundle(storage).export_json(archive_id)


async def import_archive_bundle(
    storage: Any,
    bundle: Mapping[str, Any] | str,
    target_archive_id: ArchiveId | str | None = None,
    *,
    archive_id: ArchiveId | str | None = None,
) -> ArchiveBundleImportResult:
    return await ArchiveBundle(storage).import_bundle(
        bundle,
        target_archive_id,
        archive_id=archive_id,
    )


export_archive = export_archive_bundle
export_archive_json = export_archive_bundle_json
import_archive = import_archive_bundle


__all__ = [
    "ARCHIVE_BUNDLE_FORMAT",
    "ARCHIVE_BUNDLE_VERSION",
    "BUNDLE_FORMAT",
    "BUNDLE_VERSION",
    "ArchiveBundle",
    "ArchiveBundleError",
    "ArchiveBundleExportError",
    "ArchiveBundleExporter",
    "ArchiveBundleImportError",
    "ArchiveBundleImportResult",
    "ArchiveBundleImporter",
    "ArchiveExporter",
    "ArchiveImporter",
    "export_archive",
    "export_archive_bundle",
    "export_archive_bundle_json",
    "export_archive_json",
    "import_archive",
    "import_archive_bundle",
]
