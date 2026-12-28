"""tau/alpha: ADR-0013 archive identity and archive card DTOs."""

from __future__ import annotations

import json
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta

import pytest
from hellen_axis.psi.contracts.alpha import EntityId

from hellen_agora.alpha.public import (
    ARCHIVE_URI_PREFIX,
    CARD_DERIVED_FIELDS,
    CARD_IMMUTABLE_FIELDS,
    CARD_MUTABLE_FIELDS,
    DEFAULT_LEGACY_ARCHIVE_ID,
    DEFAULT_LEGACY_OBJECT_KIND,
    LEGACY_ARCHIVE_ID,
    ArchiveCard,
    ArchiveCardStatus,
    ArchiveId,
    ArchiveStatus,
    ObjectRef,
)
from hellen_agora.beta.public import (
    ArchiveCard as BetaArchiveCard,
)
from hellen_agora.beta.public import (
    ArchiveId as BetaArchiveId,
)
from hellen_agora.psi.contracts.alpha import (
    ArchiveCard as ContractArchiveCard,
)
from hellen_agora.psi.contracts.alpha import (
    ArchiveId as ContractArchiveId,
)
from hellen_agora.psi.contracts.alpha import (
    ObjectRef as ContractObjectRef,
)
from hellen_agora.psi.contracts.beta import (
    ArchiveCard as BetaContractArchiveCard,
)
from hellen_agora.psi.contracts.beta import (
    ObjectRef as BetaContractObjectRef,
)

NOW = datetime(2026, 1, 1, tzinfo=UTC)
LATER = NOW + timedelta(minutes=5)


def _card(**overrides: object) -> ArchiveCard:
    data: dict[str, object] = {
        "archive_id": ArchiveId("arc-1"),
        "title": "Work archive",
        "description": "Main archive",
        "primary_type_id": "hellen.session",
        "type_version": "1.2.3",
        "config_rev": 4,
        "owner": "participant:alice",
        "tags": ("work", "important"),
        "favorite": True,
        "icon": "folder",
        "color": "#336699",
        "status": ArchiveCardStatus.ACTIVE,
        "created_at": NOW,
        "updated_at": LATER,
        "last_opened_at": LATER + timedelta(minutes=1),
        "object_count": 7,
        "storage_bytes": 4096,
    }
    data.update(overrides)
    return ArchiveCard(**data)  # type: ignore[arg-type]


def test_archive_id_parse_serialize_validation_and_legacy() -> None:
    aid = ArchiveId("archive_1")
    assert aid.value == "archive_1"
    assert str(aid) == "archive_1"
    assert aid.serialize() == "archive_1"
    assert aid == "archive_1"
    assert aid == ArchiveId("archive_1")
    assert hash(aid) == hash(ArchiveId("archive_1"))
    assert ArchiveId.parse("arc-2:blue") == ArchiveId("arc-2:blue")
    assert ArchiveId.parse({"value": "arc-dict"}) == ArchiveId("arc-dict")
    assert ArchiveId.parse({"archive_id": "arc-alias"}) == ArchiveId("arc-alias")
    assert ArchiveId.from_dict({"id": "arc-id"}) == ArchiveId("arc-id")
    assert ArchiveId.from_str("arc-str") == ArchiveId("arc-str")
    assert ArchiveId.coerce(ArchiveId("arc-coerce")) == ArchiveId("arc-coerce")
    assert ArchiveId.parse(aid.to_dict()) == aid
    assert ArchiveId.parse(aid.serialize()) == aid
    assert ArchiveId.from_legacy(EntityId("legacy-entity")) == DEFAULT_LEGACY_ARCHIVE_ID
    assert DEFAULT_LEGACY_ARCHIVE_ID == LEGACY_ARCHIVE_ID == "legacy"
    assert ArchiveId.legacy() == DEFAULT_LEGACY_ARCHIVE_ID
    assert sorted([ArchiveId("b"), ArchiveId("a")]) == [ArchiveId("a"), ArchiveId("b")]
    assert ArchiveId("a") != ArchiveId("b")
    assert ArchiveId("a") != "b"
    assert ArchiveId("a") != 123

    for bad in (
        "",
        " ",
        " arc",
        "arc ",
        "arc/1",
        "arc 1",
        "arc?x",
        "arc#x",
        ".hidden",
        "-leading",
        "x" * 129,
        "arc\nid",
    ):
        with pytest.raises(ValueError):
            ArchiveId(bad)
    with pytest.raises(ValueError):
        ArchiveId.parse({})
    with pytest.raises(ValueError):
        ArchiveId.parse({"value": 1})
    with pytest.raises(ValueError):
        ArchiveId(123)  # type: ignore[arg-type]


