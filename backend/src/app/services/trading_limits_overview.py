"""Builds ``TradingLimitsOverview``. Reads settings and the risk ledger; changes nothing."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.schemas.trading_limits import TradingLimitsOverview
from app.services.risk.daily_loss_budget import governed_demo_loss_budget

_HUNDRED = Decimal("100")
_CENT = Decimal("0.01")


def _percent(part: Decimal, whole: Decimal) -> Decimal:
    return (part / whole * _HUNDRED).quantize(_CENT)


def _plain(value: Decimal) -> Decimal:
    """1 not 1.00, 0.5 not 0.50000000 (never an exponent)."""

    text = format(value.normalize(), "f")
    return Decimal(text)


def sample_trading_limits(settings: Settings, now: datetime) -> TradingLimitsOverview:
    """Fixed sample figures for a guest demo sandbox (demo parity)."""

    equity = Decimal("125430.00")
    start = Decimal("126702.00")
    used = Decimal("1254.30")
    return TradingLimitsOverview(
        is_sample=True,
        risk_model="demo_v2",
        equity=equity,
        equity_as_of=now,
        equity_source="sample",
        day_start_equity=start,
        pnl_today=equity - start,
        pnl_today_percent=_percent(equity - start, start),
        risk_per_trade_percent=Decimal("1"),
        sfp_risk_percent=Decimal("0.25"),
        daily_loss_budget_percent=Decimal("5"),
        daily_loss_used=used,
        daily_loss_used_percent=_percent(used, equity),
        daily_budget_reached=False,
        kill_switch_threshold_percent=Decimal("5"),
        kill_switch_basis="demo_equity",
        simulator_equity_stop_percent=_plain(settings.account_equity_stop_threshold_percent),
    )


def build_trading_limits_overview(
    session: Session,
    settings: Settings,
    *,
    organization_id: uuid.UUID,
    is_guest_sandbox: bool = False,
    worker_v2_enabled: bool | None = None,
    now: datetime | None = None,
) -> TradingLimitsOverview:
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    if is_guest_sandbox:
        return sample_trading_limits(settings, moment)
    book_stop = _plain(settings.account_equity_stop_threshold_percent)
    budget = governed_demo_loss_budget(
        session,
        organization_id=organization_id,
        settings=settings,
        today=moment.date(),
        v2_enabled=worker_v2_enabled,
    )
    if budget is None:
        return TradingLimitsOverview(
            risk_model="legacy",
            kill_switch_threshold_percent=book_stop,
            kill_switch_basis="simulator_books",
            simulator_equity_stop_percent=book_stop,
            limitations=[
                "The BloFin demo bot's percent limits (risk model v2) are not active for this "
                "workspace, so live demo equity and today's budget are unavailable."
            ],
        )
    limitations: list[str] = []
    if worker_v2_enabled is None:
        limitations.append(
            "The bot worker has not reported its risk model; this page shows the API's setting."
        )
    equity = budget.equity
    as_of = budget.equity_as_of
    if as_of is not None and as_of.tzinfo is None:
        as_of = as_of.replace(tzinfo=UTC)
    stale_after = timedelta(seconds=int(settings.account_equity_stop_sweep_stale_after_seconds))
    stale = equity is not None and (as_of is None or moment - as_of > stale_after)
    if equity is None:
        limitations.append("Demo equity has not been read yet.")
    start = budget.day_start_equity
    pnl = equity - start if equity is not None and start is not None and start > 0 else None
    used = budget.used_amount
    amount = budget.budget_amount
    sfp = None
    if settings.governed_demo_sfp_enabled:
        sfp = _plain(min(settings.governed_demo_sfp_risk_percent, budget.risk_per_trade_percent))
    return TradingLimitsOverview(
        risk_model="demo_v2",
        equity=equity,
        equity_as_of=as_of,
        equity_source="blofin_demo" if equity is not None else None,
        equity_stale=stale,
        day_start_equity=start if pnl is not None else None,
        pnl_today=pnl,
        pnl_today_percent=_percent(pnl, start) if pnl is not None and start else None,
        risk_per_trade_percent=_plain(budget.risk_per_trade_percent),
        grade_risk_overrides={k: _plain(v) for k, v in budget.grade_risk_overrides.items()},
        grades_gate_entries=budget.grades_gate_entries,
        sfp_risk_percent=sfp,
        daily_loss_budget_percent=_plain(budget.budget_percent),
        daily_loss_used=used if equity is not None else None,
        daily_loss_used_percent=(
            _percent(used, equity) if used is not None and equity is not None else None
        ),
        daily_budget_reached=(used >= amount if used is not None and amount is not None else None),
        # Risk model v2 runs the demo equity stop at the daily stop percent
        # (governed_blofin_demo._check_demo_equity), not at the simulator's threshold.
        kill_switch_threshold_percent=_plain(budget.budget_percent),
        kill_switch_basis="demo_equity",
        kill_switch_tripped_today=budget.stop_tripped_today,
        simulator_equity_stop_percent=book_stop,
        limitations=limitations,
    )
