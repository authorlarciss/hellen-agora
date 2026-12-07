"""tau/mu: версия пакета читается из контракта и с корня пакета."""

from __future__ import annotations

import hellen_agora
from hellen_agora.psi.contracts.mu import CONTRACT_VERSION, CORE_CONTRACT, __version__


def test_version() -> None:
    assert __version__


def test_contract_versions() -> None:
    assert CONTRACT_VERSION == 1
    assert CORE_CONTRACT == "9"


def test_package_root_exports_version() -> None:
    assert hellen_agora.__version__ == __version__
