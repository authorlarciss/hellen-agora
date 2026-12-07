"""Встроенный provider-плагин: летопись через bridge."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from hellen_agora.psi.contracts.alpha import PluginKind, PluginManifest

#: Контракт модели, который понимает bridge.
REQUIRES_MODEL_CONTRACT = ">=9,<10"


def _ledger_provider(options: Mapping[str, Any]) -> Any:
    root = options.get("root")
    if root is None:
        raise ValueError("ledger provider requires options.root")
    from hellen_bridge.psi.bootstrap import build_provider

    return build_provider(root)


def ledger_provider_manifest() -> PluginManifest:
    """Манифест встроенного provider'а поверх летописи."""
    return PluginManifest(
        name="ledger",
        kind=PluginKind.PROVIDER,
        requires_contract=REQUIRES_MODEL_CONTRACT,
        factory=_ledger_provider,
    )


def builtin_manifests() -> tuple[PluginManifest, ...]:
    """Встроенные модули продукта."""
    return (ledger_provider_manifest(),)


__all__ = ["REQUIRES_MODEL_CONTRACT", "builtin_manifests", "ledger_provider_manifest"]
