"""tau/gamma: ArchiveApi читает archive storage без legacy provider."""

from __future__ import annotations

from datetime import UTC, datetime

from hellen_alphabet.psi.contracts.alpha import Actor
from hellen_axis.psi.contracts.alpha import (
    AxisDefinition,
    AxisKind,
    Entity,
    EntityId,
    Kind,
    Provenance,
    TextValue,
)
from hellen_storage.psi.contracts.delta import StorageResolver

from hellen_agora.delta.public.axis_storage import StorageAdapter
from hellen_agora.gamma.public.archive_api import ArchiveApi
from hellen_agora.psi.contracts.alpha import (
    ArchiveActor,
    ArchiveScope,
    ArchiveTypeManifest,
    CommandContext,
)
from hellen_agora.psi.contracts.beta import ArchiveEngine, ArchiveTypeRegistry

NOW = datetime(2026, 1, 1, tzinfo=UTC)
PROVENANCE = Provenance(actor=Actor.USER, source="test", at=NOW)
CONTEXT = CommandContext(
    actor=ArchiveActor.USER,
    scopes=frozenset({ArchiveScope.WRITE, ArchiveScope.APPEND}),
)


def session(entity_id: str, title: str) -> Entity:
    return Entity(
        id=EntityId(entity_id),
        kind=Kind("hellen.agent.session"),
        provenance=PROVENANCE,
        facets={"hellen.agent.title": (TextValue(value=title),)},
    )


def turn(entity_id: str, title: str) -> Entity:
    return Entity(
        id=EntityId(entity_id),
        kind=Kind("hellen.agent.turn"),
        provenance=PROVENANCE,
        facets={"hellen.agent.title": (TextValue(value=title),)},
    )


async def make_api() -> ArchiveApi:
    manifest = ArchiveTypeManifest(
        namespace="hellen",
        type_id="agent",
        first_party=True,
        object_kinds=("session", "turn"),
        axes=(AxisDefinition(name="title", kind=AxisKind.TEXT),),
    )
    registry = ArchiveTypeRegistry([], builtins=[manifest])
    storage = StorageAdapter(StorageResolver().make_memory_storage())
    engine = ArchiveEngine(registry, storage)
    await engine.put(session("s-2", "Second"), CONTEXT)
    await engine.put(session("s-1", "First"), CONTEXT)
    await engine.put(turn("t-1", "Turn"), CONTEXT)
    return ArchiveApi(engine)


async def test_archive_api_health_and_kinds() -> None:
    api = await make_api()
    assert (await api.handle("GET", "/api/v1/health")).status == 200
    assert (await api.handle("GET", "/health")).body == {"status": "ok"}

    local = await api.handle("GET", "/api/v1/entities?kind=session")
    assert local.status == 200
    assert local.body["ids"] == ["s-1", "s-2"]
    assert local.body["total"] == 2
    assert [card["kind"] for card in local.body["entities"]] == [
        "hellen.agent.session",
        "hellen.agent.session",
    ]

    canonical = await api.handle("GET", "/api/v1/entities?kind=hellen.agent.session")
    assert canonical.body["ids"] == ["s-1", "s-2"]

    turns = await api.handle("GET", "/api/v1/entities?kind=turn")
    assert turns.body["ids"] == ["t-1"]


async def test_archive_api_card_and_pagination() -> None:
    api = await make_api()
    page = await api.handle("GET", "/api/v1/entities?kind=session&limit=1&offset=1")
    assert page.status == 200
    assert page.body["ids"] == ["s-2"]
    assert page.body["limit"] == 1 and page.body["offset"] == 1
    card = page.body["entities"][0]
    assert card["id"] == "s-2"
    assert card["kind"] == "hellen.agent.session"
    assert card["address"].startswith("hellen://axis/entity/")
    assert card["rev"] == 1
    assert card["facets"]["hellen.agent.title"][0]["value"] == "Second"

    detail = await api.handle("GET", "/api/v1/entities/s-1")
    assert detail.status == 200
    assert detail.body["id"] == "s-1"
    assert detail.headers["ETag"] == '"r1"'

    missing = await api.handle("GET", "/api/v1/entities/missing")
    assert missing.status == 404


async def test_archive_api_readonly() -> None:
    api = await make_api()
    response = await api.handle("POST", "/api/v1/entities")
    assert response.status == 405
    assert response.body["error"]["code"] == "readonly"
