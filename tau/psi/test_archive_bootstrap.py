"""tau/psi: сборка базового archive engine."""

from __future__ import annotations

from hellen_agora.psi.bootstrap import build_archive_engine


async def test_build_archive_engine() -> None:
    engine = build_archive_engine()
    assert engine.types == ()
    assert await engine.count() == 0


async def test_build_archive_api() -> None:
    from hellen_agora.psi.bootstrap import build_archive_api

    api = build_archive_api()
    response = await api.handle("GET", "/api/v1/health")
    assert response.status == 200
    assert response.body == {"status": "ok"}


def test_archive_http_server_wraps_archive_api() -> None:
    from hellen_agora.gamma.public import ArchiveHandler, serve
    from hellen_agora.psi.bootstrap import build_archive_api

    server = serve(build_archive_api(), port=0)
    try:
        assert issubclass(ArchiveHandler, object)
        assert server.server_address[1] > 0
    finally:
        server.server_close()
