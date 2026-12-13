"""Full-window backtest, step 2: replay every signal with the live exits (research only).

The same replay as ``solxrp_simulate.py`` (``bt3y_simulate`` with one live scenario per family,
``bt3y_common.simulate`` unchanged), written as its own loop so that each signal is replayed:
- at 0 bps and at 3 bps slippage per side on the market entry and stop fills (BloFin taker
  0.06% per side on the entry and every exit in both; funding estimated from Binance rates and
  kept apart in ``fund``);
- mirrored at 3 bps: the same moment and the same entry, the opposite direction, the stop and
  every target reflected around the entry (same distances in R). It tells whether the direction
  the detector picked carried information. The mirror is replayed for the same signal whether or
  not its own geometry would pass the live checks.
It also records the excursions of ``trade_anatomy._anatomy`` (MFE, MAE, outcome) for the 3 bps
replay. Live exits, as in ``solxrp_simulate.py``:
- D-line ``B|live|0|5|live``: market entry, the detector's ladder, reward:risk to TP2 >= 2 at the
  quote, no break-even, 5-candle runner trail;
- Nested and SFP ``B|0.75|0|5|first``: TP1 0.75R, TP2/TP3 the first of the measured move and the
  higher-chart swings, no break-even, 5-candle trail.

Signals come from fw_chunks.py chunk files (kept only from the chunk that owns their time) or,
with ``--legacy``, from the 7/8 Dec file layout through ``bt3y_simulate.load_rows`` (used to check
this loop against the saved 7/8 Dec replays).

Usage: python -I fw_simulate.py <data> <SYMBOL> [--legacy]
Writes <data>/out/fw_sim_<SYMBOL>.json (one record per signal with a replay).
"""

from __future__ import annotations

import json
import os
import sys
import time
from bisect import bisect_left

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np  # noqa: E402

import solxrp_simulate  # noqa: E402,F401  (the tick sizes of every coin screened so far)
from bt3y_common import (  # noqa: E402
    HTF, Minutes, TICK, context, ema, live_checks, load_funding, load_np, pivot_levels, simulate,
)
from bt3y_simulate import ladder_for, load_rows, ms_of  # noqa: E402
from trade_anatomy import _anatomy  # noqa: E402

FAMILIES = ("dline", "nested", "sfp")
TFS = ("15m", "30m", "1h", "2h", "4h")


def chunk_rows(data: str, symbol: str, family: str) -> list[dict]:
    manifest = json.load(open(os.path.join(data, "fw_manifest.json")))
    rows = []
    for name, m in manifest.items():
        if m["symbol"] != symbol or m["mode"] != family:
            continue
        path = os.path.join(data, "out", name)
        if not os.path.exists(path):
            print(f"MISSING {name}", flush=True)
            continue
        for r in json.load(open(path)):
            if family != "dline" and not r.get("trade"):
                continue
            if m["own_from"] <= r["detected_at"][:10] < m["own_to"]:
                rows.append(r)
    rows.sort(key=lambda r: (r["detected_at"], r["timeframe"], r["direction"]))
    return rows


def mirror(entry: float, stop: float, ladder):
    return 2 * entry - stop, [(2 * entry - p, f) for p, f in ladder]


def main() -> None:
    data, symbol = sys.argv[1], sys.argv[2]
    legacy = "--legacy" in sys.argv
    cache = os.path.join(data, "cache")
    M = Minutes(os.path.join(data, "klines1m"), symbol, cache)
    bars = {tf: load_np(os.path.join(data, "klines"), symbol, tf, cache) for tf in TFS}
    funding = load_funding(os.path.join(data, "funding"), symbol)
    ema4 = ema(bars["4h"]["c"], 50)
    tick = TICK[symbol]
    out = []
    for family in FAMILIES:
        rows = load_rows(os.path.join(data, "out"), symbol, family) if legacy else chunk_rows(data, symbol, family)
        t0, kept = time.time(), 0
        for n, r in enumerate(rows):
            tf = r["timeframe"]
            b = bars[tf]
            sign = 1 if r["direction"] == "long" else -1
            sig_ms = ms_of(r["detected_at"])
            i = bisect_left(b["t"], sig_ms)
            if i >= len(b["t"]) or b["t"][i] != sig_ms:
                continue
            market = float(b["o"][i])
            htf = pivot_levels(bars[HTF[tf]], HTF[tf], sig_ms, sign)
            if family == "dline":
                stop = float(r["stop"])
                ladder = [(float(p), float(f)) for p, f in r["targets"]]
                if (ladder[1][0] - market) * sign < 2 * (market - stop) * sign:
                    continue
            else:
                risk = r["stop_pct"] / 100 * market
                stop = round((market - sign * risk) / tick) * tick
                struct = round((market + sign * r["planned_rr"] * risk) / tick) * tick
                risk = (market - stop) * sign
                if risk <= 0:
                    continue
                ladder = ladder_for(sign, market, stop, market + sign * 0.75 * risk, [struct, *htf], [], tick)
            risk = (market - stop) * sign
            if risk <= 0 or live_checks(sign, market, stop, ladder) is not None:
                continue
            rec = {"family": family, "tf": tf, "sign": sign, "sig_ms": sig_ms, "stage": r.get("stage"),
                   "stop_pct": risk / market * 100, "entry_ms": sig_ms,
                   **context(bars["1h"], bars["4h"], ema4, sig_ms)}
            ok = True
            trail = None if len(ladder) == 1 and ladder[0][1] == 1.0 else 5  # as bt3y_simulate
            for bps in (0, 3):
                res = simulate(M, b, tf, sign, sig_ms, market, stop, ladder, be=False, trail=trail,
                               funding=funding, slip_bps=bps)
                if res is None:
                    ok = False
                    break
                rec[f"net{bps}"], rec[f"gross{bps}"] = res["net_r"], res["gross_r"]
                rec[f"exit{bps}"], rec["fund"] = res["exit_ms"], res["fund_r"]
                if bps == 3:
                    a = _anatomy(M, sign, sig_ms, market, stop, ladder, res)
                    rec.update({k: a[k] for k in ("outcome", "hits", "ntar", "mfe", "mfe_min", "mae",
                                                  "mae_before_tp1", "hold_min")})
            if not ok:
                continue
            ms, ml = mirror(market, stop, ladder)
            res = simulate(M, b, tf, -sign, sig_ms, market, ms, ml, be=False, trail=trail,
                           funding=funding, slip_bps=3)
            if res is not None:
                rec["m_net3"], rec["m_gross3"], rec["m_fund"] = res["net_r"], res["gross_r"], res["fund_r"]
                rec["m_exit3"] = res["exit_ms"]
            out.append(rec)
            kept += 1
            if n % 2000 == 0:
                print(f"{family} {symbol}: {n}/{len(rows)} {time.time() - t0:.0f}s", flush=True)
        print(f"done {family} {symbol}: {len(rows)} signals, {kept} replayed, {time.time() - t0:.0f}s", flush=True)
    name = f"fw_sim_{symbol}{'_legacy' if legacy else ''}.json"
    json.dump(out, open(os.path.join(data, "out", name), "w"))
    print(f"wrote {name}: {len(out)} trades; missing 1m bars {M.missing}", flush=True)


if __name__ == "__main__":
    main()
