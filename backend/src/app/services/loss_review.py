"""Weekly "Loss review" of losing and break-even bot demo trades (read-only).

For each closed bot demo trade that did not end positive after fees, the worker reads
public candles (never an order call), runs the pure maths in ``loss_review_math`` and
stores one row per trade per week (``loss_reviews``; a second run finds the row and
does nothing). Everything is deterministic and templated; no model writes a number or
a word.

- Bot trades only by default (``DEFAULT_SOURCES``); never a guest sandbox.
- A week is Monday to Sunday, UTC, by the trade's exit time.
- The current week's compact summary is kept in ``loss_review_summaries`` for the
  in-app agent and the app; the Sunday-evening Telegram message (and the optional
  daily one) is claimed by the same row, so a restart or a second worker does not send
  it twice. Both Telegram messages have a switch on the Alerts page (weekly on, daily
  off) and, like the other demo pages, need the code in
  ``TELEGRAM_SAFETY_ALERT_ALLOWLIST``.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.loss_review import LossReviewRow, LossReviewSummaryRow
from app.db.models import JournalTrade, Organization, UserStrategy, UserStrategyVersion
from app.guardrails.redaction import redact_text
from app.schemas.common import JournalTradeSource, JournalTradeStatus, Timeframe, TradeDirection
from app.services.demo_daily_summary import net_r_after_fees
from app.services.demo_trade_telegram import _coin, demo_trade_pages_enabled, strategy_family_name
from app.services.journal_trade_figures import is_unfilled_order
from app.services.loss_review_math import (
    CONTEXT_FRAMES,
    VOL_HISTORY,
    TradeInput,
    TradeLossReview,
    WhatIf,
    looks_breakeven,
    review_trade,
)
from app.services.loss_review_report import (
    ReviewView,
    agent_text,
    compute_totals,
    format_message,
    trade_sentence,
)
from app.services.notifications.message_switches import telegram_message_switched_on
from app.services.paper_exit_monitor import ExitMonitorAlert
from app.services.safety_alerts import queue_safety_alert
from app.services.trade_review import _STEP, Bar, bars_from_blofin

logger = structlog.get_logger(__name__)

LOSS_REVIEW_WEEKLY = "loss_review_weekly"
LOSS_REVIEW_DAILY = "loss_review_daily"
DEFAULT_SOURCES: tuple[JournalTradeSource, ...] = (JournalTradeSource.PAPER_EXECUTION,)
WINDOW = timedelta(days=8)  # trades that closed longer ago are not picked up
SEND_HOUR_UTC = 18  # Sunday evening for the weekly message, evening for the daily one
BATCH = 3  # trades reviewed per worker cycle (each reads up to three candle series)
FORWARD_WAIT_BARS = 12
FORWARD_WAIT_MAX = timedelta(hours=6)
MAX_CANDLES = 1440  # BloFin's limit for one read
_LOCK = threading.Lock()
_DONE: dict[tuple[UUID, str, date], bool] = {}  # per-process shortcut; the row is the guard

CandleFetcher = Callable[[str, str, int], Any]


def week_start_of(moment: datetime | date) -> date:
    day = moment.date() if isinstance(moment, datetime) else moment
    return day - timedelta(days=day.weekday())


def _aware(moment: datetime) -> datetime:
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


# --------------------------------------------------------------------------- #
# Reviewing trades
# --------------------------------------------------------------------------- #


def _tp1_price(trade: JournalTrade) -> Decimal | None:
    for target in trade.planned_targets or []:
        try:
            return Decimal(str(target["price"]))
        except (KeyError, ArithmeticError, ValueError, TypeError):
            continue
    return None


def _trade_input(trade: JournalTrade) -> TradeInput | None:
    entry, stop, exit_price = trade.entry_price, trade.planned_stop_price, trade.exit_price
    if None in (entry, stop, exit_price, trade.entry_time, trade.exit_time):
        return None
    assert entry is not None and stop is not None and exit_price is not None
    assert trade.entry_time is not None and trade.exit_time is not None
    return TradeInput(
        direction=trade.direction,
        entry=entry,
        stop=stop,
        exit_price=exit_price,
        entry_time=_aware(trade.entry_time),
        exit_time=_aware(trade.exit_time),
        timeframe=str(trade.timeframe),
        tp1=_tp1_price(trade),
        mfe_price=trade.mfe_price,
        exit_reason=trade.exit_reason,
    )


def _forward_wait(trade_input: TradeInput) -> timedelta:
    """How long after the exit a break-even-looking trade waits for its forward candles."""

    if not looks_breakeven(trade_input):
        return timedelta(0)
    return min(_STEP[trade_input.timeframe] * FORWARD_WAIT_BARS, FORWARD_WAIT_MAX)


def _is_not_positive(trade_input: TradeInput) -> bool:
    net = net_r_after_fees(
        trade_input.direction, trade_input.entry, trade_input.stop, trade_input.exit_price
    )
    return net is not None and net <= 0


def _read_candles(
    fetch_rows: CandleFetcher, trade: TradeInput, symbol: str, now: datetime
) -> dict[str, list[Bar]]:
    """Closed candles for the trade's own timeframe, 1h and 4h (public market data)."""

    from app.providers.exchange.mapping import timeframe_to_bar

    out: dict[str, list[Bar]] = {}
    for frame in dict.fromkeys((trade.timeframe, *CONTEXT_FRAMES)):
        step = _STEP[frame]
        # From before the trade's lookback to now; BloFin returns the newest N candles.
        needed = int((now - trade.entry_time) / step) + VOL_HISTORY + 20
        if needed > MAX_CANDLES:
            out[frame] = []  # too old to read: the review says what it could not use
            continue
        rows = fetch_rows(symbol, timeframe_to_bar(Timeframe(frame)), needed)
        out[frame] = [b for b in bars_from_blofin(rows) if b.start + step <= now]
    return out


