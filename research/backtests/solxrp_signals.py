"""SOL/XRP backtest, step 1: raw signals from the bot's own detectors (research only).

Wraps the existing study scripts without editing them: adds the SOLUSDT/XRPUSDT tick sizes (and,
since 8 Dec, the tick sizes of the candidate coins BNB, DOGE, LINK, AVAX, ADA, SUI and the
second batch LTC, DOT, NEAR, APT, ARB, OP, INJ, BCH) to the
studies' tick table, then runs them. Run with the backend virtualenv, PYTHONPATH=src.

    python solxrp_signals.py nested <klines> <klines1m> <out.json> SYMBOL 15m,30m,1h
    SFP_MIN_SWEEP=0.003 python solxrp_signals.py sfp <klines> <klines1m> <out.json> SYMBOL 1h
    python solxrp_signals.py dline <klines_chunk> <out.json> SYMBOL 1h   (D-line, signals only)
"""

from __future__ import annotations

import json
import os
import runpy
import sys
from datetime import datetime
from decimal import Decimal

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import dline_retest_study as drs  # noqa: E402

drs.TICK.update({"SOLUSDT": Decimal("0.01"), "XRPUSDT": Decimal("0.0001")})
# Binance USD-M price ticks of the 8 Dec candidate coins (new_coins_backtest_2026-12-08.md).
drs.TICK.update({"BNBUSDT": Decimal("0.01"), "DOGEUSDT": Decimal("0.00001"),
                 "LINKUSDT": Decimal("0.001"), "AVAXUSDT": Decimal("0.001"),
                 "ADAUSDT": Decimal("0.0001"), "SUIUSDT": Decimal("0.0001")})
# Second batch (coins_batch2_2026-12-08.md); current Binance ticks (DOT and APT were coarser
# before mid-2026 / Sep 2024, the finer current tick is used for the whole window).
drs.TICK.update({"LTCUSDT": Decimal("0.01"), "DOTUSDT": Decimal("0.0001"),
                 "NEARUSDT": Decimal("0.001"), "APTUSDT": Decimal("0.0001"),
                 "ARBUSDT": Decimal("0.0001"), "OPUSDT": Decimal("0.0001"),
                 "INJUSDT": Decimal("0.001"), "BCHUSDT": Decimal("0.01")})


def dline(csv_dir: str, out: str, symbol: str, tfs: str) -> None:
    from app.schemas.common import Timeframe, TradeDirection
    from app.strategy_brain.dline.live import (
        DlineLiveParameters,
        DlineLiveSpec,
        detect_dline_live,
        htf_timeframe_for,
        simulate_split_entry,
    )

    tf_enum = {"15m": Timeframe.M15, "30m": Timeframe.M30, "1h": Timeframe.H1}
    retest_only = DlineLiveParameters().model_copy(update={"entry_mode": "retest"})
    rows = []
    for tf in tfs.split(","):
        timeframe = tf_enum[tf]
        bars = drs.load_bars(csv_dir, symbol, timeframe)
        htf = drs.load_bars(csv_dir, symbol, htf_timeframe_for(timeframe))
        for direction in (TradeDirection.LONG, TradeDirection.SHORT):
            spec = DlineLiveSpec(symbol=symbol, trigger_timeframe=timeframe, direction=direction)
            t0 = datetime.now()
            scan = detect_dline_live(bars, htf, spec, evaluated_at=bars[-1].interval_end,
                                     tick_size=drs.TICK[symbol])
            print(f"{symbol} {tf} {direction.value}: {len(scan.signals)} signals, "
                  f"{(datetime.now() - t0).seconds}s", flush=True)
            for sig in scan.signals:
                i = sig.trigger_index
                if i + 1 >= len(bars):
                    continue
                (leg,) = simulate_split_entry(sig, bars, retest_only)
                rows.append({
                    "symbol": symbol, "timeframe": tf, "direction": direction.value,
                    "detected_at": sig.detected_at.isoformat(), "attempt": sig.attempt,
                    "touches": sig.touch_count, "planned_rr": float(sig.reward_risk),
                    "stop": str(sig.stop), "breakout_close": str(bars[i].close),
                    "targets": [[str(t.price), str(t.fraction)] for t in sig.targets],
                    "retest_status": leg.status,
                    "retest_price": str(leg.price) if leg.price is not None else None,
                })
    with open(out, "w") as handle:
        json.dump(rows, handle)
    print(f"done dline {symbol}: {len(rows)} rows", flush=True)


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "dline":
        dline(*sys.argv[2:6])
    else:  # nested / sfp: the existing study, unchanged
        csv_dir, csv_1m, out, symbol, tfs = sys.argv[2:7]
        sys.argv = ["sfp_nested_study.py", csv_dir, csv_1m, out, symbol, mode, tfs]
        runpy.run_path(os.path.join(HERE, "sfp_nested_study.py"), run_name="__main__")
