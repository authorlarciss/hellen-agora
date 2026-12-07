"""HTTP-сервер шлюза: тонкая обёртка над `AgoraApi`."""

from __future__ import annotations

import asyncio
import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

from hellen_agora.gamma.public.http_api import AgoraApi

logger = logging.getLogger(__name__)


class AgoraHandler(BaseHTTPRequestHandler):
    """Обработчик запросов; вся логика — в `AgoraApi`."""

    api: ClassVar[AgoraApi]

    def do_GET(self) -> None:  # noqa: N802 - имя диктует http.server
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_PUT(self) -> None:  # noqa: N802
        self._dispatch("PUT")

    def do_PATCH(self) -> None:  # noqa: N802
        self._dispatch("PATCH")

    def do_DELETE(self) -> None:  # noqa: N802
        self._dispatch("DELETE")

    def _dispatch(self, method: str) -> None:
        headers = dict(self.headers.items())
        response = asyncio.run(self.api.handle(method, self.path, headers))
        payload = json.dumps(response.body, ensure_ascii=False).encode("utf-8")
        self.send_response(response.status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        for key, value in response.headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        logger.info("%s - %s", self.address_string(), format % args)


def serve(api: AgoraApi, host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    """Создать сервер; вызывающий решает, запускать ли `serve_forever`."""
    handler = type("BoundAgoraHandler", (AgoraHandler,), {"api": api})
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server


__all__ = ["AgoraHandler", "serve"]
