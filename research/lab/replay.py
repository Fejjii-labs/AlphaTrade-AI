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

import json
import os
import sys
from bisect import bisect_left, bisect_right

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "backtests"))

import numpy as np  # noqa: E402
from bt3y_common import (  # noqa: E402
    MAKER, MIN, TAKER, TF_MIN, TICK, ZONE, Minutes, atr_series, ema, live_checks, load_funding, load_np,
    pivot_levels,
)
from bt3y_simulate import ladder_for  # noqa: E402

TRAIL = 5
VOL_WINDOW = 720  # closed 1h bars (30 days) for the volatility percentile
# stop.mode = structure (PREREG_structure_stops.md); fixed numbers, not candidate parameters
STRUCT_PIVOT = 2  # confirmed swing: 2 closed candles each side
STRUCT_LOOKBACK = 120  # closed candles searched
STRUCT_BUFFER_ATR = 0.1
RANGE_MIN_BARS = 6
RANGE_MAX_SPAN_ATR = 1.5
X4 = {"15m": "1h", "30m": "2h", "1h": "4h"}  # the chart 4x the trigger timeframe
# stop.mode = runner (PREREG_runner_rules.md); fixed numbers, not candidate parameters
LOCK_AT_R = 2.0  # the give-back lock starts once the best open profit reaches +2R
LOCK_KEEP = 0.5  # and keeps 50% of the best open profit
# PREREG_exit_ideas_2026-12-03.md; fixed numbers, not candidate parameters
ATR_TRAIL_MULT = 3.0  # trail = atr: best price since entry -/+ 3 x ATR(14) of the trigger chart
EXT_SHARE = 0.5  # ext_half: this share of the runner exits at the 1.618 extension
TIME_STOP_BARS = 12  # time_stop: closed trigger candles without a new best price
EXT_FILE = "nested_ext.json"  # <data>/trades/: trade id -> 1.618 extension price (nested_ext.py)
# PREREG_stop_after_tp1_2026-12-04.md; fixed numbers, not candidate parameters
TP2_EXIT_BARS = 12  # tp2_time_exit: closed trigger candles after the TP1 candle without TP2
# PREREG_entry_targets_2026-12-06.md (the entry extension); the live rules a rebuilt ladder follows
NESTED_TP1_R = 0.75  # live: GOVERNED_DEMO_LADDER_TP1_R on staging, as build_trades.py
DLINE_TP1_SHARE = 0.5  # live: DlineLiveParameters.tp1_distance_fraction (dline/live.py:84)
# PREREG_exit_study_2026-12-08.md (owner-confirmed); the live Nested parameter a limit entry rests on
NESTED_CONFIRMATION_WINDOW = 24  # NestedParameters.confirmation_window (staging, as signals.py)


def minutes_from_arrays(t0: int, o, h, low, c) -> Minutes:
    """A ``Minutes`` grid built from arrays (tests and fixtures)."""
    m = Minutes.__new__(Minutes)
    m.t0 = int(t0)
    m.o, m.h, m.l, m.c = (np.asarray(a, dtype=float) for a in (o, h, low, c))
    m.n, m.missing, m.last_close = len(m.o), 0, float(m.c[-1])
    return m


class Market:
    """Candles of one coin: 1-minute grid, trigger/higher-timeframe bars, funding, indicators."""

    def __init__(self, M: Minutes, bars: dict, funding=None, ext: dict | None = None):
        self.M, self.bars, self.funding = M, bars, funding
        self.ext = ext or {}  # trade id -> Nested 1.618 extension price (stop.ext_half only)
        self.ema4 = ema(bars["4h"]["c"], 50)
        self.atr1h = atr_series(bars["1h"])
        self._atr: dict = {}

    def atr(self, tf: str):
        """Wilder ATR(14) of ``tf``, known at each bar's close (cached)."""
        if tf not in self._atr:
            self._atr[tf] = atr_series(self.bars[tf])
        return self._atr[tf]

    @classmethod
    def load(cls, data: str, symbol: str):
        cache = os.path.join(data, "cache")
        M = Minutes(os.path.join(data, "klines1m"), symbol, cache)
        bars = {tf: load_np(os.path.join(data, "klines"), symbol, tf, cache)
                for tf in ("15m", "30m", "1h", "2h", "4h")}
        fdir = os.path.join(data, "funding")
        funding = load_funding(fdir, symbol) if os.path.isdir(fdir) else None
        ext_path = os.path.join(data, "trades", EXT_FILE)
        ext = None
        if os.path.exists(ext_path):
            with open(ext_path) as handle:
                ext = {k: float(v) for k, v in json.load(handle).items() if v is not None}
        return cls(M, bars, funding if funding and funding[0] else None, ext)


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
    tr = f.get("trend_4h")
    if isinstance(tr, dict):  # PREREG_exit_study_2026-12-08.md: only the families and timeframes named
        if (trade.get("family") in tr["families"] and trade.get("tf") in tr["timeframes"]
                and trend_4h(mk, ms) != sign):
            return "filter_trend_4h"
    elif tr and trend_4h(mk, ms) != sign:
        return "filter_trend_4h"
    if "max_stop_pct" in f and abs(trade["entry"] - trade["stop"]) * 100 > f["max_stop_pct"] * trade["entry"]:
        return "filter_max_stop_pct"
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


# ----------------------------------------------------------------------------- structure stops


