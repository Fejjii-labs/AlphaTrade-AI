"""Trade sets, step 2: build ``<data>/trades/<set>.json`` + manifest.json. Owner/maintainer only.

  python -I research/lab/build_trades.py --data <dir> --set dev|holdout [--live live_trades.json]

Reads ``<data>/signals/*.json`` (signals.py: the bot's own Nested / D-line detectors) and the
candles, builds every trade with its baseline (live-rules) exits, applies one position per coin
and family (taken in time order; a signal while the baseline position is open is skipped),
stores the baseline R at 0/3/5 bps in ``recorded_r``, and writes the set and its SHA-256 into
manifest.json. The runner refuses a set that does not match the manifest. Agents never run this.

Baseline exits (assumptions about live, as in docs/strategies/nested_fresh_check_2026-12-02.md):
- nested: market entry at the next candle's open; TP1 at 0.75R (15%); TP2 (50%) and TP3 (20%)
  at the first of the measured move / 4x higher-timeframe swing; no break-even; 15% runner
  trails the last 5 closed candles;
- dline: market entry at the next candle's open; the detector's own ladder; runner trails 5
  candles; refused when reward:risk to TP2 is below 2 at the quote. Each trade stores ``be: true``
  (the first assumption: break-even after TP1). Live has it off, so ``config.json`` version 2
  overrides the flag (``baseline_rules``); ``recorded_r`` and the one-position rule of a set built
  from now on follow the config. The dev set ``ef7c37ad19a1`` was built before that, with
  break-even on for D-line.
Every trade must also pass the live pre-trade checks (bt3y_common.live_checks).

Set version 2 (PREREG_trade_set_v2_2026-12-05.md; ``config.json`` ``trade_set_rules``, config
version 3) adds the live entry rules the first sets did not apply: one position per coin across
both families, Nested 15m only with the 4h trend (``trend_4h_live``), Nested TP2/TP3 swings read
from the 256 trigger candles the bot reads (``htf_levels_live``), and D-line stops at least 1.5%
of the entry away. Without ``trade_set_rules`` the build is the version 1 build. Next to the set
it writes ``<set file stem>_build.json``: counts only (signals, why they were dropped, trades per
family / timeframe / coin / period), never an outcome. Register the printed fingerprint in
``trade_sets.json``; the runner refuses a set that is not registered there.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from bisect import bisect_left, bisect_right
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "backtests"))

import store  # noqa: E402
from bt3y_common import HTF, MIN, TF_MIN, TICK, live_checks, pivot_levels  # noqa: E402
from bt3y_simulate import ladder_for  # noqa: E402
from replay import Market, baseline_stop_mode, simulate  # noqa: E402
from run import ms_of  # noqa: E402

NESTED_STAGES = {"N2", "N3", "N4_PLUS"}  # live: N2 and later


def iso_ms(text: str) -> int:
    return int(datetime.fromisoformat(text).timestamp() * 1000)


def trend_4h_live(h4: dict, ms: int, read_bars: int = 150, period: int = 50,
                  need_full_read: bool = True) -> int:
    """The live 4h trend at ``ms`` (backend ``services/nested_htf_trend.htf_trend``): +1 / -1 / 0.

    The last ``read_bars`` 4h candles closed by ``ms``; EMA-``period`` seeded with the first close
    and run over all of them; +1 when the last close is above it, -1 otherwise. 0 (unknown, so no
    trade) with fewer than ``read_bars`` closed candles: live asks its market source for at least
    that many (``governed_blofin_demo._nested_trend_refusal``, ``min_final_bars=TREND_READ_BARS``)
    and treats a failed read as an unknown trend.
    """
    end = bisect_right(h4["t"], ms - TF_MIN["4h"] * MIN)  # candles with close time <= ms
    closes = [float(c) for c in h4["c"][max(0, end - read_bars):end]]
    if len(closes) < (max(read_bars, period + 1) if need_full_read else period + 1):
        return 0
    smoothing, ema = 2.0 / (period + 1), closes[0]
    for close in closes:
        ema = ema + smoothing * (close - ema)
    return 1 if closes[-1] > ema else -1


def htf_levels_live(b: dict, tf: str, ms: int, sign: int, window: int = 256, factor: int = 4,
                    width: int = 2) -> list[float]:
    """Swing highs (long) / lows (short) of the chart ``factor`` x up, built as live builds them.

    Backend ``services/automated_paper_loop.htf_swing_levels`` on the ``window`` trigger candles
    closed by ``ms``: ``factor`` consecutive candles starting on a UTC boundary of the higher chart
    make one higher candle, incomplete groups are dropped, and a swing needs ``width`` higher
    candles on each side. Oldest first.
    """
    step = TF_MIN[tf] * MIN
    end = bisect_right(b["t"], ms - step)
    lo = max(0, end - window)
    t, high, low = b["t"][lo:end], b["h"][lo:end], b["l"][lo:end]
    block, highs, lows, i = step * factor, [], [], 0
    while i + factor <= len(t):
        if int(t[i]) % block or any(int(t[i + k]) != int(t[i]) + step * k for k in range(factor)):
            i += 1
            continue
        highs.append(float(high[i:i + factor].max()))
        lows.append(float(low[i:i + factor].min()))
        i += factor
    values = highs if sign > 0 else [-x for x in lows]
    swings = [values[j] for j in range(width, len(values) - width)
              if values[j] > max(*values[j - width:j], *values[j + 1:j + width + 1])]
    return swings if sign > 0 else [-v for v in swings]


def build_one(row: dict, mk: Market, rules: dict | None = None):
    """Signal row -> trade dict (without recorded_r), or None when it is not tradable."""
    return build_one_reason(row, mk, rules)[0]


def build_one_reason(row: dict, mk: Market, rules: dict | None = None):
    """(trade or None, reason it was dropped or None). ``rules`` = config ``trade_set_rules``."""
    trade = _build(row, mk, rules)
    return (None, trade) if isinstance(trade, str) else (trade, None)


def _build(row: dict, mk: Market, rules: dict | None):
    tf, family = row["timeframe"], row["family"]
    fam = (rules or {}).get(family, {})
    if rules and tf not in fam["timeframes"]:
        return "timeframe_not_live"
    sign = 1 if row["direction"] == "long" else -1
    b = mk.bars[tf]
    sig_ms = iso_ms(row["detected_at"])
    i = bisect_left(b["t"], sig_ms)
    if i >= len(b["t"]) or b["t"][i] != sig_ms:
        return "no_next_candle"  # end of data or a gap
    market, tick, stop = float(b["o"][i]), TICK[row["symbol"]], float(row["stop"])
    risk = (market - stop) * sign
    if risk <= 0:
        return "entry_beyond_stop"
    if family == "nested":
        if row.get("stage") not in (set(fam["stages"]) if rules else NESTED_STAGES):
            return "nested_stage_below_minimum"
        if rules and tf in fam["trend_4h_timeframes"] and trend_4h_live(
                mk.bars["4h"], sig_ms, fam["trend_4h_read_bars"],
                need_full_read=fam["trend_4h_unknown_below_read_bars"]) != sign:
            return "nested_against_4h_trend"
        if rules:  # as live: swings of the 4x chart built from the trigger candles the bot reads
            htf = htf_levels_live(b, tf, sig_ms, sign, fam["htf_swing_trigger_candles"])
        else:
            htf = pivot_levels(mk.bars[HTF[tf]], HTF[tf], sig_ms, sign)
        ladder = ladder_for(sign, market, stop, market + sign * 0.75 * risk,
                            [float(row["target"]), *htf], [], tick)
        be = False
    else:
        ladder = [(float(p), float(f)) for p, f in row["targets"]]
        if len(ladder) < 2 or (ladder[1][0] - market) * sign < fam.get("min_reward_risk_tp2", 2) * risk:
            return "dline_reward_risk_below_minimum"
        if rules and risk * 100 < market * fam["min_stop_distance_percent"]:
            return "dline_stop_too_close_for_fees"
        be = True
    if live_checks(sign, market, stop, ladder) is not None:
        return "live_checks"
    return {"id": f"{family}-{row['symbol']}-{tf}-{sig_ms}-{row['direction']}", "source": "hist",
            "family": family, "symbol": row["symbol"], "tf": tf, "sign": sign, "signal_ms": sig_ms,
            "entry_ms": sig_ms, "entry": market, "stop": stop,
            "ladder": [[p, f] for p, f in ladder], "be": be, "trail": 5, "stage": row.get("stage")}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", required=True)
    ap.add_argument("--set", required=True, choices=["dev", "holdout"], dest="set_name")
    ap.add_argument("--live", help="live_trades.json from export_live.py (dev set only)")
    ap.add_argument("--config", default=os.path.join(HERE, "config.json"))
    a = ap.parse_args()
    config, _ = store.load_config(a.config)
    spec = config["sets"][a.set_name]
    hist = [p for p in spec["periods"] if p["source"] == "hist"]
    lo, hi = min(ms_of(p["from"]) for p in hist), max(ms_of(p["to"]) for p in hist)
    rows = []
    for path in sorted(glob.glob(os.path.join(a.data, "signals", "*.json"))):
        with open(path) as handle:
            rows += json.load(handle)
    rows.sort(key=lambda r: (r["detected_at"], r["timeframe"], r["direction"], r["family"]))
    markets, trades, busy_until = {}, [], {}
    rules = config.get("baseline_rules")  # recorded_r and the one-position rule use the config baseline
    set_rules = config.get("trade_set_rules")  # None = the version 1 build
    per_coin = bool(set_rules) and set_rules["one_position_per"] == "coin"
    stats = {"signals": 0, "not_tradable": 0, "overlap_skipped": 0}
    dropped: dict = {}  # "<family> <timeframe>" -> reason -> count

    def drop(row, reason):
        cell = dropped.setdefault(f"{row['family']} {row['timeframe']}", {})
        cell[reason] = cell.get(reason, 0) + 1
    for row in rows:
        sig = iso_ms(row["detected_at"])
        if not lo <= sig < hi:
            continue
        stats["signals"] += 1
        sym = row["symbol"]
        if sym not in markets:
            markets[sym] = Market.load(a.data, sym)
        t, reason = build_one_reason(row, markets[sym], set_rules)
        if t is None:
            stats["not_tradable"] += 1
            drop(row, reason)
            continue
        key = sym if per_coin else (t["family"], sym)
        if t["entry_ms"] < busy_until.get(key, 0):
            stats["overlap_skipped"] += 1
            drop(row, "position_open_on_coin" if per_coin else "position_open_on_coin_and_family")
            continue
        t["recorded_r"] = {}
        for s in config["slippage_bps"]:
            res = simulate(markets[sym], t["tf"], t["sign"], t["entry_ms"], t["entry"], t["stop"],
                           t["ladder"], stop_mode=baseline_stop_mode(t, rules), trail=t["trail"],
                           slip_bps=s)
            if res is None:
                drop(row, "not_replayable")
                break
            t["recorded_r"][str(s)] = round(res["r"], 6)
            if s == 0:
                busy_until[key] = res["exit_ms"]
        else:
            trades.append(t)
    if a.live:
        if a.set_name != "dev":
            print("--live only goes into the dev set", file=sys.stderr)
            return 2
        with open(a.live) as handle:
            live = json.load(handle)
        trades += live
        stats["live_added"] = len(live)
    out_dir = os.path.join(a.data, "trades")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, spec["file"])
    with open(path, "w") as handle:
        json.dump(trades, handle, sort_keys=True)
    manifest_path = os.path.join(out_dir, "manifest.json")
    manifest = json.load(open(manifest_path)) if os.path.exists(manifest_path) else {}
    manifest[spec["file"]] = store.sha256_file(path)
    with open(manifest_path, "w") as handle:
        json.dump(manifest, handle, indent=1)
    counts = {"family": {}, "timeframe": {}, "coin": {}, "period": {}, "family_timeframe": {}}
    spans = [(p["name"], p["source"], ms_of(p["from"]), ms_of(p["to"])) for p in spec["periods"]]
    for t in trades:
        period = next((n for n, src, a0, b0 in spans if src == t["source"] and a0 <= t["signal_ms"] < b0), "-")
        for group, label in (("family", t["family"]), ("timeframe", t["tf"]), ("coin", t["symbol"]),
                             ("period", period), ("family_timeframe", f"{t['family']} {t['tf']}")):
            counts[group][label] = counts[group].get(label, 0) + 1
    summary = {"set": a.set_name, "file": spec["file"], "sha256": manifest[spec["file"]],
               "set_version": spec.get("set_version", 1), "trades": len(trades), "stats": stats,
               "dropped": dropped, "counts": counts}  # counts only: never an outcome
    with open(os.path.join(out_dir, os.path.splitext(spec["file"])[0] + "_build.json"), "w") as handle:
        json.dump(summary, handle, indent=1, sort_keys=True)
    print(f"{a.set_name}: {len(trades)} trades written to {path}; {stats}; sha {manifest[spec['file']][:12]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
