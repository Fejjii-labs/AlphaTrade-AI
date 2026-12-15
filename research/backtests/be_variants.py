"""Break-even check, step 2: replay every signal under the stop variants V0..V3.

Plan: docs/strategies/breakeven_check_2026-12-02.md. Reads the signals written by
``be_signals.py`` and 1-minute klines; places nothing. Needs only numpy (no backend import).

Variants (only the stop after entry differs; entries, ladders, fees and the runner trail do not):
  V0  stop stays at the original level (live today)
  V1  after TP1 fills: stop to entry + round-trip fees
  V2  after TP1 fills: stop to -0.5R
  V3  once price trades at +1.0R: stop to entry + round-trip fees (TP1 filled or not)
A stop never loosens. A move applies from the minute after its trigger; inside a minute the stop
is checked before targets. Slippage (bps) is charged on the market entry and on every stop fill.

The trade set of a cell is built once (V0, 3 bps, one position per coin) and every variant and
slippage level is replayed on exactly that set.

Usage:
  python -I be_variants.py <root> <out.json> <cell,...> [symbols,...]
  python -I be_variants.py --selftest <root> <SYMBOL>      # V0 / V1 must equal bt3y_common.simulate
<root> holds klines/ klines1m/ funding/ sig/ cache/.  Cells: see CELLS.
"""

from __future__ import annotations

import glob
import json
import os
import sys
from bisect import bisect_left, bisect_right

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np  # noqa: E402
from bt3y_common import (  # noqa: E402
    HTF, MIN, TAKER, TF_MIN, TICK, Minutes, context, ema, live_checks, load_funding, load_np,
    pivot_levels, simulate as simulate_v0_ref,
)
from bt3y_simulate import ladder_for, ms_of  # noqa: E402

VARIANTS = ["V0", "V1", "V2", "V3"]
SLIPS = [3.0, 0.0, 5.0]  # the first is the primary case and builds the trade set
ALL = ["BTCUSDT", "ETHUSDT", "ZECUSDT"]
# cell -> (family, timeframe, coins, 4h-trend filter, gating)
CELLS = {
    "nested_1h": ("nested", "1h", ALL, False, True),
    "nested_30m": ("nested", "30m", ALL, False, True),
    "nested_15m_trend": ("nested", "15m", ["ETHUSDT", "ZECUSDT"], True, True),
    "dline_1h": ("dline", "1h", ALL, False, True),
    # supplementary, not gating
    "nested_15m_all": ("nested", "15m", ALL, False, False),
    "nested_1h_trend": ("nested", "1h", ALL, True, False),
    "nested_30m_trend": ("nested", "30m", ALL, True, False),
}
DLINE_MIN_STOP_PCT = 1.5
NESTED_TP1_R = 0.75


