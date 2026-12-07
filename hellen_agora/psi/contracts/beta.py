"""Контракт для внешнего использования."""

from hellen_agora.beta.public import ENTRY_GROUPS as ENTRY_GROUPS
from hellen_agora.beta.public import EntryPointLike as EntryPointLike
from hellen_agora.beta.public import PluginRegistry as PluginRegistry
from hellen_agora.beta.public import RegistryState as RegistryState
from hellen_agora.beta.public import UnknownPluginError as UnknownPluginError
from hellen_agora.beta.public import discover as discover

__all__ = [
    "ENTRY_GROUPS",
    "EntryPointLike",
    "PluginRegistry",
    "RegistryState",
    "UnknownPluginError",
    "discover",
]