def test_object_ref_parse_serialize_uri_and_legacy_conversion() -> None:
    archive = ArchiveId("arc-1")
    ref = ObjectRef(
        archive_id=archive,
        kind="hellen.session.turn",
        object_id="turn-1",
    )
    assert ref.archive_id == archive
    assert ref.kind == "hellen.session.turn"
    assert ref.object_id == ref.id == "turn-1"
    assert ref.identity == ("arc-1", "hellen.session.turn", "turn-1")
    assert ref.local_key == ref.archive_object_key == ref.collision_key == ("arc-1", "turn-1")
    assert ref.to_dict() == {
        "archive_id": "arc-1",
        "kind": "hellen.session.turn",
        "object_id": "turn-1",
    }
    assert ObjectRef.from_dict(ref.to_dict()) == ref
    assert ObjectRef.parse(ref.to_dict()) == ref
    assert ObjectRef.parse([archive, "hellen.session.turn", "turn-1"]) == ref
    assert ObjectRef.parse(("arc-1", "hellen.session.turn", "turn-1")) == ref
    assert ObjectRef.parse(ref.serialize()) == ref
    assert ObjectRef.from_json(ref.to_json()) == ref
    assert json.loads(ref.to_json()) == ref.to_dict()
    assert ref.serialize().startswith(ARCHIVE_URI_PREFIX)
    assert ref.serialize() == ("hellen://archive/arc-1/hellen.session.turn/turn-1")
    assert ref.to_uri() == ref.canonical_uri == str(ref)
    assert ObjectRef.from_uri(ref.uri) == ref

    # Percent-encoded components round-trip without delimiter collisions.
    tricky = ObjectRef(
        archive_id="arc.safe",
        kind="hellen.session.turn",
        object_id="id/with:chars % ? #",
    )
    assert ObjectRef.parse(tricky.serialize()) == tricky
    assert "%2F" in tricky.serialize()
    unicode_ref = ObjectRef(
        archive_id="arc-1",
        kind="hellen.session.turn",
        object_id="объект-1",
    )
    assert ObjectRef.parse(unicode_ref.serialize()) == unicode_ref

    # Legacy EntityId -> same-archive shorthand with explicit context.
    legacy = ObjectRef.from_legacy(
        EntityId("turn-legacy"),
        "arc-legacy",
        "hellen.session.turn",
    )
    assert legacy == ObjectRef(
        archive_id="arc-legacy",
        kind="hellen.session.turn",
        object_id="turn-legacy",
    )
    assert legacy.to_legacy() == "turn-legacy"
    assert legacy.to_legacy_uri().endswith("/turn-legacy")
    assert (
        ObjectRef.parse(
            legacy.to_legacy_uri(),
            archive_id="arc-legacy",
            kind="hellen.session.turn",
        )
        == legacy
    )
    assert ObjectRef.from_legacy(
        "hellen://axis/entity/turn-uri",
        archive_id="arc-uri",
        kind="hellen.session.turn",
    ) == ObjectRef("arc-uri", "hellen.session.turn", "turn-uri")

    # Defaults fill old single-storage archive/kind; same-archive shorthand helpers.
    default_legacy = ObjectRef.from_legacy(EntityId("e-1"))
    assert default_legacy.archive_id == DEFAULT_LEGACY_ARCHIVE_ID
    assert default_legacy.kind == DEFAULT_LEGACY_OBJECT_KIND
    assert default_legacy.object_id == "e-1"
    assert default_legacy == ObjectRef.same_archive(
        DEFAULT_LEGACY_ARCHIVE_ID,
        DEFAULT_LEGACY_OBJECT_KIND,
        "e-1",
    )
    assert ObjectRef.from_shorthand(
        "e-2",
        archive_id="arc-1",
        kind="hellen.session.note",
    ) == ObjectRef("arc-1", "hellen.session.note", "e-2")
    assert (
        ObjectRef.parse(
            "e-3",
            archive_id="arc-1",
            kind="hellen.session.note",
        ).to_shorthand()
        == "e-3"
    )
    mapped = ObjectRef.from_legacy(
        {"object_id": "e-map"},
        archive_id="arc",
        kind="hellen.session.note",
    )
    assert mapped.object_id == "e-map"

    for bad in (
        {"archive_id": "arc-1", "kind": "hellen.session.turn"},
        {"archive_id": "arc-1", "object_id": "x"},
        {"kind": "hellen.session.turn", "object_id": "x"},
    ):
        with pytest.raises(ValueError):
            ObjectRef.parse(bad)
    with pytest.raises(ValueError):
        ObjectRef.parse(["a", "b"])
    with pytest.raises(ValueError):
        ObjectRef.parse("bare-id")
    with pytest.raises(ValueError):
        ObjectRef.from_uri("hellen://archive/a/b")
    with pytest.raises(ValueError):
        ObjectRef.from_uri("hellen://archive/a/b/c/d")
    with pytest.raises(ValueError):
        ObjectRef.from_uri("http://archive/a/b/c")
    with pytest.raises(ValueError):
        ObjectRef(archive_id="bad/id", kind="hellen.session.turn", object_id="x")
    with pytest.raises(ValueError):
        ObjectRef(archive_id="arc", kind="Bad-Kind", object_id="x")
    with pytest.raises(ValueError):
        ObjectRef(archive_id="arc", kind="hellen.session.turn", object_id="")
    with pytest.raises(ValueError):
        ObjectRef(archive_id="arc", kind="hellen.session.turn", object_id=" x ")