def _details(review: TradeLossReview) -> dict[str, Any]:
    def what_if(w: WhatIf) -> dict[str, Any]:
        return {
            "applicable": w.applicable,
            "reached": w.reached,
            "positive": w.positive,
            "net_r": None if w.net_r is None else str(w.net_r),
            "note": w.note,
        }

    return {
        "best_source": review.best_source,
        "swings": [
            {
                "timeframe": s.timeframe,
                "price": str(s.price),
                "distance_r": str(s.distance_r),
                "reached": s.reached,
            }
            for s in review.swings
        ],
        "nearest_timeframe": None if review.nearest is None else review.nearest.timeframe,
        "what_if_swing": what_if(review.what_if_swing),
        "what_if_half_r": what_if(review.what_if_half_r),
        "what_if_original_stop": what_if(review.what_if_original_stop),
    }


def _candidates(
    session: Session,
    *,
    organization_id: UUID,
    account_id: UUID | None,
    now: datetime,
    sources: Sequence[JournalTradeSource],
) -> list[tuple[JournalTrade, object]]:
    reviewed = select(LossReviewRow.journal_trade_id).where(
        LossReviewRow.organization_id == organization_id
    )
    query = (
        select(JournalTrade, UserStrategy.setup_type)
        .outerjoin(UserStrategyVersion, UserStrategyVersion.id == JournalTrade.strategy_version_id)
        .outerjoin(
            UserStrategy,
            and_(
                UserStrategy.id == UserStrategyVersion.strategy_id,
                UserStrategy.organization_id == organization_id,
            ),
        )
        .where(
            JournalTrade.organization_id == organization_id,
            JournalTrade.source.in_(tuple(sources)),
            JournalTrade.status == JournalTradeStatus.CLOSED,
            JournalTrade.exit_time.is_not(None),
            JournalTrade.exit_time >= now - WINDOW,
            JournalTrade.exit_time <= now,
            JournalTrade.id.not_in(reviewed),
        )
        .order_by(JournalTrade.exit_time, JournalTrade.id)
        .limit(50)
    )
    if account_id is not None:
        query = query.where(JournalTrade.account_id == account_id)
    # A bot trade has an execution lifecycle; a position-less bot row is not a trade.
    query = query.where(
        or_(
            JournalTrade.source != JournalTradeSource.PAPER_EXECUTION,
            JournalTrade.execution_lifecycle_id.is_not(None),
        )
    )
    return [(trade, setup) for trade, setup in session.execute(query).all()]


