"""Take-profit level check, step 2: replay every signal under V0, L1..L4 (and S1) on one trade set.

Plan: docs/strategies/tp_levels_check_2026-12-03.md (section 1.4 defines every rule). Reads the
signals written by ``tpl_signals.py`` and the klines; places nothing. Needs numpy only.

Variants (entries, stops, fees, runner trail identical; only the targets, or the stop for S1, differ):
  V0  live today (Nested: 0.75R TP1, TP2 = first of measured move / higher-chart swing; D-line: detector ladder)
  L1  TP1 at the nearest opposing swing level of the trade's own timeframe, if 0.4R..1.5R, else V0
  L2  TP1 at the nearest opposing swing level of the 1h and 4h charts, if 0.4R..1.5R, else V0
  L3  V0 TP1; TP2 at the nearest opposing 4h swing level beyond TP1, else V0
  L4  L2 + L3
  S1  V0 targets, stop to break-even (entry + round-trip fees) after TP1
All levels come from candles closed at the entry time (``bt3y_common.pivot_levels``, width 2,
120 bars). The trade set of a cell is built once from V0 at 3 bps (one position per coin).

Usage:  python -I tpl_variants.py <root> <out.json> <cell> <SYMBOL>
        python -I tpl_variants.py --selftest <root> <SYMBOL>
<root> holds klines/ klines1m/ funding/ sig/ cache/.
"""

from __future__ import annotations

import glob
import json
import os
import sys
from bisect import bisect_left

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np  # noqa: E402
from bt3y_common import (  # noqa: E402
    HTF, MIN, TF_MIN, TICK, Minutes, context, ema, live_checks, load_funding, load_np,
    pivot_levels, simulate,
)
from bt3y_simulate import ladder_for, ms_of  # noqa: E402

VARIANTS = ["V0", "L1", "L2", "L3", "L4", "S1"]
SLIPS = [3.0, 0.0, 5.0]  # the first builds the trade set
BAND = (0.4, 1.5)
NESTED_TP1_R = 0.75
DLINE_MIN_STOP_PCT = 1.5
START_MS = ms_of("2020-01-01T00:00:00+00:00")
END_MS = ms_of("2026-12-01T00:00:00+00:00")
# cell -> (family, timeframe, trend filter)
CELLS = {
    "nested_1h": ("nested", "1h", False),
    "nested_30m": ("nested", "30m", False),
    "nested_15m_trend": ("nested", "15m", True),
    "dline_1h": ("dline", "1h", False),
}


def _toward_entry(price: float, sign: int, tick: float) -> float:
    """Round a level to the tick toward the entry (floor for a long, ceil for a short)."""
    n = price / tick
    return (np.floor(n + 1e-9) if sign > 0 else np.ceil(n - 1e-9)) * tick


def opposing(levels: list[float], entry: float, sign: int, tick: float) -> list[float]:
    """Swing levels strictly beyond the entry (above for a long, below for a short), nearest first."""
    return sorted({float(p) for p in levels if (p - entry) * sign > tick}, key=lambda p: p * sign)


def pick_tp1(levels: list[float], entry: float, risk: float, sign: int, tick: float):
    """Nearest opposing level; used only when 0.4R <= distance <= 1.5R. Returns (price, R) or None."""
    opp = opposing(levels, entry, sign, tick)
    if not opp:
        return None
    r = (opp[0] - entry) * sign / risk
    if BAND[0] <= r <= BAND[1]:
        return _toward_entry(opp[0], sign, tick), r
    return None


def nested_ladder(sign, entry, risk, tp1, pool, tick, tp2_pref=None):
    """TP1 15%; TP2 50% = ``tp2_pref`` or the first pool level beyond TP1 (else TP1 + 1R);
    TP3 20% = the next pool level beyond TP2 (merged into TP2 at 70% when none)."""
    beyond = lambda ref: sorted(  # noqa: E731
        {round(p / tick) * tick for p in pool if (p - ref) * sign > tick}, key=lambda p: p * sign)
    first = beyond(tp1)
    tp2 = tp2_pref if tp2_pref is not None else (first[0] if first else tp1 + sign * risk)
    rest = beyond(tp2)
    if rest:
        return [(tp1, 0.15), (tp2, 0.50), (rest[0], 0.20)]
    return [(tp1, 0.15), (tp2, 0.70)]


def dline_ladder(sign, legs, tp1=None, tp2=None, tick=0.01):
    """Detector ladder with TP1 and/or TP2 replaced. A level at or beyond the next leg is not used;
    a later leg that is no longer beyond the new TP2 is merged into it."""
    legs = [list(x) for x in legs]
    if tp1 is not None and (legs[1][0] - tp1) * sign > tick:
        legs[0][0] = tp1
    if tp2 is not None and (tp2 - legs[0][0]) * sign > tick:
        legs[1][0] = tp2
        out = legs[:2]
        for p, f in legs[2:]:
            if (p - out[-1][0]) * sign > tick:
                out.append([p, f])
            else:
                out[-1][1] += f
        legs = out
    return [(p, f) for p, f in legs]


