"""tau/beta: ADR-0012/0013 archive catalog manifest and service."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from hellen_axis.psi.contracts.alpha import (
    Actor,
    Entity,
    EntityId,
    Kind,
    Provenance,
    TextValue,
)
from hellen_storage.psi.contracts.delta import StorageResolver

from hellen_agora.beta.public import (
    ArchiveCard,
    ArchiveCardStatus,
    ArchiveCatalog,
    ArchiveCatalogConflictError,
    ArchiveCatalogError,
    ArchiveCatalogNotFoundError,
    ArchiveEngine,
    ArchiveId,
    ArchiveTypeRegistry,
    ObjectRef,
)
from hellen_agora.psi.bootstrap import build_archive_catalog, build_archive_engine
from hellen_agora.psi.contracts.alpha import (
    ARCHIVE_CARD_KIND,
    ARCHIVE_CATALOG_MANIFEST,
    ARCHIVE_CATALOG_TYPE,
    CATALOG_ARCHIVE_ID,
    archive_catalog_manifest,
    is_reserved_archive_id,
    manifest,
)
from hellen_agora.psi.contracts.alpha import ArchiveActor as ArchiveActor
from hellen_agora.psi.contracts.alpha import (
    ArchiveCard as ContractArchiveCard,
)
from hellen_agora.psi.contracts.alpha import ArchivePermissionError as ArchivePermissionError
from hellen_agora.psi.contracts.alpha import ArchiveScope as ArchiveScope
from hellen_agora.psi.contracts.alpha import (
    CommandContext as CommandContext,
)
from hellen_agora.psi.contracts.alpha import (
    ObjectRef as ContractObjectRef,
)
from hellen_agora.psi.contracts.beta import ArchiveCatalog as BetaContractCatalog
from hellen_agora.psi.contracts.beta import ArchiveCatalog as ContractArchiveCatalog
from hellen_agora.psi.contracts.delta import StorageAdapter

BASE = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)


class MutableClock:
    def __init__(self, now: datetime = BASE) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int = 60) -> datetime:
        self.now = self.now + timedelta(seconds=seconds)
        return self.now


def _ids(cards: tuple[ArchiveCard, ...]) -> list[str]:
    return [str(card.archive_id) for card in cards]


def _card(
    archive_id: str,
    *,
    title: str | None = None,
    owner: str = "alice",
    favorite: bool = False,
    primary_type_id: str = "hellen.session",
    status: ArchiveCardStatus | str = ArchiveCardStatus.ACTIVE,
    created_at: datetime = BASE,
    updated_at: datetime | None = None,
    description: str = "Card description",
    tags: tuple[str, ...] = ("work", "important"),
    icon: str | None = "folder",
    color: str | None = "#336699",
    last_opened_at: datetime | None = None,
    object_count: int = 0,
    storage_bytes: int = 0,
) -> ArchiveCard:
    return ArchiveCard(
        archive_id=archive_id,
        title=title or f"Archive {archive_id}",
        description=description,
        primary_type_id=primary_type_id,
        type_version="1.2.3",
        config_rev=3,
        owner=owner,
        tags=tags,
        favorite=favorite,
        icon=icon,
        color=color,
        status=status,
        created_at=created_at,
        updated_at=updated_at or created_at,
        last_opened_at=last_opened_at,
        object_count=object_count,
        storage_bytes=storage_bytes,
    )


def test_first_party_manifest_shape_and_exports() -> None:
    assert ARCHIVE_CATALOG_MANIFEST.first_party is True
    assert ARCHIVE_CATALOG_MANIFEST.canonical_type == ARCHIVE_CATALOG_TYPE == "hellen.archive"
    assert ARCHIVE_CATALOG_MANIFEST.canonical_kind_ids == ("hellen.archive.archive_card",)
    assert ARCHIVE_CARD_KIND == "hellen.archive.archive_card"
    expected_axes = (
        "title",
        "description",
        "type_id",
        "type_version",
        "config_rev",
        "owner",
        "tags",
        "favorite",
        "icon",
        "color",
        "status",
        "created_at",
        "updated_at",
        "last_opened_at",
        "object_count",
        "storage_bytes",
    )
    assert tuple(axis.name for axis in ARCHIVE_CATALOG_MANIFEST.axes) == expected_axes
    assert ARCHIVE_CATALOG_MANIFEST.canonical_axis_ids == tuple(
        f"hellen.archive.{name}" for name in expected_axes
    )
    status_axis = next(axis for axis in ARCHIVE_CATALOG_MANIFEST.axes if axis.name == "status")
    assert status_axis.values == ("active", "archived", "deleted")
    assert status_axis.strict is True
    policy = ARCHIVE_CATALOG_MANIFEST.canonical_kind_policies[0]
    assert str(policy.kind) == "hellen.archive.archive_card"
    assert manifest() is archive_catalog_manifest() is ARCHIVE_CATALOG_MANIFEST
    assert is_reserved_archive_id(CATALOG_ARCHIVE_ID) is True
    assert is_reserved_archive_id("not-reserved") is False
    registry = ArchiveTypeRegistry(builtins=[ARCHIVE_CATALOG_MANIFEST])
    assert registry.get("hellen.archive").first_party is True
    assert ArchiveCatalog is ContractArchiveCatalog is BetaContractCatalog
    assert ArchiveCard is ContractArchiveCard
    assert ObjectRef is ContractObjectRef


async def test_catalog_roundtrip_reserved_namespace_and_object_ref() -> None:
    catalog = build_archive_catalog()
    assert isinstance(catalog, ArchiveCatalog)
    assert catalog.archive_id == CATALOG_ARCHIVE_ID
    assert catalog.manifest is ARCHIVE_CATALOG_MANIFEST

    # Catalog works with an existing engine even if its registry lacked the
    # first-party meta-type manifest.
    plain_engine = build_archive_engine()
    auto_catalog = ArchiveCatalog(plain_engine)
    assert auto_catalog.engine.type("hellen.archive").first_party is True

    original = _card(
        "arc-full",
        last_opened_at=BASE + timedelta(minutes=2),
        object_count=5,
        storage_bytes=1234,
    )
    created = await catalog.create(original)
    assert created == original
    fetched = await catalog.get(ArchiveId("arc-full"))
    assert fetched == original
    entry = await catalog.get_with_rev("arc-full")
    assert entry is not None
    fetched_with_rev, rev = entry
    assert fetched_with_rev == original
    assert rev >= 1
    assert await catalog.rev("arc-full") == rev
    assert (await catalog.get_entry("arc-full")) == entry

    ref = catalog.object_ref("arc-full")
    assert ref == ObjectRef(
        archive_id=CATALOG_ARCHIVE_ID,
        kind=ARCHIVE_CARD_KIND,
        object_id="arc-full",
    )
    assert catalog.card_ref("arc-full") == catalog.entry_ref("arc-full") == ref
    assert catalog.is_catalog_ref(ref) is True
    assert catalog.is_catalog_ref(ObjectRef(CATALOG_ARCHIVE_ID, ARCHIVE_CARD_KIND, "other"))
    assert not catalog.is_catalog_ref(
        ObjectRef(ArchiveId("user-archive"), ARCHIVE_CARD_KIND, "arc-full")
    )
    assert await catalog.get(ref) == original

    # Card entity lives in the reserved catalog namespace with canonical
    # hellen.archive.* axes; it is not stored inside arc-full.
    entity = await catalog.engine.get(EntityId("arc-full"))
    assert entity is not None
    assert entity.kind == ARCHIVE_CARD_KIND
    assert entity.id == EntityId("arc-full")
    assert entity.archive_id == str(CATALOG_ARCHIVE_ID) == catalog.engine.archive_id
    assert "hellen.archive.title" in entity.facets
    assert "hellen.archive.type_id" in entity.facets
    assert "hellen.archive.status" in entity.facets
    assert "hellen.archive.favorite" in entity.facets
    assert entity.provenance.source == "hellen.archive.catalog"

    # Optional/empty fields serialize sparsely and roundtrip as DTO defaults.
    sparse = _card(
        "arc-sparse",
        description="",
        tags=(),
        icon=None,
        color=None,
        last_opened_at=None,
    )
    assert await catalog.create(sparse) == sparse
    assert await catalog.get("arc-sparse") == sparse
    sparse_entity = await catalog.engine.get(EntityId("arc-sparse"))
    assert sparse_entity is not None
    for absent in (
        "description",
        "tags",
        "icon",
        "color",
        "last_opened_at",
    ):
        assert f"hellen.archive.{absent}" not in sparse_entity.facets

    # Reserved catalog archive cannot itself have a card and is not recursive.
    assert await catalog.get(CATALOG_ARCHIVE_ID) is None
    assert await catalog.rev(CATALOG_ARCHIVE_ID) is None
    with pytest.raises(ArchiveCatalogConflictError, match="reserved"):
        await catalog.create(_card("hellen.catalog"))
    with pytest.raises(ArchiveCatalogConflictError, match="reserved"):
        await catalog.create(
            archive_id="hellen.catalog",
            title="reserved",
            primary_type_id="hellen.session",
            created_at=BASE,
        )
    for reserved_call in (
        catalog.update(CATALOG_ARCHIVE_ID, title="x"),
        catalog.delete(CATALOG_ARCHIVE_ID),
        catalog.restore(CATALOG_ARCHIVE_ID),
        catalog.with_status(CATALOG_ARCHIVE_ID, "active"),
        catalog.update_stats(CATALOG_ARCHIVE_ID, object_count=1),
    ):
        with pytest.raises(ArchiveCatalogConflictError, match="reserved"):
            await reserved_call
    all_cards = await catalog.list(include_deleted=True)
    assert all(card.archive_id != CATALOG_ARCHIVE_ID for card in all_cards)

    # Duplicate archive_id uniqueness.
    with pytest.raises(ArchiveCatalogConflictError, match="already exists"):
        await catalog.create(original)
    with pytest.raises(ArchiveCatalogConflictError, match="already exists"):
        await catalog.create(_card("arc-full", title="Different"))

    # Context permission enforcement on reads/writes.
    reader_only = CommandContext(
        actor=ArchiveActor.USER,
        scopes=frozenset({ArchiveScope.READ}),
    )
    assert await catalog.get("arc-full", context=reader_only) == original
    with pytest.raises(ArchivePermissionError):
        await catalog.create(_card("arc-denied"), context=reader_only)


async def test_catalog_create_with_fields_clock_and_context() -> None:
    clock = MutableClock()
    catalog = ArchiveCatalog(clock=clock)
    created = await catalog.create(
        archive_id="arc-fields",
        title="Created from fields",
        primary_type_id="acme.notes",
        owner="bob",
    )
    assert created.created_at == clock.now
    assert created.updated_at == clock.now
    assert created.status is ArchiveCardStatus.ACTIVE
    assert await catalog.get("arc-fields") == created
    writer = CommandContext(
        actor=ArchiveActor.AGENT,
        scopes=frozenset({ArchiveScope.READ, ArchiveScope.WRITE}),
    )
    updated = await catalog.update(
        "arc-fields",
        title="Updated with context",
        context=writer,
    )
    assert updated.title == "Updated with context"
    assert updated.updated_at == clock.now


async def test_catalog_list_sort_filters_and_pagination() -> None:
    clock = MutableClock()
    catalog = ArchiveCatalog(clock=clock)
    cards = [
        _card(
            "zeta",
            title="Alpha work",
            owner="alice",
            favorite=True,
            primary_type_id="hellen.session",
            created_at=BASE,
            updated_at=BASE + timedelta(minutes=1),
        ),
        _card(
            "beta",
            title="Beta notes",
            owner="bob",
            favorite=False,
            primary_type_id="acme.notes",
            status=ArchiveCardStatus.ARCHIVED,
            created_at=BASE,
            updated_at=BASE + timedelta(minutes=5),
        ),
        _card(
            "gamma",
            title="Gamma archive",
            owner="alice",
            favorite=True,
            primary_type_id="hellen.session",
            status=ArchiveCardStatus.DELETED,
            created_at=BASE,
            updated_at=BASE + timedelta(minutes=10),
        ),
        _card(
            "alpha",
            title="Alpha notes",
            owner="bob",
            favorite=True,
            primary_type_id="hellen.session",
            created_at=BASE,
            updated_at=BASE + timedelta(minutes=3),
        ),
    ]
    for card in cards:
        await catalog.create(card)

    assert _ids(await catalog.list()) == ["beta", "alpha", "zeta"]
    assert _ids(await catalog.list(include_deleted=True)) == [
        "gamma",
        "beta",
        "alpha",
        "zeta",
    ]
    assert _ids(await catalog.list(sort_by="updated_at", descending=False)) == [
        "zeta",
        "alpha",
        "beta",
    ]
    assert _ids(await catalog.list(sort_by="created_at", descending=False)) == [
        "alpha",
        "beta",
        "zeta",
    ]
    assert _ids(await catalog.list(sort_by="title", descending=False)) == [
        "alpha",
        "zeta",
        "beta",
    ]
    assert _ids(await catalog.list(sort_by="owner", descending=False)) == [
        "zeta",
        "alpha",
        "beta",
    ]
    assert _ids(await catalog.list(sort_by="favorite", descending=True)) == [
        "alpha",
        "zeta",
        "beta",
    ]
    assert _ids(await catalog.list(sort_by="type", descending=False)) == [
        "beta",
        "alpha",
        "zeta",
    ]
    assert _ids(await catalog.list(sort="status", order="asc")) == [
        "alpha",
        "zeta",
        "beta",
    ]
    assert _ids(await catalog.list(sort_by="title", reverse=True)) == [
        "beta",
        "zeta",
        "alpha",
    ]
    assert _ids(await catalog.list(sort_by="title", ascending=True)) == [
        "alpha",
        "zeta",
        "beta",
    ]

    # Point/property filters.
    assert _ids(await catalog.list(owner="alice")) == ["zeta"]
    assert _ids(await catalog.list(owner="alice", include_deleted=True)) == [
        "gamma",
        "zeta",
    ]
    assert _ids(await catalog.list(owner="alice", status="deleted")) == ["gamma"]
    assert _ids(await catalog.list(status="archived")) == ["beta"]
    assert _ids(await catalog.list(status=ArchiveCardStatus.ACTIVE)) == [
        "alpha",
        "zeta",
    ]
    mixed_status = await catalog.list(
        status=("active", "archived"),
        sort_by="updated_at",
        descending=False,
    )
    assert _ids(mixed_status) == ["zeta", "alpha", "beta"]
    assert _ids(await catalog.list(favorite=True)) == ["alpha", "zeta"]
    assert _ids(await catalog.list(favorite=False)) == ["beta"]
    session_cards = await catalog.list(
        type_id="hellen.session",
        sort_by="updated_at",
        descending=False,
    )
    assert _ids(session_cards) == ["zeta", "alpha"]
    assert _ids(await catalog.list(primary_type_id="acme.notes")) == ["beta"]
    title_cards = await catalog.list(
        title="alpha",
        sort_by="updated_at",
        descending=False,
    )
    assert _ids(title_cards) == ["zeta", "alpha"]
    title_notes = await catalog.list(
        title_contains="NOTES",
        sort_by="updated_at",
        descending=False,
    )
    assert _ids(title_notes) == ["alpha", "beta"]
    after_cards = await catalog.list(
        updated_after=BASE + timedelta(minutes=4),
        include_deleted=True,
    )
    assert _ids(after_cards) == ["gamma", "beta"]
    before_cards = await catalog.list(
        updated_before=BASE + timedelta(minutes=4),
        sort_by="updated_at",
        descending=False,
    )
    assert _ids(before_cards) == ["zeta", "alpha"]
    filter_cards = await catalog.list(
        filters={
            "owner": "bob",
            "favorite": True,
            "type_id": "hellen.session",
            "title": "alpha",
        }
    )
    assert _ids(filter_cards) == ["alpha"]
    page = await catalog.list(
        sort_by="updated_at",
        descending=False,
        offset=1,
        limit=2,
    )
    assert _ids(page) == ["alpha", "beta"]
    assert _ids(await catalog.list(sort_by="archive_id", descending=False)) == [
        "alpha",
        "beta",
        "zeta",
    ]

    with pytest.raises(ValueError):
        await catalog.list(sort_by="missing")
    with pytest.raises(ValueError):
        await catalog.list(status="bad")
    with pytest.raises(ValueError):
        await catalog.list(favorite="yes")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        await catalog.list(type_id="a", primary_type_id="b")
    with pytest.raises(ValueError):
        await catalog.list(offset=-1)
    with pytest.raises(ValueError):
        await catalog.list(limit=-1)
    with pytest.raises(ValueError):
        await catalog.list(updated_after="not-a-date")


async def test_catalog_update_cas_delete_restore_stats_and_status() -> None:
    clock = MutableClock()
    catalog = ArchiveCatalog(clock=clock)
    original = _card("arc-cas", object_count=1, storage_bytes=10)
    created = await catalog.create(original)
    entry = await catalog.get_with_rev("arc-cas")
    assert entry is not None
    _, rev1 = entry

    # Update via ArchiveCard DTO with optimistic rev.
    updated_card = created.with_updates(
        title="Renamed",
        tags=("new",),
        favorite=True,
        updated_at=BASE + timedelta(minutes=1),
    )
    updated = await catalog.update(updated_card, expected_rev=rev1)
    assert updated.title == "Renamed"
    assert updated.tags == ("new",)
    assert updated.favorite is True
    entry = await catalog.get_with_rev("arc-cas")
    assert entry is not None
    assert entry[1] == rev1 + 1
    rev2 = entry[1]

    # Stale rev is rejected and does not overwrite newer state.
    stale = updated.with_updates(
        title="Stale write",
        updated_at=BASE + timedelta(minutes=2),
    )
    with pytest.raises(ArchiveCatalogConflictError, match="rev conflict"):
        await catalog.update(stale, expected_rev=rev1)
    current = await catalog.get("arc-cas")
    assert current is not None and current.title == "Renamed"
    with pytest.raises(ArchiveCatalogConflictError, match="rev conflict"):
        await catalog.update("arc-cas", title="Stale id write", expected_rev=rev1)
    with pytest.raises(ArchiveCatalogConflictError, match="rev conflict"):
        await catalog.delete("arc-cas", expected_rev=rev1)

    # Update via id/changes bumps updated_at via catalog clock.
    clock.advance(120)
    by_id = await catalog.update(
        "arc-cas",
        description="Changed by id",
        owner="bob",
        expected_rev=rev2,
    )
    assert by_id.description == "Changed by id"
    assert by_id.owner == "bob"
    assert by_id.updated_at == clock.now
    entry = await catalog.get_with_rev("arc-cas")
    assert entry is not None
    rev3 = entry[1]
    assert rev3 == rev2 + 1

    # Created_at is immutable relative to persisted card; changing or passing
    # a different archive_id is rejected. Derived fields are not user-editable.
    changed_created = ArchiveCard(
        archive_id=created.archive_id,
        title=created.title,
        description=created.description,
        primary_type_id=created.primary_type_id,
        type_version=created.type_version,
        config_rev=created.config_rev,
        owner=created.owner,
        tags=created.tags,
        favorite=created.favorite,
        icon=created.icon,
        color=created.color,
        status=created.status,
        created_at=BASE - timedelta(seconds=1),
        updated_at=created.updated_at,
        last_opened_at=created.last_opened_at,
        object_count=created.object_count,
        storage_bytes=created.storage_bytes,
    )
    with pytest.raises(ArchiveCatalogConflictError, match="created_at is immutable"):
        await catalog.update(changed_created, expected_rev=rev3)
    with pytest.raises(ValueError, match="immutable"):
        await catalog.update("arc-cas", created_at=BASE - timedelta(seconds=1))
    with pytest.raises(ValueError, match="derived"):
        await catalog.update("arc-cas", object_count=99)
    with pytest.raises(ArchiveCatalogConflictError, match="archive_id cannot be changed"):
        await catalog.update("other-id", card=updated)

    # Derived stats update.
    clock.advance(60)
    stats = await catalog.update_stats(
        "arc-cas",
        object_count=12,
        storage_bytes=4096,
        expected_rev=rev3,
    )
    assert stats.object_count == 12
    assert stats.storage_bytes == 4096
    assert stats.updated_at == clock.now
    entry = await catalog.get_with_rev("arc-cas")
    assert entry is not None
    rev4 = entry[1]
    assert rev4 == rev3 + 1
    updated_count = await catalog.update_stats("arc-cas", 7, expected_rev=rev4)
    assert updated_count.object_count == 7
    with pytest.raises(ValueError):
        await catalog.update_stats("arc-cas", object_count=-1)
    with pytest.raises(ValueError):
        await catalog.update_stats("arc-cas", storage_bytes=-1)

    # Status transitions and delete/restore lifecycle (card remains queryable
    # with status=deleted rather than disappearing silently).
    entry = await catalog.get_with_rev("arc-cas")
    assert entry is not None
    rev5 = entry[1]
    clock.advance(60)
    archived = await catalog.with_status(
        "arc-cas",
        ArchiveCardStatus.ARCHIVED,
        expected_rev=rev5,
    )
    assert archived.status is ArchiveCardStatus.ARCHIVED
    entry = await catalog.get_with_rev("arc-cas")
    assert entry is not None
    rev6 = entry[1]
    clock.advance(60)
    deleted = await catalog.delete("arc-cas", expected_rev=rev6)
    assert deleted.status is ArchiveCardStatus.DELETED
    assert deleted.updated_at == clock.now
    assert await catalog.get("arc-cas") == deleted
    assert "arc-cas" not in _ids(await catalog.list())
    assert "arc-cas" in _ids(await catalog.list(include_deleted=True))
    assert _ids(await catalog.list(status="deleted")) == ["arc-cas"]
    entry = await catalog.get_with_rev("arc-cas")
    assert entry is not None
    rev7 = entry[1]
    clock.advance(60)
    restored = await catalog.restore("arc-cas", expected_rev=rev7)
    assert restored.status is ArchiveCardStatus.ACTIVE
    assert restored.updated_at == clock.now
    assert restored.title == deleted.title
    assert await catalog.get("arc-cas") == restored
    assert "arc-cas" in _ids(await catalog.list())
    entry = await catalog.get_with_rev("arc-cas")
    assert entry is not None
    rev8 = entry[1]
    set_status = await catalog.set_status(
        "arc-cas",
        "archived",
        expected_rev=rev8,
    )
    assert set_status.status is ArchiveCardStatus.ARCHIVED

    # Missing card errors.
    with pytest.raises(ArchiveCatalogNotFoundError):
        await catalog.update("missing-id", title="x")
    with pytest.raises(ArchiveCatalogNotFoundError):
        await catalog.delete("missing-id")
    with pytest.raises(ArchiveCatalogNotFoundError):
        await catalog.restore("missing-id")
    with pytest.raises(ArchiveCatalogNotFoundError):
        await catalog.update_stats("missing-id", object_count=1)
    with pytest.raises(ArchiveCatalogNotFoundError):
        await catalog.with_status("missing-id", "active")
    with pytest.raises(ArchiveCatalogError):
        catalog.object_ref(ObjectRef(ArchiveId("wrong"), ARCHIVE_CARD_KIND, "arc-cas"))


async def test_catalog_reopen_persists_cards_and_schema(tmp_path: Path) -> None:
    clock = MutableClock()
    first = ArchiveCatalog(
        storage=StorageResolver().make_json_storage(tmp_path / "agora"),
        clock=clock,
    )
    cards = [
        _card("persist-a", title="Persistent A", owner="alice", favorite=True),
        _card(
            "persist-b",
            title="Persistent B",
            owner="bob",
            primary_type_id="acme.notes",
            status=ArchiveCardStatus.ARCHIVED,
            last_opened_at=BASE + timedelta(minutes=1),
        ),
    ]
    for card in cards:
        await first.create(card)
    await first.update_stats("persist-a", object_count=4, storage_bytes=800)
    ref = first.object_ref("persist-a")
    assert ref.archive_id == CATALOG_ARCHIVE_ID

    second = build_archive_catalog(storage=StorageResolver().make_json_storage(tmp_path / "agora"))
    assert await second.get("persist-a") == await first.get("persist-a")
    reopened = await second.get("persist-a")
    assert reopened is not None
    assert reopened.object_count == 4
    reopened_cards = await second.list(sort_by="archive_id", descending=False)
    assert _ids(reopened_cards) == ["persist-a", "persist-b"]
    assert reopened_cards[0].favorite is True
    assert reopened_cards[1].status is ArchiveCardStatus.ARCHIVED
    assert reopened_cards[1].last_opened_at == BASE + timedelta(minutes=1)
    # Catalog metadata itself remains outside the described archives.
    assert all(card.archive_id != CATALOG_ARCHIVE_ID for card in reopened_cards)
    assert (await second.get_with_rev("persist-a")) is not None


def test_catalog_constructor_rejects_both_engine_and_storage(tmp_path: Path) -> None:
    engine = build_archive_engine()
    storage = StorageResolver().make_memory_storage()
    with pytest.raises(ValueError):
        ArchiveCatalog(engine, storage=storage)


async def test_catalog_direct_engine_with_storage_adapter_and_missing() -> None:
    storage = StorageResolver().make_memory_storage()
    engine = ArchiveEngine(
        ArchiveTypeRegistry(builtins=[ARCHIVE_CATALOG_MANIFEST]),
        _direct_adapter(storage),
    )
    catalog = ArchiveCatalog(engine)
    card = _card("direct-1")
    assert await catalog.create(card) == card
    assert await catalog.get("direct-1") == card


def _direct_adapter(storage: Any) -> Any:
    # The builder path is public; this verifies ArchiveCatalog accepts an
    # injected ArchiveEngine directly.
    from hellen_agora.beta.public.archive_catalog import _StorageAdapter

    return _StorageAdapter(storage)


PROVENANCE = Provenance(actor=Actor.USER, source="test", at=BASE)
WRITER = CommandContext(
    actor=ArchiveActor.USER,
    scopes=frozenset(
        {
            ArchiveScope.READ,
            ArchiveScope.WRITE,
            ArchiveScope.APPEND,
            ArchiveScope.DELETE,
        }
    ),
)


async def test_catalog_uses_reserved_archive_and_cross_archive_isolation() -> None:
    catalog = ArchiveCatalog()
    assert catalog.engine.archive_id == str(CATALOG_ARCHIVE_ID)
    assert catalog.archive_id == CATALOG_ARCHIVE_ID
    assert catalog.catalog_archive_id == str(CATALOG_ARCHIVE_ID)
    assert catalog.object_ref("arc-isolated").archive_id == CATALOG_ARCHIVE_ID

    card = _card("arc-isolated", title="Catalog card")
    created = await catalog.create(card)
    assert created == card
    card_entity = await catalog.engine.get(EntityId("arc-isolated"))
    assert card_entity is not None
    assert card_entity.archive_id == str(CATALOG_ARCHIVE_ID)
    assert card_entity.id == EntityId("arc-isolated")

    # Same EntityId can coexist in a user archive; composite storage keeps
    # catalog card and user object fully isolated.
    user_engine = ArchiveEngine(
        ArchiveTypeRegistry(builtins=[ARCHIVE_CATALOG_MANIFEST]),
        catalog.storage,
        archive_id="legacy",
    )
    user_entity = Entity(
        id=EntityId("arc-isolated"),
        kind=Kind(ARCHIVE_CARD_KIND),
        provenance=PROVENANCE,
        facets={"hellen.archive.title": (TextValue(value="User archive object"),)},
        archive_id="legacy",
    )
    assert await user_engine.put(user_entity, WRITER) == []
    loaded_user = await user_engine.get(EntityId("arc-isolated"))
    assert loaded_user is not None
    assert loaded_user.archive_id == "legacy"
    assert loaded_user.facets["hellen.archive.title"][0] == TextValue(value="User archive object")

    # Catalog update/delete/status/stats only touch the reserved catalog copy.
    updated = await catalog.update("arc-isolated", title="Catalog renamed")
    assert updated.title == "Catalog renamed"
    assert await catalog.get("arc-isolated") == updated
    assert await user_engine.get(EntityId("arc-isolated")) == loaded_user
    assert len(await catalog.list()) == 1
    assert [str(entity.id) for entity in await user_engine.list()] == ["arc-isolated"]
    assert [str(card.archive_id) for card in await catalog.list()] == ["arc-isolated"]

    # Catalog cards never appear in the legacy/user archive listing, and
    # user objects never appear in the catalog listing.
    other_card = _card("arc-other", title="Other")
    await catalog.create(other_card)
    assert [str(card.archive_id) for card in await catalog.list(sort_by="archive_id")] == [
        "arc-isolated",
        "arc-other",
    ]
    assert [str(entity.id) for entity in await user_engine.list()] == ["arc-isolated"]

    deleted = await catalog.delete("arc-isolated")
    assert deleted.status is ArchiveCardStatus.DELETED
    assert await catalog.get("arc-isolated") == deleted
    # Deleting catalog card doesn't delete the same-id object in legacy archive.
    assert await user_engine.get(EntityId("arc-isolated")) == loaded_user
    assert [str(card.archive_id) for card in await catalog.list()] == ["arc-other"]
    assert [str(entity.id) for entity in await user_engine.list()] == ["arc-isolated"]

    # Reserved archive id remains rejected even with cross-archive storage.
    with pytest.raises(ArchiveCatalogConflictError, match="reserved"):
        await catalog.create(_card(str(CATALOG_ARCHIVE_ID)))
    assert await catalog.get(CATALOG_ARCHIVE_ID) is None


async def test_catalog_accepts_legacy_scoped_engine_and_rebinds_to_catalog_archive() -> None:
    raw = StorageResolver().make_memory_storage()
    legacy_engine = ArchiveEngine(
        ArchiveTypeRegistry(builtins=[ARCHIVE_CATALOG_MANIFEST]),
        StorageAdapter(raw),
        archive_id="legacy",
    )
    user_entity = Entity(
        id=EntityId("same-id"),
        kind=Kind(ARCHIVE_CARD_KIND),
        provenance=PROVENANCE,
        facets={"hellen.archive.title": (TextValue(value="Legacy object"),)},
        archive_id="legacy",
    )
    assert await legacy_engine.put(user_entity, WRITER) == []
    assert legacy_engine.archive_id == "legacy"

    catalog = ArchiveCatalog(legacy_engine)
    assert catalog.engine.archive_id == str(CATALOG_ARCHIVE_ID)
    assert catalog.engine is not legacy_engine
    card = _card("same-id", title="Catalog card")
    assert await catalog.create(card) == card
    loaded_card = await catalog.get("same-id")
    assert loaded_card == card
    loaded_user = await legacy_engine.get(EntityId("same-id"))
    assert loaded_user is not None
    assert loaded_user.archive_id == "legacy"
    assert loaded_user.facets["hellen.archive.title"][0] == TextValue(value="Legacy object")
    catalog_entity = await catalog.engine.get(EntityId("same-id"))
    assert catalog_entity is not None
    assert catalog_entity.archive_id == str(CATALOG_ARCHIVE_ID)
    assert catalog_entity.facets["hellen.archive.title"][0] == TextValue(value="Catalog card")

    # Reopening over the same composite storage keeps both partitions intact.
    reopened_legacy = ArchiveEngine(
        ArchiveTypeRegistry(builtins=[ARCHIVE_CATALOG_MANIFEST]),
        StorageAdapter(raw),
        archive_id="legacy",
    )
    reopened_catalog = build_archive_catalog(storage=raw)
    assert await reopened_catalog.get("same-id") == card
    reopened_user = await reopened_legacy.get(EntityId("same-id"))
    assert reopened_user is not None
    assert reopened_user.archive_id == "legacy"
    assert reopened_user.facets["hellen.archive.title"][0] == TextValue(value="Legacy object")
    assert [str(card.archive_id) for card in await reopened_catalog.list()] == ["same-id"]
    assert [str(entity.id) for entity in await reopened_legacy.list()] == ["same-id"]
