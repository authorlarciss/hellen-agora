"""tau/alpha: namespace/type manifest DTO."""

from __future__ import annotations

import pytest

from hellen_agora.psi.contracts.alpha import (
    ARCHIVE_TYPE_CONTRACT,
    ArchiveTypeManifest,
)


def test_manifest_namespace_and_canonical_ids() -> None:
    manifest = ArchiveTypeManifest(
        namespace="hellen",
        type_id="agent",
        first_party=True,
        object_kinds=("session", "turn"),
        axis_ids=("title",),
    )
    assert manifest.canonical_type == "hellen.agent"
    assert manifest.canonical_kind("session") == "hellen.agent.session"
    assert manifest.canonical_axis("title") == "hellen.agent.title"
    assert manifest.requires_contract == ARCHIVE_TYPE_CONTRACT or "1" in manifest.requires_contract


def test_third_party_namespace() -> None:
    manifest = ArchiveTypeManifest(namespace="acme", type_id="notes")
    assert manifest.canonical_type == "acme.notes"
    assert manifest.first_party is False


@pytest.mark.parametrize(
    "kwargs",
    [
        {"namespace": "hellen", "type_id": "agent"},
        {"namespace": "Bad", "type_id": "agent"},
        {"namespace": "acme", "type_id": "Bad"},
        {"namespace": "acme", "type_id": "notes", "object_kinds": ("note", "note")},
        {"namespace": "acme", "type_id": "notes", "axis_ids": ("bad id",)},
        {"namespace": "acme", "type_id": "notes", "version": " "},
        {"namespace": "acme", "type_id": "notes", "requires_contract": " "},
    ],
)
def test_manifest_rejects_invalid(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        ArchiveTypeManifest(**kwargs)  # type: ignore[arg-type]


def test_command_context_scopes_and_actor() -> None:
    from hellen_agora.psi.contracts.alpha import (
        ArchiveActor,
        ArchivePermissionError,
        ArchiveScope,
        CommandContext,
    )

    ctx = CommandContext(actor=ArchiveActor.AGENT, scopes=frozenset({ArchiveScope.APPEND}))
    assert ctx.allows(ArchiveScope.APPEND)
    assert not ctx.allows(ArchiveScope.WRITE)
    with pytest.raises(ArchivePermissionError):
        ctx.require(ArchiveScope.WRITE)
    with pytest.raises(ValueError):
        CommandContext(actor="unknown")  # type: ignore[arg-type]
