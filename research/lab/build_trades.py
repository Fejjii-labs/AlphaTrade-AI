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
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from bisect import bisect_left
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "backtests"))

import store  # noqa: E402
from bt3y_common import HTF, TICK, live_checks, pivot_levels  # noqa: E402
from bt3y_simulate import ladder_for  # noqa: E402
from replay import Market, baseline_stop_mode, simulate  # noqa: E402
from run import ms_of  # noqa: E402

NESTED_STAGES = {"N2", "N3", "N4_PLUS"}  # live: N2 and later


def iso_ms(text: str) -> int:
    return int(datetime.fromisoformat(text).timestamp() * 1000)


def build_one(row: dict, mk: Market):
    """Signal row -> trade dict (without recorded_r), or None when it is not tradable."""
    tf, family = row["timeframe"], row["family"]
    sign = 1 if row["direction"] == "long" else -1
    b = mk.bars[tf]
    sig_ms = iso_ms(row["detected_at"])
    i = bisect_left(b["t"], sig_ms)
    if i >= len(b["t"]) or b["t"][i] != sig_ms:
        return None  # no next candle (end of data or a gap)
    market, tick, stop = float(b["o"][i]), TICK[row["symbol"]], float(row["stop"])
    risk = (market - stop) * sign
    if risk <= 0:
        return None
    if family == "nested":
        if row.get("stage") not in NESTED_STAGES:
            return None
        htf = pivot_levels(mk.bars[HTF[tf]], HTF[tf], sig_ms, sign)
        ladder = ladder_for(sign, market, stop, market + sign * 0.75 * risk,
                            [float(row["target"]), *htf], [], tick)
        be = False
    else:
        ladder = [(float(p), float(f)) for p, f in row["targets"]]
        if len(ladder) < 2 or (ladder[1][0] - market) * sign < 2 * risk:
            return None
        be = True
    if live_checks(sign, market, stop, ladder) is not None:
        return None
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
    rows.sort(key=lambda r: (r["detected_at"], r["timeframe"], r["direction"]))
    markets, trades, busy_until = {}, [], {}
    rules = config.get("baseline_rules")  # recorded_r and the one-position rule use the config baseline
    stats = {"signals": 0, "not_tradable": 0, "overlap_skipped": 0}
    for row in rows:
        sig = iso_ms(row["detected_at"])
        if not lo <= sig < hi:
            continue
        stats["signals"] += 1
        sym = row["symbol"]
        if sym not in markets:
            markets[sym] = Market.load(a.data, sym)
        t = build_one(row, markets[sym])
        if t is None:
            stats["not_tradable"] += 1
            continue
        key = (t["family"], sym)
        if t["entry_ms"] < busy_until.get(key, 0):
            stats["overlap_skipped"] += 1
            continue
        t["recorded_r"] = {}
        for s in config["slippage_bps"]:
            res = simulate(markets[sym], t["tf"], t["sign"], t["entry_ms"], t["entry"], t["stop"],
                           t["ladder"], stop_mode=baseline_stop_mode(t, rules), trail=t["trail"],
                           slip_bps=s)
            if res is None:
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
    print(f"{a.set_name}: {len(trades)} trades written to {path}; {stats}; sha {manifest[spec['file']][:12]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