def _closed_window(b: dict, tf: str, ms: int, entry_ms: int) -> tuple[int, int]:
    """(lo, end): bars ``lo..end-1`` closed by ``ms``, opened at/after the entry, last 120."""
    end = bisect_right(b["t"], ms - TF_MIN[tf] * MIN)
    lo = max(bisect_left(b["t"], entry_ms), end - STRUCT_LOOKBACK, 0)
    return lo, end


def swing_stop(mk: Market, tf: str, sign: int, entry: float, entry_ms: int, ms: int,
               close_px: float) -> float | None:
    """Stop just beyond the most recent confirmed swing low (long) / high (short) on ``tf``.

    The swing (pivot + 2 candles each side) is formed during the trade (every candle opened at or
    after ``entry_ms``), all closed by ``ms``, lies beyond the entry, and the stop
    (swing -/+ 0.1 ATR) is strictly on the protective side of ``close_px``. Newest first; an
    unusable swing gives way to the next older one. None when there is none.
    """
    b = mk.bars[tf]
    lo, end = _closed_window(b, tf, ms, entry_ms)
    if end - lo < 2 * STRUCT_PIVOT + 1:
        return None
    a = float(mk.atr(tf)[end - 1])
    if np.isnan(a):  # ATR not known yet
        return None
    y = -b["l"] if sign > 0 else b["h"]
    w = STRUCT_PIVOT
    for i in range(end - 1 - w, lo + w - 1, -1):
        if y[i] > y[i - w : i].max() and y[i] > y[i + 1 : i + w + 1].max():
            price = float(b["l"][i] if sign > 0 else b["h"][i])
            if (price - entry) * sign <= 0:
                continue
            stop = price - sign * STRUCT_BUFFER_ATR * a
            if (close_px - stop) * sign > 0:
                return stop
    return None


def range_stop(mk: Market, tf: str, sign: int, entry: float, entry_ms: int, ms: int,
               close_px: float) -> float | None:
    """Stop just beyond the newest consolidation on ``tf`` formed during the trade.

    The newest window of 6 consecutive closed candles whose high-low span is under 1.5 ATR(14),
    extended back while the span stays under 1.5 ATR. Its edge must lie beyond the entry and
    the stop (edge -/+ 0.1 ATR) strictly on the protective side of ``close_px``; else None
    (the caller falls back to ``swing_stop``).
    """
    b = mk.bars[tf]
    lo, end = _closed_window(b, tf, ms, entry_ms)
    n = RANGE_MIN_BARS
    if end - lo < n:
        return None
    a = float(mk.atr(tf)[end - 1])
    if np.isnan(a):
        return None
    cap = RANGE_MAX_SPAN_ATR * a
    h, low = b["h"], b["l"]
    for e in range(end - 1, lo + n - 2, -1):
        s0 = e - n + 1
        if h[s0 : e + 1].max() - low[s0 : e + 1].min() >= cap:
            continue
        while s0 - 1 >= lo and h[s0 - 1 : e + 1].max() - low[s0 - 1 : e + 1].min() < cap:
            s0 -= 1
        edge = float(low[s0 : e + 1].min() if sign > 0 else h[s0 : e + 1].max())
        if (edge - entry) * sign <= 0:
            return None
        stop = edge - sign * STRUCT_BUFFER_ATR * a
        return stop if (close_px - stop) * sign > 0 else None
    return None


def structure_level(mk: Market, trade_tf: str, cfg: dict, sign: int, entry: float, entry_ms: int,
                    ms: int, close_px: float, hits: int, prices: list[float]) -> float | None:
    """The structure stop after ``hits`` filled targets (None = no move)."""
    if hits < cfg["from_tp"]:
        return None
    if cfg["level"] == "step":
        if hits < 2:
            return None
        level = prices[hits - 2]
        return level if (close_px - level) * sign > 0 else None
    tf = trade_tf if cfg["tf"] == "trade" else X4[trade_tf]
    if cfg["level"] == "range":
        level = range_stop(mk, tf, sign, entry, entry_ms, ms, close_px)
        if level is not None:
            return level
    return swing_stop(mk, tf, sign, entry, entry_ms, ms, close_px)


def trail_swing_stop(mk: Market, tf: str, sign: int, ms: int, close_px: float) -> float | None:
    """Runner trail (stop.mode = runner, trail = swing): just beyond the newest confirmed swing.

    Swing low (long) / high (short) with 2 closed candles each side, among the last 120 candles
    of ``tf`` closed by ``ms``; stop = swing -/+ 0.1 ATR(14). Unlike ``swing_stop`` the swing need
    not form during the trade nor lie beyond the entry (it is a trail). The newest swing whose
    stop is strictly on the protective side of ``close_px`` is used; None when there is none.
    """
    b = mk.bars[tf]
    end = bisect_right(b["t"], ms - TF_MIN[tf] * MIN)
    lo = max(end - STRUCT_LOOKBACK, 0)
    w = STRUCT_PIVOT
    if end - lo < 2 * w + 1 or np.isnan(close_px):
        return None
    a = float(mk.atr(tf)[end - 1])
    if np.isnan(a):
        return None
    y = -b["l"][lo:end] if sign > 0 else b["h"][lo:end]
    n = len(y)
    mid = y[w : n - w]
    piv = np.ones(len(mid), bool)
    for d in range(1, w + 1):
        piv &= (mid > y[w - d : n - w - d]) & (mid > y[w + d : n - w + d])
    for i in np.flatnonzero(piv)[::-1]:
        stop = (-float(mid[i]) if sign > 0 else float(mid[i])) - sign * STRUCT_BUFFER_ATR * a
        if (close_px - stop) * sign > 0:
            return stop
    return None


