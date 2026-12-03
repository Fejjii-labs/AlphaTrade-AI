"""Replay one trade under one candidate, minute by minute. Deterministic; no network, no LLM.

Model (same as research/backtests/bt3y_common.simulate, extended with more stop rules):
- the trade enters at ``entry`` at ``entry_ms`` (a market entry at the next candle's open);
  slippage ``slip_bps`` hurts the market entry and stop fills (targets are limit fills);
- inside one 1-minute bar the stop is checked first, then the targets in order; a stop
  fills at the stop price, or at the minute's open when price gapped through it;
- a stop move takes effect from the NEXT minute (never inside the minute that triggered it);
- after the last target the runner (1 - sum(legs)) trails the lowest low (long) / highest
  high (short) of the last ``trail`` CLOSED trigger candles, never loosening;
- fees: taker on the entry and on every exit; funding: Binance funding rates on the open
  fraction (an estimate), when a funding folder exists;
- R = PnL / (|entry - stop| * size) with the initial stop; ``r`` = net of fees and funding.

No look-ahead: every filter and every level uses candles whose CLOSE time is <= the signal
time (``closed_idx``). The candle that contains the signal time is never read.
"""

from __future__ import annotations

import os
import sys
from bisect import bisect_right

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "backtests"))

import numpy as np  # noqa: E402
from bt3y_common import (  # noqa: E402
    MIN, TAKER, TF_MIN, TICK, Minutes, atr_series, ema, live_checks, load_funding, load_np,
    pivot_levels,
)

TRAIL = 5
VOL_WINDOW = 720  # closed 1h bars (30 days) for the volatility percentile


def minutes_from_arrays(t0: int, o, h, low, c) -> Minutes:
    """A ``Minutes`` grid built from arrays (tests and fixtures)."""
    m = Minutes.__new__(Minutes)
    m.t0 = int(t0)
    m.o, m.h, m.l, m.c = (np.asarray(a, dtype=float) for a in (o, h, low, c))
    m.n, m.missing, m.last_close = len(m.o), 0, float(m.c[-1])
    return m


class Market:
    """Candles of one coin: 1-minute grid, trigger/higher-timeframe bars, funding, indicators."""

    def __init__(self, M: Minutes, bars: dict, funding=None):
        self.M, self.bars, self.funding = M, bars, funding
        self.ema4 = ema(bars["4h"]["c"], 50)
        self.atr1h = atr_series(bars["1h"])

    @classmethod
    def load(cls, data: str, symbol: str):
        cache = os.path.join(data, "cache")
        M = Minutes(os.path.join(data, "klines1m"), symbol, cache)
        bars = {tf: load_np(os.path.join(data, "klines"), symbol, tf, cache)
                for tf in ("15m", "30m", "1h", "2h", "4h")}
        fdir = os.path.join(data, "funding")
        funding = load_funding(fdir, symbol) if os.path.isdir(fdir) else None
        return cls(M, bars, funding if funding and funding[0] else None)


def closed_idx(bars: dict, tf: str, ms: int) -> int:
    """Index of the last bar of ``tf`` whose close time is <= ms (-1 when none)."""
    return bisect_right(bars["t"], ms - TF_MIN[tf] * MIN) - 1


# ----------------------------------------------------------------------------- features


def trend_4h(mk: Market, ms: int) -> int:
    """+1 / -1: last closed 4h close above / below its EMA-50; 0 = unknown (< 51 candles)."""
    h4 = mk.bars["4h"]
    k = closed_idx(h4, "4h", ms)
    return 0 if k < 50 else (1 if h4["c"][k] > mk.ema4[k] else -1)


def vol_percentile(mk: Market, ms: int) -> float | None:
    """Percentile (0-100) of the last closed 1h ATR%(14) among the previous 720 closed 1h bars."""
    h1 = mk.bars["1h"]
    k = closed_idx(h1, "1h", ms)
    if k < VOL_WINDOW:
        return None
    window = mk.atr1h[k - VOL_WINDOW + 1 : k + 1] / h1["c"][k - VOL_WINDOW + 1 : k + 1]
    if np.isnan(window).any():
        return None
    return float(100.0 * np.mean(window <= window[-1]))


def swing_levels(mk: Market, trade_tf: str, level_tf: str, ms: int, sign: int) -> list[float]:
    tf = trade_tf if level_tf == "trade" else level_tf
    return pivot_levels(mk.bars[tf], tf, ms, sign)


# ----------------------------------------------------------------------------- candidate rules


def adapt_fractions(base: list[float], n: int) -> list[float]:
    """Baseline leg fractions for ``n`` targets: merge the tail, or split the last leg."""
    if n == len(base):
        return list(base)
    if n < len(base):
        return [*base[: n - 1], sum(base[n - 1 :])]
    extra = n - len(base) + 1
    return [*base[:-1], *([base[-1] / extra] * extra)]


