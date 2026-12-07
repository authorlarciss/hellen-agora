"""HTTP API v1: generic-объекты модели, без домена и без записи.

Шлюз не знает, что такое сессия: он отдаёт карточки объектов провайдера.
S1 (сессия и архив) получается запросом `kind=session|turn`, а не веткой
`if kind == "session"`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from hellen_alphabet.psi.contracts.alpha import Capability
from hellen_axis.psi.contracts.alpha import Entity, EntityId, Filter, Operator, Query
from hellen_axis.psi.contracts.delta import IProvider, StorageQueryError
from hellen_axis.psi.contracts.iota import facet_to_data, schema_to_data

from hellen_agora.gamma.public.api_contract import (
    API_HEADER,
    API_VERSION,
    ENDPOINTS,
    OPEN_PATHS,
    accepts_api,
)
from hellen_agora.psi.contracts.alpha import PluginManifest, RejectedPlugin
from hellen_agora.psi.contracts.beta import PluginRegistry

#: Маршруты, которые действительно реализованы. Контрактный тест сверяет
#: это множество с `ENDPOINTS`.
IMPLEMENTED: tuple[tuple[str, str], ...] = (
    ("GET", "/api/v1"),
    ("GET", "/api/v1/schema"),
    ("GET", "/api/v1/providers"),
    ("GET", "/api/v1/entities"),
    ("GET", "/api/v1/entities/{id}"),
)

#: Пределы выдачи по умолчанию.
DEFAULT_LIMIT = 50
MAX_LIMIT = 200


@dataclass(frozen=True, slots=True)
class Response:
    """Ответ API: статус, JSON-тело и заголовки."""

    status: int
    body: dict[str, Any]
    headers: dict[str, str] = field(default_factory=dict)


def _header(headers: dict[str, str] | None, name: str) -> str | None:
    if not headers:
        return None
    wanted = name.lower()
    for key, value in headers.items():
        if key.lower() == wanted:
            return value
    return None


def _error(status: int, code: str, message: str) -> Response:
    return Response(status=status, body={"error": {"code": code, "message": message}})


def _manifest_data(manifest: PluginManifest) -> dict[str, str]:
    return {
        "name": manifest.name,
        "kind": manifest.kind.value,
        "requires_contract": manifest.requires_contract,
    }


def _rejected_data(plugin: RejectedPlugin) -> dict[str, str]:
    return {"name": plugin.name, "kind": plugin.kind, "reason": plugin.reason}


def card(entity: Entity) -> dict[str, Any]:
    """Карточка объекта: только данные, без доменных типов."""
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
        "scalars": dict(entity.scalars),
        "facets": {
            axis: [facet_to_data(value) for value in values]
            for axis, values in entity.facets.items()
        },
    }


class AgoraApi:
    """Чистый HTTP-слой: принимает метод/путь/заголовки, отдаёт `Response`."""

    def __init__(self, registry: PluginRegistry, provider: IProvider, provider_name: str) -> None:
        if not provider_name.strip():
            raise ValueError("provider name must be non-empty")
        self._registry = registry
        self._provider = provider
        self._provider_name = provider_name

    def implemented_endpoints(self) -> tuple[tuple[str, str], ...]:
        """Маршруты, которые API реально обслуживает."""
        return IMPLEMENTED

    def _v1(self, body: dict[str, Any], status: int = 200) -> Response:
        return Response(
            status=status,
            body=body,
            headers={API_HEADER: API_VERSION},
        )

    async def handle(
        self,
        method: str,
        path: str,
        headers: dict[str, str] | None = None,
    ) -> Response:
        """Обработать запрос; запись запрещена целиком (read-only v1)."""
        route = urlsplit(path)
        target = route.path

        if method != "GET":
            return _error(405, "readonly", "agora v1 is read-only")
        if target in OPEN_PATHS:
            return Response(status=200, body={"status": "ok"})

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
        if target == "/api/v1/schema":
            return self._v1(await self._schema())
        if target == "/api/v1/providers":
            return self._v1(self._providers())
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
            "providers": [_manifest_data(item) for item in self._registry.available],
            "rejected": [_rejected_data(item) for item in self._registry.rejected],
        }

    def _providers(self) -> dict[str, Any]:
        return {
            "available": [_manifest_data(item) for item in self._registry.available],
            "rejected": [_rejected_data(item) for item in self._registry.rejected],
        }

    async def _schema(self) -> dict[str, Any]:
        schema = await self._provider.get_schema()
        return {
            "api_version": API_VERSION,
            "provider": self._provider_name,
            "readonly": True,
            "schema": schema_to_data(schema),
        }

    async def _entities(self, query: str) -> Response:
        params = parse_qs(query, keep_blank_values=True)
        kind = params.get("kind", [""])[0].strip()
        text = params.get("text", [""])[0].strip()
        limit = _int_param(params, "limit", DEFAULT_LIMIT, low=1, high=MAX_LIMIT)
        offset = _int_param(params, "offset", 0, low=0, high=None)

        filters: list[Filter] = []
        if kind:
            filters.append(Filter(axis="kind", op=Operator.CONTAINS, values=(kind,)))
        if text:
            filters.append(Filter(axis="text", op=Operator.SCALAR_EQ, values=(text,)))
        request = Query(all=tuple(filters), limit=limit, offset=offset)
        try:
            result = await self._provider.query(request)
        except (StorageQueryError, ValueError) as error:
            return _error(400, "bad_query", str(error))

        entities = await self._provider.fetch_many(result.ids)
        return self._v1(
            {
                "api_version": API_VERSION,
                "ids": [str(entity_id) for entity_id in result.ids],
                "total": result.total,
                "limit": result.limit,
                "offset": result.offset,
                "entities": [card(entity) for entity in entities],
            }
        )

    async def _entity(self, entity_id: str) -> Response:
        entity = await self._provider.get(EntityId(entity_id))
        if entity is None:
            return _error(404, "not_found", f"entity {entity_id!r} not found")
        return Response(
            status=200,
            body=card(entity),
            headers={API_HEADER: API_VERSION, "ETag": f'"r{entity.rev}"'},
        )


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


__all__ = ["DEFAULT_LIMIT", "IMPLEMENTED", "MAX_LIMIT", "AgoraApi", "Response", "card"]
