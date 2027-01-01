"""Публичный API модуля alpha: DTO archive type manifest и отказа плагина."""

from __future__ import annotations

from hellen_axis.psi.contracts.alpha import ARCHIVE_ID_AXIS_NAME as ARCHIVE_ID_AXIS_NAME
from hellen_axis.psi.contracts.alpha import EntityKey as EntityKey
from hellen_axis.psi.contracts.alpha import validate_archive_id as validate_archive_id

from hellen_agora.alpha.public.archive import ARCHIVE_TYPE_CONTRACT as ARCHIVE_TYPE_CONTRACT
from hellen_agora.alpha.public.archive import (
    ARCHIVE_TYPE_CONTRACT_RANGE as ARCHIVE_TYPE_CONTRACT_RANGE,
)
from hellen_agora.alpha.public.archive import CORE_AXES as CORE_AXES
from hellen_agora.alpha.public.archive import CORE_AXIS_NAMES as CORE_AXIS_NAMES
from hellen_agora.alpha.public.archive import CORE_PARENT as CORE_PARENT
from hellen_agora.alpha.public.archive import CORE_PARENT_AXIS as CORE_PARENT_AXIS
from hellen_agora.alpha.public.archive import CORE_PARENT_AXIS_NAME as CORE_PARENT_AXIS_NAME
from hellen_agora.alpha.public.archive import ArchiveActor as ArchiveActor
from hellen_agora.alpha.public.archive import ArchivePermissionError as ArchivePermissionError
from hellen_agora.alpha.public.archive import ArchiveScope as ArchiveScope
from hellen_agora.alpha.public.archive import ArchiveTypeManifest as ArchiveTypeManifest
from hellen_agora.alpha.public.archive import ArchiveValidationError as ArchiveValidationError
from hellen_agora.alpha.public.archive import CommandContext as CommandContext
from hellen_agora.alpha.public.archive import DynamicKindSpec as DynamicKindSpec
from hellen_agora.alpha.public.archive_catalog import ARCHIVE_CARD_AXES as ARCHIVE_CARD_AXES
from hellen_agora.alpha.public.archive_catalog import ARCHIVE_CARD_KIND as ARCHIVE_CARD_KIND
from hellen_agora.alpha.public.archive_catalog import ARCHIVE_CARD_KIND_ID as ARCHIVE_CARD_KIND_ID
from hellen_agora.alpha.public.archive_catalog import (
    ARCHIVE_CARD_KIND_POLICY as ARCHIVE_CARD_KIND_POLICY,
)
from hellen_agora.alpha.public.archive_catalog import ARCHIVE_CARD_MANIFEST as ARCHIVE_CARD_MANIFEST
from hellen_agora.alpha.public.archive_catalog import (
    ARCHIVE_CARD_NAMESPACE as ARCHIVE_CARD_NAMESPACE,
)
from hellen_agora.alpha.public.archive_catalog import (
    ARCHIVE_CATALOG_ARCHIVE_ID as ARCHIVE_CATALOG_ARCHIVE_ID,
)
from hellen_agora.alpha.public.archive_catalog import ARCHIVE_CATALOG_AXES as ARCHIVE_CATALOG_AXES
from hellen_agora.alpha.public.archive_catalog import ARCHIVE_CATALOG_ID as ARCHIVE_CATALOG_ID
from hellen_agora.alpha.public.archive_catalog import (
    ARCHIVE_CATALOG_KIND_POLICY as ARCHIVE_CATALOG_KIND_POLICY,
)
from hellen_agora.alpha.public.archive_catalog import (
    ARCHIVE_CATALOG_MANIFEST as ARCHIVE_CATALOG_MANIFEST,
)
from hellen_agora.alpha.public.archive_catalog import (
    ARCHIVE_CATALOG_META_NAMESPACE as ARCHIVE_CATALOG_META_NAMESPACE,
)
from hellen_agora.alpha.public.archive_catalog import (
    ARCHIVE_CATALOG_NAMESPACE as ARCHIVE_CATALOG_NAMESPACE,
)
from hellen_agora.alpha.public.archive_catalog import ARCHIVE_CATALOG_TYPE as ARCHIVE_CATALOG_TYPE
from hellen_agora.alpha.public.archive_catalog import (
    ARCHIVE_CATALOG_TYPE_ID as ARCHIVE_CATALOG_TYPE_ID,
)
from hellen_agora.alpha.public.archive_catalog import CATALOG_ARCHIVE_ID as CATALOG_ARCHIVE_ID
from hellen_agora.alpha.public.archive_catalog import CATALOG_NAMESPACE as CATALOG_NAMESPACE
from hellen_agora.alpha.public.archive_catalog import (
    RESERVED_CATALOG_ARCHIVE_ID as RESERVED_CATALOG_ARCHIVE_ID,
)
from hellen_agora.alpha.public.archive_catalog import (
    SYSTEM_CATALOG_ARCHIVE_ID as SYSTEM_CATALOG_ARCHIVE_ID,
)
from hellen_agora.alpha.public.archive_catalog import archive_card_manifest as archive_card_manifest
from hellen_agora.alpha.public.archive_catalog import (
    archive_catalog_manifest as archive_catalog_manifest,
)
from hellen_agora.alpha.public.archive_catalog import (
    is_reserved_archive_id as is_reserved_archive_id,
)
from hellen_agora.alpha.public.archive_catalog import manifest as manifest
from hellen_agora.alpha.public.identity import ARCHIVE_ID_MAX_LENGTH as ARCHIVE_ID_MAX_LENGTH
from hellen_agora.alpha.public.identity import ARCHIVE_ID_RE as ARCHIVE_ID_RE
from hellen_agora.alpha.public.identity import ARCHIVE_URI_PREFIX as ARCHIVE_URI_PREFIX
from hellen_agora.alpha.public.identity import CARD_DERIVED_FIELDS as CARD_DERIVED_FIELDS
from hellen_agora.alpha.public.identity import CARD_IMMUTABLE_FIELDS as CARD_IMMUTABLE_FIELDS
from hellen_agora.alpha.public.identity import CARD_MUTABLE_FIELDS as CARD_MUTABLE_FIELDS
from hellen_agora.alpha.public.identity import DEFAULT_ARCHIVE_ID as DEFAULT_ARCHIVE_ID
from hellen_agora.alpha.public.identity import (
    DEFAULT_LEGACY_ARCHIVE_ID as DEFAULT_LEGACY_ARCHIVE_ID,
)
from hellen_agora.alpha.public.identity import (
    DEFAULT_LEGACY_OBJECT_KIND as DEFAULT_LEGACY_OBJECT_KIND,
)
from hellen_agora.alpha.public.identity import LEGACY_ARCHIVE_ID as LEGACY_ARCHIVE_ID
from hellen_agora.alpha.public.identity import LEGACY_ENTITY_URI_PREFIX as LEGACY_ENTITY_URI_PREFIX
from hellen_agora.alpha.public.identity import LEGACY_OBJECT_KIND as LEGACY_OBJECT_KIND
from hellen_agora.alpha.public.identity import OBJECT_ID_MAX_LENGTH as OBJECT_ID_MAX_LENGTH
from hellen_agora.alpha.public.identity import TYPE_ID_RE as TYPE_ID_RE
from hellen_agora.alpha.public.identity import ArchiveCard as ArchiveCard
from hellen_agora.alpha.public.identity import ArchiveCardStatus as ArchiveCardStatus
from hellen_agora.alpha.public.identity import ArchiveId as ArchiveId
from hellen_agora.alpha.public.identity import ArchiveStatus as ArchiveStatus
from hellen_agora.alpha.public.identity import CardStatus as CardStatus
from hellen_agora.alpha.public.identity import ObjectRef as ObjectRef
from hellen_agora.alpha.public.plugins import RejectedPlugin as RejectedPlugin

