"""Nested fresh check (2020-2023), step 2: replay Nested signals with two exit ladders x three
slippage levels, one coin per run. Reads out/sn_nested_<SYMBOL>*.json written by
sfp_nested_study.py (the bot's own detector) and reuses bt3y_common.simulate.

Fixed before the run (docs/strategies/nested_fresh_check_2026-12-02.md):
- primary exits  B|0.75|0|5|first : market entry, TP1 0.75R, break-even off, 5-candle trail,
  TP2/TP3 at the first level (measured move or 4x higher-timeframe swing);
- sensitivity    B|0.75|1|5|struct: break-even on, measured-move targets (descriptive only);
- slippage 0 / 3 / 5 bps per side on market entry and stop fills;
- the 4h-trend filter is applied later (analysis), the trend is stored per signal.

Usage: python -I nfc_simulate.py <data_root> <SYMBOL>
<data_root> holds klines/ klines1m/ funding/ out/ ; result: out/nfc_<SYMBOL>.npz + .json
"""

from __future__ import annotations

import glob
import json
import os
import sys
import time
from bisect import bisect_left
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np  # noqa: E402
from bt3y_common import (  # noqa: E402
    HTF, TF_MIN, TICK, Minutes, context, ema, live_checks, load_funding, load_np,
    pivot_levels, simulate,
)
from bt3y_simulate import ladder_for  # noqa: E402

EXITS = {"B|0.75|0|5|first": (0, "first"), "B|0.75|1|5|struct": (1, "struct")}
SLIPS = (0.0, 3.0, 5.0)
STAGE_OK = {"N2", "N3", "N4_PLUS"}  # live: N2 and later
END_MS = int(datetime.fromisoformat("2023-11-01T00:00:00+00:00").timestamp() * 1000)


def ms_of(iso: str) -> int:
    return int(datetime.fromisoformat(iso).timestamp() * 1000)


def main() -> None:
    root, symbol = sys.argv[1], sys.argv[2]
    cache = os.path.join(root, "cache")
    M = Minutes(os.path.join(root, "klines1m"), symbol, cache)
    bars = {tf: load_np(os.path.join(root, "klines"), symbol, tf, cache) for tf in TF_MIN if tf != "1m"}
    funding = load_funding(os.path.join(root, "funding"), symbol)
    ema4 = ema(bars["4h"]["c"], 50)
    tick = TICK[symbol]
    rows = []
    for path in glob.glob(os.path.join(root, "out", f"sn_nested_{symbol}*.json")):
        rows += [r for r in json.load(open(path)) if r.get("trade") and r.get("stage") in STAGE_OK]
    rows = [r for r in rows if ms_of(r["entry_at"]) < END_MS]  # no entry after 2023-10-31
    rows.sort(key=lambda r: (r["detected_at"], r["timeframe"], r["direction"]))
    keys = [f"{k}|slip{int(s)}" for k in EXITS for s in SLIPS]
    shape = (len(rows), len(keys))
    net, fund = np.full(shape, np.nan), np.full(shape, np.nan)
    exit_ms, entry_ms = np.zeros(shape, dtype=np.int64), np.zeros(shape, dtype=np.int64)
    meta, t0 = [], time.time()
    for n, r in enumerate(rows):
        tf, sign = r["timeframe"], 1 if r["direction"] == "long" else -1
        b = bars[tf]
        sig_ms = ms_of(r["detected_at"])
        meta.append({"tf": tf, "sign": sign, "sig_ms": sig_ms, "stage": r.get("stage"),
                     **context(bars["1h"], bars["4h"], ema4, sig_ms)})
        i = bisect_left(b["t"], sig_ms)
        if i >= len(b["t"]) or b["t"][i] != sig_ms:
            continue
        market = float(b["o"][i])
        htf = pivot_levels(bars[HTF[tf]], HTF[tf], sig_ms, sign)
        risk0 = r["stop_pct"] / 100 * market
        stop = round((market - sign * risk0) / tick) * tick
        struct = round((market + sign * r["planned_rr"] * risk0) / tick) * tick
        risk = (market - stop) * sign
        if risk <= 0:
            continue
        for ek, (be, place) in EXITS.items():
            primary, extra = {"struct": ([struct], htf), "first": ([struct, *htf], [])}[place]
            ladder = ladder_for(sign, market, stop, market + sign * 0.75 * risk, primary, extra, tick)
            if live_checks(sign, market, stop, ladder) is not None:
                continue
            for s in SLIPS:
                k = keys.index(f"{ek}|slip{int(s)}")
                res = simulate(M, b, tf, sign, sig_ms, market, stop, ladder, be=bool(be), trail=5,
                               funding=funding, slip_bps=s)
                if res is None:
                    continue
                net[n, k], fund[n, k] = res["net_r"], res["fund_r"]
                exit_ms[n, k], entry_ms[n, k] = res["exit_ms"], sig_ms
        if n % 1000 == 0:
            print(f"{symbol}: {n}/{len(rows)} {time.time() - t0:.0f}s", flush=True)
    out = os.path.join(root, "out", f"nfc_{symbol}")
    np.savez_compressed(out, net=net, fund=fund, exit_ms=exit_ms, entry_ms=entry_ms)
    json.dump({"keys": keys, "meta": meta}, open(out + ".json", "w"))
    print(f"done {symbol}: {len(rows)} signals, {time.time() - t0:.0f}s, "
          f"missing 1m bars {M.missing}", flush=True)


if __name__ == "__main__":
    main()
