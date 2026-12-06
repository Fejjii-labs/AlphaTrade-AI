"""Daily loss budget of the governed BloFin demo account, in percent of equity.

Read-only. The enforcement lives in ``demo_risk_v2.demo_v2_claim_refusal`` (new
trades are refused once realized losses + reserved risk + the trade's own risk
pass ``daily_stop_pct`` of demo equity) and is not changed here. This module
only reads the same ledger so the dashboard and the daily "loss lock" display
flag are measured the same way, in percent of live demo equity, not in dollars.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.models import AccountRiskAccountingState, BotRiskSettings


@dataclass(frozen=True)
class DemoLossBudget:
    """The demo account's budget and what the risk ledger holds against it."""

    risk_per_trade_percent: Decimal
    budget_percent: Decimal
    grade_risk_overrides: dict[str, Decimal]
    grades_gate_entries: bool
    equity: Decimal | None = None
    equity_as_of: datetime | None = None
    day_start_equity: Decimal | None = None
    realized_loss: Decimal | None = None
    reserved_loss: Decimal | None = None
    stop_tripped_today: bool = False

    @property
    def budget_amount(self) -> Decimal | None:
        if self.equity is None:
            return None
        return self.equity * self.budget_percent / Decimal("100")

    @property
    def used_amount(self) -> Decimal | None:
        if self.realized_loss is None or self.reserved_loss is None:
            return None
        return self.realized_loss + self.reserved_loss


def _money(value: object) -> Decimal | None:
    return value if isinstance(value, Decimal) and value.is_finite() else None


def _same_org(organization_id: uuid.UUID, configured: str) -> bool:
    return bool(configured) and str(organization_id) == configured


def governed_demo_loss_budget(
    session: Session,
    *,
    organization_id: uuid.UUID,
    settings: Settings | None = None,
    today: date | None = None,
    v2_enabled: bool | None = None,
) -> DemoLossBudget | None:
    """The budget for ``organization_id``, or None when it is not the demo bot's.

    None means the organization is not the governed demo organization, risk
    model v2 is off, or the bot's risk settings row is missing. Equity and
    ledger fields stay None when the account's ledger row has no reading.
    """

    resolved = get_settings() if settings is None else settings
    enabled = resolved.risk_model_v2_enabled if v2_enabled is None else v2_enabled
    if not enabled or not _same_org(organization_id, resolved.governed_blofin_demo_organization_id):
        return None
    config = session.get(BotRiskSettings, 1)
    if config is None:
        return None
    overrides: dict[str, Decimal] = {}
    for grade, percent in dict(config.grade_risk_overrides or {}).items():
        try:
            overrides[str(grade)] = Decimal(str(percent))
        except ArithmeticError:
            continue
    base = DemoLossBudget(
        risk_per_trade_percent=Decimal(config.risk_per_trade_pct),
        budget_percent=Decimal(config.daily_stop_pct),
        grade_risk_overrides=overrides,
        grades_gate_entries=bool(config.grades_gate_entries),
    )
    try:
        account_id = uuid.UUID(resolved.governed_blofin_demo_account_id)
    except ValueError:
        return base
    row = session.scalar(
        select(AccountRiskAccountingState).where(
            AccountRiskAccountingState.organization_id == organization_id,
            AccountRiskAccountingState.account_id == account_id,
        )
    )
    if row is None:
        return base
    day = datetime.now(UTC).date() if today is None else today
    equity = _money(row.demo_equity_last)
    if equity is not None and equity <= 0:
        equity = None
    # The ledger zeroes realized losses lazily, on the first claim of a UTC day.
    realized = _money(row.actual_daily_loss) if row.demo_loss_utc_date == day else Decimal("0")
    return DemoLossBudget(
        risk_per_trade_percent=base.risk_per_trade_percent,
        budget_percent=base.budget_percent,
        grade_risk_overrides=overrides,
        grades_gate_entries=base.grades_gate_entries,
        equity=equity,
        equity_as_of=row.demo_equity_last_at if equity is not None else None,
        day_start_equity=(
            _money(row.demo_equity_baseline) if row.demo_equity_baseline_date == day else None
        ),
        realized_loss=realized,
        reserved_loss=_money(row.demo_reserved_daily_loss),
        stop_tripped_today=row.demo_equity_stop_tripped_on == day,
    )


def display_daily_loss_limit(
    session: Session,
    *,
    organization_id: uuid.UUID,
    simulator_amount: Decimal | None,
    settings: Settings | None = None,
) -> Decimal | None:
    """Amount the display-only daily "loss lock" compares realized P&L with.

    For the governed demo account it is the daily loss budget percent of live
    demo equity (None while equity is unknown: no lock from a number we do not
    have). Every other account keeps its saved paper-simulator amount.
    """

    budget = governed_demo_loss_budget(session, organization_id=organization_id, settings=settings)
    if budget is None:
        return simulator_amount
    return budget.budget_amount
