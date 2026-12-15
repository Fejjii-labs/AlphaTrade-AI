"""Favourable-excursion report of the BASELINE trades on dev (descriptive only, no pass/fail).

  python -I research/lab/excursion_report.py --data <dir>

Owner-confirmed exit study of 8 Dec 2026 (PREREG_exit_study_2026-12-08.md, item d). For every
dev v2 trade: how far price went for the trade before it came back to the ORIGINAL stop (the
favourable excursion, in R of the trade), whatever the ladder did. Measured on 1-minute bars
from the entry minute up to (not including) the first minute that touches the initial stop, and
at most 30 days. Tabulated per strategy (family and timeframe), for baseline winners and losers
apart (baseline net R at the primary slippage), next to where the trade's own targets sat.
It reads the dev set only (the registered fingerprint); the holdout is never read. Writes
``results/excursion_dev_v2.md`` and ``.json``. Deterministic; no network.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import run as runner  # noqa: E402
import store  # noqa: E402
from replay import Market, replay_trade  # noqa: E402

HORIZON_MIN = 30 * 24 * 60  # at most 30 days after the entry
REACH = (0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 5.0)  # R levels: share of trades that got there before the stop


def excursion(t: dict, mk: Market) -> tuple[float, bool]:
    """(best move for the trade before the initial stop, in R; True when the stop was touched)."""
    M, sign, entry, stop = mk.M, t["sign"], t["entry"], t["stop"]
    risk = (entry - stop) * sign
    a = M.index(t["entry_ms"])
    b = min(M.n, a + HORIZON_MIN)
    adverse = (M.l[a:b] <= stop) if sign > 0 else (M.h[a:b] >= stop)
    k = int(adverse.argmax()) if len(adverse) else 0
    hit = bool(len(adverse) and adverse[k])
    end = a + k if hit else b
    seg = M.h[a:end] if sign > 0 else M.l[a:end]
    if not len(seg) or np.isnan(seg).all():
        return 0.0, hit
    best = np.nanmax(seg) if sign > 0 else np.nanmin(seg)
    return max(0.0, float((best - entry) * sign / risk)), hit


def target_r(t: dict) -> list[float]:
    sign, entry, stop = t["sign"], t["entry"], t["stop"]
    risk = (entry - stop) * sign
    return [(float(p) - entry) * sign / risk for p, _ in t["ladder"]]


def summarize(rows: list[dict]) -> dict:
    if not rows:
        return {"n": 0}
    mfe = np.array([r["mfe"] for r in rows])
    out = {"n": len(rows), "net_r": round(float(sum(r["r"] for r in rows)), 1),
           "p25": round(float(np.percentile(mfe, 25)), 2), "median": round(float(np.median(mfe)), 2),
           "p75": round(float(np.percentile(mfe, 75)), 2), "p90": round(float(np.percentile(mfe, 90)), 2),
           "reach": {str(x): round(float(np.mean(mfe >= x)) * 100, 1) for x in REACH}}
    for i, name in ((1, "tp2"), (2, "tp3")):
        have = [r for r in rows if len(r["targets"]) > i]
        out[f"{name}_median_r"] = round(float(np.median([r["targets"][i] for r in have])), 2) if have else None
        out[f"reached_{name}_level"] = (round(float(np.mean([r["mfe"] >= r["targets"][i] for r in have])) * 100, 1)
                                        if have else None)
        out[f"with_{name}"] = len(have)
    out["tp1_median_r"] = round(float(np.median([r["targets"][0] for r in rows])), 2)
    out["reached_tp1_level"] = round(float(np.mean([r["mfe"] >= r["targets"][0] for r in rows])) * 100, 1)
    return out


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
    trades, _, _ = runner.assign_periods(trades, config["sets"]["dev"]["periods"])
    slip, rules, markets, rows = config["primary_slippage_bps"], config["baseline_rules"], {}, []
    for t in trades:
        if t["symbol"] not in markets:
            markets[t["symbol"]] = Market.load(a.data, t["symbol"])
        mk = markets[t["symbol"]]
        res = replay_trade(t, runner.BASELINE, mk, slip, rules)
        mfe, hit = excursion(t, mk)
        rows.append({"strategy": f"{t['family']} {t['tf']}", "r": res["r"], "hits": res["hits"],
                     "mfe": mfe, "stopped": hit, "targets": target_r(t)})
    groups: dict = {"all": rows}
    for s in sorted({r["strategy"] for r in rows}):
        groups[s] = [r for r in rows if r["strategy"] == s]
    table = {}
    for name, g in groups.items():
        table[name] = {"all": summarize(g), "winners": summarize([r for r in g if r["r"] > 0]),
                       "losers": summarize([r for r in g if r["r"] <= 0])}
    hits = {name: {str(h): sum(1 for r in g if r["hits"] == h) for h in range(4)} for name, g in groups.items()}
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "excursion_dev_v2.json"), "w") as handle:
        json.dump({"set_sha256": sha, "slippage_bps": slip, "horizon_days": HORIZON_MIN // 1440,
                   "groups": table, "targets_filled": hits}, handle, indent=1, sort_keys=True)
    lines = [f"# Favourable excursion of the baseline trades on dev (set `{sha[:12]}`, {slip} bps)", "",
             "Descriptive only: no pass/fail, nothing is chosen from it automatically. Excursion = the",
             "best move for the trade, in R, before price came back to the ORIGINAL stop (1-minute bars,",
             "at most 30 days), whatever the ladder did. Winner / loser = baseline net R above / at or",
             "below zero. Reach = share of trades whose excursion got at least that far.", ""]
    head = "| group | side | trades | net R | p25 | median | p75 | p90 | " + \
        " | ".join(f">={x}R" for x in REACH) + " | TP1 med R / reached | TP2 med R / reached | TP3 med R / reached |"
    lines += [head, "|" + "---|" * (head.count("|") - 1)]
    for name, sides in table.items():
        for side in ("all", "winners", "losers"):
            s = sides[side]
            if not s["n"]:
                continue
            def lvl(k, s=s):
                m, rch = s.get(f"{k}_median_r"), s.get(f"reached_{k}_level")
                return "-" if m is None else f"{m:.2f} / {rch:.0f}%"
            lines.append(f"| {name} | {side} | {s['n']} | {s['net_r']:+.1f} | {s['p25']:.2f} | {s['median']:.2f} | "
                         f"{s['p75']:.2f} | {s['p90']:.2f} | " +
                         " | ".join(f"{s['reach'][str(x)]:.0f}%" for x in REACH) +
                         f" | {lvl('tp1')} | {lvl('tp2')} | {lvl('tp3')} |")
    lines += ["", "Targets filled by the baseline (count of trades by number of targets hit):", "",
              "| group | 0 | 1 | 2 | 3 |", "|---|---|---|---|---|"]
    for name, h in hits.items():
        lines.append(f"| {name} | {h['0']} | {h['1']} | {h['2']} | {h['3']} |")
    with open(os.path.join(a.out, "excursion_dev_v2.md"), "w") as handle:
        handle.write("\n".join(lines) + "\n")
    print(f"{len(rows)} trades; written excursion_dev_v2.md / .json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
