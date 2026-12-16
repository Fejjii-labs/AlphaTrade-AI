"""What the bot would have done with one setup, on closed candles (Research "Day review").

Pure and deterministic: no database, no network, no clock. The targets and legs come from
the production planner the live bot uses (``automated_paper_loop.first_level_ladder_legs``,
``structure_ladder_legs``, ``htf_swing_levels``, ``nested_extension_target``,
``dline_ladder``) and the runner from ``partial_exits.runner.trail_runner_stop``, so the
review follows live behaviour. See ``docs/plans/research_day_review.md`` for the contract:

- entry: a market fill at the open of the first path candle at or after the confirmation
  candle's close; it must lie between the stop and the first target (as live);
- path: 5-minute candles; in each candle the stop is checked first, then the targets in
  order; a stop fills at the stop or, gapped through, at the candle's open; a stop move
  (break-even, trail) takes effect from the next candle;
- R: leg fraction x move / initial risk at the actual entry; fees and funding ignored;
- a trade still open at the last candle is marked open at its close.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Literal

from app.schemas.common import TradeDirection
from app.services.partial_exits.position import tighter_stop
from app.services.partial_exits.runner import RunnerRule, trail_runner_stop

SIM_VERSION = "day-review-sim/v1"
HTF_HISTORY_BARS = 256  # trigger candles the live Nested plan reads (strategy_brain/assembly.py)
Family = Literal["nested", "sfp", "d_line"]
SimStatus = Literal["closed", "open", "not_simulated"]


@dataclass(frozen=True, slots=True)
class Candle:
    """One closed candle. Field names match the runner's ``ClosedBar`` protocol."""

    interval_start: datetime
    interval_end: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal


@dataclass(frozen=True, slots=True)
class LadderSettings:
    """The live ladder switches, read from ``Settings`` when the job runs."""

    ladder_families: frozenset[str]
    tp1_r: Decimal
    nested_targets: str  # "first_level" | "measured_move"
    breakeven: bool
    runner_lookback_bars: int = 5

    def as_dict(self) -> dict[str, object]:
        return {
            "ladder_families": sorted(self.ladder_families),
            "tp1_r": str(self.tp1_r),
            "nested_targets": self.nested_targets,
            "breakeven": self.breakeven,
            "runner_lookback_bars": self.runner_lookback_bars,
        }


@dataclass(frozen=True, slots=True)
class PlanInput:
    """A confirmed setup's plan as the detector recorded it."""

    family: Family
    direction: TradeDirection
    confirmed_at: datetime  # close of the confirmation candle
    stop: Decimal
    targets: tuple[Decimal, ...]  # Nested: measured move first; SFP: take-profit; D-line: TPs
    timeframe_minutes: int
    # Nested 1.618 extension (measured_move mode only): candle starts of anchor and impulse.
    anchor_start: datetime | None = None
    impulse_start: datetime | None = None
    # D-line: the detector's own leg fractions and runner.
    target_fractions: tuple[Decimal, ...] = ()
    runner_fraction: Decimal = Decimal("0")


@dataclass(frozen=True, slots=True)
class Leg:
    label: str  # TP1, TP2, TP3
    price: Decimal
    fraction: Decimal


@dataclass(frozen=True, slots=True)
class Ladder:
    legs: tuple[Leg, ...]
    runner_fraction: Decimal
    runner_lookback_bars: int | None
    rule: str  # how the targets were chosen, for the page


@dataclass(frozen=True, slots=True)
class SimEvent:
    kind: str  # entry | tp1 | tp2 | tp3 | stop | breakeven | trail | exit | open
    time: datetime
    price: Decimal
    fraction: Decimal = Decimal("0")


@dataclass(frozen=True, slots=True)
class SimResult:
    status: SimStatus
    reason: str | None = None  # why not simulated
    entry: Decimal | None = None
    entry_time: datetime | None = None
    stop: Decimal | None = None
    ladder: Ladder | None = None
    r: Decimal | None = None
    exit_time: datetime | None = None
    last_price: Decimal | None = None
    events: tuple[SimEvent, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "reason": self.reason,
            "entry": _s(self.entry),
            "entry_time": _t(self.entry_time),
            "stop": _s(self.stop),
            "targets": [
                {"label": leg.label, "price": str(leg.price), "fraction": str(leg.fraction)}
                for leg in (self.ladder.legs if self.ladder else ())
            ],
            "runner_fraction": _s(self.ladder.runner_fraction) if self.ladder else None,
            "ladder_rule": self.ladder.rule if self.ladder else None,
            "r": None if self.r is None else float(self.r),
            "exit_time": _t(self.exit_time),
            "last_price": _s(self.last_price),
            "events": [
                {
                    "kind": e.kind,
                    "time": e.time.isoformat(),
                    "price": str(e.price),
                    "fraction": str(e.fraction),
                }
                for e in self.events
            ],
        }


