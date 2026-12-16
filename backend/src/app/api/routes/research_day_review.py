"""Research -> Day review: stored daily reviews, chart candles and the owner's feedback.

Owner only and tenant-scoped. Reviews are computed by the worker (``services/day_review``);
these routes only read them, read public candles, and store the owner's verdict. A guest demo
sandbox gets a synthetic sample day and cannot write feedback. Nothing here places, changes
or cancels an order, changes a setting, calls BloFin or sends a message.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Path, Query, Response, status
from sqlalchemy import select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.dependencies import SessionDep
from app.core.errors import NotFoundError, ServiceUnavailableError, ValidationAppError
from app.core.guest_sandbox import ensure_not_guest
from app.db.research_day_review import ResearchDayReviewRow, ResearchSetupFeedbackRow
from app.schemas.day_review import (
    ChartTimeframe,
    DayReviewCandle,
    DayReviewCandles,
    DayReviewFeedback,
    DayReviewFeedbackWrite,
    DayReviewResponse,
    DayReviewSetup,
)
from app.security.rbac import OwnerDep
from app.services.day_review import CANDLE_SOURCE, binance_candle_reader, cached
from app.services.day_review_sample import sample_candles, sample_review

router = APIRouter(prefix="/research/day-review", tags=["research"])

MAX_CANDLES = 500
_MINUTES = {"5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240, "1d": 1440}
_SYMBOL = r"^[A-Z0-9]{2,30}$"
_KEY = r"^[0-9a-f]{32}$"


def _today() -> date:
    return datetime.now(UTC).date()


def _response(
    *,
    day: date,
    stored: Mapping[str, Any] | None,
    sample: bool,
    feedback: Mapping[str, ResearchSetupFeedbackRow],
) -> DayReviewResponse:
    if stored is None:
        return DayReviewResponse(
            available=False,
            sample=sample,
            day=day,
            computed_at=None,
            final=False,
            sim_version=None,
            candle_source=None,
            ladder=None,
            summary=None,
            setups=[],
            what_if=[],
        )
    setups = []
    for raw in stored["setups"]:
        row = feedback.get(str(raw["key"]))
        setups.append(
            DayReviewSetup.model_validate(
                {
                    **raw,
                    "feedback": None
                    if row is None
                    else {"verdict": row.verdict, "note": row.note, "updated_at": row.updated_at},
                }
            )
        )
    return DayReviewResponse(
        available=True,
        sample=sample,
        day=stored["day"],
        computed_at=stored["computed_at"],
        final=stored["final"],
        sim_version=stored["sim_version"],
        candle_source=stored["candle_source"],
        ladder=stored["ladder"],
        summary=stored["summary"],
        setups=setups,
        what_if=stored["what_if"],
    )


@router.get(
    "",
    response_model=DayReviewResponse,
    summary="Day review: every setup of one UTC day and what it would have done (read-only)",
)
def get_day_review(
    tenant: OwnerDep,
    session: SessionDep,
    day: date | None = Query(default=None, description="UTC day; default today"),
) -> DayReviewResponse:
    if tenant.is_guest_sandbox:
        return _response(day=day or _today(), stored=sample_review(), sample=True, feedback={})
    requested = day or _today()
    row = session.scalar(
        select(ResearchDayReviewRow).where(
            ResearchDayReviewRow.organization_id == tenant.organization_id,
            ResearchDayReviewRow.day == requested,
        )
    )
    if row is None:
        return _response(day=requested, stored=None, sample=False, feedback={})
    feedback = {
        f.setup_key: f
        for f in session.scalars(
            select(ResearchSetupFeedbackRow).where(
                ResearchSetupFeedbackRow.organization_id == tenant.organization_id,
                ResearchSetupFeedbackRow.day == requested,
            )
        )
    }
    stored = {
        "day": row.day,
        "computed_at": row.computed_at,
        "final": row.final,
        "sim_version": row.sim_version,
        "candle_source": row.candle_source,
        "ladder": row.ladder,
        "summary": row.summary,
        "setups": row.setups,
        "what_if": row.what_if,
    }
    return _response(day=requested, stored=stored, sample=False, feedback=feedback)


@router.get(
    "/candles",
    response_model=DayReviewCandles,
    summary="Closed candles for the Day review charts (Binance USD-M public data)",
)
def get_day_review_candles(
    tenant: OwnerDep,
    symbol: str = Query(pattern=_SYMBOL),
    timeframe: ChartTimeframe = Query(),
    start: datetime = Query(description="Window start (UTC)"),
    end: datetime = Query(description="Window end (UTC); clipped to now"),
) -> DayReviewCandles:
    step = timedelta(minutes=_MINUTES[timeframe])
    start, end = _aware(start), min(_aware(end), datetime.now(UTC))
    # Only closed candles are returned, so a window clipped to "now" ends at the last candle
    # boundary; repeated chart reads then share one cache entry instead of one upstream read each.
    end -= (end - datetime(1970, 1, 1, tzinfo=UTC)) % step
    if end <= start or (end - start) / step > MAX_CANDLES:
        raise ValidationAppError(f"The window must hold between 1 and {MAX_CANDLES} candles.")
    if tenant.is_guest_sandbox:
        candles = sample_candles(symbol, timeframe, start, end)
        source, sample = "synthetic_sample", True
    else:
        try:
            candles = cached(binance_candle_reader(get_settings()))(symbol, timeframe, start, end)
        except Exception as exc:
            raise ServiceUnavailableError("Candles are unavailable right now.") from exc
        source, sample = CANDLE_SOURCE, False
    return DayReviewCandles(
        symbol=symbol,
        timeframe=timeframe,
        source=source,
        sample=sample,
        candles=[
            DayReviewCandle(
                time=int(c.interval_start.timestamp()),
                open=float(c.open),
                high=float(c.high),
                low=float(c.low),
                close=float(c.close),
            )
            for c in candles
        ],
    )


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _stored_setup(session: Session, organization_id: UUID, day: date, key: str) -> None:
    row = session.scalar(
        select(ResearchDayReviewRow).where(
            ResearchDayReviewRow.organization_id == organization_id,
            ResearchDayReviewRow.day == day,
        )
    )
    if row is None or not any(str(s.get("key")) == key for s in row.setups or []):
        raise NotFoundError("That setup is not in this day's review.")


@router.put(
    "/feedback/{setup_key}",
    response_model=DayReviewFeedback,
    summary="Store the owner's verdict on one setup (Good call / Bot was wrong)",
)
def put_day_review_feedback(
    body: DayReviewFeedbackWrite,
    tenant: OwnerDep,
    session: SessionDep,
    setup_key: str = Path(pattern=_KEY),
) -> DayReviewFeedback:
    ensure_not_guest(tenant, what="day_review_feedback")
    _stored_setup(session, tenant.organization_id, body.day, setup_key)
    note = (body.note or "").strip() or None
    now = datetime.now(UTC)
    _upsert_feedback(
        session,
        {
            "organization_id": tenant.organization_id,
            "user_id": tenant.user_id,
            "day": body.day,
            "setup_key": setup_key,
            "verdict": body.verdict,
            "note": note,
            "created_at": now,
            "updated_at": now,
        },
    )
    session.commit()
    return DayReviewFeedback(verdict=body.verdict, note=note, updated_at=now)


def _upsert_feedback(session: Session, values: dict[str, Any]) -> None:
    """One ``INSERT ... ON CONFLICT (organization_id, setup_key) DO UPDATE``: two concurrent
    first saves for the same setup both succeed (the later one wins) instead of one failing on
    the unique constraint."""
    dialect = session.get_bind().dialect.name
    insert = postgresql.insert if dialect == "postgresql" else sqlite.insert
    statement = insert(ResearchSetupFeedbackRow).values(id=uuid4(), **values)
    session.execute(
        statement.on_conflict_do_update(
            index_elements=["organization_id", "setup_key"],
            set_={
                "verdict": statement.excluded.verdict,
                "note": statement.excluded.note,
                "user_id": statement.excluded.user_id,
                "updated_at": statement.excluded.updated_at,
            },
        )
    )


@router.delete(
    "/feedback/{setup_key}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Clear the owner's verdict on one setup",
)
def delete_day_review_feedback(
    tenant: OwnerDep,
    session: SessionDep,
    setup_key: str = Path(pattern=_KEY),
) -> Response:
    ensure_not_guest(tenant, what="day_review_feedback")
    row = session.scalar(
        select(ResearchSetupFeedbackRow).where(
            ResearchSetupFeedbackRow.organization_id == tenant.organization_id,
            ResearchSetupFeedbackRow.setup_key == setup_key,
        )
    )
    if row is not None:
        session.delete(row)
        session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
