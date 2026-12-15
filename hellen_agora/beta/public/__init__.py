"""Публичный API модуля beta: реестр плагинов."""

from __future__ import annotations

from hellen_agora.beta.public.archive_engine import ArchiveEngine as ArchiveEngine
from hellen_agora.beta.public.archive_engine import ArchiveStorage as ArchiveStorage
from hellen_agora.beta.public.archive_registry import (
    ARCHIVE_TYPE_ENTRY_GROUP as ARCHIVE_TYPE_ENTRY_GROUP,
)
from hellen_agora.beta.public.archive_registry import (
    ArchiveTypeDisabledError as ArchiveTypeDisabledError,
)
from hellen_agora.beta.public.archive_registry import ArchiveTypeRegistry as ArchiveTypeRegistry
from hellen_agora.beta.public.archive_registry import (
    ArchiveTypeRegistryState as ArchiveTypeRegistryState,
)
from hellen_agora.beta.public.archive_registry import (
    UnknownArchiveTypeError as UnknownArchiveTypeError,
)
from hellen_agora.beta.public.archive_registry import (
    discover_archive_types as discover_archive_types,
)
from hellen_agora.beta.public.registry import ENTRY_GROUPS as ENTRY_GROUPS
from hellen_agora.beta.public.registry import EntryPointLike as EntryPointLike
from hellen_agora.beta.public.registry import PluginRegistry as PluginRegistry
from hellen_agora.beta.public.registry import RegistryState as RegistryState
from hellen_agora.beta.public.registry import UnknownPluginError as UnknownPluginError
from hellen_agora.beta.public.registry import discover as discover

__all__ = [
    "ARCHIVE_TYPE_ENTRY_GROUP",
    "ArchiveTypeDisabledError",
    "ArchiveEngine",
    "ArchiveStorage",
    "ArchiveTypeRegistry",
    "ArchiveTypeRegistryState",
    "UnknownArchiveTypeError",
    "discover_archive_types",
    "ENTRY_GROUPS",
    "EntryPointLike",
    "PluginRegistry",
    "RegistryState",
    "UnknownPluginError",
    "discover",
]
