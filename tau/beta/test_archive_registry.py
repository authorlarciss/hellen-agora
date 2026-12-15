"""tau/beta: registry archive.type plugins."""

from __future__ import annotations

from typing import Any

import pytest

from hellen_agora.psi.contracts.alpha import ArchiveTypeManifest
from hellen_agora.psi.contracts.beta import (
    ARCHIVE_TYPE_ENTRY_GROUP,
    ArchiveTypeRegistry,
    UnknownArchiveTypeError,
    discover_archive_types,
)


class FakeEntryPoint:
    def __init__(self, name: str, group: str, loaded: Any, error: Exception | None = None):
        self.name = name
        self.group = group
        self._loaded = loaded
        self._error = error

    def load(self) -> Any:
        if self._error is not None:
            raise self._error
        return self._loaded


def manifest(namespace: str = "acme", type_id: str = "notes", **kwargs: Any) -> ArchiveTypeManifest:
    return ArchiveTypeManifest(namespace=namespace, type_id=type_id, **kwargs)


def test_discover_and_get() -> None:
    point = FakeEntryPoint(
        "notes",
        ARCHIVE_TYPE_ENTRY_GROUP,
        {
            "namespace": "acme",
            "type_id": "notes",
            "requires_contract": ">=1,<2",
            "object_kinds": ["note"],
            "axis_ids": ["title"],
        },
    )
    state = discover_archive_types([point])
    assert [item.canonical_type for item in state.available] == ["acme.notes"]
    assert state.rejected == ()
    registry = ArchiveTypeRegistry([point])
    assert registry.get("acme.notes").object_kinds == ("note",)
    assert registry.by_namespace("acme")[0].canonical_type == "acme.notes"


def test_builtin_and_duplicate_rejected() -> None:
    first = manifest("hellen", "agent", first_party=True)
    second = manifest("hellen", "agent", first_party=True)
    state = discover_archive_types([], builtins=[first, second])
    assert [item.canonical_type for item in state.available] == ["hellen.agent"]
    assert state.rejected[0].reason == "duplicate archive type"


def test_incompatible_contract_and_bad_mapping() -> None:
    incompatible = manifest("acme", "new", requires_contract=">=2,<3")
    invalid = FakeEntryPoint("bad", ARCHIVE_TYPE_ENTRY_GROUP, {"namespace": "acme"})
    broken = FakeEntryPoint("broken", ARCHIVE_TYPE_ENTRY_GROUP, None, RuntimeError("boom"))
    state = discover_archive_types([invalid, broken], builtins=[incompatible])
    assert state.available == ()
    reasons = {item.name: item.reason for item in state.rejected}
    assert "requires contract" in reasons["acme.new"]
    assert "namespace" in reasons["bad"]
    assert "import failed" in reasons["broken"]


def test_callable_manifest_and_unknown() -> None:
    point = FakeEntryPoint(
        "callable", ARCHIVE_TYPE_ENTRY_GROUP, lambda: manifest("acme", "callable")
    )
    registry = ArchiveTypeRegistry([point])
    assert registry.get("acme.callable").canonical_type == "acme.callable"
    with pytest.raises(UnknownArchiveTypeError):
        registry.get("acme.missing")


def test_disable_enable_lifecycle() -> None:
    registry = ArchiveTypeRegistry([], builtins=[manifest("acme", "notes")])
    assert [item.canonical_type for item in registry.available] == ["acme.notes"]
    registry.disable("acme.notes")
    assert registry.available == ()
    assert [item.canonical_type for item in registry.disabled] == ["acme.notes"]
    with pytest.raises(UnknownArchiveTypeError):
        registry.get("acme.notes")
    registry.enable("acme.notes")
    assert registry.get("acme.notes").canonical_type == "acme.notes"


def test_mapping_with_axes_and_policies() -> None:
    from hellen_axis.psi.contracts.alpha import (
        AxisDefinition,
        AxisKind,
        Kind,
        KindPolicy,
        MutationMode,
    )

    point = FakeEntryPoint(
        "typed",
        ARCHIVE_TYPE_ENTRY_GROUP,
        {
            "namespace": "acme",
            "type_id": "typed",
            "object_kinds": ["turn"],
            "axes": [AxisDefinition(name="title", kind=AxisKind.TEXT)],
            "kind_policies": [KindPolicy(kind=Kind("turn"), mutation=MutationMode.APPEND_ONLY)],
        },
    )
    registry = ArchiveTypeRegistry([point])
    manifest = registry.get("acme.typed")
    assert manifest.canonical_axes[0].name == "acme.typed.title"
    assert manifest.canonical_kind_policies[0].kind == Kind("acme.typed.turn")