def test_object_ref_collision_safety_identity_triples() -> None:
    same_id_a = ObjectRef("arc-a", "hellen.session.turn", "shared-id")
    same_id_b = ObjectRef("arc-b", "hellen.session.turn", "shared-id")
    same_archive_other_kind = ObjectRef("arc-a", "hellen.session.note", "shared-id")
    same_archive_other_object = ObjectRef("arc-a", "hellen.session.turn", "other-id")

    # Same raw id is allowed across archives and identities stay distinct.
    assert same_id_a != same_id_b
    assert len({same_id_a, same_id_b, same_archive_other_kind}) == 3
    assert same_id_a.serialize() != same_id_b.serialize()
    # Same archive + object_id is archive-local collision key even if kind differs;
    # canonical identity still includes kind.
    assert same_id_a.local_key == same_archive_other_kind.local_key == ("arc-a", "shared-id")
    assert same_id_a != same_archive_other_kind
    assert same_id_a.identity != same_archive_other_kind.identity
    assert same_id_a.local_key != same_archive_other_object.local_key
    # URI delimiter encoding cannot collide distinct triples.
    weird = ObjectRef("arc-a", "hellen.session.turn", "x/y")
    plain = ObjectRef("arc-a", "hellen.session.turn", "x")
    assert weird.serialize() != plain.serialize()
    assert ObjectRef.parse(weird.serialize()) == weird
    assert ObjectRef.parse(plain.serialize()) == plain


