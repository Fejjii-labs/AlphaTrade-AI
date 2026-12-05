"""Losing-trade diagnostics of the BASELINE on the dev set (read this before writing a hypothesis).

  python -I research/lab/losers.py --data <dir>

Replays the baseline (live rules) on the dev set at the primary slippage and tabulates the
losers: by coin, family, timeframe, UTC hour block, 4h-trend alignment, volatility tercile,
stop distance, distance to the nearest opposing 1h level, and by how far the trade went in
favour before it lost (MFE, in R). Writes results/losers_dev.md and .json (losers_dev_v<n>.* from set version 2). The holdout is never
read here. Deterministic; no network.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import run as runner  # noqa: E402
import store  # noqa: E402
from replay import Market, replay_trade, swing_levels, trend_4h, vol_percentile  # noqa: E402


def bucket(x, edges, labels):
    for e, lab in zip(edges, labels, strict=False):
        if x < e:
            return lab
    return labels[-1]


def features(t, mk, res):
    entry, stop, sign, ms = t["entry"], t["stop"], t["sign"], t["signal_ms"]
    risk = (entry - stop) * sign
    tr = trend_4h(mk, ms)
    vp = vol_percentile(mk, ms)
    ahead = [(p - entry) * sign / risk for p in swing_levels(mk, t["tf"], "1h", ms, sign) if (p - entry) * sign > 0]
    return {
        "coin": t["symbol"], "family": t["family"], "timeframe": t["tf"],
        "hour_utc": f"{(ms // 3_600_000) % 24 // 6 * 6:02d}-{(ms // 3_600_000) % 24 // 6 * 6 + 5:02d}h",
        "4h_trend": "unknown" if tr == 0 else ("with trade" if tr == sign else "against trade"),
        "volatility": "unknown" if vp is None else bucket(vp, (33, 67), ("low", "mid", "high")),
        "stop_distance": bucket(risk / entry * 100, (0.5, 1, 2), ("<0.5%", "0.5-1%", "1-2%", ">2%")),
        "next_1h_level_ahead": "none" if not ahead else bucket(min(ahead), (1, 2, 4), ("<1R", "1-2R", "2-4R", ">4R")),
        "best_move_before_exit": bucket(res["mfe_r"], (0.25, 0.75, 1.5), ("<0.25R", "0.25-0.75R", "0.75-1.5R", ">1.5R")),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", default=os.path.join(HERE, "results"))
    a = ap.parse_args()
    config, _ = store.load_config(os.path.join(HERE, "config.json"))
    try:
        trades, sha = store.load_trade_set(a.data, "dev", config)
    except store.LabError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    trades, labels, _ = runner.assign_periods(trades, config["sets"]["dev"]["periods"])
    slip = config["primary_slippage_bps"]
    markets, rows = {}, []
    for t in trades:
        mk = markets.setdefault(t["symbol"], Market.load(a.data, t["symbol"]))
        res = replay_trade(t, runner.BASELINE, mk, slip, config.get("baseline_rules"))
        rows.append((features(t, mk, res), res["r"]))
    n, losers = len(rows), [r for _, r in rows if r < 0]
    out = {"set_sha256": sha, "slippage_bps": slip, "trades": n, "losers": len(losers),
           "loser_net_r": float(sum(losers)), "net_r": float(sum(r for _, r in rows)), "tables": {}}
    md = [f"# Baseline losing trades on dev (set `{sha[:12]}`, {slip} bps)", "",
          f"{n} trades, {len(losers)} losers ({len(losers) / n:.1%}); net R {out['net_r']:+.1f}; "
          f"losers' R {out['loser_net_r']:+.1f}.", ""]
    for dim in rows[0][0]:
        agg = {}
        for f, r in rows:
            g = agg.setdefault(f[dim], [0, 0, 0.0, 0.0])
            g[0] += 1
            g[1] += int(r < 0)
            g[2] += float(r) if r < 0 else 0.0
            g[3] += float(r)
        out["tables"][dim] = {k: {"trades": v[0], "losers": v[1], "loser_r": v[2], "net_r": v[3]}
                              for k, v in sorted(agg.items())}
        md += [f"| {dim} | trades | losers | loss rate | losers' R | net R |", "|---|---|---|---|---|---|"]
        md += [f"| {k} | {v[0]} | {v[1]} | {v[1] / v[0]:.0%} | {v[2]:+.1f} | {v[3]:+.1f} |"
               for k, v in sorted(agg.items())]
        md.append("")
    os.makedirs(a.out, exist_ok=True)
    version = config["sets"]["dev"].get("set_version")  # set version 2 and later: own files, so
    stem = "losers_dev" if version is None else f"losers_dev_v{version}"  # the v1 report is kept
    with open(os.path.join(a.out, f"{stem}.json"), "w") as handle:
        json.dump(out, handle, sort_keys=True, separators=(",", ":"))
    text = "\n".join(md)
    with open(os.path.join(a.out, f"{stem}.md"), "w") as handle:
        handle.write(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
