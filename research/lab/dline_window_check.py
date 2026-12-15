"""Report-only check for PREREG_trade_set_v2_2026-12-05.md: does the live scan window find the
same D-line signal as the lab's continuous scan? DEV set only.

``signals.py`` runs ``detect_dline_live`` over continuous history (45 days of warm-up); the live
bot runs it on the last 256 trigger candles and the last 120 candles of the next chart up
(``strategy_brain/dline/runtime.py``). For every D-line trade of the dev set this re-runs the
detector on that live window and counts whether the newest candle triggers a signal with the same
stop and the same targets. It prints counts only, changes nothing and writes nothing.

Usage (from backend/, so that ``app`` imports):
  PYTHONPATH=src .venv/bin/python ../research/lab/dline_window_check.py --data <dir>
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import UTC, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import store  # noqa: E402
from signals import TF, TICK, load_bars  # noqa: E402

from app.schemas.common import TradeDirection  # noqa: E402
from app.strategy_brain.dline.live import DlineLiveSpec, detect_dline_live, htf_timeframe_for  # noqa: E402

WINDOW, HTF_WINDOW = 256, 120


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", required=True)
    a = ap.parse_args()
    config, _ = store.load_config(os.path.join(HERE, "config.json"))
    trades, sha = store.load_trade_set(a.data, "dev", config)  # dev only
    csv_dir = os.path.join(a.data, "klines")
    bars: dict = {}
    counts = {"trades": 0, "same": 0, "other_levels": 0, "no_signal": 0, "no_window": 0}
    for t in trades:
        if t["family"] != "dline":
            continue
        counts["trades"] += 1
        key = (t["symbol"], t["tf"])
        if key not in bars:
            trig = load_bars(csv_dir, t["symbol"], TF[t["tf"]])
            high = load_bars(csv_dir, t["symbol"], htf_timeframe_for(TF[t["tf"]]))
            bars[key] = (trig, {b.interval_end: i for i, b in enumerate(trig)}, high)
        trig, index, high = bars[key]
        end = datetime.fromtimestamp(t["signal_ms"] / 1000, tz=UTC)
        i = index.get(end)
        if i is None or i < WINDOW - 1:
            counts["no_window"] += 1
            continue
        window = trig[i - WINDOW + 1 : i + 1]
        htf = [b for b in high if b.interval_end <= end][-HTF_WINDOW:]
        direction = TradeDirection.LONG if t["sign"] > 0 else TradeDirection.SHORT
        spec = DlineLiveSpec(symbol=t["symbol"], trigger_timeframe=TF[t["tf"]], direction=direction)
        scan = detect_dline_live(window, htf, spec, evaluated_at=end, tick_size=TICK[t["symbol"]])
        now = [s for s in scan.signals if s.trigger_index == len(window) - 1]
        if not now:
            counts["no_signal"] += 1
        elif any(float(s.stop) == t["stop"] and [[float(x.price), float(x.fraction)] for x in s.targets]
                 == t["ladder"] for s in now):
            counts["same"] += 1
        else:
            counts["other_levels"] += 1
    print(f"dev set {sha[:12]}: {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