# ----------------------------------------------------------------------------- engine


def simulate(mk: Market, tf: str, sign: int, entry_ms: int, entry: float, stop: float,
             ladder, *, stop_mode: str, x: float = 1.0, trail: int = TRAIL, slip_bps: float = 0.0,
             structure: dict | None = None, runner: dict | None = None,
             ext_price: float | None = None, tp2_exit: bool = False,
             limit_entry: bool = False):
    """One trade on 1-minute bars. Returns dict(r, net_r, fund_r, exit_ms, hits, fills) or None.

    stop_mode: none | be_after_tp1 | minus_half_r_after_tp1 | be_at_r (break-even once price
    trades ``x`` R in favour; only acts before the last target fills) | structure (``structure``
    = the normalized stop block: break-even after TP1 when ``be_after_tp1``, then after each
    minute with a filled target the stop tightens to ``structure_level``) | runner (``runner`` =
    the normalized stop block: break-even after TP1 when ``be_after_tp1``; the trail is the
    5-candle trail or ``trail_swing_stop`` on the trigger / 4x chart, starting after the last
    target or right after TP2; with ``lock`` the stop also keeps 50% of the best open profit once
    it reached +2R; PREREG_exit_ideas: ``trail = atr`` trails 3 x ATR(14) of the trigger chart from
    the best price since entry, ``time_stop`` closes the runner after 12 closed trigger candles
    without a new best price, ``ext_half`` puts half of the runner on a limit at ``ext_price``).
    PREREG_stop_after_tp1_2026-12-04: be_after_tp2 (break-even plus fees once TP2 fills) |
    be_on_close_beyond_tp1 (after TP1, break-even plus fees from the minute after the first
    trigger candle, from the TP1 candle on, that closes strictly beyond TP1; only while targets
    remain); ``tp2_exit`` (with any stop_mode): after TP1, if TP2 has not filled by the close of
    the 12th closed trigger candle after the TP1 candle, the rest closes at the next candle's
    open (a market exit, slipped like a stop).
    PREREG_entry_targets_2026-12-06: ``limit_entry`` = the entry is a resting limit order filled
    inside the minute of ``entry_ms``: no entry slippage, the maker fee on the entry, and in that
    first minute only the stop can fill (the minute's high and low may have come before the fill;
    a target counts from the next minute that reaches it).
    """
    M, bars = mk.M, mk.bars[tf]
    risk = (entry - stop) * sign
    if risk <= 0:
        return None
    slip = slip_bps / 10_000
    entry_fill = entry if limit_entry else entry * (1 + sign * slip)
    targets = [(float(p), float(f)) for p, f in ladder]
    remaining, pnl, fees = 1.0, 0.0, entry_fill * (MAKER if limit_entry else TAKER)
    S, hits, fills = stop, 0, []
    be_level = entry_fill * (1 + sign * 2 * TAKER)  # entry plus the round-trip fee per unit
    neg_level = entry - sign * 0.5 * risk
    trigger = entry + sign * x * risk if stop_mode == "be_at_r" else None
    cur = M.index(entry_ms)
    first_minute = cur if limit_entry else -1
    lo_arr, hi_arr, o_arr = M.l, M.h, M.o
    if stop_mode == "structure":
        prices = [p for p, _ in targets]
        if structure["be_after_tp1"]:
            stop_mode = "be_after_tp1"
    if stop_mode == "runner":
        stop_mode = "be_after_tp1" if runner["be_after_tp1"] else "none"
    swing_tf = None
    if runner is not None and runner["trail"] == "swing":
        swing_tf = tf if runner["trail_tf"] == "trade" else X4[tf]
    early = swing_tf is not None and runner["trail_from"] == "tp2"
    lock_on = runner is not None and runner["lock"]
    ent_s, best, best_upto = sign * entry, -np.inf, cur  # signed best price since entry
    fav_arr = hi_arr if sign > 0 else lo_arr
    adv_arr = lo_arr if sign > 0 else hi_arr

    def tighten(level):
        nonlocal S
        if (level - S) * sign > 0:
            S = level

    def lock_signed(b):
        return ent_s + LOCK_KEEP * (b - ent_s) if b - ent_s >= LOCK_AT_R * risk else -np.inf

    def advance(to):
        """Fold minutes [best_upto, to) into the best price; tighten to the lock (from ``to``)."""
        nonlocal best, best_upto
        if to > best_upto:
            x = float(np.fmax.reduce(sign * fav_arr[best_upto:to]))
            if not np.isnan(x) and x > best:
                best = x
            best_upto = to
            lk = lock_signed(best)
            if lk > -np.inf:
                tighten(sign * lk)

    def trail_to(c):
        """The swing trail evaluated at the start of minute ``c``."""
        level = trail_swing_stop(mk, swing_tf, sign, M.t0 + c * MIN, float(M.c[c - 1]))
        if level is not None:
            tighten(level)

    def candle_end(c):
        k = bisect_right(bars["t"], M.t0 + c * MIN) - 1
        return min(M.n, M.index(int(bars["t"][k]) + TF_MIN[tf] * MIN)) if k + 1 < len(bars["t"]) else M.n

    def close(fraction, price, j, is_stop):
        nonlocal remaining, pnl, fees
        raw = price
        if is_stop:
            price *= 1 - sign * slip
        pnl += fraction * (price - entry_fill) * sign
        fees += fraction * price * TAKER
        remaining -= fraction
        fills.append((M.t0 + (j + 1) * MIN, fraction, raw, is_stop))

    def touch(a, b, with_target, extra=None):
        step = 240
        if lock_on:
            advance(a)
        while a < b:
            e = min(b, a + step)
            if lock_on:  # the lock at minute i follows the best price up to minute i - 1
                run = np.fmax.accumulate(sign * fav_arr[a:e])
                prev = np.fmax(best, np.concatenate(([best], run[:-1])))
                lk = np.where(prev - ent_s >= LOCK_AT_R * risk, ent_s + LOCK_KEEP * (prev - ent_s),
                              -np.inf)
                m = sign * adv_arr[a:e] <= np.maximum(sign * S, lk)
            else:
                m = (lo_arr[a:e] <= S) if sign > 0 else (hi_arr[a:e] >= S)
            if extra is not None:
                m = m | ((hi_arr[a:e] >= extra) if sign > 0 else (lo_arr[a:e] <= extra))
            if with_target:
                for level in (targets[0][0], trigger):
                    if level is not None:
                        m = m | ((hi_arr[a:e] >= level) if sign > 0 else (lo_arr[a:e] <= level))
            k = int(m.argmax())
            if m[k]:
                if lock_on:
                    advance(a + k)
                return a + k
            if lock_on:
                advance(e)
            a, step = e, min(step * 2, 40_000)
        return None

    def stopped(j):
        return (lo_arr[j] <= S) if sign > 0 else (hi_arr[j] >= S)

    def stop_price(j):
        return min(o_arr[j], S) if sign > 0 else max(o_arr[j], S)

    last_price = float(ladder[-1][0]) if len(ladder) else None
    trailing = False
    close_be = stop_mode == "be_on_close_beyond_tp1"
    tp1_price = float(ladder[0][0]) if len(ladder) else None
    tp1_k = None  # trigger candle in which TP1 filled
    timed_out = False
    while remaining > 1e-9 and targets:
        if tp1_k is not None and (close_be or (tp2_exit and hits < 2)):
            k = bisect_right(bars["t"], M.t0 + cur * MIN) - 1
            if 1 <= k < len(bars["t"]) and int(bars["t"][k]) == M.t0 + cur * MIN:
                kc = k - 1  # ``cur`` opens candle k: candle k - 1 has just closed
                if close_be and kc >= tp1_k and (float(bars["c"][kc]) - tp1_price) * sign > 0:
                    tighten(be_level)  # from minute ``cur``, the minute after the close
                    close_be = False
                if tp2_exit and hits < 2 and kc - tp1_k >= TP2_EXIT_BARS:
                    q = cur
                    while q < M.n - 1 and np.isnan(o_arr[q]):
                        q += 1
                    close(remaining, float(o_arr[q]), q - 1, True)  # market exit at the open
                    timed_out = True
                    break
            end = candle_end(cur)
            j = touch(cur, end, True)
            if j is None:
                cur = end
                if cur >= M.n:
                    break
                continue
        elif early and hits >= 2:  # stop.trail_from = tp2: trail every trigger candle from TP2 on
            if not trailing:
                trailing = True
                trail_to(cur)
            end = candle_end(cur)
            j = touch(cur, end, True)
            if j is None:
                cur = end
                if cur >= M.n:
                    break
                trail_to(cur)
                continue
        else:
            j = touch(cur, M.n, True)
        if j is None:
            break
        if stopped(j):
            close(remaining, stop_price(j), j, True)
            break
        if j == first_minute:  # the fill minute of a limit entry: only the stop can fill
            cur = j + 1
            continue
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
            elif hits == 2 and stop_mode == "be_after_tp2":
                tighten(be_level)
            if hits == 1 and tp1_k is None:
                tp1_k = bisect_right(bars["t"], M.t0 + j * MIN) - 1
        if trigger is not None and (fav - trigger) * sign >= 0:
            tighten(be_level)
            trigger = None
        if structure is not None and new_hits:
            level = structure_level(mk, tf, structure, sign, entry, entry_ms,
                                    M.t0 + (j + 1) * MIN, float(M.c[j]), hits, prices)
            if level is not None:
                tighten(level)
        cur = j + 1
    if remaining > 1e-9 and not targets and cur < M.n and not timed_out:
        k = bisect_right(bars["t"], M.t0 + cur * MIN) - 1  # candle containing minute ``cur``
        tf_ms = TF_MIN[tf] * MIN
        atr_on = runner is not None and runner["trail"] == "atr"
        tstop = runner is not None and runner.get("time_stop", False)
        ext = None  # (price, fraction) of the half-runner limit at the 1.618 extension
        if (runner is not None and runner.get("ext_half") and ext_price is not None
                and last_price is not None and (ext_price - last_price) * sign > 0):
            ext = (float(ext_price), remaining * EXT_SHARE)
        trk = {"best": -np.inf, "at": -1, "upto": M.index(entry_ms)}  # best signed price since entry

        def track(to):
            if to > trk["upto"]:
                seg = sign * fav_arr[trk["upto"]:to]
                if not np.isnan(seg).all():
                    i = int(np.nanargmax(seg))
                    if seg[i] > trk["best"]:
                        trk["best"], trk["at"] = float(seg[i]), trk["upto"] + i
                trk["upto"] = to

        evaluate = True
        while remaining > 1e-9:
            if evaluate:
                if atr_on or tstop:
                    track(cur)
                if tstop and trk["at"] >= 0 and k < len(bars["t"]) and \
                        int(bars["t"][k]) == M.t0 + cur * MIN:  # ``cur`` opens candle k: k-1 closed
                    kb = bisect_right(bars["t"], M.t0 + trk["at"] * MIN) - 1
                    if (k - 1) - kb >= TIME_STOP_BARS:
                        q = cur
                        while q < M.n - 1 and np.isnan(o_arr[q]):
                            q += 1
                        close(remaining, float(o_arr[q]), q - 1, True)  # market exit at the open
                        break
                if swing_tf is not None:
                    trail_to(cur)
                elif atr_on:
                    if k >= 1 and trk["best"] > -np.inf:
                        a = float(mk.atr(tf)[k - 1])
                        if not np.isnan(a):
                            tighten(sign * (trk["best"] - ATR_TRAIL_MULT * a))
                elif k >= trail:  # the last ``trail`` CLOSED candles
                    cand = bars["l"][k - trail : k].min() if sign > 0 else bars["h"][k - trail : k].max()
                    tighten(float(cand))
            evaluate = True
            end = min(M.n, M.index(int(bars["t"][k]) + tf_ms)) if k < len(bars["t"]) else M.n
            j = touch(cur, end, False, ext[0] if ext else None)
            if j is not None:
                if ext is None or stopped(j):  # stop first inside the minute
                    close(remaining, stop_price(j), j, True)
                    break
                close(min(ext[1], remaining), ext[0], j, False)
                ext, cur, evaluate = None, j + 1, False  # same candle: nothing new to evaluate
                if cur >= M.n:
                    break
                continue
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
            "hits": hits, "fills": fills, "mfe_r": mfe, "final_stop": float(S),
            "timed_out": timed_out}


