"""The setups of one UTC day from the bot's own records, deduped and classified (read-only).

Each setup is usually stored once per strategy version, so rows are merged on
``symbol + timeframe + direction + observed_at + stage``; the kept row is the most advanced
(traded > has a decision > confirmed > other). Outcomes: **traded** (a Journal trade is
linked), **turned down** (confirmed, not traded), **never confirmed**.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import JournalTrade
from app.db.strategy_brain import BrainSetupEventRow, BrainSetupRow
from app.schemas.common import TradeDirection
from app.services.day_review_sim import Family, PlanInput
from app.strategy_brain.records import NESTED_FAMILY, aware
from app.strategy_brain.skip_reasons import setup_skip_reason

Outcome = Literal["traded", "turned_down", "never_confirmed"]
MAX_SETUP_ROWS = 4000
NOT_EVALUATED = "not_evaluated"
_CONFIRMED_STATES = frozenset({"CONFIRMED", "TRADE_CANDIDATE", "BLOCKED_BY_RISK", "COMPLETED"})
_DECISION_KINDS = frozenset({"paper_decision", "paper_trade_opened"})
_FAMILIES: dict[str, Family] = {NESTED_FAMILY: "nested", "sfp": "sfp", "d_line": "d_line"}
_TIMEFRAME_MINUTES = {"5m": 5, "15m": 15, "30m": 30, "1h": 60, "2h": 120, "4h": 240, "1d": 1440}

# Gates of the "what if" table, in display order, with the reason codes each one covers.
GATES: tuple[tuple[str, str], ...] = (
    ("stage_1", "Stage 1 allowed"),
    ("liquidation_buffer", "Liquidation-buffer refusals"),
    ("one_per_coin", "One trade per coin"),
    ("trend_4h", "4h-trend filter"),
    ("reward_risk", "Reward:risk minimum"),
    ("sfp_watch_only", "SFP watch-only"),
)
_ONE_PER_COIN = frozenset(
    {
        "autonomous_symbol_position_open",
        "demo_prior_entry_requires_reconciliation",
        "blocked_portfolio_conflict",
        "open_journal",
    }
)
_SFP_WATCH_ONLY = frozenset(
    {
        "sfp_execution_plan_not_authorized",
        "sfp_forward_test_stopped",
        "sfp_forward_test_start_missing",
    }
)


def gate_for(reason: str | None, family: str) -> str | None:
    """The what-if gate a recorded refusal belongs to, or None."""

    code = (reason or "").strip().lower()
    if code == "nested_stage_below_minimum_on_demo":
        return "stage_1"
    if "liquidation" in code:
        return "liquidation_buffer"
    if code in _ONE_PER_COIN:
        return "one_per_coin"
    if code == "nested_against_4h_trend":
        return "trend_4h"
    if "reward_risk" in code:
        return "reward_risk"
    if code in _SFP_WATCH_ONLY or code.startswith("sfp_forward_test"):
        return "sfp_watch_only"
    if family == "sfp" and code == NOT_EVALUATED:
        return "sfp_watch_only"
    return None


def day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, tzinfo=UTC)
    return start, start + timedelta(days=1)


def setup_key(
    symbol: str, timeframe: str, direction: str, observed_at: datetime, stage: str
) -> str:
    raw = "|".join((symbol, timeframe, direction, aware(observed_at).isoformat(), stage))
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


@dataclass
class Marker:
    kind: str  # pattern_start | impulse | pullback | confirmation
    time: datetime
    price: Decimal | None = None


@dataclass
class DaySetup:
    key: str
    setup_ids: list[UUID]
    symbol: str
    timeframe: str
    direction: TradeDirection
    family: Family
    stage: str
    observed_at: datetime
    state: str
    outcome: Outcome
    reached_final_check: bool
    skip_reason: str | None
    gate: str | None
    plan: PlanInput | None
    plan_entry: Decimal | None
    markers: list[Marker] = field(default_factory=list)
    journal_trade_id: UUID | None = None
    real_r: float | None = None
    real_status: str | None = None  # open | closed

    def fingerprint(self) -> str:
        """Inputs of the simulation; a stored closed result is reused while it is unchanged."""

        plan = self.plan
        parts = [self.key, self.outcome]
        if plan is not None:
            parts += [
                plan.family,
                plan.confirmed_at.isoformat(),
                str(plan.stop),
                ",".join(str(t) for t in plan.targets),
                ",".join(str(f) for f in plan.target_fractions),
            ]
        return hashlib.sha256("|".join(parts).encode()).hexdigest()[:24]


def setup_rows_truncated(session: Session, *, organization_id: UUID, day: date) -> bool:
    """True when ``day`` holds more than ``MAX_SETUP_ROWS`` setup rows, so the review shows
    only the earliest ones (one cheap probe for the row just past the cap)."""

    start, end = day_bounds(day)
    beyond = session.scalar(
        select(BrainSetupRow.id)
        .where(
            BrainSetupRow.organization_id == organization_id,
            BrainSetupRow.observed_at >= start,
            BrainSetupRow.observed_at < end,
        )
        .order_by(BrainSetupRow.observed_at, BrainSetupRow.id)
        .offset(MAX_SETUP_ROWS)
        .limit(1)
    )
    return beyond is not None


def load_day_setups(session: Session, *, organization_id: UUID, day: date) -> list[DaySetup]:
    """Deduped setups whose ``observed_at`` falls on ``day`` (UTC), oldest first. At most the
    first ``MAX_SETUP_ROWS`` rows are read (see ``setup_rows_truncated``)."""

    start, end = day_bounds(day)
    rows = list(
        session.scalars(
            select(BrainSetupRow)
            .where(
                BrainSetupRow.organization_id == organization_id,
                BrainSetupRow.observed_at >= start,
                BrainSetupRow.observed_at < end,
            )
            .order_by(BrainSetupRow.observed_at, BrainSetupRow.id)
            .limit(MAX_SETUP_ROWS)
        )
    )
    if not rows:
        return []
    events: dict[UUID, list[BrainSetupEventRow]] = {}
    ids = [row.id for row in rows]
    for chunk in _chunks(ids, 500):
        for event in session.scalars(
            select(BrainSetupEventRow)
            .where(
                BrainSetupEventRow.organization_id == organization_id,
                BrainSetupEventRow.setup_id.in_(chunk),
            )
            .order_by(BrainSetupEventRow.occurred_at, BrainSetupEventRow.id)
        ):
            events.setdefault(event.setup_id, []).append(event)
    groups: dict[str, list[tuple[BrainSetupRow, list[BrainSetupEventRow]]]] = {}
    for row in rows:
        key = _row_key(row)
        groups.setdefault(key, []).append((row, events.get(row.id, [])))
    setups = [_merge(key, members) for key, members in groups.items()]
    _attach_real_results(session, organization_id, setups)
    return sorted(setups, key=lambda s: (s.observed_at, s.symbol, s.key))


def _chunks(items: Sequence[UUID], size: int) -> Iterable[Sequence[UUID]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


def _row_key(row: BrainSetupRow) -> str:
    payload = row.payload or {}
    return setup_key(
        row.symbol.upper(),
        str(payload.get("timeframe") or ""),
        str(payload.get("direction") or ""),
        row.observed_at,
        str(payload.get("stage") or ""),
    )


def _rank(row: BrainSetupRow, events: Sequence[BrainSetupEventRow]) -> tuple[int, str]:
    kinds = {e.kind for e in events}
    if row.journal_trade_id is not None or "paper_trade_opened" in kinds:
        level = 3
    elif kinds & _DECISION_KINDS:
        level = 2
    elif _confirmed(row, events):
        level = 1
    else:
        level = 0
    return level, str(row.id)


def _confirmed(row: BrainSetupRow, events: Sequence[BrainSetupEventRow]) -> bool:
    if row.state in _CONFIRMED_STATES:
        return True
    return any(_confirmed_payload(e.payload or {}) for e in events)


def _confirmed_payload(payload: Mapping[str, Any]) -> bool:
    return str(payload.get("state") or "") == "CONFIRMED"


def _merge(key: str, members: list[tuple[BrainSetupRow, list[BrainSetupEventRow]]]) -> DaySetup:
    # Most advanced first; ties keep the lowest id so the choice is deterministic.
    ordered = sorted(members, key=lambda m: (-_rank(*m)[0], _rank(*m)[1]))
    row, events = ordered[0]
    payload = row.payload or {}
    family = _FAMILIES.get(str(payload.get("family") or NESTED_FAMILY), "nested")
    direction = TradeDirection(str(payload.get("direction") or "long"))
    timeframe = str(payload.get("timeframe") or "")
    level = _rank(row, events)[0]
    traded = level == 3
    confirmed = level >= 1
    decision = next((e for e in reversed(events) if e.kind == "paper_decision"), None)
    skip = None
    if not traded and confirmed:
        skip = setup_skip_reason(decision.payload or {}) if decision else NOT_EVALUATED
    outcome: Outcome = "traded" if traded else "turned_down" if confirmed else "never_confirmed"
    confirmed_event = next((e for e in events if _confirmed_payload(e.payload or {})), None)
    plan_payload = (confirmed_event.payload if confirmed_event else None) or (
        payload if confirmed else {}
    )
    minutes = _TIMEFRAME_MINUTES.get(timeframe, 0)
    plan, plan_entry = (
        _plan(family, direction, plan_payload, minutes) if confirmed else (None, None)
    )
    journal_trade_id = row.journal_trade_id or _uuid(payload.get("journal_trade_id"))
    return DaySetup(
        key=key,
        setup_ids=sorted(r.id for r, _ in members),
        symbol=row.symbol.upper(),
        timeframe=timeframe,
        direction=direction,
        family=family,
        stage=str(payload.get("stage") or ""),
        observed_at=aware(row.observed_at),
        state=row.state,
        outcome=outcome,
        reached_final_check=level >= 2,
        skip_reason=skip,
        gate=gate_for(skip, family) if outcome == "turned_down" else None,
        plan=plan,
        plan_entry=plan_entry,
        markers=_markers(family, events, plan_payload or payload, minutes),
        journal_trade_id=journal_trade_id if traded else None,
    )


def _uuid(value: object) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


def _dec(value: object) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        out = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return out if out.is_finite() and out > 0 else None


def _time(value: object) -> datetime | None:
    if not value:
        return None
    try:
        return aware(datetime.fromisoformat(str(value)))
    except ValueError:
        return None


def _plan(
    family: Family, direction: TradeDirection, payload: Mapping[str, Any], minutes: int
) -> tuple[PlanInput | None, Decimal | None]:
    if minutes <= 0:
        return None, None
    if family == "sfp":
        trade_plan = payload.get("trade_plan") or {}
        stop = _dec(trade_plan.get("stop"))
        target = _dec(trade_plan.get("take_profit"))
        entry = _dec(trade_plan.get("entry"))
        confirmed_at = _time(payload.get("evidence_close_at")) or _time(payload.get("observed_at"))
        targets: tuple[Decimal, ...] = (target,) if target else ()
    else:
        stop = _dec(payload.get("stop"))
        entry = _dec(payload.get("entry"))
        targets = tuple(t for t in (_dec(v) for v in payload.get("targets") or []) if t)
        confirmed_at = _time(payload.get("detected_at"))
    if stop is None or not targets or confirmed_at is None:
        return None, entry
    delta = timedelta(minutes=minutes)
    anchor = impulse = None
    event_index = payload.get("event_index")
    if family == "nested" and isinstance(event_index, int):
        event_start = confirmed_at - delta
        anchor = _index_time(event_start, event_index, payload.get("anchor_index"), delta)
        impulse = _index_time(event_start, event_index, payload.get("impulse_index"), delta)
    fractions: tuple[Decimal, ...] = ()
    runner = Decimal(0)
    if family == "d_line":
        fractions, runner = _dline_fractions(payload.get("quality_components") or {})
    return (
        PlanInput(
            family=family,
            direction=direction,
            confirmed_at=confirmed_at,
            stop=stop,
            targets=targets,
            timeframe_minutes=minutes,
            anchor_start=anchor,
            impulse_start=impulse,
            target_fractions=fractions,
            runner_fraction=runner,
        ),
        entry,
    )


def _dline_fractions(components: Mapping[str, Any]) -> tuple[tuple[Decimal, ...], Decimal]:
    """``target_fractions`` "tp1:0.15,tp2:0.5,tp3:0.2" and ``runner_fraction`` as recorded."""

    raw = str(components.get("target_fractions") or "")
    fractions: list[Decimal] = []
    for part in filter(None, raw.split(",")):
        _label, _, value = part.partition(":")
        try:
            fractions.append(Decimal(value))
        except InvalidOperation:
            return (), Decimal("0.15")
    runner_raw = components.get("runner_fraction")
    try:
        runner = Decimal(str(runner_raw)) if runner_raw is not None else Decimal("0.15")
    except InvalidOperation:
        runner = Decimal("0.15")
    return tuple(fractions), runner


def _index_time(
    event_start: datetime, event_index: int, index: object, delta: timedelta
) -> datetime | None:
    if not isinstance(index, int) or index > event_index or index < 0:
        return None
    return event_start - (event_index - index) * delta


def _markers(
    family: Family,
    events: Sequence[BrainSetupEventRow],
    payload: Mapping[str, Any],
    minutes: int,
) -> list[Marker]:
    """Pattern start, impulse, pullback and confirmation on the setup's own timeframe."""

    out: list[Marker] = []
    if events:
        out.append(Marker("pattern_start", aware(events[0].occurred_at)))
    detected = _time(payload.get("detected_at"))
    event_index = payload.get("event_index")
    if family != "sfp" and detected is not None and isinstance(event_index, int) and minutes:
        delta = timedelta(minutes=minutes)
        event_start = detected - delta
        for kind, name in (
            ("pattern_start", "anchor_index"),
            ("impulse", "impulse_index"),
            ("pullback", "pullback_index"),
            ("confirmation", "confirmed_index"),
        ):
            when = _index_time(event_start, event_index, payload.get(name), delta)
            if when is None:
                continue
            if kind == "pattern_start":
                out = [m for m in out if m.kind != "pattern_start"]
            out.append(Marker(kind, when))
    elif family == "sfp":
        sweep = payload.get("sweep") or {}
        sweep_time = _time(sweep.get("event_time"))
        if sweep_time is not None:
            out.append(Marker("impulse", sweep_time, _dec(sweep.get("extreme"))))
        close = _time(payload.get("evidence_close_at"))
        if close is not None and _confirmed_payload(payload) and minutes:
            out.append(Marker("confirmation", close - timedelta(minutes=minutes)))
    return sorted(out, key=lambda m: m.time)


