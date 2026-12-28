"""First-party ADR-0012/0013 meta-type ``hellen.archive`` (archive cards).

The catalog itself lives in the reserved system catalog archive and is never
recursive: ``archive_card`` objects are catalog entries, not children of the
archives they describe.
"""

from __future__ import annotations

from hellen_axis.psi.contracts.alpha import (
    AxisDefinition,
    AxisKind,
    DeleteMode,
    Kind,
    KindPolicy,
    MutationMode,
)

from hellen_agora.alpha.public.archive import ArchiveTypeManifest
from hellen_agora.alpha.public.identity import ArchiveId

ARCHIVE_CATALOG_NAMESPACE = "hellen"
ARCHIVE_CATALOG_TYPE = "hellen.archive"
ARCHIVE_CATALOG_TYPE_ID = "archive"
ARCHIVE_CATALOG_META_NAMESPACE = "hellen.archive"
CATALOG_NAMESPACE = "hellen.archive"
ARCHIVE_CARD_NAMESPACE = "hellen.archive"
ARCHIVE_CARD_KIND_ID = "hellen.archive.archive_card"
ARCHIVE_CARD_KIND = Kind(ARCHIVE_CARD_KIND_ID)

#: Reserved system catalog archive id (excluding it from normal archive listing).
CATALOG_ARCHIVE_ID = ArchiveId("hellen.catalog")
ARCHIVE_CATALOG_ID = CATALOG_ARCHIVE_ID
SYSTEM_CATALOG_ARCHIVE_ID = CATALOG_ARCHIVE_ID
RESERVED_CATALOG_ARCHIVE_ID = CATALOG_ARCHIVE_ID
ARCHIVE_CATALOG_ARCHIVE_ID = CATALOG_ARCHIVE_ID

ARCHIVE_CARD_AXES: tuple[AxisDefinition, ...] = (
    AxisDefinition(name="title", kind=AxisKind.TEXT, searchable=True, sortable=True),
    AxisDefinition(name="description", kind=AxisKind.TEXT, searchable=True),
    AxisDefinition(name="type_id", kind=AxisKind.TEXT, searchable=True, sortable=True),
    AxisDefinition(name="type_version", kind=AxisKind.TEXT),
    AxisDefinition(name="config_rev", kind=AxisKind.MEASURABLE, sortable=True),
    AxisDefinition(name="owner", kind=AxisKind.TEXT, searchable=True, sortable=True),
    AxisDefinition(name="tags", kind=AxisKind.TEXT, multi=True, searchable=True),
    AxisDefinition(
        name="favorite",
        kind=AxisKind.CATEGORICAL,
        strict=True,
        values=("false", "true"),
    ),
    AxisDefinition(name="icon", kind=AxisKind.TEXT),
    AxisDefinition(name="color", kind=AxisKind.TEXT),
    AxisDefinition(
        name="status",
        kind=AxisKind.CATEGORICAL,
        strict=True,
        values=("active", "archived", "deleted"),
        searchable=True,
    ),
    AxisDefinition(name="created_at", kind=AxisKind.DATE, sortable=True),
    AxisDefinition(name="updated_at", kind=AxisKind.DATE, sortable=True),
    AxisDefinition(name="last_opened_at", kind=AxisKind.DATE, sortable=True),
    AxisDefinition(name="object_count", kind=AxisKind.MEASURABLE, sortable=True),
    AxisDefinition(name="storage_bytes", kind=AxisKind.MEASURABLE, sortable=True),
)

ARCHIVE_CARD_KIND_POLICY = KindPolicy(
    kind=Kind("archive_card"),
    mutation=MutationMode.MUTABLE,
    delete=DeleteMode.TOMBSTONE,
)

ARCHIVE_CATALOG_AXES = ARCHIVE_CARD_AXES
ARCHIVE_CATALOG_KIND_POLICY = ARCHIVE_CARD_KIND_POLICY

ARCHIVE_CATALOG_MANIFEST = ArchiveTypeManifest(
    namespace=ARCHIVE_CATALOG_NAMESPACE,
    type_id=ARCHIVE_CATALOG_TYPE_ID,
    first_party=True,
    object_kinds=("archive_card",),
    axes=ARCHIVE_CARD_AXES,
    kind_policies=(ARCHIVE_CARD_KIND_POLICY,),
    description=(
        "First-party archive catalog meta-type: archive_card entries stored in "
        "the reserved system catalog archive."
    ),
)

ARCHIVE_CARD_MANIFEST = ARCHIVE_CATALOG_MANIFEST


def manifest() -> ArchiveTypeManifest:
    """Return the first-party ``hellen.archive`` manifest."""
    return ARCHIVE_CATALOG_MANIFEST


archive_catalog_manifest = manifest
archive_card_manifest = manifest


def is_reserved_archive_id(archive_id: ArchiveId | str) -> bool:
    """True for the reserved system catalog archive id."""
    return ArchiveId.parse(archive_id) == CATALOG_ARCHIVE_ID


__all__ = [
    "ARCHIVE_CARD_AXES",
    "ARCHIVE_CARD_KIND",
    "ARCHIVE_CARD_KIND_ID",
    "ARCHIVE_CARD_KIND_POLICY",
    "ARCHIVE_CARD_MANIFEST",
    "ARCHIVE_CARD_NAMESPACE",
    "ARCHIVE_CATALOG_ARCHIVE_ID",
    "ARCHIVE_CATALOG_AXES",
    "ARCHIVE_CATALOG_ID",
    "ARCHIVE_CATALOG_KIND_POLICY",
    "ARCHIVE_CATALOG_MANIFEST",
    "ARCHIVE_CATALOG_META_NAMESPACE",
    "ARCHIVE_CATALOG_NAMESPACE",
    "ARCHIVE_CATALOG_TYPE",
    "ARCHIVE_CATALOG_TYPE_ID",
    "CATALOG_ARCHIVE_ID",
    "CATALOG_NAMESPACE",
    "RESERVED_CATALOG_ARCHIVE_ID",
    "SYSTEM_CATALOG_ARCHIVE_ID",
    "archive_card_manifest",
    "archive_catalog_manifest",
    "is_reserved_archive_id",
    "manifest",
]
