"""Research -> Week review: the week's demo trades, where each could have been better, and the
owner's written conclusions for the week.

Owner only and tenant-scoped. The trades and numbers are read from the Journal and public
candles when the page is opened (cached for a few minutes, never stored); only the owner's note
is saved. A guest demo sandbox gets a synthetic sample week and cannot write the note. Nothing
here places, changes or cancels an order, changes a setting, calls BloFin or sends a message.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Query
from sqlalchemy import select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.dependencies import SessionDep
from app.core.errors import ServiceUnavailableError
from app.core.guest_sandbox import ensure_not_guest
from app.db.research_week_review import ResearchWeekNoteRow
from app.schemas.week_review import WeekNote, WeekNoteWrite, WeekReviewResponse
from app.security.rbac import OwnerDep
from app.services.day_review import binance_candle_reader
from app.services.week_review import cached_week
from app.services.week_review_math import week_bounds
from app.services.week_review_sample import SAMPLE_NOTE, SAMPLE_NOW, SAMPLE_WEEK, sample_week

router = APIRouter(prefix="/research/week-review", tags=["research"])


def _bot_organization() -> UUID | None:
    try:
        return UUID(get_settings().governed_blofin_demo_organization_id)
    except (ValueError, TypeError):
        return None


def _note(session: Session, organization_id: UUID, week_start: date) -> WeekNote:
    row = session.scalar(
        select(ResearchWeekNoteRow).where(
            ResearchWeekNoteRow.organization_id == organization_id,
            ResearchWeekNoteRow.week_start == week_start,
        )
    )
    return (
        WeekNote(text="", updated_at=None)
        if row is None
        else WeekNote(text=row.text, updated_at=row.updated_at)
    )


def _response(
    *,
    week_start: date,
    include_hand: bool,
    payload: dict[str, Any] | None,
    sample: bool,
    note: WeekNote,
) -> WeekReviewResponse:
    _monday, next_monday = week_bounds(week_start)
    week_end = date.fromordinal(next_monday.toordinal() - 1)
    if payload is None:
        return WeekReviewResponse(
            available=False,
            sample=sample,
            week_start=week_start,
            week_end=week_end,
            include_hand=include_hand,
            computed_at=None,
            candle_source=None,
            after_exit_candles=0,
            sim_version=None,
            trades=[],
            summary=None,
            note=note,
        )
    return WeekReviewResponse.model_validate(
        {
            "available": True,
            "sample": sample,
            "week_start": week_start,
            "week_end": week_end,
            "include_hand": include_hand,
            "note": note,
            **payload,
        }
    )


@router.get(
    "",
    response_model=WeekReviewResponse,
    summary="Week review: every demo trade of one UTC week and where each could have been better",
)
def get_week_review(
    tenant: OwnerDep,
    session: SessionDep,
    week_start: date | None = Query(
        default=None, description="Any day of the UTC week (Monday to Sunday); default this week"
    ),
    include_hand: bool = Query(default=False, description="Also list hand-placed demo trades"),
) -> WeekReviewResponse:
    if tenant.is_guest_sandbox:
        return _response(
            week_start=SAMPLE_WEEK,
            include_hand=include_hand,
            payload=sample_week(include_hand),
            sample=True,
            note=WeekNote(text=SAMPLE_NOTE, updated_at=SAMPLE_NOW),
        )
    now = datetime.now(UTC)
    monday, _end = week_bounds(week_start or now.date())
    note = _note(session, tenant.organization_id, monday)
    if tenant.organization_id != _bot_organization():
        return _response(
            week_start=monday, include_hand=include_hand, payload=None, sample=False, note=note
        )
    try:
        payload = cached_week(
            session,
            organization_id=tenant.organization_id,
            week_start=monday,
            include_hand=include_hand,
            now=now,
            read_candles=binance_candle_reader(get_settings()),
        )
    except Exception as exc:
        raise ServiceUnavailableError("The week review is unavailable right now.") from exc
    return _response(
        week_start=monday, include_hand=include_hand, payload=payload, sample=False, note=note
    )


@router.put(
    "/note",
    response_model=WeekNote,
    summary="Save the owner's conclusions for one week (kept for good; there is no delete)",
)
def put_week_note(body: WeekNoteWrite, tenant: OwnerDep, session: SessionDep) -> WeekNote:
    ensure_not_guest(tenant, what="week_review_note")
    monday, _end = week_bounds(body.week_start)
    text = body.text.strip()
    now = datetime.now(UTC)
    _upsert_note(
        session,
        {
            "organization_id": tenant.organization_id,
            "user_id": tenant.user_id,
            "week_start": monday,
            "text": text,
            "created_at": now,
            "updated_at": now,
        },
    )
    session.commit()
    return WeekNote(text=text, updated_at=now)


def _upsert_note(session: Session, values: dict[str, Any]) -> None:
    """One ``INSERT ... ON CONFLICT (organization_id, week_start) DO UPDATE``: two concurrent
    first saves both succeed (the later one wins) instead of one failing on the unique key."""
    dialect = session.get_bind().dialect.name
    insert = postgresql.insert if dialect == "postgresql" else sqlite.insert
    statement = insert(ResearchWeekNoteRow).values(id=uuid4(), **values)
    session.execute(
        statement.on_conflict_do_update(
            index_elements=["organization_id", "week_start"],
            set_={
                "text": statement.excluded.text,
                "user_id": statement.excluded.user_id,
                "updated_at": statement.excluded.updated_at,
            },
        )
    )
