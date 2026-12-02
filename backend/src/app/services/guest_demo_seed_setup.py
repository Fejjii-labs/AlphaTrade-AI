"""Strategies, risk and bot settings, watchlist and alert preferences for the guest demo.

Safety: every seeded strategy is stored with ``enabled=False`` (the paper and BloFin workers
scan ``UserStrategy.enabled``), the bot is never armed, no execution account is created, and
Telegram stays unconnected with every external delivery channel off.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import select

from app.db.models import UserStrategy, UserStrategyVersion
from app.repositories.watcher_watchlist import WatcherWatchlistRepository
from app.schemas.autonomous_trading_settings import AutonomousTradingSettingsUpdate
from app.schemas.common import (
    NotificationDigestMode,
    PaperAlertSeverity,
    PaperAlertType,
    StrategyId,
    StrategyValidationStatus,
    Timeframe,
)
from app.schemas.notifications import NotificationPreferencesUpdate
from app.schemas.risk import UserRiskSettingsUpdate
from app.schemas.strategy_library import StrategyCard, UserStrategyCreate, UserStrategyVersionCreate
from app.services.audit_service import AuditService
from app.services.autonomous_trading_settings_service import AutonomousTradingSettingsService
from app.services.guest_demo_seed_common import (
    ACCOUNT_BALANCE,
    LANES,
    MANUAL_STRATEGY_NAME,
    MARKETS,
    Lane,
    SeedContext,
    StrategyHandle,
)
from app.services.notifications.preferences_service import NotificationPreferencesService
from app.services.risk.settings_service import RiskSettingsService
from app.services.strategy_library_service import StrategyLibraryService

# The two trade caps stay separate and labelled, as in the real app: the account cap is the
# risk setting; the bot cap is the autonomous setting and may not exceed the account cap.
ACCOUNT_MAX_TRADES_PER_DAY = 8
BOT_MAX_TRADES_PER_DAY = 4

_RULES: dict[str, dict[str, list[str]]] = {
    "D-line": {
        "entry": ["Price touches the daily D-line level and rejects it."],
        "confirm": [
            "A candle closes back through the line.",
            "Volume is not rising into the level.",
        ],
        "stop": ["Beyond the rejection wick, plus a small buffer."],
        "tp": ["Half off at 1R, a quarter at 2R, the rest runs."],
        "runner": ["Move the stop to breakeven after the first target, then trail."],
        "no_trade": ["No entry in the first 15 minutes after a major news release."],
    },
    "Nested": {
        "entry": ["Higher-timeframe trend is intact and a nested pullback finishes."],
        "confirm": ["The nested structure breaks in the trend direction."],
        "stop": ["Below the nested low (above the nested high for shorts)."],
        "tp": ["Half off at 1.5R, a quarter at 3R, the rest runs."],
        "runner": ["Trail under the previous swing once the second target fills."],
        "no_trade": ["No entry against the daily trend."],
    },
    "SFP": {
        "entry": ["Price sweeps a key level with a wick and closes back inside."],
        "confirm": ["A reclaim close back inside the level."],
        "stop": ["Beyond the sweep extreme."],
        "tp": ["Half off at 1.5R, the rest at 3R."],
        "runner": ["Move the stop to breakeven after the first target."],
        "no_trade": ["Skip the setup if the level was swept twice in the last hour."],
    },
    "Manual": {
        "entry": ["A planned level with a written reason before entry."],
        "confirm": ["The trade fits at least one written playbook setup."],
        "stop": ["A hard stop is set when the order is placed."],
        "tp": ["Scale out at the planned levels."],
        "runner": ["Leave a small runner only if the stop is at breakeven."],
        "no_trade": ["No trades after two losses in a row on the same day."],
    },
}


def _card(
    name: str, family: str, symbols: list[str], timeframe: str, *, version: int
) -> StrategyCard:
    rules = _RULES[family]
    entry = list(rules["entry"])
    if version > 1:
        entry.append("Version 2: wait for the candle close before entering.")
    return StrategyCard(
        strategy_name=name,
        asset_universe=symbols,
        timeframes=[Timeframe(timeframe)],
        entry_conditions=entry,
        confirmation_conditions=rules["confirm"],
        invalidation=["The setup is invalid if price closes beyond the stop level."],
        stop_loss=rules["stop"],
        take_profit_plan=rules["tp"],
        runner_plan=rules["runner"],
        position_sizing=["Risk a fixed small share of the account per trade (synthetic sample)."],
        no_trade_rules=rules["no_trade"],
        success_criteria=["Positive expectancy over at least 30 trades (sample rules only)."],
        validation_status=(
            StrategyValidationStatus.IN_REVIEW if version > 1 else StrategyValidationStatus.DRAFT
        ),
    )


def seed_strategies(ctx: SeedContext) -> dict[str, StrategyHandle]:
    """One strategy per lane plus a manual one, all disabled. Keys: lane keys and ``manual``."""
    service = StrategyLibraryService(ctx.session)
    handles: dict[str, StrategyHandle] = {}
    for lane in LANES:
        handles[lane.key] = _create(ctx, service, lane)
    handles["manual"] = _create_manual(ctx, service)
    ids = [h.strategy_id for h in handles.values()]
    for row in ctx.session.scalars(select(UserStrategy).where(UserStrategy.id.in_(ids))):
        row.enabled = False
        row.paper_eligible = False
    ctx.session.flush()
    return handles


def _create(ctx: SeedContext, service: StrategyLibraryService, lane: Lane) -> StrategyHandle:
    created = service.create(
        UserStrategyCreate(
            organization_id=ctx.organization_id,
            user_id=ctx.user_id,
            name=lane.name,
            setup_type=lane.setup_type,
            card=_card(lane.name, lane.family, [lane.symbol], lane.timeframe, version=1),
            notes="Synthetic sample strategy for the demo. Disabled: it never trades.",
        )
    )
    versions = [_version_id(ctx, created.id, 1)]
    for number in range(2, lane.versions + 1):
        service.create_version(
            created.id,
            UserStrategyVersionCreate(
                card=_card(lane.name, lane.family, [lane.symbol], lane.timeframe, version=number)
            ),
            organization_id=ctx.organization_id,
            user_id=ctx.user_id,
        )
        versions.append(_version_id(ctx, created.id, number))
    return StrategyHandle(created.id, tuple(versions), lane)


def _create_manual(ctx: SeedContext, service: StrategyLibraryService) -> StrategyHandle:
    created = service.create(
        UserStrategyCreate(
            organization_id=ctx.organization_id,
            user_id=ctx.user_id,
            name=MANUAL_STRATEGY_NAME,
            setup_type=StrategyId.MANUAL_REVIEW,
            card=_card(MANUAL_STRATEGY_NAME, "Manual", list(MARKETS), "1h", version=1),
            notes="Hand-logged trades that follow the written playbook. Synthetic sample.",
        )
    )
    return StrategyHandle(created.id, (_version_id(ctx, created.id, 1),), None)


def _version_id(ctx: SeedContext, strategy_id: uuid.UUID, version: int) -> uuid.UUID:
    row = ctx.session.scalar(
        select(UserStrategyVersion.id).where(
            UserStrategyVersion.strategy_id == strategy_id, UserStrategyVersion.version == version
        )
    )
    assert row is not None
    return row


def seed_settings(ctx: SeedContext) -> None:
    """Account cap (risk settings), bot cap (autonomous settings), watchlist and alerts."""
    audit = AuditService(ctx.session)
    RiskSettingsService(ctx.session, audit).update(
        UserRiskSettingsUpdate(
            daily_loss_limit=Decimal("300"),
            daily_target=Decimal("450"),
            max_trades_per_day=ACCOUNT_MAX_TRADES_PER_DAY,
            max_risk_per_trade_percent=Decimal("1"),
            default_account_balance=ACCOUNT_BALANCE,
            timezone="UTC",
            green_day_protection_enabled=True,
            one_loss_stop_enabled=False,
            overtrading_guard_enabled=True,
            notes="Account cap for the whole account. Synthetic demo settings.",
        ),
        organization_id=ctx.organization_id,
        user_id=ctx.user_id,
    )
    # No strategy is selected and the paper switch is not written: the bot is not armed.
    AutonomousTradingSettingsService(ctx.session, audit).update(
        AutonomousTradingSettingsUpdate(
            daily_loss_limit_percent=Decimal("3"),
            max_trades_per_day=BOT_MAX_TRADES_PER_DAY,
            risk_per_trade_percent=Decimal("0.5"),
            demo_leverage=10,
            demo_margin_mode="isolated",
        ),
        organization_id=ctx.organization_id,
        user_id=ctx.user_id,
    )
    WatcherWatchlistRepository(ctx.session).replace(
        ctx.organization_id, [(symbol, True) for symbol in MARKETS], expected_revision=0
    )
    NotificationPreferencesService(ctx.session, audit).update(
        NotificationPreferencesUpdate(
            in_app_enabled=True,
            webhook_enabled=False,
            telegram_enabled=False,
            min_severity=PaperAlertSeverity.INFO,
            enabled_alert_types=[
                PaperAlertType.PAPER_TRADE_OPENED,
                PaperAlertType.PAPER_TRADE_CLOSED,
                PaperAlertType.STOP_HIT,
                PaperAlertType.TP_HIT,
                PaperAlertType.OVERTRADING_WARNING,
                PaperAlertType.DAILY_LOSS_LOCK_WARNING,
            ],
            quiet_hours_enabled=True,
            quiet_hours_start="22:00",
            quiet_hours_end="07:00",
            timezone="UTC",
            digest_mode=NotificationDigestMode.IMMEDIATE,
        ),
        organization_id=ctx.organization_id,
        user_id=ctx.user_id,
    )
    ctx.session.flush()
