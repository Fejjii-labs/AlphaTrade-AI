"""Risk checks exclusive to the governed BloFin demo account."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from decimal import ROUND_FLOOR, Decimal, InvalidOperation
from typing import TYPE_CHECKING
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.models import AccountRiskAccountingState, BotRiskSettings
from app.db.runtime_status import ControlledRuntimeStatusRow
from app.providers.exchange.demo_order_book import MAXIMUM_QUOTE_BPS
from app.schemas.trade_plan import TradePlanRevision
from app.services.risk_policy.equity_stop import (
    _arm,
    evaluate_equity_stop,
    reading_is_newer,
    record_baseline_carried,
)
from app.services.risk_policy.plan_sizing import _GRADE_BY_CODE, PROFILE_SIZING_GRADE
from app.services.risk_policy.profile import Grade

if TYPE_CHECKING:
    from app.providers.exchange.governed_blofin import DemoVenueSnapshot

_logger = structlog.get_logger(__name__)

# Page: demo venue equity could not be read while today's baseline is overdue,
# or for DEMO_EQUITY_FAILED_READS_TO_PAGE sweeps in a row.
DEMO_EQUITY_UNREADABLE_CODE = "demo_equity_unreadable"
DEMO_EQUITY_FAILED_READS_TO_PAGE = 3
DEMO_EQUITY_UNREADABLE_COOLDOWN = timedelta(hours=1)
# Durable read state, one runtime-status row per account (see _read_state).
DEMO_EQUITY_READ_COMPONENT_PREFIX = "demo_equity_read:"
DEMO_EQUITY_READ_MARKET_SOURCE = "demo_equity_read"


def valid_demo_equity(equity: Decimal | None) -> bool:
    return equity is not None and equity.is_finite() and equity > 0


def demo_grade_risk(config: BotRiskSettings, grade: Grade | None) -> Decimal | None:
    if config.grades_gate_entries and grade in {None, Grade.C}:
        return None
    try:
        risk = (
            Decimal(config.grade_risk_overrides.get(grade.value, str(config.risk_per_trade_pct)))
            if grade is not None
            else config.risk_per_trade_pct
        )
    except (AttributeError, TypeError, InvalidOperation):
        return None
    return risk if risk.is_finite() and 0 < risk <= config.daily_stop_pct else None


# Calculation input on a plan sized at a per-family risk (SFP forward test). Its
# result_value is the percent of demo equity the plan was sized at.
FAMILY_RISK_INPUT = "family_risk_percent"
SFP_FORWARD_TEST_FORMULA = "sfp-forward-test-risk"
# Same input name for D-line half size; the formula id tells the families apart.
DLINE_DEMO_RISK_FORMULA = "dline-demo-risk"


def demo_family_risk(normal: Decimal | None, family_percent: Decimal | None) -> Decimal | None:
    """The smaller of the normal (grade) risk and a family's own risk percent.

    ``None`` when the normal risk refuses the entry (a blocked grade) or the family
    percent is not a finite positive number: a family never lifts its risk above
    the normal risk per trade and never trades a grade the normal risk blocks.
    """

    if normal is None:
        return None
    if family_percent is None:
        return normal
    if not family_percent.is_finite() or family_percent <= 0:
        return None
    return min(normal, family_percent)


def family_risk_payload(percent: Decimal, *, family: str = "sfp") -> dict[str, object]:
    """Immutable plan input recording a family's own risk percent (SFP or D-line)."""

    return {
        "name": FAMILY_RISK_INPUT,
        "input_value": percent,
        "result_value": percent,
        "unit": "PERCENT",
        "formula_id": DLINE_DEMO_RISK_FORMULA if family == "dline" else SFP_FORWARD_TEST_FORMULA,
        "formula_version": "1",
        "precision": 8,
        "rounding_mode": "ROUND_FLOOR",
        "conservative_remainder": Decimal("0"),
    }


def sfp_risk_note(percent: Decimal) -> str:
    """``SFP forward test: risk 0.25% of demo equity.`` (plan notes, Journal)."""

    text = format(percent.normalize(), "f")
    return f"SFP forward test: risk {text}% of demo equity."


def dline_risk_note(percent: Decimal) -> str:
    """D-line half-size note, e.g. "D-line: risk 0.5% of demo equity." (plan notes, Journal)."""

    text = format(percent.normalize(), "f")
    return f"D-line: risk {text}% of demo equity."