def simulate_v(M: Minutes, bars: dict, tf: str, sign: int, entry_ms: int, entry: float,
               stop: float, ladder, variant: str, *, trail: int = 5, slip_bps: float = 0.0,
               funding=None):
    """One trade on 1-minute bars under ``variant``. Same model as ``bt3y_common.simulate``
    (market entry), plus V2 and V3. Returns dict(net_r, gross_r, fund_r, exit_ms, hits, reason)."""
    risk = (entry - stop) * sign
    if risk <= 0:
        return None
    slip = slip_bps / 10_000
    entry_fill = entry * (1 + sign * slip)
    targets = list(ladder)
    remaining, pnl, fees = 1.0, 0.0, entry_fill * TAKER
    fills = []
    cur = M.index(entry_ms)
    S, source, hits = stop, "orig", 0
    be_level = entry_fill * (1 + sign * 2 * TAKER)
    half_level = entry - sign * 0.5 * risk
    trig = entry + sign * risk if variant == "V3" else None  # pending +1R trigger
    tf_ms = TF_MIN[tf] * MIN
    lo_arr, hi_arr, o_arr = M.l, M.h, M.o

    def tighten(level, why):
        nonlocal S, source
        if (level - S) * sign > 0:
            S, source = level, why

    def close(fraction, price, j, is_stop):
        nonlocal remaining, pnl, fees
        raw = price
        if is_stop:
            price *= 1 - sign * slip
        pnl += fraction * (price - entry_fill) * sign
        fees += fraction * price * TAKER
        remaining -= fraction
        fills.append((M.t0 + (j + 1) * MIN, fraction, raw, is_stop))

    def touch(a, b, with_target):
        step = 240
        while a < b:
            e = min(b, a + step)
            m = (lo_arr[a:e] <= S) if sign > 0 else (hi_arr[a:e] >= S)
            if with_target:
                T = targets[0][0]
                m = m | ((hi_arr[a:e] >= T) if sign > 0 else (lo_arr[a:e] <= T))
                if trig is not None:
                    m = m | ((hi_arr[a:e] >= trig) if sign > 0 else (lo_arr[a:e] <= trig))
            k = int(m.argmax())
            if m[k]:
                return a + k
            a, step = e, min(step * 2, 40_000)
        return None

    def stopped(j):
        return (lo_arr[j] <= S) if sign > 0 else (hi_arr[j] >= S)

    def stop_price(j):
        return min(o_arr[j], S) if sign > 0 else max(o_arr[j], S)

    reason = None
    while remaining > 1e-9 and targets:
        j = touch(cur, M.n, True)
        if j is None:
            break
        if stopped(j):
            close(remaining, stop_price(j), j, True)
            reason = {"orig": "stop_orig", "move": "stop_moved", "trail": "stop_trail"}[source]
            break
        fav = hi_arr[j] if sign > 0 else lo_arr[j]
        first_fill = hits == 0
        while targets and (fav - targets[0][0]) * sign >= 0:
            price, fraction = targets.pop(0)
            close(min(fraction, remaining), price, j, False)
            hits += 1
        if hits and first_fill:  # TP1 just filled
            if variant == "V1":
                tighten(be_level, "move")
            elif variant == "V2":
                tighten(half_level, "move")
        if trig is not None and (fav - trig) * sign >= 0:
            tighten(be_level, "move")
            trig = None
        cur = j + 1
    if remaining > 1e-9 and not targets:
        bt, bh, bl = bars["t"], bars["h"], bars["l"]
        k = bisect_right(bt, M.t0 + cur * MIN) - 1
        while remaining > 1e-9:
            if k >= trail:
                cand = bl[k - trail:k].min() if sign > 0 else bh[k - trail:k].max()
                if (cand - S) * sign > 0:
                    S, source = float(cand), "trail"
            end = min(M.n, M.index(int(bt[k]) + tf_ms)) if k < len(bt) else M.n
            j = touch(cur, end, False)
            if j is not None:
                close(remaining, stop_price(j), j, True)
                reason = {"orig": "stop_orig", "move": "stop_moved", "trail": "runner_trail"}[source]
                break
            cur, k = end, k + 1
            if cur >= M.n:
                break
    if remaining > 1e-9:
        close(remaining, M.last_close, M.n - 1, False)
        reason = "open_at_end"
    exit_ms = fills[-1][0]
    fund = 0.0
    if funding is not None:
        keys, rates = funding
        open_fraction, fi = 1.0, 0
        for q in range(bisect_right(keys, entry_ms), bisect_right(keys, exit_ms)):
            while fi < len(fills) and fills[fi][0] <= keys[q]:
                open_fraction -= fills[fi][1]
                fi += 1
            fund -= sign * rates[q] * entry * max(open_fraction, 0.0)
    return {"net_r": (pnl - fees) / risk, "gross_r": pnl / risk, "fund_r": fund / risk,
            "exit_ms": int(exit_ms), "hits": hits, "reason": reason}


def load_signals(sig_dir: str, family: str, symbol: str, tf: str) -> list[dict]:
    rows = []
    for path in sorted(glob.glob(os.path.join(sig_dir, f"{family}_{symbol}_{tf}_*.json"))):
        rows += json.load(open(path))
    rows.sort(key=lambda r: (r["detected_at"], r["direction"]))
    return rows


def build_trade(family, tf, r, b, bars, tick, ctx_args):
    """Entry, stop and live ladder of one signal, or None when a live check refuses it."""
    sign = 1 if r["direction"] == "long" else -1
    sig_ms = ms_of(r["detected_at"])
    i = bisect_left(b["t"], sig_ms)
    if i >= len(b["t"]) or b["t"][i] != sig_ms:
        return None
    entry = float(b["o"][i])  # market at the next candle's open
    stop = float(r["stop"])
    if (entry - stop) * sign <= 0:
        return None
    risk = (entry - stop) * sign
    if family == "dline":
        live = [(float(p), float(f)) for p, f in r["targets"]]
        if len(live) < 2:
            return None
        if (live[1][0] - entry) * sign < 2 * risk:
            return None  # live: reward:risk to TP2 below 2 at the quote
        if risk / entry * 100 < DLINE_MIN_STOP_PCT:
            return None
        ladder = live
    else:
        struct = float(r["target"])
        htf = pivot_levels(bars[HTF[tf]], HTF[tf], sig_ms, sign)
        first = entry + sign * NESTED_TP1_R * risk
        ladder = ladder_for(sign, entry, stop, first, [struct, *htf], [], tick)
    if live_checks(sign, entry, stop, ladder) is not None:
        return None
    return {"sign": sign, "sig_ms": sig_ms, "entry": entry, "stop": stop, "ladder": ladder,
            "stop_pct": risk / entry * 100, **context(*ctx_args, sig_ms)}


