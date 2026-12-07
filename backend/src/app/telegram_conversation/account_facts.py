"""Read-only account facts for the Telegram brain: practice-account size, the last
closed trades and a 30-day result per strategy.

Only BloFin demo (practice) account trades count: bot trades whose execution belongs
to the governed demo account, and hand-placed trades the demo mirror recorded. Every
figure is computed here, so the brain quotes numbers instead of doing arithmetic (its
replies are checked against the snapshot). Best-effort: any failure leaves the part
out. Results are cached briefly because the snapshot is built for every message.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings

logger = structlog.get_logger(__name__)

RECENT_LIMIT = 5
STATS_DAYS = 30
CACHE_SECONDS = 20.0

AccountFactsSource = Callable[[], dict[str, Any]]


def _money(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN), "f")


def _r(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN), "f")


def _coin(symbol: str) -> str:
    return symbol.split("-")[0].split("/")[0].removesuffix("USDT")


def _trade_r(trade: Any) -> Decimal | None:
    risk = trade.planned_risk_amount
    if trade.net_pnl is None or risk is None or risk <= 0:
        return None
    return Decimal(trade.net_pnl) / Decimal(risk)


_FAMILIES = {"d-line": "D-line", "nested": "Nested", "sfp": "SFP"}


def _families(session: Session, organization_id: UUID, trades: list[Any]) -> dict[UUID, str]:
    """Journal trade id -> strategy family (Nested, D-line, SFP), the way the Dashboard's open
    positions name it: the trade's strategy version, else its plan's."""

    from app.db.models import (
        ExecutionCommand,
        TradePlanRevision,
        UserStrategy,
        UserStrategyVersion,
    )
    from app.services.display_names import family_label

    version_of: dict[UUID, UUID] = {
        t.id: t.strategy_version_id for t in trades if t.strategy_version_id is not None
    }
    missing = {
        t.execution_lifecycle_id: t.id
        for t in trades
        if t.strategy_version_id is None and t.execution_lifecycle_id is not None
    }
    if missing:
        for command_id, version in session.execute(
            select(ExecutionCommand.id, TradePlanRevision.strategy_version_id)
            .join(TradePlanRevision, TradePlanRevision.id == ExecutionCommand.revision_id)
            .where(
                ExecutionCommand.organization_id == organization_id,
                ExecutionCommand.id.in_(list(missing)),
            )
        ):
            if version is not None:
                version_of[missing[command_id]] = version
    if not version_of:
        return {}
    names = {
        version: family_label(setup_type)
        for version, setup_type in session.execute(
            select(UserStrategyVersion.id, UserStrategy.setup_type)
            .join(UserStrategy, UserStrategy.id == UserStrategyVersion.strategy_id)
            .where(
                UserStrategy.organization_id == organization_id,
                UserStrategyVersion.id.in_(set(version_of.values())),
            )
        )
    }
    return {trade: names[v] for trade, v in version_of.items() if names.get(v)}


def _strategy(trade: Any, families: dict[UUID, str]) -> str:
    if trade.id in families:
        return families[trade.id]
    words = (trade.strategy_label or "").replace("·", " ").split()
    if words and words[0].lower() in _FAMILIES:
        return _FAMILIES[words[0].lower()]
    if trade.execution_lifecycle_id is None:
        return "Hand-placed"
    return "Telegram or other bot trade"


def read_account_facts(
    session: Session, settings: Settings, *, organization_id: UUID, now: datetime
) -> dict[str, Any]:
    from app.db.models import AccountRiskAccountingState, ExecutionCommand, JournalTrade
    from app.schemas.common import JournalTradeSource, JournalTradeStatus
    from app.services.blofin_demo_manual_mirror import DEMO_ACCOUNT

    try:
        demo_org = UUID(settings.governed_blofin_demo_organization_id)
        demo_account = UUID(settings.governed_blofin_demo_account_id)
    except (TypeError, ValueError):
        return {}
    if demo_org != organization_id:
        return {}

    facts: dict[str, Any] = {}
    accounting = session.scalar(
        select(AccountRiskAccountingState).where(
            AccountRiskAccountingState.organization_id == organization_id,
            AccountRiskAccountingState.account_id == demo_account,
        )
    )
    if accounting is not None and accounting.demo_equity_last is not None:
        at = accounting.demo_equity_last_at
        facts["practice_account_equity_usd"] = _money(Decimal(accounting.demo_equity_last))
        if at is not None:
            facts["equity_read_at_utc"] = at.astimezone(UTC).strftime("%Y-%m-%d %H:%M")

    bot_ids = select(ExecutionCommand.id).where(
        ExecutionCommand.organization_id == organization_id,
        ExecutionCommand.account_id == demo_account,
    )
    manual_sources = (
        JournalTradeSource.BLOFIN_DEMO_MANUAL,
        JournalTradeSource.MANUAL_DEMO_TEST,
        JournalTradeSource.MANUAL,
    )
    demo_trade = or_(
        JournalTrade.execution_lifecycle_id.in_(bot_ids),
        (
            JournalTrade.source.in_(manual_sources)
            & (JournalTrade.exchange == DEMO_ACCOUNT.exchange)
            & JournalTrade.external_ref.like(f"{DEMO_ACCOUNT.ref_prefix}%")
        ),
    )
    since = now - timedelta(days=STATS_DAYS)
    closed = list(
        session.scalars(
            select(JournalTrade)
            .where(
                JournalTrade.organization_id == organization_id,
                JournalTrade.status == JournalTradeStatus.CLOSED,
                JournalTrade.exit_time.is_not(None),
                JournalTrade.exit_time >= since,
                demo_trade,
            )
            .order_by(JournalTrade.exit_time.desc())
            .limit(500)
        )
    )

    try:
        families = _families(session, organization_id, closed)
    except Exception:
        logger.warning("telegram_conversation_account_families_failed", exc_info=True)
        families = {}
    recent: list[dict[str, Any]] = []
    for trade in closed[:RECENT_LIMIT]:
        r = _trade_r(trade)
        recent.append(
            {
                "coin": _coin(trade.symbol),
                "side": getattr(trade.direction, "value", str(trade.direction)),
                "strategy": _strategy(trade, families),
                "timeframe": trade.timeframe,
                "result": getattr(trade.result, "value", str(trade.result)),
                "pnl_usd": None if trade.net_pnl is None else _money(Decimal(trade.net_pnl)),
                "r": None if r is None else _r(r),
                "closed_at_utc": None
                if trade.exit_time is None
                else trade.exit_time.astimezone(UTC).strftime("%Y-%m-%d %H:%M"),
                "exit_reason": trade.exit_reason,
            }
        )
    facts["recent_closed_trades"] = recent

    groups: dict[str, list[Any]] = {}
    for trade in closed:
        groups.setdefault(_strategy(trade, families), []).append(trade)
    stats: list[dict[str, Any]] = []
    for name, trades in sorted(groups.items()):
        wins = sum(1 for t in trades if getattr(t.result, "value", t.result) == "win")
        losses = sum(1 for t in trades if getattr(t.result, "value", t.result) == "loss")
        pnl = sum((Decimal(t.net_pnl) for t in trades if t.net_pnl is not None), Decimal("0"))
        rs = [r for r in (_trade_r(t) for t in trades) if r is not None]
        stats.append(
            {
                "strategy": name,
                "trades": len(trades),
                "wins": wins,
                "losses": losses,
                "win_rate_percent": format(
                    (Decimal(wins) * 100 / len(trades)).quantize(Decimal("1")), "f"
                ),
                "pnl_usd": _money(pnl),
                "total_r": _r(sum(rs, Decimal("0"))) if rs else None,
                "average_r": _r(sum(rs, Decimal("0")) / len(rs)) if rs else None,
            }
        )
    facts[f"strategy_results_last_{STATS_DAYS}_days"] = stats
    total_pnl = sum((Decimal(t.net_pnl) for t in closed if t.net_pnl is not None), Decimal("0"))
    facts[f"closed_trades_last_{STATS_DAYS}_days"] = len(closed)
    facts[f"pnl_last_{STATS_DAYS}_days_usd"] = _money(total_pnl)
    return facts


def account_facts_source(
    session_factory: sessionmaker[Session],
    organization_id: UUID,
    settings: Settings,
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    monotonic: Callable[[], float] = time.monotonic,
) -> AccountFactsSource:
    cached: list[tuple[float, dict[str, Any]]] = []

    def read() -> dict[str, Any]:
        tick = monotonic()
        if cached and tick - cached[0][0] < CACHE_SECONDS:
            return cached[0][1]
        try:
            with session_factory() as session:
                facts = read_account_facts(
                    session, settings, organization_id=organization_id, now=clock()
                )
        except Exception:
            logger.warning("telegram_conversation_account_facts_failed", exc_info=True)
            return {}
        cached[:] = [(tick, facts)]
        return facts

    return read