def plan_family_risk_formula(plan: object) -> str | None:
    """The formula id of the family risk input a plan carries, or None."""

    for item in getattr(plan, "calculation_inputs", ()) or ():
        if getattr(item, "name", None) == FAMILY_RISK_INPUT:
            formula = getattr(item, "formula_id", None)
            return formula if isinstance(formula, str) else None
    return None


def family_risk_note(plan: object) -> str | None:
    """The family risk note for a plan's Journal trade, or None (normal risk)."""

    percent = plan_family_risk_percent(plan)
    if percent is None:
        return None
    if plan_family_risk_formula(plan) == DLINE_DEMO_RISK_FORMULA:
        return dline_risk_note(percent)
    return sfp_risk_note(percent)


def plan_family_risk_percent(plan: object) -> Decimal | None:
    """The family risk percent a plan was sized at, or ``None`` (normal risk)."""

    for item in getattr(plan, "calculation_inputs", ()) or ():
        if getattr(item, "name", None) == FAMILY_RISK_INPUT:
            value = getattr(item, "result_value", None)
            return value if isinstance(value, Decimal) else None
    return None


def demo_v2_claim_refusal(
    session: Session,
    accounting: AccountRiskAccountingState,
    plan: TradePlanRevision,
    equity: Decimal | None,
) -> str | None:
    if equity is None or not valid_demo_equity(equity):
        return "demo_equity_unverified"
    config = session.get(BotRiskSettings, 1, populate_existing=True, with_for_update=True)
    exits = plan.risk_and_exits
    if (
        config is None
        or exits.margin_assumption_version != "2"
        or exits.leverage != config.leverage
        or plan.margin_mode.value.lower() != config.margin_mode
    ):
        return "demo_risk_settings_changed"
    grade_inputs = [
        _GRADE_BY_CODE.get(item.input_value)
        for item in plan.calculation_inputs
        if item.name == PROFILE_SIZING_GRADE
    ]
    if len(grade_inputs) > 1:
        return "demo_risk_grade_invalid"
    percent = demo_grade_risk(config, grade_inputs[0] if grade_inputs else None)
    family = plan_family_risk_percent(plan)
    if family is not None:
        # An SFP forward-test plan is re-checked at its own (smaller) percent.
        percent = demo_family_risk(percent, family)
    if percent is None:
        return "demo_risk_grade_blocked"
    risk = exits.risk_budget.value
    if risk > equity * percent / 100:
        return "demo_depth_exceeds_risk_limit"
    if accounting.actual_daily_loss + accounting.demo_reserved_daily_loss + risk > (
        equity * config.daily_stop_pct / 100
    ):
        return "insufficient_daily_loss_allocation"
    return None


def enforce_demo_equity_stop(
    session: Session,
    *,
    accounting: AccountRiskAccountingState,
    user_id: UUID,
    equity: Decimal,
    threshold: Decimal,
    now: datetime,
    settings: Settings,
) -> bool:
    verdict = evaluate_equity_stop(
        threshold_percent=threshold,
        grace=timedelta(seconds=settings.account_equity_stop_baseline_grace_seconds),
        baseline=accounting.demo_equity_baseline,
        baseline_day=accounting.demo_equity_baseline_date,
        first_sight=accounting.demo_equity_baseline_date is None,
        trip_at_threshold=True,
        equity=equity,
        now=now,
        last_equity=accounting.demo_equity_last,
        last_equity_at=accounting.demo_equity_last_at,
        carry_window=timedelta(seconds=settings.account_equity_stop_baseline_carry_seconds),
    )
    if verdict.new_baseline is not None:
        accounting.demo_equity_baseline = verdict.new_baseline
        accounting.demo_equity_baseline_date = verdict.day
    record_baseline_carried(
        session,
        verdict,
        organization_id=accounting.organization_id,
        user_id=user_id,
        account_id=accounting.account_id,
        carry_seconds=settings.account_equity_stop_baseline_carry_seconds,
    )
    # Every usable venue reading is kept, so a first check that comes late after
    # 00:00 UTC can take the day's baseline from the last one before midnight.
    if verdict.equity is not None and reading_is_newer(now, accounting.demo_equity_last_at):
        accounting.demo_equity_last = verdict.equity
        accounting.demo_equity_last_at = now
    if not verdict.trip or accounting.demo_equity_stop_tripped_on == verdict.day:
        return False
    accounting.demo_equity_stop_tripped_on = verdict.day
    session.flush()
    _arm(
        session,
        organization_id=accounting.organization_id,
        user_id=user_id,
        account_id=accounting.account_id,
        verdict=verdict,
        threshold_percent=threshold,
        settings=settings,
    )
    return True


