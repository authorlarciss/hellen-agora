"""Read-only Archive HTTP API поверх ArchiveEngine и hellen-storage.

Совместим с текущим UI: отдаёт `entities`/`ids`/`total`/`limit`/`offset` и
карточки с `id/kind/address/rev/facets`. Не использует legacy IProvider,
ledger или bridge.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from hellen_alphabet.psi.contracts.alpha import Capability
from hellen_axis.psi.contracts.alpha import Entity, EntityId, Filter, Operator, Query
from hellen_storage.psi.contracts.delta import StorageQueryError
from hellen_storage.psi.contracts.iota import facet_to_data

from hellen_agora.gamma.public.api_contract import (
    API_HEADER,
    API_VERSION,
    ENDPOINTS,
    accepts_api,
)
from hellen_agora.psi.contracts.alpha import ArchiveValidationError
from hellen_agora.psi.contracts.beta import ArchiveEngine

DEFAULT_LIMIT = 50
MAX_LIMIT = 200

IMPLEMENTED: tuple[tuple[str, str], ...] = (
    ("GET", "/health"),
    ("GET", "/api/v1/health"),
    ("GET", "/api/v1"),
    ("GET", "/api/v1/entities"),
    ("GET", "/api/v1/entities/{id}"),
)


@dataclass(frozen=True, slots=True)
class ArchiveResponse:
    """Ответ ArchiveApi: статус, JSON-тело и заголовки."""

    status: int
    body: dict[str, Any]
    headers: dict[str, str] = field(default_factory=dict)


def _error(status: int, code: str, message: str) -> ArchiveResponse:
    return ArchiveResponse(status=status, body={"error": {"code": code, "message": message}})


def _header(headers: dict[str, str] | None, name: str) -> str | None:
    if not headers:
        return None
    wanted = name.lower()
    for key, value in headers.items():
        if key.lower() == wanted:
            return value
    return None


def _int_param(
    params: dict[str, list[str]],
    name: str,
    default: int,
    *,
    low: int,
    high: int | None,
) -> int:
    raw = params.get(name, [str(default)])[0]
    try:
        value = int(raw)
    except ValueError:
        return default
    if value < low:
        return low
    if high is not None and value > high:
        return high
    return value


def archive_card(entity: Entity) -> dict[str, Any]:
    """Карточка archive-объекта; совместимый набор полей для UI."""
    provenance = entity.provenance
    return {
        "id": str(entity.id),
        "kind": str(entity.kind),
        "address": str(entity.address),
        "rev": entity.rev,
        "readonly": Capability.READONLY in entity.capabilities,
        "provenance": {
            "actor": provenance.actor.value,
            "source": provenance.source,
            "at": provenance.at.isoformat(),
        },
        "facets": {
            axis: [facet_to_data(value) for value in values]
            for axis, values in entity.facets.items()
        },
    }


# Backward-friendly name for callers that used old `card`.
card = archive_card


class ArchiveApi:
    """Read-only HTTP-слой над ArchiveEngine; запись остаётся через engine/API."""

    def __init__(self, engine: ArchiveEngine, *, provider_name: str = "archive") -> None:
        if not provider_name.strip():
            raise ValueError("provider name must be non-empty")
        self._engine = engine
        self._provider_name = provider_name

    def implemented_endpoints(self) -> tuple[tuple[str, str], ...]:
        return IMPLEMENTED

    def _v1(self, body: dict[str, Any], status: int = 200) -> ArchiveResponse:
        return ArchiveResponse(
            status=status,
            body=body,
            headers={API_HEADER: API_VERSION},
        )

    async def handle(
        self,
        method: str,
        path: str,
        headers: dict[str, str] | None = None,
    ) -> ArchiveResponse:
        route = urlsplit(path)
        target = route.path

        if method != "GET":
            return _error(405, "readonly", "archive v1 is read-only")
        if target in ("/health", "/api/v1/health"):
            return self._v1({"status": "ok"})
        if not target.startswith("/api/v1"):
            return _error(404, "not_found", f"unknown path {target!r}")

        declared = _header(headers, API_HEADER)
        if declared is not None and not accepts_api(declared):
            return _error(
                400,
                "api_version",
                f"client declares API {declared!r}, server serves v{API_VERSION}",
            )

        if target == "/api/v1":
            return self._v1(self._root())
        if target == "/api/v1/entities":
            return await self._entities(route.query)
        if target.startswith("/api/v1/entities/") and len(target) > len("/api/v1/entities/"):
            return await self._entity(unquote(target[len("/api/v1/entities/") :]))
        return _error(404, "not_found", f"unknown path {target!r}")

    def _root(self) -> dict[str, Any]:
        return {
            "api_version": API_VERSION,
            "provider": self._provider_name,
            "endpoints": [
                {"method": method, "path": path, "summary": summary}
                for method, path, summary in ENDPOINTS
            ],
            "types": [manifest.canonical_type for manifest in self._engine.types],
        }

    def _resolve_kind(self, kind: str) -> tuple[str, ...]:
        if "." in kind:
            return (kind,)
        matched = tuple(
            manifest.canonical_kind(local)
            for manifest in self._engine.types
            for local in manifest.object_kinds
            if local == kind
        )
        return matched or (kind,)

    async def _entities(self, query: str) -> ArchiveResponse:
        params = parse_qs(query, keep_blank_values=True)
        kind = params.get("kind", [""])[0].strip()
        limit = _int_param(params, "limit", DEFAULT_LIMIT, low=1, high=MAX_LIMIT)
        offset = _int_param(params, "offset", 0, low=0, high=None)

        filters: list[Filter] = []
        if kind:
            filters.append(Filter(axis="kind", op=Operator.ANY_OF, values=self._resolve_kind(kind)))
        request = Query(all=tuple(filters), limit=limit, offset=offset)
        try:
            result = await self._engine.query(request)
        except (StorageQueryError, ArchiveValidationError, ValueError) as error:
            return _error(400, "bad_query", str(error))

        entities = await self._engine.fetch_many(result.ids)
        return self._v1(
            {
                "api_version": API_VERSION,
                "ids": [str(entity_id) for entity_id in result.ids],
                "total": result.total,
                "limit": result.limit,
                "offset": result.offset,
                "entities": [archive_card(entity) for entity in entities],
            }
        )

    async def _entity(self, entity_id: str) -> ArchiveResponse:
        entity = await self._engine.get(EntityId(entity_id))
        if entity is None:
            return _error(404, "not_found", f"entity {entity_id!r} not found")
        return ArchiveResponse(
            status=200,
            body=archive_card(entity),
            headers={API_HEADER: API_VERSION, "ETag": f'"r{entity.rev}"'},
        )


__all__ = [
    "ArchiveApi",
    "ArchiveResponse",
    "DEFAULT_LIMIT",
    "IMPLEMENTED",
    "MAX_LIMIT",
    "archive_card",
    "card",
]