# ----------------------------------------------------------------------------- entry extension
# PREREG_entry_targets_2026-12-06.md. Every rule here reads ``trade["x"]``: the entry detail of
# the trade (the registered side file, attached in memory by run.py; never part of the set).


def break_distance_r(trade: dict) -> float | None:
    """How far past the break level the confirmation candle closed, in R of the trade.

    (close - break level) in the trade's direction, over the trade's own risk (entry to stop).
    None for a trade without entry detail (a live demo trade): the entry rules leave it alone.
    """
    x = trade.get("x")
    if not x:
        return None
    sign = trade["sign"]
    return (x["close"] - x["break"]) * sign / ((trade["entry"] - trade["stop"]) * sign)


def _tick_toward_entry(price: float, tick: float, sign: int) -> float:
    """Round to the tick toward the entry side, as the D-line detector rounds its targets."""
    steps = np.floor(price / tick + 1e-9) if sign > 0 else np.ceil(price / tick - 1e-9)
    return round(float(steps) * tick, 10)


def rebuilt_ladder(trade: dict, entry: float, min_gap_r: float = 0.0, skip_first: bool = False,
                   set_rules: dict | None = None):
    """The family's live ladder rebuilt from the trade's stored levels. A list, or a reason (str).

    Nested (live ``automated_paper_loop.first_level_ladder_legs``, as ``build_trades.py`` builds
    it): TP1 15% at 0.75R from ``entry``; TP2 50% at the first stored level beyond TP1; TP3 20% at
    the next one (TP2 70% without one); TP2 = TP1 + 1R when no level is left.
    - ``min_gap_r``: a level less than this many R beyond TP1 is not a level (the TP2 gap rule).
    - ``skip_first``: the levels up to and including the first-level TP2 are not levels (the
      reference ladder of the planned-reward check); "no_next_level" when none is left.
    D-line (``dline/live.py`` ``plan``): TP2 and TP3 stay at the stored structure prices; TP1 is
    recomputed halfway from ``entry`` to the structure extreme, so a new ``entry`` moves it.
    ``min_gap_r``: when TP2 is closer than that to TP1 and a TP3 exists, TP3 takes TP2's place.
    With ``set_rules`` (``config.json`` ``trade_set_rules``) a D-line rebuilt at another entry
    must still pass the build's own entry rules (reward to TP2, minimum stop distance).
    With the trade's own entry and no option this returns the stored ladder (tests pin it).
    """
    x, sign, stop = trade["x"], trade["sign"], trade["stop"]
    risk = (entry - stop) * sign
    if risk <= 0:
        return "bad_geometry"
    tick = TICK[trade["symbol"]]
    if trade["family"] == "nested":
        tp1 = entry + sign * NESTED_TP1_R * risk
        levels = [float(p) for p in x["levels"]]
        if min_gap_r:
            levels = [p for p in levels if (p - tp1) * sign >= min_gap_r * risk]
        if skip_first:
            tp2 = ladder_for(sign, entry, stop, tp1, levels, [], tick)[1][0]
            levels = [p for p in levels if (round(p / tick) * tick - tp2) * sign > tick]
            if not levels:
                return "no_next_level"
        return [(float(p), float(f)) for p, f in ladder_for(sign, entry, stop, tp1, levels, [], tick)]
    base = [(float(p), float(f)) for p, f in trade["ladder"]]
    if entry != trade["entry"]:
        tp1 = _tick_toward_entry(entry + DLINE_TP1_SHARE * (x["extreme"] - entry), tick, sign)
        tp2 = base[1][0]
        if not (tp1 - entry) * sign > 0 or not (tp2 - tp1) * sign > 0:
            return "targets_not_ordered"
        fam = (set_rules or {}).get("dline")
        if fam:
            if (tp2 - entry) * sign < fam["min_reward_risk_tp2"] * risk:
                return "dline_reward_risk_below_minimum"
            if risk * 100 < entry * fam["min_stop_distance_percent"]:
                return "dline_stop_too_close_for_fees"
        base = [(tp1, base[0][1]), *base[1:]]
    if min_gap_r and len(base) == 3 and (base[1][0] - base[0][0]) * sign < min_gap_r * risk:
        base = [base[0], (base[2][0], round(base[1][1] + base[2][1], 10))]
    if skip_first:
        if len(base) < 3:
            return "no_next_level"
        base = [base[0], (base[2][0], round(base[1][1] + base[2][1], 10))]
    return base


