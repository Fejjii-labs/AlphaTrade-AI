"""Entry extension, step 1: what the detector saw at each signal (needs the backend on the path).

Writes ``<out>/signal_detail/<family>_<SYMBOL>_<tf>.json``: signal id -> the break level, the
confirmation candle's close and the structure prices the bot's own detector used. No order, no
network, no secret. Reads the CSV candles and ``<data>/signals/*.json`` (signals.py) only; it never
reads a trade set or a result. PREREG_entry_targets_2026-12-06.md.

Every value comes from the live detector, called exactly as signals.py calls it, and every signal
is checked against the row signals.py stored (same stop, same target or ladder). A mismatch stops
the run: the detail then does not describe the signal the trade set was built from.

- Nested (``app/strategy_brain/detector.py``): ``break_level`` = the impulse extreme the candle
  had to close beyond (``extreme = highs[impulse]``, line 151; the test ``closes[i] > extreme``,
  line 197); ``confirm_close`` = that candle's close (``entry = closes[i] * sign``, line 214);
  ``anchor`` = the low (long) / high (short) the impulse started from; ``measured_move`` =
  ``extreme + span`` (line 217), unrounded.
- D-line (``app/strategy_brain/dline/live.py``): ``break_level`` = the trendline's price on the
  trigger candle, frozen and rounded toward the entry (``breakout_level=at(i)``, line 504;
  ``level = toward_entry(line.breakout_level)``, line 365; it is also the live retest limit,
  line 391); ``confirm_close`` = the body close beyond it (``entry = closes[i]``, line 331);
  ``structure_extreme`` = the line's first touch, where TP2 sits (line 505).

Signal id = ``<family>-<SYMBOL>-<tf>-<signal ms>-<direction>``, the id build_trades.py gives the
trade built from that signal.

Usage (from backend/, so that ``app`` imports), one process per coin, family and timeframe:
  PYTHONPATH=src .venv/bin/python ../research/lab/entry_detail.py <data> <out> <SYMBOL> <nested|dline> <tf>
"""

from __future__ import annotations

import glob
import json
import os
import sys
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "backtests"))
from dline_retest_study import TICK, load_bars  # noqa: E402
from signals import NESTED_PARAMS, TF, WINDOW, _round, day  # noqa: E402

from app.schemas.common import TradeDirection  # noqa: E402
from app.schemas.nested_continuation import (  # noqa: E402
    BrainSetupState,
    NestedContinuationSpec,
    NestedParameters,
)
from app.strategy_brain.detector import detect_nested  # noqa: E402
from app.strategy_brain.dline.live import (  # noqa: E402
    DlineLiveSpec,
    detect_dline_live,
    htf_timeframe_for,
)

NESTED_STAGES = {"N2", "N3", "N4_PLUS"}  # live trades N2 and later; N1 signals are never trades


class DetailError(RuntimeError):
    """The detector no longer gives the signal that signals.py stored."""


def signal_id(row: dict) -> str:
    ms = int(datetime.fromisoformat(row["detected_at"]).timestamp() * 1000)  # as build_trades.iso_ms
    return f"{row['family']}-{row['symbol']}-{row['timeframe']}-{ms}-{row['direction']}"


def nested_detail(window, row: dict, tick) -> dict:
    """The detector's view of one stored Nested signal; ``window`` = the 256 candles it read."""
    direction = TradeDirection(row["direction"])
    long = direction is TradeDirection.LONG
    spec = NestedContinuationSpec(symbol=row["symbol"], trigger_timeframe=TF[row["timeframe"]],
                                  direction=direction, parameters=NestedParameters(**NESTED_PARAMS))
    events = detect_nested(window, spec, evaluated_at=window[-1].interval_end)
    last = events[-1] if events else None
    if (last is None or last.state is not BrainSetupState.CONFIRMED
            or last.confirmed_index != len(window) - 1 or last.stop is None or not last.targets):
        raise DetailError(f"no confirmed Nested signal at {row['detected_at']} ({row['symbol']})")
    stop, target = str(_round(last.stop, tick, up=not long)), str(_round(last.targets[0], tick, up=not long))
    if (stop, target, last.stage) != (row["stop"], row["target"], row["stage"]):
        raise DetailError(f"Nested signal at {row['detected_at']} differs from the stored row")
    impulse, anchor = window[last.impulse_index], window[last.anchor_index]
    return {"break_level": str(impulse.high if long else impulse.low),
            "confirm_close": str(window[-1].close),
            "anchor": str(anchor.low if long else anchor.high),
            "measured_move": str(last.targets[0])}


