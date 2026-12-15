"""tau/gamma: HTTP API v1 — generic-объекты и readonly."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from hellen_alphabet.psi.contracts.alpha import Actor, Capability, Kind, Provenance
from hellen_axis.psi.contracts.alpha import (
    AxisDefinition,
    AxisKind,
    Entity,
    EntityId,
    Query,
    QueryResult,
    StorageCapability,
    StorageSchema,
    TextValue,
)
from hellen_axis.psi.contracts.delta import IProvider
from hellen_storage.psi.contracts.delta import StorageResolver

from hellen_agora.gamma.public import ENDPOINTS, IMPLEMENTED, AgoraApi
from hellen_agora.psi.contracts.alpha import PluginKind, PluginManifest
from hellen_agora.psi.contracts.beta import PluginRegistry

NOW = datetime(2026, 1, 1, tzinfo=UTC)
SCHEMA = StorageSchema(
    axes=(AxisDefinition(name="text", kind=AxisKind.TEXT, sortable=True, searchable=True),)
)


def entity(entity_id: str, kind: str, text: str) -> Entity:
    return Entity(
        id=EntityId(entity_id),
        kind=Kind(kind),
        provenance=Provenance(
            actor=Actor.USER,
            source=f"hellen://ledger/session/{entity_id}",
            at=NOW,
        ),
        capabilities=frozenset({Capability.READONLY}),
        facets={"text": (TextValue(value=text),)},
    )


ENTITIES = (
    entity("s-1", "session", "alpha"),
    entity("t-1", "turn", "hello"),
)


class FakeProvider(IProvider):
    def describe(self) -> str:
        return "fake"

    def capabilities(self) -> frozenset[StorageCapability]:
        return frozenset({StorageCapability.QUERY_CATEGORICAL})

    async def get_schema(self) -> StorageSchema:
        return SCHEMA

    async def get(self, entity_id: EntityId) -> Entity | None:
        return next((item for item in ENTITIES if item.id == entity_id), None)

    async def fetch_many(self, ids: Sequence[EntityId]) -> tuple[Entity, ...]:
        by_id = {item.id: item for item in ENTITIES}
        return tuple(by_id[entity_id] for entity_id in ids if entity_id in by_id)

    async def query(self, query: Query) -> QueryResult:
        storage = StorageResolver().make_memory_storage(SCHEMA)
        assert await storage.bulk_upsert(ENTITIES) == []
        return await storage.query(query)


def api() -> AgoraApi:
    provider = FakeProvider()
    registry = PluginRegistry(
        core_contract="9",
        product_range=">=9,<10",
        builtins=[
            PluginManifest(
                name="fake",
                kind=PluginKind.PROVIDER,
                requires_contract=">=9,<10",
                factory=lambda options: provider,
            )
        ],
    )
    return AgoraApi(registry, provider, "fake")


def test_route_contract_is_exact() -> None:
    declared = {(method, path) for method, path, _ in ENDPOINTS}
    assert set(IMPLEMENTED) == declared
    assert set(api().implemented_endpoints()) == declared


async def test_health_root_and_providers() -> None:
    health = await api().handle("GET", "/health")
    assert health.status == 200 and health.body == {"status": "ok"}

    root = await api().handle("GET", "/api/v1")
    assert root.status == 200
    assert root.body["api_version"] == "1"
    assert len(root.body["endpoints"]) == len(ENDPOINTS)
    assert root.headers["X-Agora-Api"] == "1"

    providers = await api().handle("GET", "/api/v1/providers")
    assert providers.body["available"][0]["name"] == "fake"
    assert providers.body["rejected"] == []


async def test_schema_is_versioned_and_readonly() -> None:
    response = await api().handle("GET", "/api/v1/schema")
    assert response.status == 200
    assert response.body["readonly"] is True
    assert response.body["schema"]["axes"][0]["name"] == "text"


async def test_entities_filters_and_cards() -> None:
    sessions = await api().handle("GET", "/api/v1/entities?kind=session")
    assert sessions.status == 200
    assert sessions.body["total"] == 1
    assert sessions.body["entities"][0]["id"] == "s-1"
    assert sessions.body["entities"][0]["readonly"] is True

    text = await api().handle("GET", "/api/v1/entities?text=hello")
    assert [item["id"] for item in text.body["entities"]] == ["t-1"]

    page = await api().handle("GET", "/api/v1/entities?limit=1&offset=1")
    assert page.body["total"] == 2
    assert page.body["limit"] == 1
    assert page.body["offset"] == 1
    assert page.body["ids"] == ["t-1"]


async def test_entity_card_etag_and_missing() -> None:
    response = await api().handle("GET", "/api/v1/entities/s-1")
    assert response.status == 200
    assert response.body["kind"] == "session"
    assert response.body["readonly"] is True
    assert response.body["address"].startswith("hellen://axis/entity/")
    assert response.headers["ETag"] == '"r0"'

    missing = await api().handle("GET", "/api/v1/entities/missing")
    assert missing.status == 404
    assert missing.body["error"]["code"] == "not_found"


async def test_readonly_and_api_header() -> None:
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        response = await api().handle(method, "/api/v1/entities")
        assert response.status == 405
        assert response.body["error"]["code"] == "readonly"

    bad = await api().handle("GET", "/api/v1", {"X-Agora-Api": "2"})
    assert bad.status == 400
    assert bad.body["error"]["code"] == "api_version"

    good = await api().handle("GET", "/api/v1", {"X-Agora-Api": ">=1,<2"})
    assert good.status == 200


async def test_unknown_path() -> None:
    response = await api().handle("GET", "/api/v1/nope")
    assert response.status == 404
