"""Сборка шлюза: реестр плагинов, провайдер и каркасное приложение."""

from __future__ import annotations

from pathlib import Path

from hellen_storage.psi.contracts.alpha import IStorageEngine
from hellen_storage.psi.contracts.delta import StorageResolver

from hellen_agora.psi.application import Application
from hellen_agora.psi.context import Context
from hellen_agora.psi.contracts.alpha import ARCHIVE_TYPE_CONTRACT, ARCHIVE_TYPE_CONTRACT_RANGE
from hellen_agora.psi.contracts.beta import ArchiveEngine, ArchiveTypeRegistry, PluginRegistry
from hellen_agora.psi.contracts.delta import AgoraResolver, StorageAdapter
from hellen_agora.psi.contracts.gamma import AgoraApi, ArchiveApi
from hellen_agora.psi.contracts.mu import CORE_CONTRACT, CORE_CONTRACT_RANGE
from hellen_agora.psi.contracts.sigma import LoggingConfig, setup_logging


def build_api(root: Path | str) -> AgoraApi:
    """Собрать API v1 поверх встроенного провайдера летописи."""
    registry = PluginRegistry(
        core_contract=CORE_CONTRACT,
        product_range=CORE_CONTRACT_RANGE,
        builtins=AgoraResolver().builtin_manifests(),
    )
    provider = registry.create("ledger", {"root": root})
    return AgoraApi(registry, provider, "ledger")


def build_archive_engine(
    registry: ArchiveTypeRegistry | None = None,
    storage: IStorageEngine | None = None,
) -> ArchiveEngine:
    """Собрать базовый archive engine поверх hellen-storage."""
    actual_registry = registry or ArchiveTypeRegistry(
        core_contract=ARCHIVE_TYPE_CONTRACT,
        product_range=ARCHIVE_TYPE_CONTRACT_RANGE,
    )
    actual_storage = storage or StorageResolver().make_memory_storage()
    return ArchiveEngine(actual_registry, StorageAdapter(actual_storage))


def build_archive_api(engine: ArchiveEngine | None = None) -> ArchiveApi:
    """Собрать read-only Archive HTTP API поверх ArchiveEngine."""
    return ArchiveApi(engine or build_archive_engine())


def build_application(level: str = "INFO") -> Application:
    """Собрать каркасное приложение: контекст и журналирование."""
    context = Context()
    setup_logging(LoggingConfig(level=level))
    return Application(context)


__all__ = ["build_api", "build_archive_api", "build_archive_engine", "build_application"]