def retest_fill(mk: Market, trade: dict, bars: int) -> tuple[int, float] | None:
    """(fill time ms, fill price) of a limit entry at the break level, or None when not filled.

    The limit rests from the market-entry time (the next candle's open) for ``bars`` trigger
    candles. It fills in the first 1-minute bar that trades back to the level, at the level, or at
    that minute's open when the open is already through it ("limit fills never beat the open",
    live ``dline/live.py`` ``simulate_split_entry``, line 555).
    """
    M, sign, limit = mk.M, trade["sign"], float(trade["x"]["break"])
    a = M.index(trade["entry_ms"])
    b = min(M.n, M.index(trade["entry_ms"] + bars * TF_MIN[trade["tf"]] * MIN))
    if a >= b:
        return None
    hit = (M.l[a:b] <= limit) if sign > 0 else (M.h[a:b] >= limit)
    k = int(hit.argmax())
    if not hit[k]:
        return None
    o = float(M.o[a + k])
    price = min(o, limit) if sign > 0 else max(o, limit)
    return M.t0 + (a + k) * MIN, float(price)


def cap_tp3(ladder: list[tuple[float, float]], trade: dict, cap_r: float) -> list[tuple[float, float]]:
    """tp3_cap_r (PREREG_exit_study_2026-12-08.md): TP3 at the nearer of its level and ``cap_r`` R.

    The cap price is ``entry + cap_r * risk`` rounded to the nearest tick. TP3 is never moved
    before TP2: when TP2 already lies beyond the cap, TP3 goes to TP2's price (both fill
    together). A ladder without a third target is returned unchanged.
    """
    if len(ladder) < 3:
        return list(ladder)
    sign, entry = trade["sign"], trade["entry"]
    tick = TICK.get(trade["symbol"], 0.0)
    cap = entry + sign * cap_r * (entry - trade["stop"]) * sign
    if tick:
        cap = round(round(cap / tick) * tick, 10)
    (p1, f1), (p2, f2), (p3, f3), *rest = ladder
    if (p3 - cap) * sign > 0:
        p3 = cap if (cap - p2) * sign >= 0 else p2
    return [(p1, f1), (p2, f2), (float(p3), f3), *rest]