def run_cell(root: str, cell: str, symbols: list[str]) -> list[dict]:
    family, tf, coins, trend_filter, _gating = CELLS[cell]
    trades = []
    for symbol in [s for s in coins if s in symbols]:
        cache = os.path.join(root, "cache")
        M = Minutes(os.path.join(root, "klines1m"), symbol, cache)
        bars = {x: load_np(os.path.join(root, "klines"), symbol, x, cache) for x in TF_MIN if x != "1m"}
        funding = load_funding(os.path.join(root, "funding"), symbol)
        ema4 = ema(bars["4h"]["c"], 50)
        ctx = (bars["1h"], bars["4h"], ema4)
        tick = TICK[symbol]
        busy_until = 0
        rows = load_signals(os.path.join(root, "sig"), family, symbol, tf)
        for r in rows:
            if family == "nested" and r.get("stage") in ("N1",):
                continue  # live trades N2 and later
            if ms_of(r["detected_at"]) < busy_until:
                continue  # one position per coin (V0 exit time)
            t = build_trade(family, tf, r, bars[tf], bars, tick, ctx)
            if t is None:
                continue
            if trend_filter and t["trend"] != t["sign"]:
                continue
            res = {}
            for slip in SLIPS:
                for v in VARIANTS:
                    res[f"{v}|{slip:g}"] = simulate_v(
                        M, bars[tf], tf, t["sign"], t["sig_ms"], t["entry"], t["stop"], t["ladder"],
                        v, slip_bps=slip, funding=funding)
            base = res["V0|3"]
            if base is None:
                continue
            busy_until = base["exit_ms"]
            trades.append({
                "cell": cell, "symbol": symbol, "tf": tf, "dir": r["direction"],
                "stage": r.get("stage"), "entry_ms": t["sig_ms"], "stop_pct": t["stop_pct"],
                "ret30": t["ret30"], "trend": t["trend"],
                "res": {k: {x: v[x] for x in ("net_r", "fund_r", "exit_ms", "hits", "reason")}
                        for k, v in res.items() if v is not None},
            })
        print(f"{cell} {symbol}: {len(rows)} signals -> {sum(1 for x in trades if x['symbol'] == symbol)}"
              f" trades; missing 1m bars {M.missing}", flush=True)
    return trades


def selftest(root: str, symbol: str) -> None:
    """V0 / V1 must equal bt3y_common.simulate (be off / on) on real signals, at 0 and 3 bps."""
    cache = os.path.join(root, "cache")
    M = Minutes(os.path.join(root, "klines1m"), symbol, cache)
    bars = {x: load_np(os.path.join(root, "klines"), symbol, x, cache) for x in TF_MIN if x != "1m"}
    ctx = (bars["1h"], bars["4h"], ema(bars["4h"]["c"], 50))
    checked, worst = 0, 0.0
    for family, tf in (("nested", "1h"), ("dline", "1h")):
        for r in load_signals(os.path.join(root, "sig"), family, symbol, tf)[:60]:
            t = build_trade(family, tf, r, bars[tf], bars, TICK[symbol], ctx)
            if t is None:
                continue
            for slip in (0.0, 3.0):
                for variant, be in (("V0", False), ("V1", True)):
                    a = simulate_v(M, bars[tf], tf, t["sign"], t["sig_ms"], t["entry"], t["stop"],
                                   t["ladder"], variant, slip_bps=slip)
                    b = simulate_v0_ref(M, bars[tf], tf, t["sign"], t["sig_ms"], t["entry"], t["stop"],
                                        t["ladder"], be=be, trail=5, slip_bps=slip)
                    worst = max(worst, abs(a["net_r"] - b["net_r"]), abs(a["exit_ms"] - b["exit_ms"]))
                    checked += 1
    print(f"selftest {symbol}: {checked} comparisons, worst |difference| = {worst:.3e}")
    assert worst < 1e-9, "V0/V1 do not reproduce bt3y_common.simulate"


def main() -> None:
    if sys.argv[1] == "--selftest":
        selftest(sys.argv[2], sys.argv[3])
        return
    root, out, cells = sys.argv[1:4]
    symbols = sys.argv[4].split(",") if len(sys.argv) > 4 else ALL
    trades = []
    for cell in cells.split(","):
        trades += run_cell(root, cell, symbols)
    with open(out, "w") as handle:
        json.dump({"slips": SLIPS, "variants": VARIANTS, "trades": trades}, handle)
    print(f"done: {len(trades)} trades -> {out}", flush=True)


if __name__ == "__main__":
    main()
