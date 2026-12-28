"""Сборка archive engine/API и каркасного приложения."""

from __future__ import annotations

from hellen_storage.psi.contracts.alpha import IStorageEngine
from hellen_storage.psi.contracts.delta import StorageResolver

from hellen_agora.psi.application import Application
from hellen_agora.psi.context import Context
from hellen_agora.psi.contracts.alpha import ARCHIVE_TYPE_CONTRACT, ARCHIVE_TYPE_CONTRACT_RANGE
from hellen_agora.psi.contracts.beta import (
    ARCHIVE_CATALOG_MANIFEST,
    ArchiveCatalog,
    ArchiveEngine,
    ArchiveTypeRegistry,
)
from hellen_agora.psi.contracts.delta import StorageAdapter
from hellen_agora.psi.contracts.gamma import ArchiveApi
from hellen_agora.psi.contracts.sigma import LoggingConfig, setup_logging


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


def build_archive_catalog(
    engine: ArchiveEngine | None = None,
    storage: IStorageEngine | None = None,
) -> ArchiveCatalog:
    """Собрать archive catalog поверх ArchiveEngine/hellen-storage."""
    if engine is not None:
        return ArchiveCatalog(engine)
    registry = ArchiveTypeRegistry(builtins=[ARCHIVE_CATALOG_MANIFEST])
    actual_engine = build_archive_engine(registry=registry, storage=storage)
    return ArchiveCatalog(actual_engine)


def build_archive_api(engine: ArchiveEngine | None = None) -> ArchiveApi:
    """Собрать read-only Archive HTTP API поверх ArchiveEngine."""
    return ArchiveApi(engine or build_archive_engine())


def build_application(level: str = "INFO") -> Application:
    """Собрать каркасное приложение: контекст и журналирование."""
    context = Context()
    setup_logging(LoggingConfig(level=level))
    return Application(context)


__all__ = [
    "build_archive_api",
    "build_archive_catalog",
    "build_archive_engine",
    "build_application",
]