def signal_expiry_ms(mk: Market, trade: dict) -> int | None:
    """The Nested detector's ``expires_at`` for this signal (ms), rebuilt from the trigger chart.

    ``detector.py``: ``expiry = bars[impulse].interval_end + delta * confirmation_window``. The
    impulse is the pivot candle whose high (long) / low (short) is the break level (entry detail
    ``break``, ``highs[impulse]``); the confirmation candle is within ``confirmation_window``
    candles of it. The newest such candle before the confirmation candle is used. None when no
    candle matches (the trade is then not taken and counted).
    """
    b, tf, sign = mk.bars[trade["tf"]], trade["tf"], trade["sign"]
    i = closed_idx(b, tf, trade["signal_ms"])  # the confirmation candle
    level = float(trade["x"]["break"])
    tol = TICK.get(trade["symbol"], 0.0) / 2 or 1e-12
    ext = b["h"] if sign > 0 else b["l"]
    for j in range(i - 1, max(i - NESTED_CONFIRMATION_WINDOW, -1), -1):
        if abs(float(ext[j]) - level) <= tol:
            return int(b["t"][j]) + (1 + NESTED_CONFIRMATION_WINDOW) * TF_MIN[tf] * MIN
    return None


def signal_limit_fill(mk: Market, trade: dict) -> tuple[int, float] | str:
    """(fill ms, fill price) of a resting limit at the signal close, or why there is none (str).

    PREREG_exit_study_2026-12-08.md. The limit sits at the confirmation candle's close (entry
    detail ``close``, the detector's own ``entry``) from the market-entry time until the signal's
    expiry (``signal_expiry_ms``). It fills in the first 1-minute bar that trades strictly through
    it (low below a long limit, high above a short one), at the limit or at that minute's open
    when the open is already through it.
    """
    until = signal_expiry_ms(mk, trade)
    if until is None:
        return "no_signal_window"
    M, sign, limit = mk.M, trade["sign"], float(trade["x"]["close"])
    a, b = M.index(trade["entry_ms"]), min(M.n, M.index(until))
    if a >= b:
        return "limit_not_filled"
    hit = (M.l[a:b] < limit) if sign > 0 else (M.h[a:b] > limit)
    k = int(hit.argmax())
    if not hit[k]:
        return "limit_not_filled"
    o = float(M.o[a + k])
    price = min(o, limit) if sign > 0 else max(o, limit)
    return M.t0 + (a + k) * MIN, float(price)


