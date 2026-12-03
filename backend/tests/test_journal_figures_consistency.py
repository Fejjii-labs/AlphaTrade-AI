"""One fixture set through every stats endpoint: the same trades give the same figures.

Covers the Dashboard calendar (``/journal/statistics/calendar``), Trades -> Stats
(``/journal/statistics``) and the Autonomous per-strategy stats
(``/autonomous/strategy-stats``). Shared definition: ``journal_trade_figures``.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import JournalTrade, UserStrategy, UserStrategyVersion
from app.schemas.common import (
    JournalTradeSource,
    JournalTradeStatus,
    StrategyId,
    TradeDirection,
    TradeResult,
)
from tests.test_at031_journal_statistics import ORG_A, USER_A, _auth, _build_env

T0 = datetime(2026, 7, 10, 8, 0, tzinfo=UTC)
EMAIL = "stats-a@test.example"
_BOT = JournalTradeSource.PAPER_EXECUTION


@pytest.fixture
def env() -> Iterator[tuple[TestClient, sessionmaker[Session], dict[str, str]]]:
    client, factory = _build_env()
    with client:
        yield client, factory, _auth(client, EMAIL)


def _strategy(factory: sessionmaker[Session]) -> tuple[uuid.UUID, uuid.UUID]:
    with factory() as session:
        strategy = UserStrategy(
            organization_id=ORG_A,
            user_id=USER_A,
            name="Nested BTC",
            setup_type=StrategyId.NESTED_CONTINUATION,
        )
        session.add(strategy)
        session.flush()
        version = UserStrategyVersion(strategy_id=strategy.id, version=1, card={"name": "n"})
        session.add(version)
        session.commit()
        return strategy.id, version.id


def _trade(
    factory: sessionmaker[Session],
    *,
    net_pnl: str | None,
    n: int,
    source: JournalTradeSource = _BOT,
    exchange: str | None = "BLOFIN_DEMO",
    result: TradeResult = TradeResult.OPEN,
    exit_reason: str | None = None,
    strategy_id: uuid.UUID | None = None,
    version_id: uuid.UUID | None = None,
    prices: bool = True,
) -> None:
    with factory() as session:
        session.add(
            JournalTrade(
                organization_id=ORG_A,
                user_id=USER_A,
                source=source,
                status=JournalTradeStatus.CLOSED,
                exchange=exchange,
                symbol="BTCUSDT",
                timeframe="15m",
                direction=TradeDirection.LONG,
                result=result,
                net_pnl=Decimal(net_pnl) if net_pnl is not None else None,
                entry_price=Decimal("100") if prices else None,
                exit_price=Decimal("101") if prices else None,
                size=Decimal("1"),
                exit_reason=exit_reason,
                entry_time=T0 + timedelta(hours=n),
                exit_time=T0 + timedelta(hours=n, minutes=30),
                user_strategy_id=strategy_id,
                strategy_version_id=version_id,
                tags=[],
                planned_targets=[],
            )
        )
        session.commit()


def _seed(factory: sessionmaker[Session]) -> uuid.UUID:
    """Seven countable bot trades on BloFin demo plus rows that must not count."""
    strategy_id, version_id = _strategy(factory)
    # Counted: wins 2, losses 3, breakeven 1, one with no recorded P&L.
    _trade(factory, net_pnl="100", n=1, result=TradeResult.WIN, strategy_id=strategy_id)
    _trade(factory, net_pnl="50", n=2, result=TradeResult.WIN, version_id=version_id)
    _trade(factory, net_pnl="-30", n=3, result=TradeResult.LOSS, version_id=version_id)
    # Stored label says WIN, the P&L says loss: the P&L wins.
    _trade(factory, net_pnl="-20", n=4, result=TradeResult.WIN, version_id=version_id)
    _trade(factory, net_pnl="0", n=5, result=TradeResult.BREAKEVEN, version_id=version_id)
    # Filled and closed, P&L not recorded yet: a trade, but not a win, loss or $0.
    _trade(factory, net_pnl=None, n=6, result=TradeResult.WIN, version_id=version_id)
    _trade(
        factory,
        net_pnl="-80",
        n=7,
        result=TradeResult.LOSS,
        exit_reason="liquidation",
        version_id=version_id,
    )
    # Never counted: a cancelled order that reached CLOSED, and a no-fill order.
    _trade(factory, net_pnl=None, n=8, exit_reason="cancelled", version_id=version_id)
    _trade(factory, net_pnl=None, n=9, prices=False, version_id=version_id)
    # Internal simulator trade: not BloFin demo, so not in the demo scope.
    _trade(factory, net_pnl="1000", n=10, exchange="PAPER_INTERNAL", result=TradeResult.WIN)
    return strategy_id


def _figures(env_: tuple[TestClient, Any, dict[str, str]], **params: str) -> dict[str, Any]:
    """The same figures from every endpoint, normalised to one shape."""
    client, _factory, headers = env_
    stats = client.get("/journal/statistics", headers=headers, params=params)
    calendar = client.get("/journal/statistics/calendar", headers=headers, params=params)
    autonomous = client.get("/autonomous/strategy-stats", headers=headers, params=params)
    for response in (stats, calendar, autonomous):
        assert response.status_code == 200, response.text
    by_strategy = client.get(
        "/journal/statistics", headers=headers, params={**params, "group_by": "strategy"}
    )
    assert by_strategy.status_code == 200, by_strategy.text
    s = stats.json()["overall"]
    c = calendar.json()["summary"]
    a = autonomous.json()
    bucket_total = sum(b["metrics"]["trade_count"] for b in by_strategy.json()["buckets"])
    a_all = [row["stats"] for row in a["strategies"]] + [a["unattributed"]]
    return {
        "stats": (s["trade_count"], s["wins"], s["losses"], s["breakeven"], s["win_rate"]),
        "stats_pnl": s["net_pnl_total"],
        "calendar": (c["trade_count"], c["wins"], c["losses"], c["breakeven"], c["win_rate"]),
        "calendar_pnl": c["net_pnl"],
        "autonomous": tuple(
            sum(x[k] for x in a_all) for k in ("closed_trades", "wins", "losses", "breakeven")
        ),
        "autonomous_pnl": [x["net_pnl"] for x in a_all],
        "strategy_buckets_total": bucket_total,
        "liquidation": (s["liquidation_count"], c["liquidation_count"]),
        "raw": (stats.json(), calendar.json(), autonomous.json(), by_strategy.json()),
    }


def test_every_endpoint_gives_the_same_counts_win_rate_and_pnl(env: Any) -> None:
    _client, factory, _headers = env
    _seed(factory)
    out = _figures(env, scope="demo", source="paper_execution")
    expected = (7, 2, 3, 1)
    # Win rate = wins / (wins + losses) = 2 / 5; the no-P&L trade and the breakeven are out.
    assert out["stats"] == (*expected, pytest.approx(0.4))
    assert out["calendar"] == (*expected, pytest.approx(0.4))
    assert out["autonomous"] == expected
    assert out["strategy_buckets_total"] == 7
    # Net P&L over the six trades that have one; the cancelled, no-fill and simulator rows
    # add nothing.
    assert Decimal(out["stats_pnl"]) == Decimal("20")
    assert Decimal(out["calendar_pnl"]) == Decimal("20")
    assert [Decimal(x) for x in out["autonomous_pnl"] if x is not None] == [Decimal("20")]
    # #603/#604: the liquidation figures survive, identically.
    assert out["liquidation"] == (1, 1)
    stats, calendar, _autonomous, _buckets = out["raw"]
    assert Decimal(stats["overall"]["liquidation_net_pnl"]) == Decimal("-80")
    assert Decimal(calendar["summary"]["liquidation_net_pnl"]) == Decimal("-80")
    assert stats["overall"]["pnl_sample_count"] == calendar["summary"]["pnl_sample_count"] == 6


def test_unassigned_bot_trades_group_under_their_strategy(env: Any) -> None:
    _client, factory, _headers = env
    strategy_id = _seed(factory)
    out = _figures(env, scope="demo", source="paper_execution")
    _stats, _calendar, autonomous, by_strategy = out["raw"]
    # Six of the seven rows carry only the strategy version; none lands in "Unassigned".
    assert [b["key"] for b in by_strategy["buckets"]] == [str(strategy_id)]
    assert by_strategy["buckets"][0]["metrics"]["trade_count"] == 7
    (row,) = autonomous["strategies"]
    assert row["strategy_id"] == str(strategy_id)
    assert row["stats"]["closed_trades"] == 7
    assert row["stats"]["wins"] == 2 and row["stats"]["losses"] == 3
    assert row["stats"]["win_rate"] == pytest.approx(0.4)
    assert autonomous["unattributed"]["closed_trades"] == 0


def test_filtering_by_strategy_includes_version_only_bot_trades(env: Any) -> None:
    client, factory, headers = env
    strategy_id = _seed(factory)
    body = client.get(
        "/journal/statistics",
        headers=headers,
        params={"scope": "demo", "source": "paper_execution", "user_strategy_id": str(strategy_id)},
    ).json()
    assert body["overall"]["trade_count"] == 7


def test_cancelled_and_never_filled_orders_are_not_trades(env: Any) -> None:
    _client, factory, _headers = env
    _seed(factory)
    out = _figures(env, scope="demo", source="paper_execution")
    # Seven, not nine: the cancelled order and the no-fill order are excluded everywhere.
    assert out["stats"][0] == out["calendar"][0] == out["autonomous"][0] == 7
    # The legacy account filter (no scope) drops them too, in every figure.
    legacy = _client.get(
        "/journal/statistics", headers=_headers, params={"source": "paper_execution"}
    ).json()["overall"]
    assert legacy["trade_count"] == 8  # the seven plus the simulator trade
    assert legacy["wins"] == 3 and legacy["win_rate"] == pytest.approx(3 / 6)


def test_demo_scope_excludes_the_simulator_on_every_screen(env: Any) -> None:
    _client, factory, _headers = env
    _seed(factory)
    paper = _figures(env, scope="paper")
    assert paper["stats"][0] == paper["calendar"][0] == paper["autonomous"][0] == 1
    assert Decimal(paper["stats_pnl"]) == Decimal("1000")
    assert Decimal(paper["calendar_pnl"]) == Decimal("1000")


def test_missing_pnl_stays_null_everywhere(env: Any) -> None:
    _client, factory, _headers = env
    _strategy_id, version_id = _strategy(factory)
    _trade(factory, net_pnl=None, n=1, result=TradeResult.WIN, version_id=version_id)
    out = _figures(env, scope="demo", source="paper_execution")
    stats, calendar, autonomous, _buckets = out["raw"]
    assert stats["overall"]["trade_count"] == calendar["summary"]["trade_count"] == 1
    assert stats["overall"]["net_pnl_total"] is None
    assert calendar["summary"]["net_pnl"] is None
    (row,) = autonomous["strategies"]
    assert row["stats"]["closed_trades"] == 1
    assert row["stats"]["net_pnl"] is None
    # The stored WIN label is not a win without a P&L.
    assert row["stats"]["wins"] == 0 and row["stats"]["win_rate"] is None
    assert stats["overall"]["win_rate"] is None and calendar["summary"]["win_rate"] is None


def test_real_money_scope_selects_the_same_rows_on_every_screen(env: Any) -> None:
    _client, factory, _headers = env
    _seed(factory)
    _trade(
        factory,
        net_pnl="-40",
        n=11,
        source=JournalTradeSource.BLOFIN_LIVE_MANUAL,
        exchange="BLOFIN_LIVE",
    )
    real = _figures(env, scope="real_money")
    assert real["stats"][0] == real["calendar"][0] == real["autonomous"][0] == 1
    assert Decimal(real["stats_pnl"]) == Decimal("-40")
    demo = _figures(env, scope="demo")
    assert demo["stats"][0] == demo["calendar"][0] == demo["autonomous"][0] == 7
