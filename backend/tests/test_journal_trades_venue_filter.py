"""GET /journal/trades?venue=blofin_demo lists every trade with BloFin demo evidence.

Governed bot trades (source ``paper_execution``) never record ``exchange``; their
venue lives on the linked plan revision. The Trades page relies on this filter so
bot trades appear next to my own BloFin demo trades.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.schemas.common import JournalTradeSource
from tests.test_at031_journal_statistics import _auth, _build_env, _closed_trade
from tests.test_journal_performance_dashboard import _plan_revision, _set_columns


@pytest.fixture
def client() -> Iterator[tuple[TestClient, sessionmaker[Session]]]:
    test_client, factory = _build_env()
    with test_client:
        yield test_client, factory


def test_venue_filter_keeps_bot_trades_whose_venue_is_on_the_plan(
    client: tuple[TestClient, sessionmaker[Session]],
) -> None:
    test_client, factory = client
    headers = _auth(test_client, "stats-a@test.example")
    demo_plan = _plan_revision(factory, venue="BLOFIN_DEMO")
    paper_plan = _plan_revision(factory, venue="PAPER_INTERNAL")
    bot = JournalTradeSource.PAPER_EXECUTION
    on_demo = _closed_trade(factory, source=bot, symbol="ETHUSDT")
    _set_columns(factory, on_demo, trade_plan_revision_id=demo_plan)
    internal = _closed_trade(factory, source=bot, symbol="SIMUSDT")
    _set_columns(factory, internal, trade_plan_revision_id=paper_plan)
    _closed_trade(factory, source=bot, symbol="NOVENUE")
    mine = _closed_trade(factory, source=JournalTradeSource.BLOFIN_DEMO_MANUAL, symbol="SOLUSDT")
    _set_columns(factory, mine, exchange="BLOFIN_DEMO")

    def symbols(params: dict[str, str]) -> set[str]:
        response = test_client.get("/journal/trades", headers=headers, params=params)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["total"] == len(body["items"])
        return {item["symbol"] for item in body["items"]}

    assert symbols({"source": "paper_execution", "venue": "blofin_demo"}) == {"ETHUSDT"}
    assert symbols({"source": "blofin_demo_manual", "venue": "blofin_demo"}) == {"SOLUSDT"}
    assert symbols({"venue": "blofin_demo"}) == {"ETHUSDT", "SOLUSDT"}
    # Without the filter the list is unchanged.
    assert symbols({"source": "paper_execution"}) == {"ETHUSDT", "SIMUSDT", "NOVENUE"}


def test_venue_filter_rejects_unknown_values(
    client: tuple[TestClient, sessionmaker[Session]],
) -> None:
    test_client, _factory = client
    headers = _auth(test_client, "stats-a@test.example")
    response = test_client.get("/journal/trades", headers=headers, params={"venue": "live"})
    assert response.status_code == 422