def test_archive_card_validation_serialize_and_defaults() -> None:
    card = _card()
    assert card.archive_id == ArchiveId("arc-1")
    assert card.title == card.to_dict()["title"] == "Work archive"
    assert card.primary_type_id == card.type_id == "hellen.session"
    assert card.status is ArchiveCardStatus.ACTIVE
    assert card.status is ArchiveStatus.ACTIVE
    assert card.is_active is True
    assert card.is_deleted is False
    assert card.tags == ("work", "important")
    assert card.created_at == NOW
    assert card.updated_at == LATER
    assert card.last_opened_at == LATER + timedelta(minutes=1)
    assert card.object_count == 7
    assert card.storage_bytes == 4096
    assert isinstance(card, BetaArchiveCard | BetaContractArchiveCard)
    assert ArchiveCard is ContractArchiveCard
    assert ArchiveId is BetaArchiveId is ContractArchiveId
    assert ObjectRef is ContractObjectRef is BetaContractObjectRef

    data = card.to_dict()
    assert data == card.serialize()
    assert data["archive_id"] == "arc-1"
    assert data["status"] == "active"
    assert data["tags"] == ["work", "important"]
    assert data["created_at"] == "2026-01-01T00:00:00Z"
    assert data["updated_at"] == "2026-01-01T00:05:00Z"
    assert data["last_opened_at"] == "2026-01-01T00:06:00Z"
    json.dumps(data)
    assert ArchiveCard.from_dict(data) == card
    assert ArchiveCard.parse(data) == card
    assert ArchiveCard.from_json(card.to_json()) == card
    # ADR-0012 alias type_id accepted on input.
    alias_data = dict(data)
    alias_data["type_id"] = alias_data.pop("primary_type_id")
    assert ArchiveCard.from_dict(alias_data) == card

    minimal = ArchiveCard(
        archive_id="arc-min",
        title="Minimal",
        primary_type_id="acme.notes",
        created_at=NOW,
    )
    assert minimal.description == ""
    assert minimal.type_version == "1"
    assert minimal.config_rev == 0
    assert minimal.owner == "local"
    assert minimal.tags == ()
    assert minimal.favorite is False
    assert minimal.icon is None
    assert minimal.color is None
    assert minimal.status is ArchiveCardStatus.ACTIVE
    assert minimal.updated_at == NOW
    assert minimal.last_opened_at is None
    assert minimal.object_count == 0
    assert minimal.storage_bytes == 0
    assert ArchiveCard.from_dict(minimal.to_dict()) == minimal

    with pytest.raises(FrozenInstanceError):
        minimal.title = "mutated"  # type: ignore[misc]