def _s(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def _t(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def not_simulated(reason: str) -> SimResult:
    return SimResult(status="not_simulated", reason=reason)


# --------------------------------------------------------------------------- ladder


def build_ladder(
    plan: PlanInput,
    *,
    entry: Decimal,
    settings: LadderSettings,
    trigger_bars: Sequence[Candle],
) -> Ladder | str:
    """The legs the live planner builds for this plan at this entry, or a refusal code.

    ``trigger_bars`` are closed candles of the setup's own timeframe, oldest first; only
    those that closed at or before the confirmation are read (no look-ahead).
    """

    from app.services.automated_paper_loop import (
        dline_ladder,
        first_level_ladder_legs,
        htf_swing_levels,
        structure_ladder_legs,
    )

    if not plan.targets:
        return "no_target"
    is_long = plan.direction is TradeDirection.LONG
    history = tuple(bar for bar in trigger_bars if bar.interval_end <= plan.confirmed_at)
    history = history[-HTF_HISTORY_BARS:]
    lookback = settings.runner_lookback_bars
    built: tuple[tuple[tuple[Decimal, Decimal, str], ...], dict[str, object] | None] | str
    if plan.family == "d_line":
        labels = ("tp1", "tp2", "tp3")[: len(plan.targets)]
        fractions = plan.target_fractions or _dline_default_fractions(len(plan.targets))
        if len(fractions) != len(plan.targets):
            return "dline_fractions_unreadable"
        signal = SimpleNamespace(
            targets=[
                SimpleNamespace(price=p, fraction=f, label=label)
                for p, f, label in zip(plan.targets, fractions, labels, strict=True)
            ],
            runner_fraction=plan.runner_fraction,
        )
        spec = SimpleNamespace(parameters=SimpleNamespace(runner_trail_lookback_bars=lookback))
        built = dline_ladder(signal, spec)
        rule = "D-line detector targets"
    elif plan.family not in settings.ladder_families:
        # Not a stepped-exit family on the demo: one target for the whole position.
        return Ladder((Leg("TP1", plan.targets[0], Decimal("1")),), Decimal("0"), None, "single")
    elif plan.family == "nested" and settings.nested_targets == "first_level":
        built = first_level_ladder_legs(
            is_long=is_long,
            entry=entry,
            stop=plan.stop,
            measured_move=plan.targets[0],
            htf_levels=htf_swing_levels(history, is_long=is_long),  # type: ignore[arg-type]
            tp1_r=settings.tp1_r,
            runner_lookback_bars=lookback,
        )
        rule = "first_level"
    else:
        tp3: Decimal | None = None
        if plan.family == "nested":
            tp3 = _nested_extension(plan, history, is_long)
        built = structure_ladder_legs(
            family=plan.family,
            is_long=is_long,
            entry=entry,
            stop=plan.stop,
            tp2=plan.targets[0],
            tp3=tp3,
            tp1_r=settings.tp1_r,
            runner_lookback_bars=lookback,
        )
        rule = "measured_move" if plan.family == "nested" else "sfp_structure"
    if isinstance(built, str):
        return built
    legs_raw, runner = built
    legs = tuple(
        Leg(f"TP{i}", price, fraction) for i, (price, fraction, _f) in enumerate(legs_raw, 1)
    )
    runner_fraction = Decimal(str(runner["remaining_quantity_fraction"])) if runner else Decimal(0)
    runner_lookback = _lookback(runner) if runner else None
    return Ladder(legs, runner_fraction, runner_lookback, rule)


def _dline_default_fractions(n: int) -> tuple[Decimal, ...]:
    from app.strategy_brain.dline.live import DlineLiveParameters

    p = DlineLiveParameters.model_fields
    tp1, tp2, tp3 = (p[name].default for name in ("tp1_fraction", "tp2_fraction", "tp3_fraction"))
    return (tp1, tp2, tp3) if n == 3 else (tp1, tp2 + tp3)[:n]


def _lookback(runner: dict[str, object]) -> int:
    expression = str(runner.get("expression", ""))
    return int(expression.removeprefix("lookback_bars=") or 5)


def _nested_extension(plan: PlanInput, history: Sequence[Candle], is_long: bool) -> Decimal | None:
    """The live 1.618 extension TP3 (``measured_move`` mode), from the recorded indices."""

    from app.services.automated_paper_loop import nested_extension_target

    starts = {bar.interval_start: i for i, bar in enumerate(history)}
    if plan.anchor_start not in starts or plan.impulse_start not in starts:
        return None
    event = SimpleNamespace(
        anchor_index=starts[plan.anchor_start], impulse_index=starts[plan.impulse_start]
    )
    return nested_extension_target(tuple(history), event, is_long=is_long)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- path


def simulate(
    plan: PlanInput,
    *,
    settings: LadderSettings,
    path: Sequence[Candle],
    trigger_bars: Sequence[Candle],
) -> SimResult:
    """Replay the plan on ``path`` (5-minute candles, any order) with the live ladder."""

    ordered = sorted(path, key=lambda bar: bar.interval_start)
    start = next(
        (i for i, bar in enumerate(ordered) if bar.interval_start >= plan.confirmed_at), None
    )
    if start is None:
        return not_simulated("no_candles_after_confirmation")
    sign = Decimal(1) if plan.direction is TradeDirection.LONG else Decimal(-1)
    first = ordered[start]
    entry = first.open
    risk = (entry - plan.stop) * sign
    if risk <= 0:
        return not_simulated("price_through_stop_at_entry")
    ladder = build_ladder(plan, entry=entry, settings=settings, trigger_bars=trigger_bars)
    if isinstance(ladder, str):
        return not_simulated(ladder)
    if (ladder.legs[0].price - entry) * sign <= 0:
        return not_simulated("price_past_first_target_at_entry")

    events: list[SimEvent] = [SimEvent("entry", first.interval_start, entry, Decimal(1))]
    stop = plan.stop
    pending = list(ladder.legs)
    remaining = Decimal(1)
    realised = Decimal(0)  # sum of fraction x signed move
    breakeven_done = False
    rule = RunnerRule(ladder.runner_lookback_bars) if ladder.runner_lookback_bars else None
    trail_source = sorted(trigger_bars, key=lambda bar: bar.interval_start)
    long = plan.direction is TradeDirection.LONG
    exit_time: datetime | None = None
    for bar in ordered[start:]:
        crossed = bar.low <= stop if long else bar.high >= stop
        if crossed:
            gapped = bar.open <= stop if long else bar.open >= stop
            price = bar.open if gapped else stop
            realised += remaining * (price - entry) * sign
            events.append(SimEvent("stop", bar.interval_start, price, remaining))
            remaining = Decimal(0)
            exit_time = bar.interval_start
            break
        for leg in list(pending):
            reached = bar.high >= leg.price if long else bar.low <= leg.price
            if not reached:
                break
            realised += leg.fraction * (leg.price - entry) * sign
            remaining -= leg.fraction
            pending.remove(leg)
            events.append(SimEvent(leg.label.lower(), bar.interval_start, leg.price, leg.fraction))
        if remaining <= 0:
            exit_time = bar.interval_start
            break
        # Stop moves decided after this candle apply from the next one.
        if settings.breakeven and not breakeven_done and len(pending) < len(ladder.legs):
            breakeven_done = True
            moved = tighter_stop(plan.direction, stop, entry)
            if moved != stop:
                stop = moved
                events.append(SimEvent("breakeven", bar.interval_end, stop))
        if rule is not None and not pending:
            trailed = trail_runner_stop(
                rule=rule,
                direction=plan.direction,
                current_stop=stop,
                bars=trail_source,
                evaluated_at=bar.interval_end,
            )
            if trailed != stop:
                stop = trailed
                events.append(SimEvent("trail", bar.interval_end, stop))
    last = ordered[-1]
    if remaining > 0:
        realised += remaining * (last.close - entry) * sign
        events.append(SimEvent("open", last.interval_start, last.close, remaining))
        status: SimStatus = "open"
    else:
        status = "closed"
    r = (realised / risk).quantize(Decimal("0.01"))
    return SimResult(
        status=status,
        entry=entry,
        entry_time=first.interval_start,
        stop=plan.stop,
        ladder=ladder,
        r=r,
        exit_time=exit_time,
        last_price=last.close,
        events=tuple(_compact_trails(events)),
    )


def _compact_trails(events: list[SimEvent]) -> list[SimEvent]:
    """Keep only the last of consecutive trail moves (the chart needs the level, not each step)."""

    out: list[SimEvent] = []
    for event in events:
        if out and event.kind == "trail" and out[-1].kind == "trail":
            out[-1] = event
            continue
        out.append(event)
    return out


def aggregate(candles: Sequence[Candle], minutes: int) -> list[Candle]:
    """UTC-aligned candles of ``minutes`` built from shorter closed candles; incomplete
    blocks are dropped. Used for the chart timeframes and the guest sample."""

    if not candles:
        return []
    ordered = sorted(candles, key=lambda bar: bar.interval_start)
    step = ordered[0].interval_end - ordered[0].interval_start
    size = timedelta(minutes=minutes)
    if size <= step:
        return list(ordered)
    per = int(size / step)
    epoch = datetime(1970, 1, 1, tzinfo=ordered[0].interval_start.tzinfo)
    groups: dict[datetime, list[Candle]] = {}
    for bar in ordered:
        key = bar.interval_start - (bar.interval_start - epoch) % size
        groups.setdefault(key, []).append(bar)
    out = []
    for key in sorted(groups):
        block = groups[key]
        if len(block) != per:
            continue
        out.append(
            Candle(
                key,
                key + size,
                block[0].open,
                max(b.high for b in block),
                min(b.low for b in block),
                block[-1].close,
            )
        )
    return out
