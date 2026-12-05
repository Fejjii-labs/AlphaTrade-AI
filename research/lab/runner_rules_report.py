"""Extra read-only metrics for PREREG_runner_rules.md, on the DEV set only.

  python -I research/lab/runner_rules_report.py --data <dir>

Replays the harness baseline (no break-even), the live trial (break-even after TP1 =
candidates/stop-be-after-tp1) and the six runner-rule candidates at the primary slippage (3 bps),
and writes results/runner_rules_dev_extra.{json,md}: R per Nested trade with its 95% interval, the
paired difference vs both references (all slots and Nested only, by period and by coin), max
drawdown, and for Nested trades that reached TP2 the average R given back from the best open profit,
plus how often a trade whose best open profit reached +1R ended at or below break-even (net R <= 0).
It writes no leaderboard row (the pass rule is run.py's) and never reads the holdout set.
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
    "R1": "runner-swing-x4", "R1-BE": "runner-swing-x4-be",
    "R2": "runner-swing-from-tp2", "R2-BE": "runner-swing-from-tp2-be",
    "R3": "runner-giveback-lock", "R3-BE": "runner-giveback-lock-be",
}
LIVE = "stop-be-after-tp1"


def paired(a, b, mask) -> dict:
    """b minus a over ``mask``: mean, 95% interval, net, losers saved / winners cut (vs a)."""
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
    m, lo, hi = stats.mean_ci(r[mask])
    tp2 = mask & (hits >= 2)
    up1 = mask & (mfe >= 1.0)
    return {"r_per_trade": m, "r_lo": lo, "r_hi": hi, "net_r": float(r[mask].sum()),
            "win_rate": float((r[mask] > 0).mean()), "max_dd": stats.max_drawdown(r[mask], ex[mask]),
            "reached_tp2": int(tp2.sum()),
            "tp2_peak": float(mfe[tp2].mean()) if tp2.any() else 0.0,
            "tp2_kept": float(r[tp2].mean()) if tp2.any() else 0.0,
            "tp2_giveback": float((mfe[tp2] - r[tp2]).mean()) if tp2.any() else 0.0,
            "reached_1r": int(up1.sum()),
            "reached_1r_ended_le_0": int((up1 & (r <= 0)).sum()),
            "reached_1r_ended_le_0_share": float((r[up1] <= 0).mean()) if up1.any() else 0.0}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", required=True)
    a = ap.parse_args()
    config, _ = store.load_config(os.path.join(HERE, "config.json"))
    trades, set_sha = store.load_trade_set(a.data, "dev", config)  # dev only, manifest-checked
    trades, labels, _ = assign_periods(trades, config["sets"]["dev"]["periods"])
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
    path = os.path.join(HERE, "results", "runner_rules_dev_extra")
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
    lines = [f"# Runner rules: extra dev metrics ({o['slippage_bps']} bps, set `{o['set_sha12']}`)",
             "", f"{o['slots']} slots, {o['nested_slots']} Nested (the rules apply to Nested only). "
             "Read-only; the pass rule is run.py's. Best open profit = best 1-minute high (long) / "
             "low (short) between entry and exit, in R of the initial risk. Give-back = best open "
             "profit - net R.", "",
             "| Rule | Nested R/trade [95%] | Nested net R | win rate | maxDD (all) | maxDD (Nested) "
             "| reached TP2 | TP2: avg best R | TP2: avg kept R | TP2: avg give-back R "
             "| reached +1R | of those, ended <= 0 |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for k, v in s.items():
        n = v["nested"]
        lines.append(f"| {k} | {f(n['r_per_trade'])} [{f(n['r_lo'])}, {f(n['r_hi'])}] | "
                     f"{f(n['net_r'], 1)} | {n['win_rate']:.1%} | {v['all']['max_dd']:.1f} | "
                     f"{n['max_dd']:.1f} | {n['reached_tp2']} | {n['tp2_peak']:.2f} | "
                     f"{n['tp2_kept']:.2f} | {n['tp2_giveback']:.2f} | {n['reached_1r']} | "
                     f"{n['reached_1r_ended_le_0']} ({n['reached_1r_ended_le_0_share']:.1%}) |")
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
            lines += ["", f"Nested diff per trade by {title2} [95%]:", "",
                      "| Rule | " + " | ".join(groups) + " |", "|---" * (len(groups) + 1) + "|"]
            for k, v in o["vs"].items():
                if ref in v:
                    lines.append(f"| {k} | " + " | ".join(
                        f"{f(v[ref][key][g]['diff'])} [{f(v[ref][key][g]['lo'], 2)}, "
                        f"{f(v[ref][key][g]['hi'], 2)}] (n={v[ref][key][g]['n']})" for g in groups) + " |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