@pytest.mark.parametrize(
    "overrides",
    [
        {"archive_id": "bad/id"},
        {"title": ""},
        {"title": "  "},
        {"description": 123},
        {"primary_type_id": ""},
        {"primary_type_id": "Bad.Type"},
        {"type_version": ""},
        {"type_version": "1 2"},
        {"config_rev": -1},
        {"config_rev": True},
        {"owner": ""},
        {"owner": "bad\x00owner"},
        {"tags": "not-a-sequence"},
        {"tags": ("",)},
        {"tags": (1,)},
        {"favorite": "yes"},
        {"icon": ""},
        {"color": 5},
        {"status": "unknown"},
        {"created_at": datetime(2026, 1, 1)},
        {"created_at": "not-a-date"},
        {"updated_at": NOW - timedelta(seconds=1)},
        {"updated_at": datetime(2026, 1, 1)},
        {"last_opened_at": NOW - timedelta(seconds=1)},
        {"last_opened_at": datetime(2026, 1, 1)},
        {"object_count": -1},
        {"object_count": True},
        {"storage_bytes": -1},
        {"storage_bytes": False},
    ],
)
def test_archive_card_rejects_invalid_fields(overrides: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        _card(**overrides)


def test_archive_card_immutable_mutable_and_derived_updates() -> None:
    card = _card()
    assert {"archive_id", "created_at"} <= CARD_IMMUTABLE_FIELDS
    assert {"object_count", "storage_bytes"} <= CARD_DERIVED_FIELDS
    assert {"title", "description", "tags", "status"} <= CARD_MUTABLE_FIELDS
    assert CARD_IMMUTABLE_FIELDS.isdisjoint(CARD_MUTABLE_FIELDS)
    assert CARD_DERIVED_FIELDS.isdisjoint(CARD_MUTABLE_FIELDS)

    updated = card.with_updates(
        title="Renamed",
        description="Updated",
        primary_type_id="hellen.agent",
        type_version="2",
        config_rev=5,
        owner="local",
        tags=("x", "y"),
        favorite=False,
        icon=None,
        color=None,
        status="archived",
        updated_at=LATER + timedelta(minutes=2),
        last_opened_at=None,
    )
    assert updated.archive_id == card.archive_id
    assert updated.created_at == card.created_at
    assert updated.title == "Renamed"
    assert updated.description == "Updated"
    assert updated.primary_type_id == "hellen.agent"
    assert updated.type_version == "2"
    assert updated.config_rev == 5
    assert updated.owner == "local"
    assert updated.tags == ("x", "y")
    assert updated.favorite is False
    assert updated.icon is None and updated.color is None
    assert updated.status is ArchiveCardStatus.ARCHIVED
    assert updated.updated_at == LATER + timedelta(minutes=2)
    assert updated.last_opened_at is None
    assert updated.object_count == card.object_count
    assert updated.storage_bytes == card.storage_bytes
    assert card.update(title="Also renamed").title == "Also renamed"

    # Same immutable values are accepted as no-op; changing them is rejected.
    assert card.with_updates(archive_id="arc-1", created_at=NOW) == card
    with pytest.raises(ValueError, match="archive_id is immutable"):
        card.with_updates(archive_id="arc-2")
    with pytest.raises(ValueError, match="created_at is immutable"):
        card.with_updates(created_at=NOW - timedelta(seconds=1))
    with pytest.raises(ValueError, match="derived"):
        card.with_updates(object_count=10)
    with pytest.raises(ValueError, match="derived"):
        card.with_updates(storage_bytes=1)
    assert card.with_updates(object_count=7, storage_bytes=4096) == card
    with pytest.raises(ValueError, match="unknown"):
        card.with_updates(unknown="x")

    stats = card.with_stats(
        object_count=9,
        storage_bytes=8192,
        updated_at=LATER + timedelta(minutes=3),
    )
    assert stats.object_count == 9
    assert stats.storage_bytes == 8192
    assert stats.updated_at == LATER + timedelta(minutes=3)
    assert stats.title == card.title
    assert stats.archive_id == card.archive_id
    # Partial stats update preserves other derived fields.
    assert card.with_stats(object_count=1).storage_bytes == card.storage_bytes
    with pytest.raises(ValueError):
        card.with_stats(object_count=-1)
    with pytest.raises(ValueError):
        card.with_stats(updated_at=NOW - timedelta(seconds=1))

    archived = card.with_status("archived", updated_at=LATER + timedelta(minutes=4))
    assert archived.status is ArchiveCardStatus.ARCHIVED
    assert archived.updated_at == LATER + timedelta(minutes=4)
    deleted = card.with_status(ArchiveCardStatus.DELETED)
    assert deleted.is_deleted is True
    with pytest.raises(ValueError):
        card.with_status("invalid")


def test_archive_card_from_dict_validation() -> None:
    base = _card().to_dict()
    for missing in ("archive_id", "title", "primary_type_id", "created_at"):
        data = dict(base)
        data.pop(missing)
        with pytest.raises(ValueError):
            ArchiveCard.from_dict(data)
    bad_tags = dict(base, tags="work")
    with pytest.raises(ValueError):
        ArchiveCard.from_dict(bad_tags)
    bad_data = dict(base, status="invalid")
    with pytest.raises(ValueError):
        ArchiveCard.from_dict(bad_data)
    with pytest.raises(ValueError):
        ArchiveCard.from_json("[]")
    with pytest.raises(ValueError):
        ArchiveCard.from_dict([])  # type: ignore[arg-type]