def build_trade(family, tf, r, bars, tick, ctx_args):
    """Entry, stop, V0 ladder and the pieces the variants need, or None when a live check refuses V0."""
    b = bars[tf]
    sign = 1 if r["direction"] == "long" else -1
    sig_ms = ms_of(r["detected_at"])
    i = bisect_left(b["t"], sig_ms)
    if i >= len(b["t"]) or b["t"][i] != sig_ms:
        return None
    entry = float(b["o"][i])
    stop = float(r["stop"])
    risk = (entry - stop) * sign
    if risk <= 0:
        return None
    htf = pivot_levels(bars[HTF[tf]], HTF[tf], sig_ms, sign)
    if family == "dline":
        legs = [(float(p), float(f)) for p, f in r["targets"]]
        if len(legs) < 2 or (legs[1][0] - entry) * sign < 2 * risk or risk / entry * 100 < DLINE_MIN_STOP_PCT:
            return None
        v0 = legs
        pool = None
    else:
        struct = float(r["target"])
        pool = [struct, *htf]
        v0 = ladder_for(sign, entry, stop, entry + sign * NESTED_TP1_R * risk, pool, [], tick)
        legs = None
    if live_checks(sign, entry, stop, v0) is not None:
        return None
    return {"sign": sign, "sig_ms": sig_ms, "entry": entry, "stop": stop, "risk": risk, "v0": v0,
            "pool": pool, "legs": legs, "own": pivot_levels(b, tf, sig_ms, sign),
            "h1": pivot_levels(bars["1h"], "1h", sig_ms, sign),
            "h4": pivot_levels(bars["4h"], "4h", sig_ms, sign),
            "stop_pct": risk / entry * 100, **context(*ctx_args, sig_ms)}


def variant_ladders(family: str, t: dict, tick: float) -> dict:
    """Ladder per variant (V0 itself when a rule does not apply) and whether TP1 / TP2 changed."""
    sign, entry, risk, v0 = t["sign"], t["entry"], t["risk"], t["v0"]
    own = pick_tp1(t["own"], entry, risk, sign, tick)
    pooled = pick_tp1(t["h1"] + t["h4"], entry, risk, sign, tick)
    opp4 = opposing(t["h4"], entry, sign, tick)

    def make(tp1_pick, use_l3):
        tp1 = tp1_pick[0] if tp1_pick else v0[0][0]
        tp2 = None
        if use_l3:
            ref = tp1
            beyond = [p for p in opp4 if (p - ref) * sign > tick]
            tp2 = round(beyond[0] / tick) * tick if beyond else None
        if family == "dline":
            return dline_ladder(sign, t["legs"], tp1 if tp1_pick else None, tp2, tick)
        return nested_ladder(sign, entry, risk, tp1, t["pool"], tick, tp2)

    ladders = {"V0": list(v0), "S1": list(v0)}
    ladders["L1"] = make(own, False)
    ladders["L2"] = make(pooled, False)
    ladders["L3"] = make(None, True)
    ladders["L4"] = make(pooled, True)
    return ladders


def mfe(M: Minutes, sign: int, entry_ms: int, entry: float, risk: float, stop: float, end_idx: int | None):
    """Best favourable excursion in R from the entry minute to ``end_idx`` (exclusive), or, when
    ``end_idx`` is None, to the first minute that touches ``stop`` (stop checked first in a minute)."""
    a = M.index(entry_ms)
    if end_idx is None:
        b, step = a, 240
        end_idx = M.n
        while b < M.n:
            e = min(M.n, b + step)
            m = (M.l[b:e] <= stop) if sign > 0 else (M.h[b:e] >= stop)
            k = int(m.argmax())
            if m[k]:
                end_idx = b + k
                break
            b, step = e, min(step * 2, 40_000)
    if end_idx <= a:
        return 0.0
    if sign > 0:
        best = np.nanmax(M.h[a:end_idx]) - entry
    else:
        best = entry - np.nanmin(M.l[a:end_idx])
    return float(max(best, 0.0) / risk)


