"""Break-even check, step 1: detector signals only (no exit simulation).

Runs the bot's own detectors on a folder of klines and writes the raw signals, so that
``be_variants.py`` can replay each one under the stop variants V0..V3.

- nested: ``detect_nested`` on a rolling 256-bar window (as live); a signal is the newest
  event CONFIRMED on the newest bar. Stored: stage, stop and measured-move target rounded to
  the tick (long floor, short ceil), as ``sfp_nested_study.row_for``.
- dline: ``detect_dline_live`` over the chunk (45 days of warm-up bars before ``from`` so lines
  exist at the start; signals before ``from`` are dropped). Stored: stop and the live ladder
  targets with their fractions and the runner fraction.

Usage: python be_signals.py <klines_dir> <out.json> <SYMBOL> <family nested|dline> <tf> <from YYYY-MM-DD> <to YYYY-MM-DD>
Signals are kept when ``from <= detected_at < to`` (detected_at = close time of the trigger bar).
Run with backend/src on PYTHONPATH (see README). Reads CSV files only.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import UTC, datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dline_retest_study import TICK, load_bars  # noqa: E402

from app.schemas.common import Timeframe, TradeDirection  # noqa: E402
from app.schemas.nested_continuation import (  # noqa: E402
    BrainSetupState,
    NestedContinuationSpec,
    NestedParameters,
)
from app.strategy_brain.detector import detect_nested  # noqa: E402
from app.strategy_brain.dline.live import DlineLiveSpec, detect_dline_live, htf_timeframe_for  # noqa: E402

WINDOW = 256
TF = {"15m": Timeframe.M15, "30m": Timeframe.M30, "1h": Timeframe.H1, "4h": Timeframe.H4}
NESTED_PARAMS = {  # identical to sfp_nested_study.NESTED_PARAMS (the live staging parameters)
    "version": "nested-research/v1", "provisional": True, "pivot_sensitivity": 2,
    "minimum_impulse": "0.005", "retracement_depth": "0.20", "maximum_retracement": "0.75",
    "retracement_duration": 12, "structural_invalidation": "0", "confirmation_window": 24,
    "relative_volume_threshold": "0", "entry_trigger": "closed_break_of_impulse_extreme",
    "max_sequence_bars": 96,
}


def _round(value: Decimal, tick: Decimal, *, up: bool) -> Decimal:
    return (value / tick).to_integral_value(rounding=ROUND_CEILING if up else ROUND_FLOOR) * tick


def day(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def nested(symbol: str, tf: str, bars, lo: datetime, hi: datetime) -> list[dict]:
    rows = []
    tick = TICK[symbol]
    for direction in (TradeDirection.LONG, TradeDirection.SHORT):
        spec = NestedContinuationSpec(
            symbol=symbol, trigger_timeframe=TF[tf], direction=direction,
            parameters=NestedParameters(**NESTED_PARAMS),
        )
        long = direction is TradeDirection.LONG
        for t in range(WINDOW - 1, len(bars) - 1):
            end = bars[t].interval_end
            if end < lo or end >= hi:
                continue
            window = bars[t - WINDOW + 1 : t + 1]
            events = detect_nested(window, spec, evaluated_at=window[-1].interval_end)
            if not events:
                continue
            last = events[-1]
            if last.state is not BrainSetupState.CONFIRMED or last.confirmed_index != WINDOW - 1:
                continue
            if last.stop is None or not last.targets:
                continue
            rows.append({
                "family": "nested", "symbol": symbol, "timeframe": tf, "direction": direction.value,
                "detected_at": end.isoformat(), "stage": last.stage,
                "stop": str(_round(last.stop, tick, up=not long)),
                "target": str(_round(last.targets[0], tick, up=not long)),
            })
    return rows


def dline(symbol: str, tf: str, csv_dir: str, lo: datetime, hi: datetime) -> list[dict]:
    warm = lo - timedelta(days=45)
    bars = [b for b in load_bars(csv_dir, symbol, TF[tf]) if warm <= b.interval_start < hi]
    htf = [b for b in load_bars(csv_dir, symbol, htf_timeframe_for(TF[tf]))
           if warm <= b.interval_start < hi]
    rows = []
    for direction in (TradeDirection.LONG, TradeDirection.SHORT):
        spec = DlineLiveSpec(symbol=symbol, trigger_timeframe=TF[tf], direction=direction)
        scan = detect_dline_live(
            bars, htf, spec, evaluated_at=bars[-1].interval_end, tick_size=TICK[symbol]
        )
        for sig in scan.signals:
            if not (lo <= sig.detected_at < hi) or sig.trigger_index + 1 >= len(bars):
                continue
            rows.append({
                "family": "dline", "symbol": symbol, "timeframe": tf, "direction": direction.value,
                "detected_at": sig.detected_at.isoformat(), "attempt": sig.attempt,
                "planned_rr": float(sig.reward_risk), "stop": str(sig.stop),
                "targets": [[str(t.price), str(t.fraction)] for t in sig.targets],
                "runner_fraction": str(sig.runner_fraction),
            })
    return rows


def main() -> None:
    csv_dir, out, symbol, family, tf, first, last = sys.argv[1:8]
    lo, hi = day(first), day(last)
    if family == "nested":
        warm = lo - timedelta(minutes=WINDOW * {"15m": 15, "30m": 30, "1h": 60}[tf])
        bars = [b for b in load_bars(csv_dir, symbol, TF[tf]) if warm <= b.interval_start < hi]
        rows = nested(symbol, tf, bars, lo, hi)
    else:
        rows = dline(symbol, tf, csv_dir, lo, hi)
    with open(out, "w") as handle:
        json.dump(rows, handle)
    print(f"done {family} {symbol} {tf} {first}..{last}: {len(rows)} signals", flush=True)


if __name__ == "__main__":
    main()
