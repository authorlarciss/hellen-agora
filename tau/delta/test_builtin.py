"""tau/delta: встроенный provider-плагин и резолвер."""

from __future__ import annotations

from pathlib import Path

import pytest
from hellen_axis.psi.contracts.delta import IProvider

from hellen_agora.delta._internal.builtin import (
    REQUIRES_MODEL_CONTRACT,
    builtin_manifests,
    ledger_provider_manifest,
)
from hellen_agora.delta.public import AgoraResolver
from hellen_agora.psi.contracts.alpha import PluginKind


def test_manifest_is_provider_with_contract() -> None:
    manifest = ledger_provider_manifest()
    assert manifest.kind is PluginKind.PROVIDER
    assert manifest.requires_contract == REQUIRES_MODEL_CONTRACT


def test_factory_requires_root() -> None:
    manifest = ledger_provider_manifest()
    with pytest.raises(ValueError, match="root"):
        manifest.factory({})


def test_factory_builds_provider(tmp_path: Path) -> None:
    provider = ledger_provider_manifest().factory({"root": tmp_path})
    assert isinstance(provider, IProvider)
    assert provider.describe().startswith("ledger:")


def test_resolver_returns_builtins() -> None:
    manifests = AgoraResolver().builtin_manifests()
    assert [manifest.name for manifest in manifests] == ["ledger"]
    assert manifests == builtin_manifests()
