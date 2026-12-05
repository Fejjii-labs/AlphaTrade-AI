"""Extra read-only metrics for PREREG_structure_stops.md, on the DEV set only.

  python -I research/lab/structure_stops_report.py --data <dir>

Replays the harness baseline, the live trial (break-even after TP1 = candidates/stop-be-after-tp1)
and the five structure-stop candidates at the primary slippage (3 bps), and writes
results/structure_stops_dev_extra.{json,md}: paired difference vs both references (all slots and
Nested only), losers saved vs winners cut short, average R given back from the peak on winners,
max drawdown, and per period / coin. It writes no leaderboard row (it decides nothing: the pass
rule is run.py's) and never reads the holdout set.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import numpy as np  # noqa: E402

import schema  # noqa: E402
import stats  # noqa: E402
import store  # noqa: E402
from run import BASELINE, assign_periods, replay_all  # noqa: E402

VARIANTS = {
    "S1": "stop-struct-swing-trade", "S2": "stop-struct-swing-htf", "S3": "stop-struct-step-lock",
    "S4": "stop-struct-range", "S5": "stop-struct-no-be-swing-from-tp2",
}
LIVE = "stop-be-after-tp1"


def paired(a, b, mask) -> dict:
    """b minus a over ``mask``: mean, 95% interval, losers saved / winners cut (vs a)."""
    a, b = np.asarray(a)[mask], np.asarray(b)[mask]
    d = b - a
    m, lo, hi = stats.mean_ci(d)
    saved, cut = (a < 0) & (b > a), (a > 0) & (b < a)
    return {"n": int(mask.sum()), "diff": m, "lo": lo, "hi": hi, "net": float(d.sum()),
            "losers_saved": int(saved.sum()), "losers_saved_r": float(d[saved].sum()),
            "winners_cut": int(cut.sum()), "winners_cut_r": float(d[cut].sum())}


def side(res, mask) -> dict:
    r = np.array([x["r"] for x in res])
    mfe = np.array([x["mfe_r"] for x in res])
    ex = np.array([x["exit_ms"] or 0 for x in res])
    hits = np.array([x["hits"] for x in res])
    win = mask & (r > 0)
    return {"r_per_trade": float(r[mask].mean()), "net_r": float(r[mask].sum()),
            "win_rate": float((r[mask] > 0).mean()),
            "giveback_winners": float((mfe[win] - r[win]).mean()) if win.any() else 0.0,
            "peak_winners": float(mfe[win].mean()) if win.any() else 0.0,
            "max_dd": stats.max_drawdown(r[mask], ex[mask]),
            "reached_tp2": int((hits[mask] >= 2).sum())}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", required=True)
    a = ap.parse_args()
    config, _ = store.load_config(os.path.join(HERE, "config.json"))
    trades, set_sha = store.load_trade_set(a.data, "dev", config)  # dev only, manifest-checked
    periods = config["sets"]["dev"]["periods"]
    trades, labels, _ = assign_periods(trades, periods)
    slip = config["primary_slippage_bps"]
    cands = {"base": BASELINE,
             "live": schema.load_candidate(os.path.join(HERE, "candidates", f"{LIVE}.json"))}
    for k, cid in VARIANTS.items():
        cands[k] = schema.load_candidate(os.path.join(HERE, "candidates", f"{cid}.json"))
    markets: dict = {}
    rules = config.get("baseline_rules")  # the baseline is the config's (version 2: D-line no break-even)
    res = {k: replay_all(trades, c, a.data, [slip], markets, rules)[slip] for k, c in cands.items()}
    r = {k: np.array([x["r"] for x in v]) for k, v in res.items()}
    labels = np.array(labels)
    fam = np.array([t["family"] for t in trades])
    coin = np.array([t["symbol"] for t in trades])
    allm, nest = np.ones(len(trades), bool), fam == "nested"
    out = {"set_sha12": set_sha[:12], "slippage_bps": slip, "slots": len(trades),
           "nested_slots": int(nest.sum()), "sides": {}, "vs": {}}
    for k in res:
        out["sides"][k] = {"all": side(res[k], allm), "nested": side(res[k], nest)}
    for k in ["live", *VARIANTS]:
        block = {}
        for ref in ("base", "live"):
            if k == ref:
                continue
            block[ref] = {"all": paired(r[ref], r[k], allm), "nested": paired(r[ref], r[k], nest),
                          "by_period": {p: paired(r[ref], r[k], nest & (labels == p))
                                        for p in sorted(set(labels)) if (nest & (labels == p)).any()},
                          "by_coin": {c: paired(r[ref], r[k], nest & (coin == c))
                                      for c in sorted(set(coin))}}
        out["vs"][k] = block
    path = os.path.join(HERE, "results", "structure_stops_dev_extra")
    with open(path + ".json", "w") as handle:
        json.dump(out, handle, sort_keys=True, indent=1)
    with open(path + ".md", "w") as handle:
        handle.write(markdown(out))
    print(markdown(out))
    return 0


def f(x, d=3):
    return f"{x:+.{d}f}"


def markdown(o: dict) -> str:
    s = o["sides"]
    lines = [f"# Structure stops: extra dev metrics ({o['slippage_bps']} bps, set `{o['set_sha12']}`)",
             "", f"{o['slots']} slots, {o['nested_slots']} Nested (the rules apply to Nested only). "
             "Read-only; the pass rule is run.py's. Give-back = mean over winners of "
             "(best excursion in R while open - net R).", "",
             "| Rule | Nested R/trade | Nested net R | win rate | maxDD (all) | maxDD (Nested) "
             "| reached TP2 | avg peak R (winners) | avg give-back R (winners) |",
             "|---|---|---|---|---|---|---|---|---|"]
    for k, v in s.items():
        n = v["nested"]
        lines.append(f"| {k} | {f(n['r_per_trade'])} | {f(n['net_r'], 1)} | {n['win_rate']:.1%} | "
                     f"{v['all']['max_dd']:.1f} | {n['max_dd']:.1f} | {n['reached_tp2']} | "
                     f"{n['peak_winners']:.2f} | {n['giveback_winners']:.2f} |")
    for ref, title in (("base", "harness baseline (no break-even)"),
                       ("live", "live trial (break-even after TP1)")):
        lines += ["", f"## Versus the {title}", "",
                  "| Rule | diff/slot all [95%] | diff/trade Nested [95%] | Nested net R | losers saved "
                  "(R) | winners cut short (R) |", "|---|---|---|---|---|---|"]
        for k, v in o["vs"].items():
            if ref not in v:
                continue
            a, n = v[ref]["all"], v[ref]["nested"]
            lines.append(f"| {k} | {f(a['diff'])} [{f(a['lo'])}, {f(a['hi'])}] | {f(n['diff'])} "
                         f"[{f(n['lo'])}, {f(n['hi'])}] | {f(n['net'], 1)} | {n['losers_saved']} "
                         f"({f(n['losers_saved_r'], 1)}) | {n['winners_cut']} ({f(n['winners_cut_r'], 1)}) |")
        for key, title2 in (("by_period", "period"), ("by_coin", "coin")):
            groups = sorted({g for v in o["vs"].values() if ref in v for g in v[ref][key]})
            lines += ["", f"Nested diff per trade by {title2}:", "",
                      "| Rule | " + " | ".join(groups) + " |", "|---" * (len(groups) + 1) + "|"]
            for k, v in o["vs"].items():
                if ref in v:
                    lines.append(f"| {k} | " + " | ".join(
                        f"{f(v[ref][key][g]['diff'])} (n={v[ref][key][g]['n']})" for g in groups) + " |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