def nested(symbol: str, tf: str, csv_dir: str, rows: list[dict]) -> dict:
    bars = load_bars(csv_dir, symbol, TF[tf])
    at = {b.interval_end: i for i, b in enumerate(bars)}
    out, tick = {}, TICK[symbol]
    for row in rows:
        if row.get("stage") not in NESTED_STAGES:
            continue
        t = at[datetime.fromisoformat(row["detected_at"])]
        out[signal_id(row)] = nested_detail(bars[t - WINDOW + 1: t + 1], row, tick)
    return out


def dline(symbol: str, tf: str, csv_dir: str, chunks: dict) -> dict:
    """``chunks`` = {(from, to): rows}: the scans signals.py ran, repeated with the same candles."""
    all_bars = load_bars(csv_dir, symbol, TF[tf])
    all_htf = load_bars(csv_dir, symbol, htf_timeframe_for(TF[tf]))
    out = {}
    for (first, last), rows in sorted(chunks.items()):
        lo, hi = day(first), day(last)
        warm = lo - timedelta(days=45)
        bars = tuple(b for b in all_bars if warm <= b.interval_start < hi)
        htf = tuple(b for b in all_htf if warm <= b.interval_start < hi)
        found = {}
        for direction in (TradeDirection.LONG, TradeDirection.SHORT):
            if not bars:
                continue
            spec = DlineLiveSpec(symbol=symbol, trigger_timeframe=TF[tf], direction=direction)
            scan = detect_dline_live(bars, htf, spec, evaluated_at=bars[-1].interval_end,
                                     tick_size=TICK[symbol])
            for sig in scan.signals:
                found[(direction.value, sig.detected_at.isoformat())] = sig
        for row in rows:
            sig = found.get((row["direction"], row["detected_at"]))
            if sig is None or str(sig.stop) != row["stop"] or [
                    [str(t.price), str(t.fraction)] for t in sig.targets] != row["targets"]:
                raise DetailError(f"D-line signal at {row['detected_at']} differs from the stored row")
            out[signal_id(row)] = {"break_level": str(sig.breakout_level),
                                   "confirm_close": str(sig.entry),
                                   "structure_extreme": str(sig.structure_extreme),
                                   "attempt": sig.attempt}
    return out


def main() -> None:
    data, out_root, symbol, family, tf = sys.argv[1:6]
    csv_dir = os.path.join(data, "klines")
    chunks: dict = {}
    for path in sorted(glob.glob(os.path.join(data, "signals", f"{family}_{symbol}_{tf}_*.json"))):
        first, last = os.path.basename(path)[:-5].split("_")[-2:]
        with open(path) as handle:
            chunks[(first, last)] = json.load(handle)
    if family == "nested":
        detail = nested(symbol, tf, csv_dir, [r for rows in chunks.values() for r in rows])
    else:
        detail = dline(symbol, tf, csv_dir, chunks)
    out_dir = os.path.join(out_root, "signal_detail")
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, f"{family}_{symbol}_{tf}.json"), "w") as handle:
        json.dump(detail, handle, sort_keys=True)
    print(f"done {family} {symbol} {tf}: {len(detail)} signals checked against the detector", flush=True)


if __name__ == "__main__":
    main()