def candidate_ladder(trade: dict, cand: dict, mk: Market) -> list[tuple[float, float]]:
    sign, entry, stop = trade["sign"], trade["entry"], trade["stop"]
    risk = (entry - stop) * sign
    base = [(float(p), float(f)) for p, f in trade["ladder"]]
    tp, legs = cand["tp"], cand["legs"]
    n = len(tp["r"]) if tp["mode"] == "fixed_r" else (len(legs) if legs else len(base))
    fracs = legs or adapt_fractions([f for _, f in base], n)
    tick = TICK.get(trade["symbol"], 0.0)

    def snap(price: float) -> float:
        return round(round(price / tick) * tick, 10) if tick else price

    if tp["mode"] == "baseline":
        prices = [base[min(i, len(base) - 1)][0] for i in range(n)]
    elif tp["mode"] == "fixed_r":
        prices = [snap(entry + sign * r * risk) for r in tp["r"]]
    else:
        levels = swing_levels(mk, trade["tf"], tp["tf"], trade["signal_ms"], sign)
        prices, prev = [], entry
        for _ in range(n):
            beyond = sorted((p for p in levels if (p - prev) * sign > 0), key=lambda p: p * sign)
            dist = (beyond[0] - entry) * sign / risk if beyond else tp["max_r"]
            dist = min(max(dist, tp["min_r"]), tp["max_r"])
            price = snap(entry + sign * dist * risk)
            if (price - prev) * sign < 0:
                price = prev
            prices.append(price)
            prev = price
    return list(zip(prices, fracs, strict=True))