def _read_state_component(account_id: UUID) -> str:
    return f"{DEMO_EQUITY_READ_COMPONENT_PREFIX}{account_id}"


def _read_state(session: Session, account_id: UUID, moment: datetime) -> ControlledRuntimeStatusRow:
    """The account's durable demo equity read state (a runtime-status row).

    ``request_count`` is the number of failed reads in a row, ``last_scan_at``
    when that run of failures began, ``last_scan_reason`` the latest failure
    reason, and ``last_delivery_at`` when ``demo_equity_unreadable`` last paged.
    It survives a worker restart and is shared by every process.
    """

    component = _read_state_component(account_id)
    row = session.get(ControlledRuntimeStatusRow, component, with_for_update=True)
    if row is None:
        row = ControlledRuntimeStatusRow(
            component=component,
            worker_id="demo_equity_read",
            heartbeat_at=moment,
            activation_state="ok",
            market_source=DEMO_EQUITY_READ_MARKET_SOURCE,
            request_count=0,
        )
        session.add(row)
    return row


def note_demo_equity_read_ok(session: Session, *, account_id: UUID, now: datetime) -> None:
    """A usable demo equity reading ends a run of failed reads. The page cooldown stays."""

    row = session.get(ControlledRuntimeStatusRow, _read_state_component(account_id))
    if row is None or not row.request_count:
        return
    row.request_count = 0
    row.last_scan_at = None
    row.activation_state = "ok"
    row.heartbeat_at = now.astimezone(UTC)


def _paged_within_cooldown(row: ControlledRuntimeStatusRow, moment: datetime) -> bool:
    sent = row.last_delivery_at
    if not isinstance(sent, datetime):
        return False
    sent = sent if sent.tzinfo else sent.replace(tzinfo=UTC)
    return moment - sent.astimezone(UTC) < DEMO_EQUITY_UNREADABLE_COOLDOWN


def report_demo_equity_unreadable(
    session: Session,
    settings: Settings,
    *,
    organization_id: UUID,
    account_id: UUID,
    now: datetime,
    reason: str,
) -> bool:
    """Make a failed demo equity read visible. Returns True when it queued a page.

    With no reading there is nothing to judge, so this neither arms nor writes
    a baseline. Entries stay blocked on their own: each one reads venue equity
    again and refuses ``demo_equity_unverified``. It always logs and counts the
    failure in the account's durable read state. It pages when today's baseline
    is due (past the grace window) and still unset, saying until when the next
    good reading can still carry the last reading from before 00:00 UTC, or when
    ``DEMO_EQUITY_FAILED_READS_TO_PAGE`` reads in a row have failed, whatever the
    baseline. The page cooldown is kept in the same row, so a restart or a second
    process does not page again within the hour. The caller commits, which
    stores the state and sends the page.
    """

    moment = now.astimezone(UTC)
    day = moment.date()
    midnight = datetime.combine(day, time(), UTC)
    state = _read_state(session, account_id, moment)
    if not state.request_count or state.last_scan_at is None:
        state.last_scan_at = moment
    state.request_count = (state.request_count or 0) + 1
    state.last_scan_reason = reason[:64]
    state.activation_state = "failing"
    state.heartbeat_at = moment
    accounting = session.scalar(
        select(AccountRiskAccountingState).where(
            AccountRiskAccountingState.organization_id == organization_id,
            AccountRiskAccountingState.account_id == account_id,
        )
    )
    baseline_day = None if accounting is None else accounting.demo_equity_baseline_date
    last_at = None if accounting is None else accounting.demo_equity_last_at
    carry = timedelta(seconds=settings.account_equity_stop_baseline_carry_seconds)
    carry_until = None
    if isinstance(last_at, datetime) and carry > timedelta(0):
        read_at = (last_at if last_at.tzinfo else last_at.replace(tzinfo=UTC)).astimezone(UTC)
        # Inclusive, as the carry itself is: a reading exactly at the cap still carries.
        if read_at < midnight and read_at + carry >= moment:
            carry_until = read_at + carry
    grace = timedelta(seconds=settings.account_equity_stop_baseline_grace_seconds)
    in_grace = moment - midnight <= grace
    # A never-snapshotted account seeds its baseline from its first reading, and a
    # clock behind the stored baseline's day is not a missing baseline.
    baseline_overdue = baseline_day is not None and baseline_day < day and not in_grace
    repeated = state.request_count >= DEMO_EQUITY_FAILED_READS_TO_PAGE
    _logger.warning(
        "demo_equity_unreadable",
        organization_id=str(organization_id),
        account_id=str(account_id),
        reason=reason,
        failed_reads=state.request_count,
        baseline_overdue=baseline_overdue,
        carry_until="" if carry_until is None else carry_until.isoformat(),
    )
    if not (baseline_overdue or repeated) or _paged_within_cooldown(state, moment):
        return False
    from app.services.paper_exit_monitor import ExitMonitorAlert
    from app.services.safety_alerts import queue_safety_alert

    since = state.last_scan_at
    since_text = "" if since is None else f" since {since.astimezone(UTC):%H:%M} UTC"
    message = (
        f"Demo account equity could not be read ({state.request_count} checks in a row"
        f"{since_text}), so the equity stop cannot be checked. New demo trades are "
        "blocked until it can be read."
    )
    if baseline_overdue and carry_until is not None:
        message += (
            " Today's start-of-day baseline is not set. A good reading by "
            f"{carry_until:%H:%M:%S} UTC takes the last reading from before midnight as "
            "today's baseline. After that, the first good reading switches the kill switch "
            "on as a missed snapshot, not a measured loss."
        )
    elif baseline_overdue:
        message += (
            " Today's start-of-day baseline is not set, and no reading from before "
            "midnight is recent enough to stand in, so the first good reading switches the "
            "kill switch on as a missed snapshot, not a measured loss."
        )
    state.last_delivery_at = moment
    state.last_error_code = DEMO_EQUITY_UNREADABLE_CODE
    queue_safety_alert(
        session,
        settings,
        ExitMonitorAlert(
            code=DEMO_EQUITY_UNREADABLE_CODE,
            severity="critical",
            message=message,
            fields={
                "reason": reason,
                "organization_id": str(organization_id),
                "account_id": str(account_id),
                "dedup_key": f"{DEMO_EQUITY_UNREADABLE_CODE}:{account_id}",
            },
        ),
    )
    return True


