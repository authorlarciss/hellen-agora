"""Публичный API модуля beta: реестр плагинов."""

from __future__ import annotations

from hellen_agora.beta.public.registry import ENTRY_GROUPS as ENTRY_GROUPS
from hellen_agora.beta.public.registry import EntryPointLike as EntryPointLike
from hellen_agora.beta.public.registry import PluginRegistry as PluginRegistry
from hellen_agora.beta.public.registry import RegistryState as RegistryState
from hellen_agora.beta.public.registry import UnknownPluginError as UnknownPluginError
from hellen_agora.beta.public.registry import discover as discover

__all__ = [
    "ENTRY_GROUPS",
    "EntryPointLike",
    "PluginRegistry",
    "RegistryState",
    "UnknownPluginError",
    "discover",
]
