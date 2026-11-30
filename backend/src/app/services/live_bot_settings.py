"""Read-only "Live bot settings" block for the agent's stored facts.

Lets the agent answer "what is the bot set to right now?" from the running
configuration instead of guessing. Everything here is a value an operator
chose: percentages, timeframes, flags, rule thresholds and strategy names. No
credential, key, token, account or organization id is read or printed, and
nothing is written. The values come from this service's own configuration; a
worker started with a different environment can differ until it is redeployed.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

import structlog
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.models import UserStrategy, WatchlistItem
from app.services.sfp_forward_test import MAX_TRADES, NEGATIVE_CHECK_TRADES, STOP_LOSS_R

logger = structlog.get_logger(__name__)

HEADER = "Live bot settings (read-only, no secrets):"


@dataclass(frozen=True)
class BotAccountSettings:
    """Per-owner bot settings stored in the database (None when not saved)."""

    daily_loss_limit_percent: Decimal | None = None
    risk_per_trade_percent: Decimal | None = None
    max_trades_per_day: int | None = None
    strategy_scope: str | None = None
    symbol: str | None = None
    strategy_names: Sequence[str] = ()
    using_defaults: bool = True


@dataclass(frozen=True)
class CoinStrategies:
    coin: str
    strategies: Sequence[str] = field(default_factory=tuple)


def _pct(value: Decimal | None) -> str:
    if value is None:
        return "not set"
    return f"{value.normalize():f}%"


def _on(flag: bool) -> str:
    return "on" if flag else "off"


def _list(values: Sequence[str]) -> str:
    return ", ".join(values) if values else "none"


def render_live_bot_settings(
    settings: Settings,
    *,
    account: BotAccountSettings | None = None,
    coins: Sequence[CoinStrategies] = (),
) -> str:
    """Plain-text block. Pure: depends only on its arguments."""
    account = account or BotAccountSettings()
    lines = [HEADER]
    lines.append("Strategy families (BloFin demo bot):")
    lines.append(
        f"- D-line: timeframes {_list(settings.governed_demo_dline_timeframes)}; "
        f"minimum stop distance {_pct(settings.governed_demo_dline_min_stop_distance_percent)} "
        "of entry price"
    )
    lines.append(
        f"- Nested: timeframes {_list(settings.governed_demo_nested_timeframes)}; "
        f"minimum stage {settings.governed_demo_nested_min_stage}"
    )
    sfp_start = settings.governed_demo_sfp_forward_test_start
    lines.append(
        f"- SFP: {_on(settings.governed_demo_sfp_enabled)}; risk "
        f"{_pct(settings.governed_demo_sfp_risk_percent)} of demo equity (never above the "
        "normal risk per trade); forward test starts "
        f"{sfp_start.isoformat() if sfp_start else 'not set (SFP entries refused)'}, "
        f"stops at {STOP_LOSS_R}R or worse, or {NEGATIVE_CHECK_TRADES}+ closed trades with a "
        f"negative result, or {MAX_TRADES} closed trades"
    )
    lines.append("Risk:")
    lines.append(
        f"- Risk per trade: {_pct(account.risk_per_trade_percent)} saved for the bot"
        + (" (defaults in use)" if account.using_defaults else "")
        + f"; demo stop-loss band {_pct(settings.governed_demo_stop_loss_min_percent)} to "
        f"{_pct(settings.governed_demo_stop_loss_max_percent)} of equity"
    )
    lines.append(
        f"- Daily stop: bot daily loss limit {_pct(account.daily_loss_limit_percent)} of equity"
        + (
            f"; at most {account.max_trades_per_day} bot trades per day"
            if account.max_trades_per_day is not None
            else ""
        )
    )
    lines.append(
        "- Equity stop: kill switch arms at "
        f"{_pct(settings.account_equity_stop_threshold_percent)} below the start-of-day equity"
    )
    families = settings.governed_demo_ladder_families
    lines.append("Exit ladder (stepped exits):")
    lines.append(
        f"- Partial exits on demo: {_on(settings.governed_demo_partial_exits_enabled)}; "
        f"ladder families {_list(families)}; TP1 at "
        f"{settings.governed_demo_ladder_tp1_r.normalize():f}R; "
        f"break-even after TP1 {_on(settings.governed_demo_ladder_breakeven)}; "
        f"backup stop on BloFin {_on(settings.governed_demo_ladder_backup_stop)}; "
        f"Nested ladder targets {settings.governed_demo_nested_ladder_targets}"
    )
    lines.append("Enabled strategies per coin:")
    if coins:
        lines.extend(f"- {item.coin}: {_list(item.strategies)}" for item in coins)
    else:
        lines.append("- no enabled watchlist coins are saved")
    if account.strategy_scope is not None:
        lines.append(
            f"Bot strategy scope: {account.strategy_scope}"
            + (f"; strategies {_list(account.strategy_names)}" if account.strategy_names else "")
            + (f"; coin {account.symbol}" if account.symbol else "")
        )
    if settings.governed_demo_data_mode_enabled:
        lines.append("Demo data mode is on: every valid setup is taken on every scanned coin.")
    return "\n".join(lines)


def load_live_bot_settings(
    session: Session,
    settings: Settings,
    *,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
) -> str:
    """Block for one owner. A failed database read falls back to configuration only."""
    account: BotAccountSettings | None = None
    coins: list[CoinStrategies] = []
    try:
        # A savepoint keeps a failed read from aborting the turn's transaction.
        with session.begin_nested():
            account, coins = _read_owner(session, organization_id=organization_id, user_id=user_id)
    except SQLAlchemyError:
        logger.warning("live_bot_settings_database_unavailable")
    return render_live_bot_settings(settings, account=account, coins=coins)


def _names(
    session: Session, *, organization_id: uuid.UUID, user_id: uuid.UUID
) -> Mapping[str, str]:
    rows = session.execute(
        select(UserStrategy.id, UserStrategy.name).where(
            UserStrategy.organization_id == organization_id,
            UserStrategy.user_id == user_id,
        )
    ).all()
    return {str(strategy_id): name for strategy_id, name in rows}


def _read_owner(
    session: Session, *, organization_id: uuid.UUID, user_id: uuid.UUID
) -> tuple[BotAccountSettings, list[CoinStrategies]]:
    from app.services.audit_service import AuditService
    from app.services.autonomous_trading_settings_service import (
        AutonomousTradingSettingsService,
    )

    names = _names(session, organization_id=organization_id, user_id=user_id)
    view = AutonomousTradingSettingsService(session, AuditService(session)).get(
        organization_id=organization_id, user_id=user_id
    )
    account = BotAccountSettings(
        daily_loss_limit_percent=view.daily_loss_limit_percent,
        risk_per_trade_percent=view.risk_per_trade_percent,
        max_trades_per_day=view.effective_max_trades_per_day,
        strategy_scope=view.strategy_scope,
        symbol=view.symbol,
        strategy_names=[names[str(i)] for i in view.strategy_ids if str(i) in names],
        using_defaults=view.using_defaults,
    )
    items = session.scalars(
        select(WatchlistItem)
        .where(
            WatchlistItem.organization_id == organization_id,
            WatchlistItem.user_id == user_id,
            WatchlistItem.enabled.is_(True),
        )
        .order_by(WatchlistItem.symbol)
    ).all()
    coins = [
        CoinStrategies(
            coin=item.symbol,
            strategies=tuple(names[str(i)] for i in (item.strategy_ids or []) if str(i) in names),
        )
        for item in items
    ]
    return account, coins
