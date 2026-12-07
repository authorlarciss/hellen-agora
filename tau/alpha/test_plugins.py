"""tau/alpha: DTO плагинов."""

from __future__ import annotations

import pytest

from hellen_agora.psi.contracts.alpha import PluginKind, PluginManifest, RejectedPlugin


def test_manifest_validation_and_describe() -> None:
    manifest = PluginManifest(
        name="ledger",
        kind=PluginKind.PROVIDER,
        requires_contract=">=9,<10",
        factory=lambda options: options,
    )
    assert manifest.kind is PluginKind.PROVIDER
    assert "ledger" in manifest.describe()
    with pytest.raises(ValueError):
        PluginManifest(
            name=" ", kind=PluginKind.PROVIDER, requires_contract=">=9", factory=lambda o: o
        )
    with pytest.raises(ValueError):
        PluginManifest(
            name="x", kind=PluginKind.PROVIDER, requires_contract=" ", factory=lambda o: o
        )


def test_rejected_plugin() -> None:
    rejected = RejectedPlugin(name="bad", kind="provider", reason="no contract")
    assert "no contract" in rejected.describe()
    with pytest.raises(ValueError):
        RejectedPlugin(name="bad", kind="provider", reason=" ")
