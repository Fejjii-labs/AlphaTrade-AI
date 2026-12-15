"""GET /journal/loss-review: the weekly Loss review of losing and break-even bot trades."""

from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Query

from app.core.dependencies import SessionDep
from app.db.models import Organization
from app.schemas.loss_review import (
    LossReviewGroup,
    LossReviewResponse,
    LossReviewTally,
    LossReviewTrade,
)
from app.security.rbac import TraderDep
from app.services.loss_review import load_review_rows, period_bounds, to_view, week_start_of
from app.services.loss_review_report import Tally, compute_totals, headline

router = APIRouter(prefix="/journal/loss-review", tags=["journal"])


def _tally(t: Tally) -> LossReviewTally:
    return LossReviewTally(**{**t.as_dict(), "net_r": float(t.net_r)})


def _groups(groups: dict[str, Tally]) -> list[LossReviewGroup]:
    ranked = sorted(groups.items(), key=lambda item: (-item[1].n, item[0]))
    return [LossReviewGroup(name=name, tally=_tally(t)) for name, t in ranked]


@router.get(
    "",
    response_model=LossReviewResponse,
    summary="Loss review of losing and break-even bot demo trades for one week (read-only)",
)
def get_loss_review(
    tenant: TraderDep,
    session: SessionDep,
    week_start: date | None = Query(
        default=None, description="Any day of the week to show (Monday to Sunday, UTC)."
    ),
) -> LossReviewResponse:
    """Stored reviews and totals, computed in code from candles at entry and the Journal.

    Reads only. Guest sandboxes are never reviewed and get ``available = false``.
    """

    from datetime import UTC, datetime

    start = week_start_of(week_start or datetime.now(UTC))
    organization = session.get(Organization, tenant.organization_id)
    guest = organization is None or organization.is_guest_sandbox
    first, last = period_bounds("week", start)
    rows = (
        []
        if guest
        else load_review_rows(
            session, organization_id=tenant.organization_id, start=first, end=last
        )
    )
    totals = compute_totals([to_view(r) for r in rows])
    return LossReviewResponse(
        available=not guest,
        week_start=start,
        week_end=start + timedelta(days=6),
        headline=headline(totals.overall) if rows else "No losing or break-even bot trades.",
        overall=_tally(totals.overall),
        by_strategy=_groups(totals.by_strategy),
        by_timeframe=_groups(totals.by_timeframe),
        by_coin=_groups(totals.by_coin),
        trades=[
            LossReviewTrade(
                exit_time=r.exit_time,
                coin=r.coin,
                direction=r.direction,
                strategy_family=r.strategy_family,
                timeframe=r.timeframe,
                outcome=r.outcome,
                net_r=float(r.net_r),
                best_r=None if r.best_r is None else float(r.best_r),
                reached_half_r=r.reached_half_r,
                trend=r.trend,
                vol_percentile=r.vol_percentile,
                swing_what_if_positive=r.swing_what_if_positive,
                half_r_what_if_positive=r.half_r_what_if_positive,
                original_stop_what_if_positive=r.original_stop_what_if_positive,
                sentence=r.sentence,
            )
            for r in rows
        ],
    )
