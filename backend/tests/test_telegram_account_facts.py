"""Telegram co-pilot account facts: practice-account trades only, figures computed
here (the brain only quotes them), cached briefly, and best-effort."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select

from app.db.models import JournalTrade
from app.schemas.common import JournalTradeStatus, TradeResult
from app.telegram_conversation.account_facts import account_facts_source, read_account_facts
from tests.test_demo_close_requests_api import ACCOUNT, _seed_trade
from tests.test_guest_demo import SOFIEN_ORG, SOFIEN_USER, _make_env

NOW = datetime(2026, 12, 7, 18, 0, tzinfo=UTC)


@pytest.fixture
def env() -> Iterator[Any]:
    # Keep the generator alive for the whole test: closing it drops the database.
    yield from _make_env(
        governed_blofin_demo_organization_id=str(SOFIEN_ORG),
        governed_blofin_demo_user_id=str(SOFIEN_USER),
        governed_blofin_demo_account_id=str(ACCOUNT),
    )


def _close(
    env: Any,
    command_id: uuid.UUID,
    *,
    label: str | None,
    pnl: str,
    risk: str | None,
    result: TradeResult,
    hours_ago: float,
) -> None:
    with env.factory() as session:
        trade = session.scalar(
            select(JournalTrade).where(JournalTrade.execution_lifecycle_id == command_id)
        )
        assert trade is not None
        trade.status = JournalTradeStatus.CLOSED
        trade.strategy_label = label
        trade.net_pnl = Decimal(pnl)
        trade.planned_risk_amount = None if risk is None else Decimal(risk)
        trade.result = result
        trade.exit_time = NOW - timedelta(hours=hours_ago)
        trade.exit_reason = "stop"
        session.commit()


def test_recent_trades_and_strategy_results_cover_the_practice_account_only(env: Any) -> None:
    a = _seed_trade(env, symbol="SOL-USDT")
    b = _seed_trade(env, symbol="ETH-USDT")
    c = _seed_trade(env, symbol="BTC-USDT")
    other = _seed_trade(env, symbol="XRP-USDT", account=uuid.uuid4())
    old = _seed_trade(env, symbol="ZEC-USDT")
    _close(env, a, label="Nested", pnl="20", risk="10", result=TradeResult.WIN, hours_ago=1)
    _close(env, b, label="Nested", pnl="-10", risk="10", result=TradeResult.LOSS, hours_ago=2)
    _close(env, c, label="D-line", pnl="5.5", risk=None, result=TradeResult.WIN, hours_ago=3)
    _close(env, other, label="Nested", pnl="99", risk="10", result=TradeResult.WIN, hours_ago=1)
    _close(env, old, label="Nested", pnl="50", risk="10", result=TradeResult.WIN, hours_ago=24 * 40)

    with env.factory() as session:
        facts = read_account_facts(session, env.settings, organization_id=SOFIEN_ORG, now=NOW)

    recent = facts["recent_closed_trades"]
    assert [t["coin"] for t in recent] == ["SOL", "ETH", "BTC"]
    assert recent[0] == {
        "coin": "SOL",
        "side": "long",
        "strategy": "Nested",
        "timeframe": "15m",
        "result": "win",
        "pnl_usd": "20.00",
        "r": "2.00",
        "closed_at_utc": "2026-12-07 17:00",
        "exit_reason": "stop",
    }
    assert recent[2]["r"] is None  # no planned risk: no R
    stats = {s["strategy"]: s for s in facts["strategy_results_last_30_days"]}
    assert stats["Nested"] == {
        "strategy": "Nested",
        "trades": 2,
        "wins": 1,
        "losses": 1,
        "win_rate_percent": "50",
        "pnl_usd": "10.00",
        "total_r": "1.00",
        "average_r": "0.50",
    }
    assert stats["D-line"]["total_r"] is None
    assert facts["closed_trades_last_30_days"] == 3
    assert facts["pnl_last_30_days_usd"] == "15.50"


def test_another_organization_gets_nothing(env: Any) -> None:
    with env.factory() as session:
        assert (
            read_account_facts(session, env.settings, organization_id=uuid.uuid4(), now=NOW) == {}
        )


def test_source_caches_briefly_and_fails_closed_to_empty(env: Any) -> None:
    tick = [0.0]
    read = account_facts_source(
        env.factory, SOFIEN_ORG, env.settings, clock=lambda: NOW, monotonic=lambda: tick[0]
    )
    first = read()
    assert first["recent_closed_trades"] == []
    a = _seed_trade(env, symbol="SOL-USDT")
    _close(env, a, label="Nested", pnl="20", risk="10", result=TradeResult.WIN, hours_ago=1)
    assert read()["recent_closed_trades"] == []  # cached
    tick[0] = 60.0
    assert [t["coin"] for t in read()["recent_closed_trades"]] == ["SOL"]

    def broken() -> Any:
        raise RuntimeError("db down")

    failing = account_facts_source(broken, SOFIEN_ORG, env.settings)  # type: ignore[arg-type]
    assert failing() == {}


def test_snapshot_carries_the_account_and_its_summary_names_the_equity() -> None:
    from app.telegram_conversation.snapshot import Snapshot

    snap = Snapshot({"account": {"practice_account_equity_usd": "10234.50"}})
    assert "Practice account equity: $10234.50" in snap.summary()


def test_practice_account_equity_comes_from_the_last_reading(env: Any) -> None:
    from sqlalchemy import text

    from app.db.models import AccountRiskAccountingState

    with env.factory() as session:
        session.execute(text("PRAGMA foreign_keys=OFF"))  # no exchange-account row needed
        session.add(
            AccountRiskAccountingState(
                organization_id=SOFIEN_ORG,
                account_id=ACCOUNT,
                reserved_notional=Decimal("0"),
                reserved_daily_loss=Decimal("0"),
                reserved_trade_slots=0,
                actual_notional=Decimal("0"),
                actual_daily_loss=Decimal("0"),
                actual_trade_count=0,
                symbol_reserved={},
                symbol_actual={},
                max_notional=Decimal("100000"),
                max_daily_loss=Decimal("100000"),
                max_trade_slots=3,
                max_symbol_notional=Decimal("100000"),
                demo_equity_last=Decimal("125574.6234"),
                demo_equity_last_at=NOW - timedelta(minutes=2),
            )
        )
        session.commit()
        facts = read_account_facts(session, env.settings, organization_id=SOFIEN_ORG, now=NOW)
    assert facts["practice_account_equity_usd"] == "125574.62"
    assert facts["equity_read_at_utc"] == "2026-12-07 17:58"


def test_bot_trades_are_named_by_their_strategy_version_like_the_dashboard(env: Any) -> None:
    from app.db.models import UserStrategy, UserStrategyVersion
    from app.schemas.common import StrategyId

    a = _seed_trade(env, symbol="SOL-USDT")
    b = _seed_trade(env, symbol="ETH-USDT")
    _close(env, a, label=None, pnl="20", risk="10", result=TradeResult.WIN, hours_ago=1)
    _close(env, b, label=None, pnl="-10", risk="10", result=TradeResult.LOSS, hours_ago=2)
    with env.factory() as session:
        strategy = UserStrategy(
            organization_id=SOFIEN_ORG,
            user_id=SOFIEN_USER,
            name="Nested ETHUSDT long 30m",
            setup_type=StrategyId.NESTED_CONTINUATION,
            current_version=1,
        )
        session.add(strategy)
        session.flush()
        version = UserStrategyVersion(strategy_id=strategy.id, version=1, card={})
        session.add(version)
        session.flush()
        trade = session.scalar(select(JournalTrade).where(JournalTrade.execution_lifecycle_id == a))
        assert trade is not None
        trade.strategy_version_id = version.id
        session.commit()
        facts = read_account_facts(session, env.settings, organization_id=SOFIEN_ORG, now=NOW)
    names = {t["coin"]: t["strategy"] for t in facts["recent_closed_trades"]}
    assert names["SOL"] == "Nested"
    assert names["ETH"] == "Telegram or other bot trade"
