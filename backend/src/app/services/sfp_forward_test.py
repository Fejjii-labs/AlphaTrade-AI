"""SFP forward test on the BloFin DEMO account: stop rules and the one-time page.

Approved by Sofien on 28 Nov 2026 (demo only). The bot trades SFP on the demo
account at a reduced risk (``GOVERNED_DEMO_SFP_RISK_PERCENT``) while the owner
rates each setup in Telegram. The research rounds expect small losses, so the
test stops itself:

* the cumulative SFP result reaches **-8R or worse**, or
* **50 or more** SFP trades are closed and the cumulative result is negative, or
* **100** SFP trades are closed (end of the test), whatever the result.

Counted trades are closed bot demo trades of the SFP family in the Journal
(``PAPER_EXECUTION`` rows with an execution lifecycle on the governed demo
account, opened on or after ``GOVERNED_DEMO_SFP_FORWARD_TEST_START``). The
result of a trade in R is BloFin's realised net P&L over the planned risk
(``net_pnl / planned_risk_amount``); without both, the fee-adjusted price
estimate the daily summary uses; without prices, the trade counts toward the
number of trades only.

The rules are replayed over the trades in close order, so once a rule fired the
test stays stopped even if a later close lifts the total back above -8R. Only a
new start date restarts the count. The stop refuses new SFP demo entries
(``sfp_forward_test_stopped``); D-line and Nested are never affected. The page
(``sfp_forward_test_stopped``, a default safety-alert code) is sent once per
start date: an audit row keyed by the start date claims it. Nothing here places,
changes or cancels an order.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from decimal import Decimal
from hashlib import sha256
from uuid import UUID, uuid4

import structlog
from sqlalchemy import and_, func, select, text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.models import AuditLog, JournalTrade, UserStrategy, UserStrategyVersion
from app.schemas.audit import AuditRecordCreate
from app.schemas.common import (
    AuditEventType,
    JournalTradeSource,
    JournalTradeStatus,
    StrategyId,
)
from app.services.audit_service import AuditService
from app.services.demo_daily_summary import net_r_after_fees
from app.services.paper_exit_monitor import ExitMonitorAlert
from app.services.safety_alerts import queue_safety_alert

logger = structlog.get_logger(__name__)

SFP_FORWARD_TEST_STOPPED = "sfp_forward_test_stopped"
SFP_FORWARD_TEST_START_MISSING = "sfp_forward_test_start_missing"
AUDIT_RESOURCE = "sfp_forward_test_stop"
STOP_LOSS_R = Decimal("-8")
NEGATIVE_CHECK_TRADES = 50
MAX_TRADES = 100
_R_QUANT = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class ForwardTestStatus:
    """Counted trades and, when stopped, which rule fired and at what point."""

    start: date
    trades: int
    total_r: Decimal
    stopped: bool
    rule: str | None = None  # "loss_limit" | "negative_after_50" | "end_of_test"
    stopped_after: int | None = None
    stopped_total_r: Decimal | None = None


def evaluate_rules(start: date, results: list[Decimal | None]) -> ForwardTestStatus:
    """Replay the stop rules over trade results in close order (``None`` = no R)."""

    total = Decimal("0")
    for count, result in enumerate(results, start=1):
        if result is not None:
            total += result
        rule = None
        if total <= STOP_LOSS_R:
            rule = "loss_limit"
        elif count >= NEGATIVE_CHECK_TRADES and total < 0:
            rule = "negative_after_50"
        elif count >= MAX_TRADES:
            rule = "end_of_test"
        if rule is not None:
            final = sum((r for r in results if r is not None), Decimal("0"))
            return ForwardTestStatus(
                start=start,
                trades=len(results),
                total_r=final,
                stopped=True,
                rule=rule,
                stopped_after=count,
                stopped_total_r=total,
            )
    return ForwardTestStatus(start=start, trades=len(results), total_r=total, stopped=False)


def _trade_r(trade: JournalTrade) -> Decimal | None:
    risk = trade.planned_risk_amount
    if trade.net_pnl is not None and risk is not None and risk > 0:
        return trade.net_pnl / risk
    if None not in (trade.entry_price, trade.planned_stop_price, trade.exit_price):
        return net_r_after_fees(
            trade.direction,
            trade.entry_price,  # type: ignore[arg-type]
            trade.planned_stop_price,  # type: ignore[arg-type]
            trade.exit_price,  # type: ignore[arg-type]
        )
    return None


def closed_sfp_results(
    session: Session, *, organization_id: UUID, account_id: UUID, start: date
) -> list[Decimal | None]:
    """R of each closed bot demo SFP trade opened since ``start``, in close order."""

    since = datetime.combine(start, time.min, tzinfo=UTC)
    trades = session.scalars(
        select(JournalTrade)
        .join(UserStrategyVersion, UserStrategyVersion.id == JournalTrade.strategy_version_id)
        .join(
            UserStrategy,
            and_(
                UserStrategy.id == UserStrategyVersion.strategy_id,
                UserStrategy.organization_id == organization_id,
            ),
        )
        .where(
            JournalTrade.organization_id == organization_id,
            JournalTrade.account_id == account_id,
            JournalTrade.source == JournalTradeSource.PAPER_EXECUTION,
            JournalTrade.execution_lifecycle_id.is_not(None),
            JournalTrade.status == JournalTradeStatus.CLOSED,
            JournalTrade.entry_time >= since,
            UserStrategy.setup_type == StrategyId.SFP,
        )
        .order_by(JournalTrade.exit_time, JournalTrade.id)
    ).all()
    return [_trade_r(trade) for trade in trades]


def forward_test_status(
    session: Session, *, organization_id: UUID, account_id: UUID, start: date
) -> ForwardTestStatus:
    return evaluate_rules(
        start,
        closed_sfp_results(
            session, organization_id=organization_id, account_id=account_id, start=start
        ),
    )


def _signed_r(value: Decimal) -> str:
    return f"{'+' if value > 0 else ''}{value.quantize(_R_QUANT)}R"


def format_stop_page(status: ForwardTestStatus) -> str:
    """Plain page: why SFP stopped, result and trade count. No ids or codes."""

    why = {
        "loss_limit": "the SFP result reached -8R",
        "negative_after_50": "50 SFP trades closed with a negative result",
        "end_of_test": "100 SFP trades closed (end of the test)",
    }.get(status.rule or "", "a stop rule fired")
    count = status.trades
    noun = "trade" if count == 1 else "trades"
    return "\n".join(
        [
            "🛑 SFP forward test stopped",
            f"Why: {why}.",
            f"Result: {_signed_r(status.total_r)} over {count} {noun}"
            f" since {status.start.isoformat()}.",
            "The bot takes no new SFP trades on the demo. D-line and Nested continue.",
            "Open SFP trades keep their stop and target. Change "
            "GOVERNED_DEMO_SFP_FORWARD_TEST_START to start a new test.",
        ]
    )


def _page_claimed(session: Session, organization_id: UUID, start: date) -> bool:
    return (
        session.scalar(
            select(AuditLog.id).where(
                AuditLog.organization_id == organization_id,
                AuditLog.resource_type == AUDIT_RESOURCE,
                AuditLog.resource_id == start.isoformat(),
            )
        )
        is not None
    )


def page_forward_test_stop_once(
    session: Session,
    settings: Settings,
    *,
    organization_id: UUID,
    status: ForwardTestStatus,
    now: datetime,
) -> bool:
    """Claim and queue the one stop page for this start date. True when queued.

    The audit claim and the page commit together; the page is sent after
    commit. A second worker or a restart finds the claim and sends nothing.
    """

    if not status.stopped:
        return False
    bind = session.get_bind()
    if bind.dialect.name == "postgresql":
        digest = sha256(f"{AUDIT_RESOURCE}:{organization_id}".encode()).digest()
        session.execute(text("SET LOCAL lock_timeout = '5s'"))
        session.execute(
            select(func.pg_advisory_xact_lock(int.from_bytes(digest[:8], "big", signed=True)))
        )
    if _page_claimed(session, organization_id, status.start):
        return False
    AuditService(session, strict_mode=True).record(
        AuditRecordCreate(
            request_id=f"{AUDIT_RESOURCE}:{status.start.isoformat()}",
            trace_id=uuid4().hex,
            event_type=AuditEventType.SFP_FORWARD_TEST_STOPPED,
            resource_type=AUDIT_RESOURCE,
            organization_id=organization_id,
            resource_id=status.start.isoformat(),
            metadata={
                "rule": status.rule,
                "trades": status.trades,
                "total_r": str(status.total_r.quantize(_R_QUANT)),
                "stopped_after": status.stopped_after,
            },
            timestamp=now,
        )
    )
    queue_safety_alert(
        session,
        settings,
        ExitMonitorAlert(
            code=SFP_FORWARD_TEST_STOPPED,
            severity="warning",
            message=format_stop_page(status),
            fields={
                "dedup_key": f"{SFP_FORWARD_TEST_STOPPED}:{organization_id}:{status.start}",
                "organization_id": str(organization_id),
            },
            telegram_verbatim=True,
            background=True,
        ),
    )
    logger.warning(
        "sfp_forward_test_stopped",
        rule=status.rule,
        trades=status.trades,
        total_r=str(status.total_r.quantize(_R_QUANT)),
    )
    return True


def sfp_entry_refusal(
    session: Session,
    settings: Settings,
    *,
    organization_id: UUID,
    account_id: UUID,
    now: datetime,
) -> str | None:
    """Refusal code for a new SFP demo entry, or ``None`` while the test runs.

    Commits when it claims the one-time page, so the claim and page survive the
    caller's skip.
    """

    start = getattr(settings, "governed_demo_sfp_forward_test_start", None)
    if not isinstance(start, date):
        return SFP_FORWARD_TEST_START_MISSING
    status = forward_test_status(
        session, organization_id=organization_id, account_id=account_id, start=start
    )
    if not status.stopped:
        return None
    if page_forward_test_stop_once(
        session, settings, organization_id=organization_id, status=status, now=now
    ):
        session.commit()
    return SFP_FORWARD_TEST_STOPPED