def placed_ladder(trade: dict, entry: float, tp1_r: float = NESTED_TP1_R, tp2: str = "first"):
    """tp_place (PREREG_tp_placement_2026-12-09.md): the live ladder with the TPs placed elsewhere.

    Nested: TP1 15% at ``tp1_r`` R from ``entry``; TP2 and TP3 are rebuilt from it exactly as live
    (``ladder_for``: TP2 50% at the first stored level more than a tick beyond TP1, TP3 20% at the
    next, TP2 70% without one, TP2 = TP1 + 1R when no level is left). ``tp2 = "second"`` drops the
    nearest qualifying level (rounded to the tick) first, so TP2 sits at the second and TP3 at the
    third; with fewer than two qualifying levels the ladder is built as live builds it.
    D-line keeps its TP1 (halfway to the structure extreme). Its qualifying levels beyond TP1 are
    the structure extreme (TP2) and the one higher-timeframe swing (TP3); with ``"second"`` a
    three-target ladder becomes TP1 15% and TP2 70% at the former TP3 (the live fallback without a
    TP3); a two-target ladder has fewer than two levels and is unchanged.
    With ``tp1_r = 0.75`` and ``tp2 = "first"`` this is the stored ladder (tests pin it).
    """
    x, sign, stop = trade["x"], trade["sign"], trade["stop"]
    if (entry - stop) * sign <= 0:
        return "bad_geometry"
    tick = TICK[trade["symbol"]]
    if trade["family"] == "nested":
        tp1 = entry + sign * tp1_r * (entry - stop) * sign
        levels = [float(p) for p in x["levels"]]
        if tp2 == "second":
            near = sorted({round(p / tick) * tick for p in levels if (p - tp1) * sign > tick},
                          key=lambda p: p * sign)
            if len(near) >= 2:
                levels = [p for p in levels if round(p / tick) * tick != near[0]]
        return [(float(p), float(f)) for p, f in ladder_for(sign, entry, stop, tp1, levels, [], tick)]
    base = [(float(p), float(f)) for p, f in trade["ladder"]]
    if tp2 == "second" and len(base) == 3:
        return [base[0], (base[2][0], round(base[1][1] + base[2][1], 10))]
    return base


def below_planned_reward_floor(sign: int, entry: float, stop: float, ladder, floor: float) -> bool:
    """planned_reward_floor (PREREG_tp_placement_2026-12-09.md): the live 1:1 check with ``floor``.

    The arithmetic of ``bt3y_common.live_checks`` (live ``planned_reward_risk``): size-weighted
    target distance from the worst edge of the 10 bps entry zone, the unpriced runner counting
    zero, against the risk from that edge. True when the reward is under ``floor`` times the risk.
    """
    adverse = entry * (1 + ZONE) if sign > 0 else entry * (1 - ZONE)
    reward = sum((price - adverse) * sign * fraction for price, fraction in ladder)
    return reward < floor * (adverse - stop) * sign


def shift_tp1(ladder: list[tuple[float, float]], shift: float) -> list[tuple[float, float]]:
    """tp1_shift: move ``shift`` of the position from the TP2 leg to the TP1 leg (same prices).

    Needs two targets and a TP2 leg of at least ``shift``; otherwise the ladder is unchanged.
    """
    if len(ladder) < 2 or ladder[1][1] < shift - 1e-9:
        return list(ladder)
    (p1, f1), (p2, f2), *rest = ladder
    return [(p1, round(f1 + shift, 10)), (p2, round(f2 - shift, 10)), *rest]


def baseline_stop_mode(trade: dict, rules: dict | None = None) -> str:
    """The baseline (live-rules) stop rule of one trade: ``be_after_tp1`` or ``none``.

    ``rules`` = ``config.json`` ``baseline_rules`` (config version 2): per family, ``be_after_tp1``
    overrides the break-even flag ``build_trades.py`` stored on the trade. A family that is not
    listed, or no rules at all (config version 1), keeps the stored flag.
    """
    rule = (rules or {}).get(trade.get("family"))
    be = rule["be_after_tp1"] if isinstance(rule, dict) and "be_after_tp1" in rule else trade.get("be")
    return "be_after_tp1" if be else "none"


