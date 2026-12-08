"""tau/psi: сборка API поверх встроенного провайдера летописи."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from hellen_ledger.psi.contracts.alpha import (
    DYN,
    PIN,
    TURN_USER,
    ContextMode,
    DynAuthor,
    DynId,
    DynTurn,
    Pin,
    PinAuthor,
    PinId,
    Session,
    SessionId,
    Turn,
    TurnAuthor,
    TurnId,
)
from hellen_ledger.psi.contracts.delta import (
    LedgerResolver,
    dyn_payload,
    pin_payload,
    turn_payload,
)

from hellen_agora.psi.bootstrap import build_api

NOW = datetime(2026, 1, 1, tzinfo=UTC)
SESSION = SessionId("s-1")


async def seed(root: Path) -> None:
    store = LedgerResolver().open_store(root)
    await store.setup(now=NOW)
    session = Session(
        id=SESSION,
        role="dev",
        cwd="/work",
        context_mode=ContextMode.DYNAMIC,
        created_at=NOW,
    )
    await store.create_session(session)

    turn = Turn(
        id=TurnId("t-1"),
        session_id=SESSION,
        author=TurnAuthor.USER,
        text="hello",
        created_at=NOW,
    )
    dyn = DynTurn(
        id=DynId("d-1"),
        session_id=SESSION,
        static_turn_id=turn.id,
        covers_from=1,
        covers_to=1,
        text="hello",
        author=DynAuthor.FALLBACK,
        created_at=NOW,
    )
    pin = Pin(
        id=PinId("p-1"),
        session_id=SESSION,
        text="remember",
        author=PinAuthor.USER,
        created_at=NOW,
    )
    await store.append(SESSION, TURN_USER, turn_payload(turn), at=NOW)
    await store.append(SESSION, DYN, dyn_payload(dyn), at=NOW)
    await store.append(SESSION, PIN, pin_payload(pin), at=NOW)


async def test_api_built_from_ledger(tmp_path: Path) -> None:
    await seed(tmp_path)
    api = build_api(tmp_path)

    sessions = await api.handle("GET", "/api/v1/entities?kind=session")
    assert sessions.status == 200
    assert [item["id"] for item in sessions.body["entities"]] == ["s-1"]
    assert sessions.body["entities"][0]["readonly"] is True

    turns = await api.handle("GET", "/api/v1/entities?kind=turn")
    assert [item["id"] for item in turns.body["entities"]] == ["t-1"]

    card = await api.handle("GET", "/api/v1/entities/t-1")
    assert card.status == 200
    assert card.body["facets"]["text"][0]["value"] == "hello"

    schema = await api.handle("GET", "/api/v1/schema")
    assert schema.status == 200
    assert schema.body["readonly"] is True
    assert schema.body["schema"]["version"] == 1

    providers = await api.handle("GET", "/api/v1/providers")
    assert providers.body["available"][0]["name"] == "ledger"
