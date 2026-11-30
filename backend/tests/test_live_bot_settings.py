"""Read-only "Live bot settings" block in the agent's stored facts."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.db.base import Base
from app.db.models import Organization, User, WatchlistItem
from app.interactive_agent.service import _with_live_bot_settings
from app.persistence.worker_runtime_state import WorkerRuntimeWrite, publish_worker_runtime_state
from app.schemas.common import StrategyId, Timeframe
from app.schemas.nested_continuation import NestedContinuationSpec
from app.services.bot_settings_snapshot import load_bot_settings_snapshot, snapshot_payload
from app.services.live_bot_settings import (
    HEADER,
    UNAVAILABLE,
    BotAccountSettings,
    CoinStrategies,
    load_live_bot_settings,
    render_live_bot_settings,
)
from app.services.worker_heartbeat import _publish_effective_flags
from tests.test_strategy_brain_nested import approved

ORG = uuid.uuid4()
USER = uuid.uuid4()


def _settings(**updates: object) -> Settings:
    base: dict[str, object] = {
        "environment": "local",
        "execution_mode": "paper",
        "enable_real_trading": False,
        "exchange_mode": "paper_internal",
        "provider_mode": "mock",
    }
    base.update(updates)
    return Settings(**base)  # type: ignore[arg-type]


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine, expire_on_commit=False)() as current:
        current.add(Organization(id=ORG, name="Org"))
        current.add(User(id=USER, email="bot@test.example", hashed_password="x"))
        current.commit()
        yield current


def test_block_lists_every_requested_setting() -> None:
    text = render_live_bot_settings(
        _settings(
            governed_demo_dline_timeframes="15m,1h",
            governed_demo_dline_min_stop_distance_percent="1.5",
            governed_demo_nested_timeframes="30m",
            governed_demo_nested_min_stage="N3",
            governed_demo_sfp_enabled=True,
            governed_demo_sfp_risk_percent="0.25",
            governed_demo_sfp_forward_test_start=date(2026, 11, 28),
            governed_demo_partial_exits_enabled=True,
            governed_demo_ladder_families="nested,sfp",
            governed_demo_ladder_tp1_r="1",
            governed_demo_ladder_backup_stop=True,
            account_equity_stop_threshold_percent="10",
        ),
        account=BotAccountSettings(
            daily_loss_limit_percent=Decimal("3"),
            risk_per_trade_percent=Decimal("0.5"),
            max_trades_per_day=5,
            using_defaults=False,
        ),
        coins=[CoinStrategies("BTCUSDT", ("Nested", "D-line")), CoinStrategies("ETHUSDT", ())],
    )
    assert text.startswith(HEADER)
    assert "D-line: timeframes 15m, 1h; minimum stop distance 1.5% of entry price" in text
    assert "Nested: timeframes 30m; minimum stage N3" in text
    assert "SFP: on; risk 0.25% of demo equity" in text
    assert "forward test starts 2026-11-28" in text
    assert "-8R or worse" in text and "50+ closed trades" in text and "100 closed trades" in text
    assert "Risk per trade: 0.5% saved for the bot" in text
    assert "bot daily loss limit 3% of equity; at most 5 bot trades per day" in text
    assert "kill switch arms at 10% below the start-of-day equity" in text
    assert "ladder families nested, sfp; TP1 at 1R" in text
    assert "backup stop on BloFin on" in text
    assert "- BTCUSDT: Nested, D-line" in text and "- ETHUSDT: none" in text


def test_block_says_so_when_nothing_is_saved_or_sfp_has_no_start() -> None:
    text = render_live_bot_settings(_settings())
    assert "SFP: off" in text and "not set (SFP entries refused)" in text
    assert "no enabled watchlist coins are saved" in text
    assert "Partial exits on demo: off; ladder families none" in text


def test_block_carries_no_secret_or_identifier() -> None:
    secret = "sk-very-secret-value"
    text = render_live_bot_settings(
        _settings(
            openai_api_key=secret,
            blofin_demo_api_key=secret,
            blofin_demo_api_secret=secret,
            governed_blofin_demo_organization_id=str(ORG),
            governed_blofin_demo_user_id=str(USER),
            governed_blofin_demo_account_id=str(uuid.uuid4()),
            telegram_bot_token=secret,
            telegram_chat_id="99887766",
        )
    )
    for forbidden in (secret, str(ORG), str(USER), "99887766"):
        assert forbidden not in text
    body = text.removeprefix(HEADER).lower()
    assert not any(word in body for word in ("api_key", "token", "password", "secret"))


NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def _publish(session: Session, worker: Settings, at: datetime) -> None:
    publish_worker_runtime_state(
        sessionmaker(bind=session.get_bind()),
        WorkerRuntimeWrite(
            worker_id="paper-worker",
            heartbeat_at=at,
            autonomous_internal_paper_env_ceiling=False,
            watcher_orchestration_enabled=False,
            watcher_paper_staging_activation=False,
            telegram_paper_activation_armed=False,
            telegram_interaction_enabled=False,
            telegram_alerts_enabled=False,
            automatic_telegram_delivery_enabled=False,
            bot_settings=(snapshot_payload(worker),),
        ),
    )


def _load(session: Session) -> str:
    return load_live_bot_settings(session, _settings(), organization_id=ORG, user_id=USER, now=NOW)


def test_per_coin_strategies_come_from_the_scan_targets_not_the_watchlist_rows(
    session: Session,
) -> None:
    approved(session, ORG, USER, NestedContinuationSpec(symbol="BTCUSDT"))
    approved(
        session,
        ORG,
        USER,
        NestedContinuationSpec(symbol="ETHUSDT", trigger_timeframe=Timeframe.H1),
    )
    # What the API saves: strategy type names, which the worker never reads.
    session.add(
        WatchlistItem(
            organization_id=ORG,
            user_id=USER,
            symbol="SOLUSDT",
            exchange="BLOFIN_DEMO",
            strategy_ids=[next(iter(StrategyId)).value],
            enabled=True,
        )
    )
    session.commit()
    text = _load(session)
    btc = next(line for line in text.splitlines() if line.startswith("- BTCUSDT:"))
    eth = next(line for line in text.splitlines() if line.startswith("- ETHUSDT:"))
    assert "(15m)" in btc and "none" not in btc
    assert "(1h)" in eth and "none" not in eth
    assert "none" in next(line for line in text.splitlines() if line.startswith("- ZECUSDT:"))
    assert "SOLUSDT" not in text


def test_other_users_strategies_are_not_listed(session: Session) -> None:
    other = uuid.uuid4()
    session.add(User(id=other, email="other@test.example", hashed_password="x"))
    session.commit()
    approved(session, ORG, other, NestedContinuationSpec(symbol="BTCUSDT"))
    text = _load(session)
    assert "- BTCUSDT: none" in text


def test_worker_snapshot_is_read_not_the_api_settings(session: Session) -> None:
    worker = _settings(
        governed_demo_sfp_enabled=True,
        governed_demo_sfp_forward_test_start=date(2026, 11, 28),
        governed_demo_partial_exits_enabled=True,
        governed_demo_ladder_families="nested",
        governed_demo_ladder_backup_stop=True,
        governed_demo_dline_timeframes="1h",
        governed_demo_nested_htf_trend_timeframes="30m",
    )
    _publish(session, worker, NOW - timedelta(minutes=3))
    text = _load(session)  # the API's own settings are all defaults
    assert "SFP: on" in text and "forward test starts 2026-11-28" in text
    assert "Partial exits on demo: on; ladder families nested" in text
    assert "D-line: timeframes 1h" in text
    assert "4h trend filter on 30m" in text
    assert "Source: bot worker settings published 2026-12-01 11:57 UTC (3 min ago)" in text


def test_stale_snapshot_is_reported_and_no_defaults_are_printed(session: Session) -> None:
    _publish(session, _settings(governed_demo_sfp_enabled=True), NOW - timedelta(minutes=20))
    text = _load(session)
    assert "older than 15 minutes" in text and "20 min ago" in text
    assert "SFP" not in text.replace("SFP, exit ladder", "")
    assert "Strategy families" not in text and "Exit ladder" not in text


def test_missing_snapshot_is_reported_and_no_defaults_are_printed(session: Session) -> None:
    text = _load(session)
    assert "has not published its settings" in text
    assert "Strategy families" not in text and "forward test" not in text
    assert "Risk per trade: not set saved for the bot (defaults in use)" in text


@pytest.mark.parametrize("error", [RuntimeError("boom"), SQLAlchemyError("db")])
def test_read_error_gives_only_the_unavailable_line(
    session: Session, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    def fail(*_args: object, **_kwargs: object) -> None:
        raise error

    monkeypatch.setattr("app.services.live_bot_settings._read_owner", fail)
    text = _load(session)
    assert text == f"{HEADER}\n{UNAVAILABLE}"
    assert "Risk" not in text and "no enabled watchlist" not in text
    assert session.scalar(select(1)) == 1  # the turn's transaction is still usable


def test_worker_heartbeat_publishes_the_bot_settings(session: Session) -> None:
    worker = _settings(governed_demo_sfp_enabled=True)
    _publish_effective_flags(sessionmaker(bind=session.get_bind()), worker, now=NOW)
    snapshot = load_bot_settings_snapshot(session, _settings(), now=NOW)
    assert snapshot.state == "fresh" and snapshot.settings is not None
    assert snapshot.settings.governed_demo_sfp_enabled is True


def test_snapshot_publishes_no_secret() -> None:
    payload = snapshot_payload(
        _settings(openai_api_key="sk-very-secret-value", telegram_bot_token="tok-123")
    )
    assert "sk-very-secret-value" not in payload and "tok-123" not in payload


def test_agent_adds_the_block_only_for_bot_questions(session: Session) -> None:
    kwargs = {"organization_id": ORG, "user_id": USER}
    asked = _with_live_bot_settings(
        session, _settings(), "facts", "What timeframes is Nested on?", **kwargs
    )
    assert asked.startswith("facts\n\n" + HEADER)
    unrelated = _with_live_bot_settings(session, _settings(), "facts", "hello there", **kwargs)
    assert unrelated == "facts"