__all__ = [
    "CORE_AXES",
    "CORE_AXIS_NAMES",
    "CORE_PARENT",
    "CORE_PARENT_AXIS",
    "CORE_PARENT_AXIS_NAME",
    "ARCHIVE_ID_AXIS_NAME",
    "EntityKey",
    "validate_archive_id",
    "CATALOG_NAMESPACE",
    "ARCHIVE_CARD_NAMESPACE",
    "ARCHIVE_CATALOG_ARCHIVE_ID",
    "ARCHIVE_CARD_AXES",
    "ARCHIVE_CARD_KIND",
    "ARCHIVE_CARD_KIND_ID",
    "ARCHIVE_CARD_KIND_POLICY",
    "ARCHIVE_CARD_MANIFEST",
    "ARCHIVE_CATALOG_AXES",
    "ARCHIVE_CATALOG_ID",
    "ARCHIVE_CATALOG_KIND_POLICY",
    "ARCHIVE_CATALOG_MANIFEST",
    "ARCHIVE_CATALOG_META_NAMESPACE",
    "ARCHIVE_CATALOG_NAMESPACE",
    "ARCHIVE_CATALOG_TYPE",
    "ARCHIVE_CATALOG_TYPE_ID",
    "CATALOG_ARCHIVE_ID",
    "RESERVED_CATALOG_ARCHIVE_ID",
    "SYSTEM_CATALOG_ARCHIVE_ID",
    "archive_card_manifest",
    "archive_catalog_manifest",
    "is_reserved_archive_id",
    "manifest",
    "ARCHIVE_ID_MAX_LENGTH",
    "ARCHIVE_ID_RE",
    "ARCHIVE_URI_PREFIX",
    "CARD_DERIVED_FIELDS",
    "CARD_IMMUTABLE_FIELDS",
    "CARD_MUTABLE_FIELDS",
    "DEFAULT_ARCHIVE_ID",
    "DEFAULT_LEGACY_ARCHIVE_ID",
    "DEFAULT_LEGACY_OBJECT_KIND",
    "LEGACY_ARCHIVE_ID",
    "LEGACY_ENTITY_URI_PREFIX",
    "LEGACY_OBJECT_KIND",
    "OBJECT_ID_MAX_LENGTH",
    "TYPE_ID_RE",
    "ArchiveCard",
    "ArchiveCardStatus",
    "ArchiveId",
    "ArchiveStatus",
    "CardStatus",
    "ObjectRef",
    "ARCHIVE_TYPE_CONTRACT",
    "ARCHIVE_TYPE_CONTRACT_RANGE",
    "ArchiveActor",
    "ArchivePermissionError",
    "ArchiveScope",
    "ArchiveTypeManifest",
    "ArchiveValidationError",
    "CommandContext",
    "DynamicKindSpec",
    "RejectedPlugin",
]
