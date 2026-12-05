"""Extra read-only metrics for PREREG_exit_ideas_2026-12-03.md, on the DEV set only.

  python -I research/lab/exit_ideas_report.py --data <dir>

Replays the harness baseline (break-even off, the live setting) and the four exit ideas (A bigger
runner, B 3x ATR trail, C half-runner at the 1.618 extension, D 12-candle time stop) at the primary
slippage (3 bps) and writes results/exit_ideas_dev_extra.{json,md}: R per trade with its 95%
interval and the paired difference vs the baseline (all slots and Nested only, Nested by period and
by coin), give-back on Nested trades that reached TP2, capture of big moves (best open profit >= 5R),
and how often each rule acted. It writes no leaderboard row and never reads the holdout set.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import numpy as np  # noqa: E402

import replay  # noqa: E402
import schema  # noqa: E402
import stats  # noqa: E402
import store  # noqa: E402
from run import BASELINE, assign_periods, replay_all  # noqa: E402

IDEAS = {"A": "runner-legs-bigger", "B": "runner-atr-trail", "C": "runner-ext-half",
         "D": "runner-time-stop"}
BIG_R = 5.0


def paired(a, b, mask) -> dict:
    a, b = np.asarray(a)[mask], np.asarray(b)[mask]
    d = b - a
    m, lo, hi = stats.mean_ci(d)
    saved, cut = (a < 0) & (b > a), (a > 0) & (b < a)
    return {"n": int(mask.sum()), "diff": m, "lo": lo, "hi": hi, "net": float(d.sum()),
            "losers_saved": int(saved.sum()), "losers_saved_r": float(d[saved].sum()),
            "winners_cut": int(cut.sum()), "winners_cut_r": float(d[cut].sum())}


def side(res, mask, big) -> dict:
    r = np.array([x["r"] for x in res])
    mfe = np.array([x["mfe_r"] for x in res])
    ex = np.array([x["exit_ms"] or 0 for x in res])
    hits = np.array([x["hits"] for x in res])
    m, lo, hi = stats.mean_ci(r[mask])
    tp2 = mask & (hits >= 2)
    own_big = mask & (mfe >= BIG_R)
    return {"r_per_trade": m, "r_lo": lo, "r_hi": hi, "net_r": float(r[mask].sum()),
            "win_rate": float((r[mask] > 0).mean()), "max_dd": stats.max_drawdown(r[mask], ex[mask]),
            "reached_tp2": int(tp2.sum()),
            "tp2_best": float(mfe[tp2].mean()) if tp2.any() else 0.0,
            "tp2_kept": float(r[tp2].mean()) if tp2.any() else 0.0,
            "tp2_giveback": float((mfe[tp2] - r[tp2]).mean()) if tp2.any() else 0.0,
            "big_n": int(big["mask"].sum()), "big_kept": float(r[big["mask"]].mean()),
            "big_capture": float(r[big["mask"]].sum() / big["best_sum"]),
            "own_big_n": int(own_big.sum()),
            "own_big_kept": float(r[own_big].mean()) if own_big.any() else 0.0,
            "own_big_best": float(mfe[own_big].mean()) if own_big.any() else 0.0,
            "own_big_capture": float(r[own_big].sum() / mfe[own_big].sum()) if own_big.any() else 0.0}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", required=True)
    a = ap.parse_args()
    config, _ = store.load_config(os.path.join(HERE, "config.json"))
    trades, set_sha = store.load_trade_set(a.data, "dev", config)  # dev only, manifest-checked
    trades, labels, _ = assign_periods(trades, config["sets"]["dev"]["periods"])
    slip = config["primary_slippage_bps"]
    cands = {"base": BASELINE}
    for k, cid in IDEAS.items():
        cands[k] = schema.load_candidate(os.path.join(HERE, "candidates", f"{cid}.json"))
    markets: dict = {}
    rules = config.get("baseline_rules")  # the baseline is the config's (version 2: D-line no break-even)
    res = {k: replay_all(trades, c, a.data, [slip], markets, rules)[slip] for k, c in cands.items()}
    r = {k: np.array([x["r"] for x in v]) for k, v in res.items()}
    labels = np.array(labels)
    fam = np.array([t["family"] for t in trades])
    coin = np.array([t["symbol"] for t in trades])
    allm, nest = np.ones(len(trades), bool), fam == "nested"
    base_mfe = np.array([x["mfe_r"] for x in res["base"]])
    big_mask = nest & (base_mfe >= BIG_R)
    big = {"mask": big_mask, "best_sum": float(base_mfe[big_mask].sum())}
    ext_path = os.path.join(a.data, "trades", replay.EXT_FILE)
    ext_sha = hashlib.sha256(open(ext_path, "rb").read()).hexdigest() if os.path.exists(ext_path) else None
    out = {"set_sha12": set_sha[:12], "slippage_bps": slip, "slots": len(trades),
           "nested_slots": int(nest.sum()), "nested_ext_sha12": ext_sha[:12] if ext_sha else None,
           "big_set": {"n": int(big_mask.sum()), "base_best_mean": float(base_mfe[big_mask].mean())},
           "sides": {}, "vs": {}, "acted": {}}
    for k in res:
        out["sides"][k] = {"all": side(res[k], allm, {"mask": big_mask & allm, **big}),
                           "nested": side(res[k], nest, big)}
    for k in IDEAS:
        out["vs"][k] = {"all": paired(r["base"], r[k], allm), "nested": paired(r["base"], r[k], nest),
                        "by_period": {p: paired(r["base"], r[k], nest & (labels == p))
                                      for p in sorted(set(labels)) if (nest & (labels == p)).any()},
                        "by_coin": {c: paired(r["base"], r[k], nest & (coin == c))
                                    for c in sorted(set(coin))}}
    # how often each rule acted (Nested): a rule that does not act replays the baseline exactly
    hits = np.array([x["hits"] for x in res["base"]])
    nlad = np.array([len(t["ladder"]) for t in trades])
    last = nest & (hits >= nlad)
    changed = {k: nest & (np.abs(r[k] - r["base"]) > 1e-12) for k in IDEAS}
    skipped_a = sum(1 for x, t in zip(res["A"], trades) if t["family"] == "nested" and not x["taken"])
    ext = {}
    if os.path.exists(ext_path):
        ext = {k: v for k, v in json.load(open(ext_path)).items() if v is not None}
    placed = np.array([t["id"] in ext and (float(ext[t["id"]]) - t["ladder"][-1][0]) * t["sign"] > 0
                       for t in trades]) & last
    out["acted"] = {
        "nested_reached_last_target_base": int(last.sum()),
        "A": {"two_target_ladders": int((nest & (nlad == 2)).sum()),
              "three_target_ladders": int((nest & (nlad == 3)).sum()),
              "skipped_by_live_checks": skipped_a, "r_changed": int(changed["A"].sum())},
        "B": {"runner_exit_changed": int((changed["B"] & last).sum())},
        "C": {"extension_known": int(sum(1 for t in trades if t["family"] == "nested" and t["id"] in ext)),
              "orders_placed": int(placed.sum()), "filled": int((changed["C"] & placed).sum())},
        "D": {"runner_exit_changed": int((changed["D"] & last).sum())},
    }
    path = os.path.join(HERE, "results", "exit_ideas_dev_extra")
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
    lines = [f"# Exit ideas: extra dev metrics ({o['slippage_bps']} bps, set `{o['set_sha12']}`)", "",
             f"{o['slots']} slots, {o['nested_slots']} Nested (the ideas apply to Nested only). "
             f"Read-only; the pass rule is run.py's. Extension file sha256 `{o['nested_ext_sha12']}`. "
             "Best open profit = best 1-minute high (long) / low (short) between entry and exit, in R. "
             "Give-back = best open profit - net R. Big moves = the fixed set of "
             f"{o['big_set']['n']} Nested trades whose best open profit reached >= 5R in the baseline "
             f"replay (average best {o['big_set']['base_best_mean']:.2f}R); capture = their net R / "
             "their baseline best.", "",
             "| | R/trade all [95%] | R/trade Nested [95%] | Nested net R | maxDD all | maxDD Nested "
             "| reached TP2 | TP2: best / kept / give-back R | big moves: kept R, capture "
             "| own >=5R: n, best, kept, capture |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for k, v in s.items():
        al, n = v["all"], v["nested"]
        lines.append(
            f"| {k} | {f(al['r_per_trade'])} [{f(al['r_lo'])}, {f(al['r_hi'])}] | {f(n['r_per_trade'])} "
            f"[{f(n['r_lo'])}, {f(n['r_hi'])}] | {f(n['net_r'], 1)} | {al['max_dd']:.1f} | {n['max_dd']:.1f} | "
            f"{n['reached_tp2']} | {n['tp2_best']:.2f} / {n['tp2_kept']:.2f} / {n['tp2_giveback']:.2f} | "
            f"{n['big_kept']:.2f}, {n['big_capture']:.1%} | {n['own_big_n']}, {n['own_big_best']:.2f}, "
            f"{n['own_big_kept']:.2f}, {n['own_big_capture']:.1%} |")
    lines += ["", "## Versus the harness baseline", "",
              "| Idea | diff/slot all [95%] | diff/trade Nested [95%] | Nested net R | losers saved (R) "
              "| winners cut (R) |", "|---|---|---|---|---|---|"]
    for k, v in o["vs"].items():
        a, n = v["all"], v["nested"]
        lines.append(f"| {k} | {f(a['diff'])} [{f(a['lo'])}, {f(a['hi'])}] | {f(n['diff'])} "
                     f"[{f(n['lo'])}, {f(n['hi'])}] | {f(n['net'], 1)} | {n['losers_saved']} "
                     f"({f(n['losers_saved_r'], 1)}) | {n['winners_cut']} ({f(n['winners_cut_r'], 1)}) |")
    for key, title in (("by_period", "period"), ("by_coin", "coin")):
        groups = sorted({g for v in o["vs"].values() for g in v[key]})
        lines += ["", f"Nested diff per trade by {title} [95%]:", "",
                  "| Idea | " + " | ".join(groups) + " |", "|---" * (len(groups) + 1) + "|"]
        for k, v in o["vs"].items():
            lines.append(f"| {k} | " + " | ".join(
                f"{f(v[key][g]['diff'])} [{f(v[key][g]['lo'], 2)}, {f(v[key][g]['hi'], 2)}] "
                f"(n={v[key][g]['n']})" if g in v[key] else "-" for g in groups) + " |")
    lines += ["", "How often each rule acted (Nested):", "", "```",
              json.dumps(o["acted"], indent=1), "```"]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
