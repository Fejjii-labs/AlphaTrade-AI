"""GET /journal/trades fills the strategy label for bot trades from their strategy version.

Bot trades (source ``paper_execution``) store only ``strategy_version_id``; the Trades
table must still show the strategy name. Hand trades with no strategy stay unlabelled.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import JournalTrade
from app.schemas.common import JournalTradeSource
from tests.test_at031_journal_statistics import (
    _auth,
    _build_env,
    _closed_trade,
    _seed_strategy_with_versions,
)


@pytest.fixture
def client() -> Iterator[tuple[TestClient, sessionmaker[Session]]]:
    test_client, factory = _build_env()
    with test_client:
        yield test_client, factory


def _items(test_client: TestClient, headers: dict[str, str]) -> dict[str, dict]:
    response = test_client.get("/journal/trades", headers=headers)
    assert response.status_code == 200, response.text
    return {item["symbol"]: item for item in response.json()["items"]}


def test_bot_trade_label_comes_from_its_strategy_version(
    client: tuple[TestClient, sessionmaker[Session]],
) -> None:
    test_client, factory = client
    headers = _auth(test_client, "stats-a@test.example")
    _strategy_id, versions = _seed_strategy_with_versions(factory, name="Nested BTCUSDT short 15m")
    bot = JournalTradeSource.PAPER_EXECUTION
    _closed_trade(factory, source=bot, symbol="BTCUSDT", strategy_version_id=versions[0])
    _closed_trade(factory, source=JournalTradeSource.MANUAL, symbol="ETHUSDT")

    items = _items(test_client, headers)
    assert items["BTCUSDT"]["strategy_label"] == "Nested BTCUSDT short 15m"
    assert items["ETHUSDT"]["strategy_label"] is None


def test_existing_label_is_kept_and_lookup_is_one_query_per_page(
    client: tuple[TestClient, sessionmaker[Session]],
) -> None:
    test_client, factory = client
    headers = _auth(test_client, "stats-a@test.example")
    _strategy_id, versions = _seed_strategy_with_versions(factory, name="Opening range", versions=2)
    bot = JournalTradeSource.PAPER_EXECUTION
    for number in range(5):
        _closed_trade(
            factory,
            source=bot,
            symbol=f"COIN{number}USDT",
            strategy_version_id=versions[number % 2],
        )
    labelled = _closed_trade(
        factory, source=bot, symbol="KEPTUSDT", strategy_version_id=versions[0]
    )
    with factory() as session:
        session.get(JournalTrade, labelled).strategy_label = "My own label"  # type: ignore[union-attr]
        session.commit()

    engine = factory.kw["bind"]
    version_selects: list[str] = []

    @event.listens_for(engine, "before_cursor_execute")
    def _count(_conn, _cursor, statement, *_rest):  # type: ignore[no-untyped-def]
        if "user_strategy_versions" in statement and statement.lstrip().startswith("SELECT"):
            version_selects.append(statement)

    try:
        items = _items(test_client, headers)
    finally:
        event.remove(engine, "before_cursor_execute", _count)

    assert items["KEPTUSDT"]["strategy_label"] == "My own label"
    assert all(items[f"COIN{n}USDT"]["strategy_label"] == "Opening range" for n in range(5))
    assert len(version_selects) == 1
