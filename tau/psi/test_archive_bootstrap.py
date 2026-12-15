"""tau/psi: сборка базового archive engine."""

from __future__ import annotations

from hellen_agora.psi.bootstrap import build_archive_engine


async def test_build_archive_engine() -> None:
    engine = build_archive_engine()
    assert engine.types == ()
    assert await engine.count() == 0
