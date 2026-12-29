"""Cost re-run (29 Dec 2026): D-line signals and docB-mode legs, one coin and timeframe per run.

Same detector, legs, simulator and stored fields as `dline_1m_study.py` with
`DLINE_SPEC=docb`. The only difference is speed: `detect_dline_live` grows roughly with the
square of the history, so it runs on chunks of `CHUNK` candles with `WARMUP` earlier candles
(the live bot scans 256 candles). Exits are always simulated on the full history, so a trade
opened near a chunk end is not cut short. Slippage is stored at 5 bps per side; it scales
linearly, so other levels are derived in `cost_rerun.py`.

Usage (from backend/, PYTHONPATH=src):
    python ../research/backtests/cost_rerun_dline.py <data_root> <SYMBOL> <15m|30m|1h>
"""

from __future__ import annotations

import json
import os
import sys
import time
from bisect import bisect_left, bisect_right

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from bt3y_common import load_funding  # noqa: E402
from dline_1m_study import Minutes, load_minutes, simulate  # noqa: E402
from dline_docb import docb_live_checks  # noqa: E402
from dline_retest_study import TICK, load_bars  # noqa: E402
from execution_costs import ExecutionCosts  # noqa: E402

from app.schemas.common import Timeframe, TradeDirection  # noqa: E402
from app.strategy_brain.dline.live import (  # noqa: E402
    DlineLiveParameters,
    DlineLiveSpec,
    detect_dline_live,
    htf_timeframe_for,
    simulate_split_entry,
)

TF = {"15m": Timeframe.M15, "30m": Timeframe.M30, "1h": Timeframe.H1}
CHUNK, WARMUP, HTF_WARMUP = 1500, 1000, 400


def chunks(n: int, size: int = CHUNK, warmup: int = WARMUP):
    """(scan_start, keep_start, end) windows covering [0, n) without overlap in kept candles."""
    return [(max(0, a - warmup), a, min(n, a + size)) for a in range(0, n, size)]


def main() -> None:
    root, symbol, tf = sys.argv[1:4]
    timeframe = TF[tf]
    costs = ExecutionCosts(slippage_bps=5.0)
    funding = load_funding(os.path.join(root, "funding"), symbol)
    if not funding[0]:
        raise SystemExit(f"no funding data for {symbol}")
    minutes = Minutes(*load_minutes(os.path.join(root, "klines1m"), symbol))
    bars = load_bars(os.path.join(root, "klines"), symbol, timeframe)
    htf = load_bars(os.path.join(root, "klines"), symbol, htf_timeframe_for(timeframe))
    htf_end = [b.interval_end for b in htf]
    retest_only = DlineLiveParameters().model_copy(update={"entry_mode": "retest"})
    kw = {"minutes": minutes, "fee_spec": "docb", "costs": costs, "funding": funding}
    rows, t0 = [], time.time()
    for direction in (TradeDirection.LONG, TradeDirection.SHORT):
        spec = DlineLiveSpec(symbol=symbol, trigger_timeframe=timeframe, direction=direction)
        for lo, keep, hi in chunks(len(bars)):
            part = bars[lo:hi]
            h0 = max(0, bisect_left(htf_end, part[0].interval_end) - HTF_WARMUP)
            h1 = bisect_right(htf_end, part[-1].interval_end)
            scan = detect_dline_live(part, htf[h0:h1], spec, evaluated_at=part[-1].interval_end,
                                     tick_size=TICK[symbol])
            for sig in scan.signals:
                i = lo + sig.trigger_index
                if i < keep or i + 1 >= len(bars):
                    continue
                sig = sig.model_copy(update={"trigger_index": i})
                entry = bars[i + 1].open
                (leg,) = simulate_split_entry(sig, bars, retest_only)
                row = {
                    "symbol": symbol, "timeframe": tf, "direction": direction.value,
                    "detected_at": sig.detected_at.isoformat(), "attempt": sig.attempt,
                    "touches": sig.touch_count, "planned_rr": float(sig.reward_risk),
                    "stop": str(sig.stop), "entry": str(entry),
                    "targets": [[str(t.price), str(t.fraction)] for t in sig.targets],
                    "breakout": simulate(bars, sig, entry, i + 1, retest=False, maker_entry=False, **kw),
                    "retest_status": leg.status,
                    "retest": (simulate(bars, sig, leg.price, leg.filled_index, retest=True,
                                        maker_entry=True, **kw) if leg.status == "filled" else None),
                    "docb": docb_live_checks(sig, entry),
                }
                if row["retest"] is not None:
                    row["retest"]["docb"] = docb_live_checks(sig, leg.price)
                rows.append(row)
    os.makedirs(os.path.join(root, "out"), exist_ok=True)
    with open(os.path.join(root, "out", f"out1m_{symbol}_{tf}.json"), "w") as handle:
        json.dump(rows, handle)
    print(f"done dline {symbol} {tf}: {len(rows)} rows, {time.time() - t0:.0f}s, "
          f"1m missing {minutes.missing}", flush=True)


if __name__ == "__main__":
    main()