def _attach_real_results(
    session: Session, organization_id: UUID, setups: Sequence[DaySetup]
) -> None:
    ids = [s.journal_trade_id for s in setups if s.journal_trade_id is not None]
    if not ids:
        return
    trades = {
        t.id: t
        for t in session.scalars(
            select(JournalTrade).where(
                JournalTrade.organization_id == organization_id, JournalTrade.id.in_(ids)
            )
        )
    }
    for setup in setups:
        trade = trades.get(setup.journal_trade_id) if setup.journal_trade_id else None
        if trade is None:
            continue
        setup.real_status = "closed" if trade.exit_time is not None else "open"
        setup.real_r = real_r(trade) if trade.exit_time is not None else None


def real_r(trade: JournalTrade) -> float | None:
    """R of a closed Journal trade: net P&L over planned risk (after fees) when both are
    known, else the price move over the planned stop distance."""

    if trade.net_pnl is not None and trade.planned_risk_amount and trade.planned_risk_amount > 0:
        return float((trade.net_pnl / trade.planned_risk_amount).quantize(Decimal("0.01")))
    entry, exit_, stop = trade.entry_price, trade.exit_price, trade.planned_stop_price
    if entry is None or exit_ is None or stop is None:
        return None
    sign = Decimal(1) if trade.direction is TradeDirection.LONG else Decimal(-1)
    risk = (entry - stop) * sign
    if risk <= 0:
        return None
    return float(((exit_ - entry) * sign / risk).quantize(Decimal("0.01")))