def demo_stop_sized_contracts(
    snapshot: DemoVenueSnapshot, *, stop: Decimal, risk: Decimal, allowance: Decimal
) -> Decimal:
    """Largest lot-aligned quantity whose worst entry fits the stop budget.

    Each level is taken at its price moved ``allowance`` (a rate) away from the
    stop, the worst fill the plan's widened entry zone authorizes.
    """
    depth = Decimal("0")
    quantity = Decimal("0")
    for price, contracts in snapshot.book.levels:
        if abs(price - snapshot.price) / snapshot.price * 10000 > MAXIMUM_QUOTE_BPS:
            break
        depth += contracts
        distance = abs(price - stop) + price * allowance
        affordable = min(depth, snapshot.maximum, risk / (distance * snapshot.multiplier))
        rounded = (affordable / snapshot.lot).to_integral_value(rounding=ROUND_FLOOR) * snapshot.lot
        if rounded <= quantity:
            break
        quantity = rounded
    return quantity


def demo_v2_venue_refusal(
    plan: TradePlanRevision, snapshot: DemoVenueSnapshot, worst_price: Decimal
) -> str | None:
    """Verify the executable book and margin again before the venue POST."""
    from app.services.demo_leverage_config import demo_liquidation_refusal
    from app.services.risk_policy.plan_sizing import PAPER_DEMO_TAKER_FEE_RATE

    exits = plan.risk_and_exits
    if not valid_demo_equity(snapshot.venue_equity):
        return "demo_equity_unverified"
    is_long = plan.side.value == "BUY"
    upper = max(snapshot.price, worst_price)
    adverse_entry = upper if is_long else min(snapshot.price, worst_price)
    base = plan.quantity.value * snapshot.multiplier
    stop = exits.stop.value
    distance = abs(adverse_entry - stop)
    if base * distance > exits.risk_budget.value:
        return "demo_depth_exceeds_risk_limit"
    if (upper + stop) * PAPER_DEMO_TAKER_FEE_RATE > distance / 5:
        return "demo_fees_exceed_risk_limit"
    if base * upper * (1 / exits.leverage + PAPER_DEMO_TAKER_FEE_RATE) > snapshot.available:
        return "demo_margin_exceeds_available"
    return demo_liquidation_refusal(
        entry=adverse_entry,
        stop=stop,
        direction="long" if is_long else "short",
        leverage=exits.leverage,
        notional=base * adverse_entry,
        maintenance_tiers=snapshot.maintenance_tiers,
    )