def run_cell(root: str, cell: str, symbol: str) -> list[dict]:
    family, tf, trend_filter = CELLS[cell]
    cache = os.path.join(root, "cache")
    M = Minutes(os.path.join(root, "klines1m"), symbol, cache)
    bars = {x: load_np(os.path.join(root, "klines"), symbol, x, cache) for x in TF_MIN if x != "1m"}
    funding = load_funding(os.path.join(root, "funding"), symbol)
    ctx = (bars["1h"], bars["4h"], ema(bars["4h"]["c"], 50))
    tick = TICK[symbol]
    rows = []
    for path in sorted(glob.glob(os.path.join(root, "sig", f"{family}_{symbol}_{tf}_*.json"))):
        rows += json.load(open(path))
    rows.sort(key=lambda r: (r["detected_at"], r["direction"]))
    trades, busy_until = [], 0
    for r in rows:
        if family == "nested" and r.get("stage") == "N1":
            continue
        sig_ms = ms_of(r["detected_at"])
        if sig_ms < START_MS or sig_ms >= END_MS or sig_ms < busy_until:
            continue
        t = build_trade(family, tf, r, bars, tick, ctx)
        if t is None or (trend_filter and t["trend"] != t["sign"]):
            continue
        ladders = variant_ladders(family, t, tick)
        fell_back = []
        for v in ("L1", "L2", "L3", "L4"):
            if live_checks(t["sign"], t["entry"], t["stop"], ladders[v]) is not None:
                ladders[v] = list(t["v0"])
                fell_back.append(v)
        res = {}
        for slip in SLIPS:
            for v in VARIANTS:
                x = simulate(M, bars[tf], tf, t["sign"], t["sig_ms"], t["entry"], t["stop"], ladders[v],
                             be=(v == "S1"), trail=5, funding=funding, slip_bps=slip)
                if x is not None:
                    res[f"{v}|{slip:g}"] = {k: x[k] for k in ("net_r", "fund_r", "exit_ms", "hits")}
                    if v == "V0" and slip == 3.0:
                        res["_fill"] = x["fills"][-1]
        base = res.get("V0|3")
        if base is None:
            continue
        busy_until = base["exit_ms"]
        fill = res.pop("_fill")
        end_idx = (base["exit_ms"] - M.t0) // MIN - (1 if fill[3] else 0)  # minutes before a stop exit
        sign, entry, risk = t["sign"], t["entry"], t["risk"]
        dist = {}
        for name, lv in (("own", t["own"]), ("h1", t["h1"]), ("h4", t["h4"])):
            opp = opposing(lv, entry, sign, tick)
            dist[name] = (opp[0] - entry) * sign / risk if opp else None
        trades.append({
            "cell": cell, "symbol": symbol, "tf": tf, "dir": r["direction"], "stage": r.get("stage"),
            "entry_ms": t["sig_ms"], "stop_pct": t["stop_pct"], "trend": t["trend"],
            "mfe_life": mfe(M, sign, t["sig_ms"], entry, risk, t["stop"], int(end_idx)),
            "mfe_stop": mfe(M, sign, t["sig_ms"], entry, risk, t["stop"], None),
            "dist_r": dist,
            "tp_r": {v: [(p - entry) * sign / risk for p, _ in ladders[v][:2]] for v in ("V0", "L1", "L2", "L3", "L4")},
            "fell_back": fell_back, "res": res,
        })
    print(f"{cell} {symbol}: {len(rows)} signals -> {len(trades)} trades; missing 1m bars {M.missing}", flush=True)
    return trades


def selftest(root: str, symbol: str) -> None:
    """V0 ladder must equal ``ladder_for`` (the 2 Dec V0), and L rules must reduce to V0 when no level applies."""
    cache = os.path.join(root, "cache")
    bars = {x: load_np(os.path.join(root, "klines"), symbol, x, cache) for x in TF_MIN if x != "1m"}
    ctx = (bars["1h"], bars["4h"], ema(bars["4h"]["c"], 50))
    tick = TICK[symbol]
    n = same = changed = 0
    for tf in ("1h", "30m", "15m"):
        rows = []
        for path in sorted(glob.glob(os.path.join(root, "sig", f"nested_{symbol}_{tf}_*.json")))[:3]:
            rows += json.load(open(path))
        for r in rows[:300]:
            t = build_trade("nested", tf, r, bars, tick, ctx)
            if t is None:
                continue
            lad = variant_ladders("nested", t, tick)
            ref = ladder_for(t["sign"], t["entry"], t["stop"], t["entry"] + t["sign"] * 0.75 * t["risk"],
                             t["pool"], [], tick)
            assert lad["V0"] == ref
            # rebuilt V0 through nested_ladder must also match
            assert nested_ladder(t["sign"], t["entry"], t["risk"], ref[0][0], t["pool"], tick) == ref
            for v in ("L1", "L2", "L3", "L4"):
                for p, _ in lad[v]:
                    assert (p - t["entry"]) * t["sign"] > 0, "target behind entry"
                prices = [p * t["sign"] for p, _ in lad[v]]
                assert prices == sorted(prices) and len(set(prices)) == len(prices), "ladder not increasing"
                assert abs(sum(f for _, f in lad[v]) - sum(f for _, f in ref)) < 1e-9
            n += 1
            same += lad["L1"] == ref
            changed += lad["L1"] != ref
    print(f"selftest {symbol}: {n} trades, V0 == ladder_for on all; L1 changed TP1 on {changed}, unchanged on {same}")


def main() -> None:
    if sys.argv[1] == "--selftest":
        selftest(sys.argv[2], sys.argv[3])
        return
    root, out, cell, symbol = sys.argv[1:5]
    trades = run_cell(root, cell, symbol)
    with open(out, "w") as handle:
        json.dump({"slips": SLIPS, "variants": VARIANTS, "trades": trades}, handle)
    print(f"done: {len(trades)} trades -> {out}", flush=True)


if __name__ == "__main__":
    main()