def skip_reason(trade: dict, cand: dict, mk: Market) -> str | None:
    """Why the candidate would not take this trade (None = take it)."""
    skip = cand["skip"]
    for key, field in (("symbols", "symbol"), ("families", "family"), ("timeframes", "tf"),
                       ("stages", "stage")):
        if trade.get(field) in skip.get(key, []):
            return f"skip_{key}"
    if ("long" if trade["sign"] > 0 else "short") in skip.get("directions", []):
        return "skip_directions"
    f, ms, sign = cand["filters"], trade["signal_ms"], trade["sign"]
    if f.get("trend_4h") and trend_4h(mk, ms) != sign:
        return "filter_trend_4h"
    if "vol_pct" in f:
        pct = vol_percentile(mk, ms)
        if pct is None or not f["vol_pct"]["min"] <= pct <= f["vol_pct"]["max"]:
            return "filter_vol_pct"
    if "hours_utc" in f:
        hour = (ms // 3_600_000) % 24
        h = f["hours_utc"]
        if ("allow" in h and hour not in h["allow"]) or ("deny" in h and hour in h["deny"]):
            return "filter_hour"
    if "min_opposing_level_r" in f:
        o = f["min_opposing_level_r"]
        risk = (trade["entry"] - trade["stop"]) * sign
        ahead = [(p - trade["entry"]) * sign for p in swing_levels(mk, trade["tf"], o["tf"], ms, sign)
                 if (p - trade["entry"]) * sign > 0]
        if ahead and min(ahead) / risk < o["min_r"]:
            return "filter_opposing_level"
    return None


# ----------------------------------------------------------------------------- engine


def simulate(mk: Market, tf: str, sign: int, entry_ms: int, entry: float, stop: float,
             ladder, *, stop_mode: str, x: float = 1.0, trail: int = TRAIL, slip_bps: float = 0.0):
    """One trade on 1-minute bars. Returns dict(r, net_r, fund_r, exit_ms, hits, fills) or None.

    stop_mode: none | be_after_tp1 | minus_half_r_after_tp1 | be_at_r (break-even once price
    trades ``x`` R in favour; only acts before the last target fills).
    """
    M, bars = mk.M, mk.bars[tf]
    risk = (entry - stop) * sign
    if risk <= 0:
        return None
    slip = slip_bps / 10_000
    entry_fill = entry * (1 + sign * slip)
    targets = [(float(p), float(f)) for p, f in ladder]
    remaining, pnl, fees = 1.0, 0.0, entry_fill * TAKER
    S, hits, fills = stop, 0, []
    be_level = entry_fill * (1 + sign * 2 * TAKER)  # entry plus the round-trip fee per unit
    neg_level = entry - sign * 0.5 * risk
    trigger = entry + sign * x * risk if stop_mode == "be_at_r" else None
    cur = M.index(entry_ms)
    lo_arr, hi_arr, o_arr = M.l, M.h, M.o

    def tighten(level):
        nonlocal S
        if (level - S) * sign > 0:
            S = level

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
                for level in (targets[0][0], trigger):
                    if level is not None:
                        m = m | ((hi_arr[a:e] >= level) if sign > 0 else (lo_arr[a:e] <= level))
            k = int(m.argmax())
            if m[k]:
                return a + k
            a, step = e, min(step * 2, 40_000)
        return None

    def stopped(j):
        return (lo_arr[j] <= S) if sign > 0 else (hi_arr[j] >= S)

    def stop_price(j):
        return min(o_arr[j], S) if sign > 0 else max(o_arr[j], S)

    while remaining > 1e-9 and targets:
        j = touch(cur, M.n, True)
        if j is None:
            break
        if stopped(j):
            close(remaining, stop_price(j), j, True)
            break
        fav = hi_arr[j] if sign > 0 else lo_arr[j]
        new_hits = 0
        while targets and (fav - targets[0][0]) * sign >= 0:
            price, fraction = targets.pop(0)
            close(min(fraction, remaining), price, j, False)
            hits += 1
            new_hits += 1
            if hits == 1 and stop_mode == "be_after_tp1":
                tighten(be_level)
            elif hits == 1 and stop_mode == "minus_half_r_after_tp1":
                tighten(neg_level)
        if trigger is not None and (fav - trigger) * sign >= 0:
            tighten(be_level)
            trigger = None
        cur = j + 1
    if remaining > 1e-9 and not targets:
        k = bisect_right(bars["t"], M.t0 + cur * MIN) - 1  # candle containing minute ``cur``
        tf_ms = TF_MIN[tf] * MIN
        while remaining > 1e-9:
            if k >= trail:  # the last ``trail`` CLOSED candles
                cand = bars["l"][k - trail : k].min() if sign > 0 else bars["h"][k - trail : k].max()
                tighten(float(cand))
            end = min(M.n, M.index(int(bars["t"][k]) + tf_ms)) if k < len(bars["t"]) else M.n
            j = touch(cur, end, False)
            if j is not None:
                close(remaining, stop_price(j), j, True)
                break
            cur, k = end, k + 1
            if cur >= M.n:
                break
    if remaining > 1e-9:  # still open at the end of the data: mark at the last close
        close(remaining, M.last_close, M.n - 1, False)
    exit_ms = fills[-1][0]
    fund = 0.0
    if mk.funding is not None:
        keys, rates = mk.funding
        open_fraction, fi = 1.0, 0
        for q in range(bisect_right(keys, entry_ms), bisect_right(keys, exit_ms)):
            while fi < len(fills) and fills[fi][0] <= keys[q]:
                open_fraction -= fills[fi][1]
                fi += 1
            fund -= sign * rates[q] * entry * max(open_fraction, 0.0)
    net, fund_r = (pnl - fees) / risk, fund / risk
    a, b = M.index(entry_ms), min(M.n, M.index(int(exit_ms)))  # best excursion while open, in R
    seg = hi_arr[a:b] if sign > 0 else lo_arr[a:b]
    if len(seg) and not np.isnan(seg).all():
        best = np.nanmax(seg) if sign > 0 else np.nanmin(seg)
        mfe = float((best - entry) * sign / risk)
    else:
        mfe = 0.0
    return {"r": net + fund_r, "net_r": net, "fund_r": fund_r, "exit_ms": int(exit_ms),
            "hits": hits, "fills": fills, "mfe_r": mfe}


def baseline_stop_mode(trade: dict) -> str:
    return "be_after_tp1" if trade.get("be") else "none"


def replay_trade(trade: dict, cand: dict, mk: Market, slip_bps: float) -> dict:
    """Replay under ``cand``. Result: dict(taken, reason, r, exit_ms, hits). Skipped: r = 0."""
    reason = skip_reason(trade, cand, mk)
    if reason:
        return {"taken": False, "reason": reason, "r": 0.0, "exit_ms": None, "hits": 0, "mfe_r": 0.0}
    changed_ladder = cand["tp"]["mode"] != "baseline" or cand["legs"] is not None
    ladder = candidate_ladder(trade, cand, mk) if changed_ladder else [
        (float(p), float(f)) for p, f in trade["ladder"]]
    if changed_ladder and cand["enforce_live_checks"] and live_checks(
            trade["sign"], trade["entry"], trade["stop"], ladder) is not None:
        return {"taken": False, "reason": "live_checks", "r": 0.0, "exit_ms": None, "hits": 0, "mfe_r": 0.0}
    mode = cand["stop"]["mode"]
    mode = baseline_stop_mode(trade) if mode == "baseline" else mode
    res = simulate(mk, trade["tf"], trade["sign"], trade["entry_ms"], trade["entry"], trade["stop"],
                   ladder, stop_mode=mode, x=cand["stop"].get("x", 1.0),
                   trail=trade.get("trail", TRAIL), slip_bps=slip_bps)
    if res is None:
        return {"taken": False, "reason": "bad_geometry", "r": 0.0, "exit_ms": None, "hits": 0, "mfe_r": 0.0}
    return {"taken": True, "reason": None, "r": res["r"], "exit_ms": res["exit_ms"],
            "hits": res["hits"], "mfe_r": res["mfe_r"]}