def review_new_trades(
    session: Session,
    *,
    organization_id: UUID,
    account_id: UUID | None,
    fetch_rows: CandleFetcher,
    now: datetime,
    limit: int = BATCH,
    sources: Sequence[JournalTradeSource] = DEFAULT_SOURCES,
) -> int:
    """Review up to ``limit`` closed trades that have no review yet. Returns how many
    were written. Winners are skipped without a candle read; a failed read is retried
    on the next cycle. Never touches a trade."""

    organization = session.get(Organization, organization_id)
    if organization is None or organization.is_guest_sandbox:
        return 0
    written = 0
    for trade, setup_type in _candidates(
        session, organization_id=organization_id, account_id=account_id, now=now, sources=sources
    ):
        if written >= limit:
            break
        trade_input = _trade_input(trade)
        if (
            trade_input is None
            or trade_input.timeframe not in _STEP
            or is_unfilled_order(trade)  # type: ignore[arg-type]
            or not _is_not_positive(trade_input)
        ):
            continue
        if now < trade_input.exit_time + _forward_wait(trade_input):
            continue  # a break-even exit needs the candles after it for its what-if
        try:
            candles = _read_candles(fetch_rows, trade_input, trade.symbol, now)
        except Exception:
            logger.warning("loss_review_candles_unavailable", symbol=trade.symbol)
            continue
        review = review_trade(trade_input, candles)
        if review is None:
            continue
        family = (
            redact_text(strategy_family_name(setup_type))[:60]
            if setup_type is not None
            else "Other"
        )
        side = "long" if trade.direction is TradeDirection.LONG else "short"
        coin = _coin(trade.symbol)[:20]
        timeframe = trade_input.timeframe
        exit_time = trade_input.exit_time
        session.add(
            LossReviewRow(
                organization_id=organization_id,
                journal_trade_id=trade.id,
                week_start=week_start_of(exit_time),
                exit_time=exit_time,
                strategy_family=family,
                timeframe=timeframe,
                coin=coin,
                direction=side,
                outcome=review.outcome,
                net_r=review.net_r,
                best_r=review.best_r,
                reached_half_r=review.reached_half_r,
                trend=review.trend,
                vol_percentile=review.vol_percentile,
                swing_what_if_positive=review.what_if_swing.positive,
                half_r_what_if_positive=review.what_if_half_r.positive,
                original_stop_what_if_positive=review.what_if_original_stop.positive,
                sentence=trade_sentence(
                    coin=coin, direction=side, family=family, timeframe=timeframe, review=review
                ),
                details=_details(review),
            )
        )
        session.flush()
        written += 1
    if written:
        refresh_week_summary(session, organization_id=organization_id, now=now)
    return written


# --------------------------------------------------------------------------- #
# Reading, totals and the stored summary
# --------------------------------------------------------------------------- #


def load_review_rows(
    session: Session, *, organization_id: UUID, start: datetime, end: datetime
) -> list[LossReviewRow]:
    """Stored reviews of trades that exited in ``[start, end)``, oldest first."""

    return list(
        session.scalars(
            select(LossReviewRow)
            .where(
                LossReviewRow.organization_id == organization_id,
                LossReviewRow.exit_time >= start,
                LossReviewRow.exit_time < end,
            )
            .order_by(LossReviewRow.exit_time, LossReviewRow.id)
        ).all()
    )


def to_view(row: LossReviewRow) -> ReviewView:
    original = (row.details or {}).get("what_if_original_stop") or {}
    swings = (row.details or {}).get("swings") or []
    nearest_tf = (row.details or {}).get("nearest_timeframe")
    nearest = next((s for s in swings if s.get("timeframe") == nearest_tf), None)
    return ReviewView(
        strategy_family=row.strategy_family,
        timeframe=row.timeframe,
        coin=row.coin,
        outcome=row.outcome,
        net_r=row.net_r,
        reached_half_r=row.reached_half_r,
        trend=row.trend,
        swing_reached=None if nearest is None else nearest.get("reached"),
        swing_positive=row.swing_what_if_positive,
        half_r_positive=row.half_r_what_if_positive,
        original_stop_applicable=bool(original.get("applicable")),
        original_stop_positive=row.original_stop_what_if_positive,
        sentence=row.sentence,
        direction=row.direction,
        best_r=row.best_r,
    )


def period_bounds(kind: str, start: date) -> tuple[datetime, datetime]:
    first = datetime.combine(start, time.min, tzinfo=UTC)
    return first, first + timedelta(days=7 if kind == "week" else 1)


def _upsert_summary(
    session: Session, *, organization_id: UUID, kind: str, start: date
) -> LossReviewSummaryRow:
    first, last = period_bounds(kind, start)
    views = [
        to_view(r)
        for r in load_review_rows(session, organization_id=organization_id, start=first, end=last)
    ]
    row = session.scalar(
        select(LossReviewSummaryRow).where(
            LossReviewSummaryRow.organization_id == organization_id,
            LossReviewSummaryRow.period_kind == kind,
            LossReviewSummaryRow.period_start == start,
        )
    )
    if row is None:
        row = LossReviewSummaryRow(
            organization_id=organization_id, period_kind=kind, period_start=start
        )
        session.add(row)
    row.reviewed = len(views)
    row.totals = compute_totals(views).as_dict()
    row.agent_text = agent_text(kind, start, views)
    session.flush()
    return row


def refresh_week_summary(session: Session, *, organization_id: UUID, now: datetime) -> None:
    """Keep the current week's compact summary current for the app and the agent.
    Skips a week whose message was already sent, so the sent text stays as sent."""

    start = week_start_of(now)
    existing = session.scalar(
        select(LossReviewSummaryRow.sent_at).where(
            LossReviewSummaryRow.organization_id == organization_id,
            LossReviewSummaryRow.period_kind == "week",
            LossReviewSummaryRow.period_start == start,
        )
    )
    if existing is None:
        _upsert_summary(session, organization_id=organization_id, kind="week", start=start)


