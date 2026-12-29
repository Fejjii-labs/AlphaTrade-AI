"""Read-only "Live bot settings" block for the agent's stored facts.

Lets the agent answer "what is the bot set to right now?" from what the bot
runs on instead of guessing. Everything here is a value an operator chose:
percentages, timeframes, flags, rule thresholds and strategy names. No
credential, key, token, account or organization id is read or printed, and
nothing is written.

Sources, each named in the block:
- the worker's published snapshot (``services/bot_settings_snapshot.py``): the
  ``GOVERNED_DEMO_*`` values. The API process does not have those env keys, so
  its own ``Settings`` is never used for them. A missing or stale snapshot is
  reported as such instead of printing defaults.
- the owner's saved bot settings (database).
- the strategies the worker scans per coin: the same loader the worker uses
  (approved compiled strategies at their authored timeframe).
A failed read prints one "unavailable this turn" line and nothing else.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.models import UserStrategy
from app.services.bot_settings_snapshot import (
    BOT_SETTINGS_STALE_AFTER_SECONDS,
    BotSettingsSnapshot,
    load_bot_settings_snapshot,
)
from app.services.display_names import strategy_label
from app.services.sfp_forward_test import MAX_TRADES, NEGATIVE_CHECK_TRADES, STOP_LOSS_R

logger = structlog.get_logger(__name__)

HEADER = "Live bot settings (read-only, no secrets):"
UNAVAILABLE = (
    "Bot settings are unavailable this turn (they could not be read). "
    "Do not state any bot setting; say they could not be read right now."
)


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


def _age(reported_at: datetime, now: datetime) -> str:
    minutes = max(0, int((now - reported_at).total_seconds() // 60))
    return f"{minutes} min ago"


def source_line(snapshot: BotSettingsSnapshot, *, now: datetime) -> str:
    """Where the worker-run values come from and when, or why they are not shown."""
    if snapshot.state == "fresh" and snapshot.reported_at is not None:
        stamp = snapshot.reported_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
        return (
            f"Source: bot worker settings published {stamp} ({_age(snapshot.reported_at, now)}); "
            "risk limits and strategies below are read from the database now."
        )
    if snapshot.state == "stale" and snapshot.reported_at is not None:
        stamp = snapshot.reported_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
        return (
            f"Source: the bot worker last published its settings {stamp} "
            f"({_age(snapshot.reported_at, now)}), older than "
            f"{BOT_SETTINGS_STALE_AFTER_SECONDS // 60} minutes. The worker may be stopped or "
            "changed since, so its timeframes, SFP, exit ladder and demo limits are not shown "
            "and are unknown right now."
        )
    return (
        "Source: the bot worker has not published its settings, so its timeframes, SFP, exit "
        "ladder and demo limits are not shown and are unknown right now."
    )


def render_live_bot_settings(
    settings: Settings | None,
    *,
    account: BotAccountSettings | None = None,
    coins: Sequence[CoinStrategies] = (),
    source: str | None = None,
) -> str:
    """Plain-text block. Pure: depends only on its arguments.

    ``settings`` are the worker's values; None leaves the worker-run lines out.
    """
    account = account or BotAccountSettings()
    lines = [HEADER]
    if source:
        lines.append(source)
    if settings is not None:
        lines.extend(_worker_family_lines(settings))
    lines.append("Risk:")
    lines.append(
        f"- Risk per trade: {_pct(account.risk_per_trade_percent)} saved for the bot"
        + (" (defaults in use)" if account.using_defaults else "")
        + (
            f"; demo stop-loss band {_pct(settings.governed_demo_stop_loss_min_percent)} to "
            f"{_pct(settings.governed_demo_stop_loss_max_percent)} of equity"
            if settings is not None
            else ""
        )
    )
    lines.append(
        f"- Daily stop: bot daily loss limit {_pct(account.daily_loss_limit_percent)} of equity"
        + (
            f"; at most {account.max_trades_per_day} bot trades per day"
            if account.max_trades_per_day is not None
            else ""
        )
    )
    if settings is not None:
        lines.append(
            "- Equity stop: kill switch arms at "
            f"{_pct(settings.account_equity_stop_threshold_percent)} below the start-of-day equity"
        )
        lines.extend(_ladder_lines(settings))
    lines.append(
        "Strategies the bot scans per coin (approved strategies at their own timeframe; "
        "demo trading is further limited by the family timeframes above):"
    )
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
    if settings is not None and settings.governed_demo_data_mode_enabled:
        lines.append("Demo data mode is on: every valid setup is taken on every scanned coin.")
    return "\n".join(lines)


def _dline_risk_text(settings: Settings) -> str:
    percent = getattr(settings, "governed_demo_dline_risk_percent", None)
    if not isinstance(percent, Decimal):
        return ""
    return f"; risk {_pct(percent)} of demo equity (never above the normal risk per trade)"


def _worker_family_lines(settings: Settings) -> list[str]:
    lines = ["Strategy families (BloFin demo bot):"]
    lines.append(
        f"- D-line: timeframes {_list(settings.governed_demo_dline_timeframes)}; "
        f"minimum stop distance {_pct(settings.governed_demo_dline_min_stop_distance_percent)} "
        "of entry price" + _dline_risk_text(settings)
    )
    lines.append(
        f"- Nested: timeframes {_list(settings.governed_demo_nested_timeframes)}; "
        f"minimum stage {settings.governed_demo_nested_min_stage}; 4h trend filter on "
        f"{_list(settings.governed_demo_nested_htf_trend_timeframes)}"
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
    return lines


def _ladder_lines(settings: Settings) -> list[str]:
    families = settings.governed_demo_ladder_families
    return [
        "Exit ladder (stepped exits):",
        f"- Partial exits on demo: {_on(settings.governed_demo_partial_exits_enabled)}; "
        f"ladder families {_list(families)}; TP1 at "
        f"{settings.governed_demo_ladder_tp1_r.normalize():f}R; "
        f"break-even after TP1 {_on(settings.governed_demo_ladder_breakeven)}; "
        f"backup stop on BloFin {_on(settings.governed_demo_ladder_backup_stop)}; "
        f"Nested ladder targets {settings.governed_demo_nested_ladder_targets}",
    ]


def load_live_bot_settings(
    session: Session,
    settings: Settings,
    *,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    now: datetime | None = None,
) -> str:
    """Block for one owner.

    ``settings`` is this (API) process's configuration, used only as the base the
    worker's published values are applied to. Any failed read gives the single
    "unavailable" line, never values built from an empty record.
    """
    moment = now or datetime.now(UTC)
    try:
        # A savepoint keeps a failed read from aborting the turn's transaction.
        with session.begin_nested():
            snapshot = load_bot_settings_snapshot(session, settings, now=moment)
            account, coins = _read_owner(session, organization_id=organization_id, user_id=user_id)
    except Exception as exc:
        logger.warning("live_bot_settings_unavailable", error_type=type(exc).__name__)
        return f"{HEADER}\n{UNAVAILABLE}"
    return render_live_bot_settings(
        snapshot.settings,
        account=account,
        coins=coins,
        source=source_line(snapshot, now=moment),
    )


def _read_owner(
    session: Session, *, organization_id: uuid.UUID, user_id: uuid.UUID
) -> tuple[BotAccountSettings, list[CoinStrategies]]:
    from app.repositories.watcher_watchlist import WatcherWatchlistRepository
    from app.services.audit_service import AuditService
    from app.services.autonomous_trading_settings_service import (
        AutonomousTradingSettingsService,
    )
    from app.workers.watcher_paper_targets import load_watchlist_scan_targets
    from app.workers.watcher_watchlist import ordered_watch_symbols

    owned = {
        row.id: row.name
        for row in session.execute(
            select(UserStrategy.id, UserStrategy.name).where(
                UserStrategy.organization_id == organization_id,
                UserStrategy.user_id == user_id,
            )
        ).all()
    }
    view = AutonomousTradingSettingsService(session, AuditService(session)).get(
        organization_id=organization_id, user_id=user_id
    )
    account = BotAccountSettings(
        daily_loss_limit_percent=view.daily_loss_limit_percent,
        risk_per_trade_percent=view.risk_per_trade_percent,
        max_trades_per_day=view.effective_max_trades_per_day,
        strategy_scope=view.strategy_scope,
        symbol=view.symbol,
        strategy_names=[strategy_label(owned[i]) for i in view.strategy_ids if i in owned],
        using_defaults=view.using_defaults,
    )
    # The worker's own loader: enabled org watchlist coins, approved compiled
    # strategies at their authored timeframe, explicit assignments included.
    symbols = ordered_watch_symbols(
        WatcherWatchlistRepository(session).load(organization_id).enabled_symbols()
    )
    targets = load_watchlist_scan_targets(
        session,
        symbols=symbols,
        organization_id=organization_id,
        limit=max(1, len(symbols) * 50),
    ).targets
    coins = [
        CoinStrategies(
            coin=symbol,
            strategies=tuple(
                dict.fromkeys(
                    f"{strategy_label(owned[t.strategy_id])} ({t.timeframe})"
                    for t in targets
                    if t.symbol == symbol and t.user_id == user_id and t.strategy_id in owned
                )
            ),
        )
        for symbol in symbols
    ]
    return account, coins