def replay_trade(trade: dict, cand: dict, mk: Market, slip_bps: float,
                 baseline_rules: dict | None = None, set_rules: dict | None = None) -> dict:
    """Replay under ``cand``. Result: dict(taken, reason, r, exit_ms, hits). Skipped: r = 0.

    ``baseline_rules``: see ``baseline_stop_mode`` (what "baseline" means for the stop).
    ``set_rules`` = ``config.json`` ``trade_set_rules``: read only by a retest entry
    (``rebuilt_ladder``). The entry extension (PREREG_entry_targets_2026-12-06.md) acts only when
    the candidate carries one of its keys; a trade refused by the live planned-reward check (a
    companion-set trade, ``trade["refused"]``) is taken only by a candidate that admits it: a
    ``planned_reward`` candidate whose reference ladder passes the live checks, or a
    ``tp2_min_gap_r`` candidate with ``admit_refused`` whose changed ladder passes them
    (``not_admitted`` otherwise).
    """
    def skipped(why: str) -> dict:
        return {"taken": False, "reason": why, "r": 0.0, "exit_ms": None, "hits": 0, "mfe_r": 0.0}

    needs_new_ladder = False  # a refused trade under the gap rule: only its changed ladder can admit it
    if trade.get("refused"):
        if "planned_reward" in cand:
            ref = rebuilt_ladder(trade, trade["entry"], skip_first=True)
            if isinstance(ref, str) or live_checks(trade["sign"], trade["entry"], trade["stop"], ref) is not None:
                return skipped("not_admitted")
        elif cand.get("admit_refused"):
            needs_new_ladder = True
        else:
            return skipped("refused_planned_reward")
    reason = skip_reason(trade, cand, mk)
    if reason:
        return {"taken": False, "reason": reason, "r": 0.0, "exit_ms": None, "hits": 0, "mfe_r": 0.0}
    changed_ladder = cand["tp"]["mode"] != "baseline" or cand["legs"] is not None
    ladder = candidate_ladder(trade, cand, mk) if changed_ladder else [
        (float(p), float(f)) for p, f in trade["ladder"]]
    entry_ms, entry, limit_entry = trade["entry_ms"], trade["entry"], False
    if trade.get("x"):  # the entry extension; a trade without entry detail is left alone
        ent = cand.get("entry")
        if ent and break_distance_r(trade) > ent["max_break_distance_r"]:
            if ent["beyond"] == "skip":
                return skipped("entry_far_from_break")
            fill = retest_fill(mk, trade, ent["retest_bars"])
            if fill is None:
                return skipped("retest_not_filled")
            entry_ms, entry = fill
            rebuilt = rebuilt_ladder(trade, entry, set_rules=set_rules)
            if isinstance(rebuilt, str):
                return skipped(rebuilt)
            ladder, limit_entry, changed_ladder = rebuilt, True, True
        lim = cand.get("limit_entry")  # PREREG_exit_study_2026-12-08.md
        if lim and trade.get("family") in lim["families"]:
            fill = signal_limit_fill(mk, trade)
            if isinstance(fill, str):
                return skipped(fill)
            entry_ms, entry = fill
            rebuilt = rebuilt_ladder(trade, entry, set_rules=set_rules)
            if isinstance(rebuilt, str):
                return skipped(rebuilt)
            ladder, limit_entry, changed_ladder = rebuilt, True, True
        if cand.get("tp2_min_gap_r"):
            rebuilt = rebuilt_ladder(trade, entry, min_gap_r=cand["tp2_min_gap_r"])
            if isinstance(rebuilt, str):
                return skipped(rebuilt)
            if rebuilt != ladder:
                ladder, changed_ladder = rebuilt, True
        place = cand.get("tp_place")  # PREREG_tp_placement_2026-12-09.md
        if place:
            placed = placed_ladder(trade, entry, place["tp1_r"], place["tp2"])
            if isinstance(placed, str):
                return skipped(placed)
            if placed != ladder:
                ladder, changed_ladder = placed, True
    if needs_new_ladder and (not changed_ladder or live_checks(
            trade["sign"], entry, trade["stop"], ladder) is not None):
        return skipped("not_admitted")
    st = cand["stop"]
    if (st["mode"] == "runner" and st.get("fractions") is not None
            and trade.get("family") in st["families"]):  # runner fractions for the families in scope
        fr = adapt_fractions(st["fractions"], len(ladder))
        ladder = [(p, f) for (p, _), f in zip(ladder, fr, strict=True)]
        changed_ladder = True
    if cand.get("tp3_cap_r"):  # PREREG_exit_study_2026-12-08.md
        capped = cap_tp3(ladder, trade, cand["tp3_cap_r"])
        if capped != ladder:
            ladder, changed_ladder = capped, True
    if cand.get("tp1_shift"):  # PREREG_stop_after_tp1_2026-12-04 (V4)
        ladder = shift_tp1(ladder, cand["tp1_shift"])
        changed_ladder = True
    if changed_ladder and cand["enforce_live_checks"] and live_checks(
            trade["sign"], entry, trade["stop"], ladder) is not None:
        return {"taken": False, "reason": "live_checks", "r": 0.0, "exit_ms": None, "hits": 0, "mfe_r": 0.0}
    floor = cand.get("planned_reward_floor")  # PREREG_tp_placement_2026-12-09.md
    if floor and below_planned_reward_floor(trade["sign"], entry, trade["stop"], ladder, floor):
        return skipped("planned_reward_floor")
    mode, structure, runner = cand["stop"]["mode"], None, None
    if mode in ("structure", "runner"):
        if trade.get("family") not in cand["stop"]["families"]:
            mode = "baseline"
        elif mode == "structure":
            structure = cand["stop"]
        else:
            runner = cand["stop"]
    tp2_exit = mode == "tp2_time_exit"  # the family's baseline stop rule plus the time exit
    if tp2_exit:
        mode = "baseline"
    mode = baseline_stop_mode(trade, baseline_rules) if mode == "baseline" else mode
    res = simulate(mk, trade["tf"], trade["sign"], entry_ms, entry, trade["stop"],
                   ladder, stop_mode=mode, x=cand["stop"].get("x", 1.0),
                   trail=trade.get("trail", TRAIL), slip_bps=slip_bps, structure=structure,
                   runner=runner, tp2_exit=tp2_exit,
                   ext_price=mk.ext.get(trade.get("id")) if runner and runner.get("ext_half") else None,
                   limit_entry=limit_entry)
    if res is None:
        return {"taken": False, "reason": "bad_geometry", "r": 0.0, "exit_ms": None, "hits": 0, "mfe_r": 0.0}
    out = {"taken": True, "reason": None, "r": res["r"], "exit_ms": res["exit_ms"],
           "hits": res["hits"], "mfe_r": res["mfe_r"],
           "ladder": ladder, "fills": res["fills"]}  # display only (detail.py); never scored
    if limit_entry:  # display and reports only: where and when the limit filled
        out["entry"], out["entry_ms"] = entry, entry_ms
    return out