def latest_agent_summary(session: Session, *, organization_id: UUID) -> str:
    """The newest stored weekly summary text for the in-app agent, or ""."""

    row = session.scalar(
        select(LossReviewSummaryRow)
        .where(
            LossReviewSummaryRow.organization_id == organization_id,
            LossReviewSummaryRow.period_kind == "week",
            LossReviewSummaryRow.reviewed > 0,
        )
        .order_by(LossReviewSummaryRow.period_start.desc())
        .limit(1)
    )
    return "" if row is None else row.agent_text


# --------------------------------------------------------------------------- #
# Telegram: Sunday evening weekly, optional daily
# --------------------------------------------------------------------------- #


def _switch_on(session: Session, organization_id: UUID, code: str) -> bool:
    return telegram_message_switched_on(session, organization_id, code)


def send_loss_reviews_if_due(
    settings: Settings, session_factory: sessionmaker[Session], *, now: datetime
) -> int:
    """Queue the weekly (Sunday from 18:00 UTC) and daily (from 18:00 UTC) messages once
    each. Returns how many were queued; never raises."""

    queued = 0
    moment = _aware(now)
    if moment.hour < SEND_HOUR_UTC:
        return 0
    jobs = [("day", moment.date(), LOSS_REVIEW_DAILY)]
    if moment.weekday() == 6:
        jobs.insert(0, ("week", week_start_of(moment), LOSS_REVIEW_WEEKLY))
    for kind, start, code in jobs:
        try:
            queued += _send_period(settings, session_factory, kind, start, code, moment)
        except Exception:
            logger.warning("loss_review_send_failed", period=kind, exc_info=True)
    return queued


def _send_period(
    settings: Settings,
    factory: sessionmaker[Session],
    kind: str,
    start: date,
    code: str,
    now: datetime,
) -> int:
    try:
        organization_id = UUID(settings.governed_blofin_demo_organization_id)
    except ValueError:
        return 0
    key = (organization_id, kind, start)
    with _LOCK:
        if key in _DONE:
            return 0
    with factory() as session:
        organization = session.get(Organization, organization_id)
        if organization is None or organization.is_guest_sandbox:
            return 0
        if session.get_bind().dialect.name == "postgresql":
            digest = hashlib.sha256(f"{code}:{organization_id}:{start}".encode()).digest()
            session.execute(text("SET LOCAL lock_timeout = '5s'"))
            session.execute(
                select(func.pg_advisory_xact_lock(int.from_bytes(digest[:8], "big", signed=True)))
            )
        sent_at = session.scalar(
            select(LossReviewSummaryRow.sent_at).where(
                LossReviewSummaryRow.organization_id == organization_id,
                LossReviewSummaryRow.period_kind == kind,
                LossReviewSummaryRow.period_start == start,
            )
        )
        queued = 0
        if sent_at is None:
            first, last = period_bounds(kind, start)
            rows = load_review_rows(session, organization_id=organization_id, start=first, end=last)
            views = [to_view(r) for r in rows]
            # A quiet day sends nothing; a quiet week still says so.
            wanted = kind == "week" or bool(views)
            allowed = (
                wanted
                and demo_trade_pages_enabled(settings, code)
                and _switch_on(session, organization_id, code)
            )
            if kind == "week" or allowed:
                summary = _upsert_summary(
                    session, organization_id=organization_id, kind=kind, start=start
                )
                if allowed:
                    summary.sent_at = now
                    queue_safety_alert(
                        session,
                        settings,
                        ExitMonitorAlert(
                            code=code,
                            severity="info",
                            message=format_message(kind, start, views),
                            fields={
                                "dedup_key": f"{code}:{organization_id}:{start.isoformat()}",
                                "organization_id": str(organization_id),
                            },
                            telegram_verbatim=True,
                            background=True,
                        ),
                    )
                    queued = 1
        session.commit()
    with _LOCK:
        _DONE[key] = True
    return queued


def run_loss_review_cycle(
    settings: Settings,
    session_factory: sessionmaker[Session],
    *,
    fetch_rows: CandleFetcher,
    now: datetime,
) -> int:
    """Worker entry: review new trades for the configured demo organization. Never raises."""

    try:
        organization_id = UUID(settings.governed_blofin_demo_organization_id)
        account_id = UUID(settings.governed_blofin_demo_account_id)
    except ValueError:
        return 0
    try:
        with session_factory() as session:
            written = review_new_trades(
                session,
                organization_id=organization_id,
                account_id=account_id,
                fetch_rows=fetch_rows,
                now=_aware(now),
            )
            session.commit()
        if written:
            logger.info("loss_reviews_written", count=written)
        return written
    except Exception:
        logger.warning("loss_review_failed", exc_info=True)
        return 0


def reset_loss_review_memo() -> None:
    with _LOCK:
        _DONE.clear()
