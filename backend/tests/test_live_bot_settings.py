"""Read-only "Live bot settings" block in the agent's stored facts."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.db.base import Base
from app.db.models import Organization, User, UserStrategy, WatchlistItem
from app.interactive_agent.service import _with_live_bot_settings
from app.schemas.common import StrategyId
from app.services.live_bot_settings import (
    HEADER,
    BotAccountSettings,
    CoinStrategies,
    load_live_bot_settings,
    render_live_bot_settings,
)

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


def test_loader_reads_enabled_coins_and_strategy_names_only(session: Session) -> None:
    nested = UserStrategy(
        organization_id=ORG, user_id=USER, name="My Nested", setup_type=next(iter(StrategyId))
    )
    session.add(nested)
    session.flush()
    session.add_all(
        [
            WatchlistItem(
                organization_id=ORG,
                user_id=USER,
                symbol="BTCUSDT",
                exchange="BLOFIN_DEMO",
                strategy_ids=[str(nested.id)],
                enabled=True,
            ),
            WatchlistItem(
                organization_id=ORG,
                user_id=USER,
                symbol="SOLUSDT",
                exchange="BLOFIN_DEMO",
                strategy_ids=[str(nested.id)],
                enabled=False,
            ),
        ]
    )
    session.commit()
    text = load_live_bot_settings(session, _settings(), organization_id=ORG, user_id=USER)
    assert "- BTCUSDT: My Nested" in text
    assert "SOLUSDT" not in text  # disabled coin
    assert str(nested.id) not in text
    assert "Risk per trade: not set saved for the bot (defaults in use)" in text


def test_agent_adds_the_block_only_for_bot_questions(session: Session) -> None:
    kwargs = {"organization_id": ORG, "user_id": USER}
    asked = _with_live_bot_settings(
        session, _settings(), "facts", "What timeframes is Nested on?", **kwargs
    )
    assert asked.startswith("facts\n\n" + HEADER)
    unrelated = _with_live_bot_settings(session, _settings(), "facts", "hello there", **kwargs)
    assert unrelated == "facts"
