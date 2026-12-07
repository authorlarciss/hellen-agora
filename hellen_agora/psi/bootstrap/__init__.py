"""Сборка шлюза: реестр плагинов, провайдер и каркасное приложение."""

from __future__ import annotations

from pathlib import Path

from hellen_agora.psi.application import Application
from hellen_agora.psi.context import Context
from hellen_agora.psi.contracts.beta import PluginRegistry
from hellen_agora.psi.contracts.delta import AgoraResolver
from hellen_agora.psi.contracts.gamma import AgoraApi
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


def build_application(level: str = "INFO") -> Application:
    """Собрать каркасное приложение: контекст и журналирование."""
    context = Context()
    setup_logging(LoggingConfig(level=level))
    return Application(context)


__all__ = ["build_api", "build_application"]
