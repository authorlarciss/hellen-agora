"""tau/beta: реестр плагинов — манифест, контракт, rejected."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest

from hellen_agora.psi.contracts.alpha import PluginKind, PluginManifest
from hellen_agora.psi.contracts.beta import (
    PluginRegistry,
    UnknownPluginError,
    discover,
)

CORE = "9"
RANGE = ">=9,<10"


class FakeEntryPoint:
    def __init__(self, name: str, group: str, loaded: Any = None, error: Exception | None = None):
        self.name = name
        self.group = group
        self._loaded = loaded
        self._error = error

    def load(self) -> Any:
        if self._error is not None:
            raise self._error
        return self._loaded


def _manifest(name: str = "ledger", requires: str = ">=9,<10") -> PluginManifest:
    return PluginManifest(
        name=name,
        kind=PluginKind.PROVIDER,
        requires_contract=requires,
        factory=lambda options: options,
    )


def test_discover_valid_mapping_and_create() -> None:
    point = FakeEntryPoint(
        "ledger",
        "hellen.provider",
        {"requires_contract": ">=9,<10", "factory": lambda options: dict(options)},
    )
    state = discover([point], core_contract=CORE, product_range=RANGE)
    assert [manifest.name for manifest in state.available] == ["ledger"]
    assert state.rejected == ()
    registry = PluginRegistry([point], core_contract=CORE, product_range=RANGE)
    assert registry.create("ledger", {"root": "/tmp"}) == {"root": "/tmp"}


def test_discover_rejects_missing_contract_and_import_errors() -> None:
    missing = FakeEntryPoint("no-contract", "hellen.provider", {"factory": lambda o: o})
    broken = FakeEntryPoint("broken", "hellen.provider", error=RuntimeError("boom"))
    state = discover([missing, broken], core_contract=CORE, product_range=RANGE)
    assert state.available == ()
    reasons = {item.name: item.reason for item in state.rejected}
    assert "requires_contract" in reasons["no-contract"]
    assert "import failed" in reasons["broken"]


def test_discover_rejects_incompatible_and_invalid_contract() -> None:
    incompatible = FakeEntryPoint(
        "new", "hellen.provider", {"requires_contract": ">=10,<11", "factory": lambda o: o}
    )
    invalid = FakeEntryPoint(
        "bad", "hellen.provider", {"requires_contract": "not-a-spec", "factory": lambda o: o}
    )
    state = discover([incompatible, invalid], core_contract=CORE, product_range=RANGE)
    reasons = {item.name: item.reason for item in state.rejected}
    assert "kernel provides 9" in reasons["new"]
    assert "invalid requires_contract" in reasons["bad"]


def test_discover_rejects_duplicates_and_unsupported_groups() -> None:
    first = _manifest("ledger")
    second = _manifest("ledger")
    other = FakeEntryPoint(
        "log", "other.group", {"requires_contract": ">=9,<10", "factory": lambda o: o}
    )
    state = discover([other], core_contract=CORE, product_range=RANGE, builtins=[first, second])
    assert [manifest.name for manifest in state.available] == ["ledger"]
    assert state.rejected[0].reason == "duplicate plugin name"


def test_registry_get_and_unknown() -> None:
    registry = PluginRegistry([], core_contract=CORE, product_range=RANGE, builtins=[_manifest()])
    assert registry.get("ledger").name == "ledger"
    with pytest.raises(UnknownPluginError):
        registry.get("missing")


def test_mapping_factory_can_be_called() -> None:
    def factory(options: Mapping[str, Any]) -> str:
        return str(options["value"])

    point = FakeEntryPoint(
        "callable",
        "hellen.provider",
        lambda: {"requires_contract": ">=9,<10", "factory": factory},
    )
    registry = PluginRegistry([point], core_contract=CORE, product_range=RANGE)
    assert registry.create("callable", {"value": 42}) == "42"
