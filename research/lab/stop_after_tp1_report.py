"""Extra read-only metrics for PREREG_stop_after_tp1_2026-12-04.md, on the DEV set only.

  python -I research/lab/stop_after_tp1_report.py --data <dir>

Replays the harness baseline and the five stop-after-TP1 variants (V1 -0.5R after TP1, V2
break-even after a candle closes beyond TP1, V3 break-even after TP2, V4 TP1 leg 30% and -0.5R,
V5 time exit 12 candles after TP1 without TP2) on all slots at the primary slippage (3 bps) and
writes results/stop_after_tp1_dev_extra.{json,md}: R per trade with its 95% interval and the
paired difference vs the baseline (all, Nested, D-line; by period and by coin per family), the
"winners turned losers" count (reached TP1, ended net negative), the baseline TP2/TP3 trades the
variant closed early and what that cost, and how often each rule acted. It writes no leaderboard
row and never reads the holdout set.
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

VARIANTS = {"V1": "stop-minus-half-after-tp1", "V2": "stop-be-on-close-beyond-tp1",
            "V3": "stop-be-after-tp2", "V4": "tp1-30-minus-half", "V5": "tp2-time-exit-12"}
SCOPES = ("all", "nested", "dline")


def _arr(res, key, default=0):
    return np.array([(x.get(key) if x.get(key) is not None else default) for x in res])


def paired(a, b, mask) -> dict:
    a, b = np.asarray(a, float)[mask], np.asarray(b, float)[mask]
    d = b - a
    m, lo, hi = stats.mean_ci(d) if len(d) else (0.0, 0.0, 0.0)
    return {"n": int(mask.sum()), "diff": m, "lo": lo, "hi": hi, "net": float(d.sum())}


def side(res, mask) -> dict:
    r, hits = _arr(res, "r", 0.0).astype(float), _arr(res, "hits")
    m, lo, hi = stats.mean_ci(r[mask]) if mask.any() else (0.0, 0.0, 0.0)
    tp1 = mask & (hits >= 1)
    return {"n": int(mask.sum()), "r_per_trade": m, "r_lo": lo, "r_hi": hi,
            "net_r": float(r[mask].sum()), "reached_tp1": int(tp1.sum()),
            "tp1_then_negative": int((tp1 & (r < 0)).sum()),
            "tp1_then_negative_r": float(r[tp1 & (r < 0)].sum())}


def metrics(trades: list[dict], labels, res: dict) -> dict:
    """``res`` = {"base": [...], "V1": [...], ...}: replay_trade results in trade order."""
    labels = np.asarray(labels)
    fam = np.array([t["family"] for t in trades])
    coin = np.array([t["symbol"] for t in trades])
    nlad = np.array([len(t["ladder"]) for t in trades])
    masks = {"all": np.ones(len(trades), bool), "nested": fam == "nested", "dline": fam == "dline"}
    rb, hb = _arr(res["base"], "r", 0.0).astype(float), _arr(res["base"], "hits")
    out = {"slots": {k: int(v.sum()) for k, v in masks.items()}, "sides": {}, "vs": {}}
    for k, v in res.items():
        out["sides"][k] = {s: side(v, m) for s, m in masks.items()}
    for k, v in res.items():
        if k == "base":
            continue
        r, h = _arr(v, "r", 0.0).astype(float), _arr(v, "hits")
        taken = np.array([bool(x.get("taken")) for x in v])
        last_stop = np.array([bool(x.get("fills")) and bool(x["fills"][-1][3]) for x in v])
        changed = np.abs(r - rb) > 1e-12
        cut = (hb >= 2) & (h < hb)  # baseline reached TP2/TP3; the variant filled fewer targets
        entry = {}
        for s, m in masks.items():
            base_tp1 = m & (hb >= 1)
            entry[s] = {
                "paired": paired(rb, r, m),
                "by_period": {p: paired(rb, r, m & (labels == p))
                              for p in sorted(set(labels.tolist())) if (m & (labels == p)).any()},
                "by_coin": {c: paired(rb, r, m & (coin == c))
                            for c in sorted(set(coin.tolist())) if (m & (coin == c)).any()},
                "base_tp1_set": {"n": int(base_tp1.sum()),
                                 "negative_base": int((base_tp1 & (rb < 0)).sum()),
                                 "negative_variant": int((base_tp1 & (r < 0)).sum())},
                "cut_winners": {"n": int((m & cut).sum()), "base_tp2_tp3": int((m & (hb >= 2)).sum()),
                                "cost_r": float((r - rb)[m & cut].sum()),
                                "cost_mean": float((r - rb)[m & cut].mean()) if (m & cut).any() else 0.0},
                "acted": {"r_changed": int((m & changed).sum()),
                          "skipped": int((m & ~taken).sum()),
                          "stopped_after_tp1_before_last": int(
                              (m & taken & last_stop & (h >= 1) & (h < nlad)).sum())},
            }
        out["vs"][k] = entry
    return out


def main() -> int:
    import store
    from run import BASELINE, assign_periods, replay_all

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", required=True)
    a = ap.parse_args()
    config, _ = store.load_config(os.path.join(HERE, "config.json"))
    trades, set_sha = store.load_trade_set(a.data, "dev", config)  # dev only, manifest-checked
    trades, labels, _ = assign_periods(trades, config["sets"]["dev"]["periods"])
    slip = config["primary_slippage_bps"]
    cands = {"base": BASELINE}
    for k, cid in VARIANTS.items():
        cands[k] = schema.load_candidate(os.path.join(HERE, "candidates", f"{cid}.json"))
    markets: dict = {}
    res = {k: replay_all(trades, c, a.data, [slip], markets)[slip] for k, c in cands.items()}
    out = {"set_sha12": set_sha[:12], "slippage_bps": slip, **metrics(trades, labels, res)}
    path = os.path.join(HERE, "results", "stop_after_tp1_dev_extra")
    with open(path + ".json", "w") as handle:
        json.dump(out, handle, sort_keys=True, indent=1)
    with open(path + ".md", "w") as handle:
        handle.write(markdown(out))
    print(markdown(out))
    return 0


def f(x, d=3):
    return f"{x:+.{d}f}"


def markdown(o: dict) -> str:
    lines = [f"# Stop after TP1: extra dev metrics ({o['slippage_bps']} bps, set `{o['set_sha12']}`)", "",
             f"Slots: {o['slots']['all']} ({o['slots']['nested']} Nested, {o['slots']['dline']} D-line). "
             "Read-only; the pass rule is run.py's. Reached TP1 = at least one target filled in that "
             "replay; negative = net R < 0 after fees, funding and slippage.", "",
             "| | scope | R/trade [95%] | net R | reached TP1 | of those net negative (R) |",
             "|---|---|---|---|---|---|"]
    for k, v in o["sides"].items():
        for s in SCOPES:
            x = v[s]
            lines.append(f"| {k} | {s} | {f(x['r_per_trade'])} [{f(x['r_lo'])}, {f(x['r_hi'])}] | "
                         f"{f(x['net_r'], 1)} | {x['reached_tp1']} | {x['tp1_then_negative']} "
                         f"({f(x['tp1_then_negative_r'], 1)}) |")
    lines += ["", "## Versus the harness baseline", "",
              "| Variant | scope | diff/trade [95%] | net | baseline TP1 trades: negative base -> variant "
              "| baseline TP2/TP3 trades closed early: n of N, cost R (mean) | acted |",
              "|---|---|---|---|---|---|---|"]
    for k, v in o["vs"].items():
        for s in SCOPES:
            e = v[s]
            p, b, c = e["paired"], e["base_tp1_set"], e["cut_winners"]
            lines.append(f"| {k} | {s} | {f(p['diff'])} [{f(p['lo'])}, {f(p['hi'])}] | {f(p['net'], 1)} | "
                         f"{b['negative_base']} -> {b['negative_variant']} of {b['n']} | "
                         f"{c['n']} of {c['base_tp2_tp3']}, {f(c['cost_r'], 1)} ({f(c['cost_mean'], 2)}) | "
                         f"changed {e['acted']['r_changed']}, skipped {e['acted']['skipped']}, stopped after "
                         f"TP1 {e['acted']['stopped_after_tp1_before_last']} |")
    for key, title in (("by_period", "period"), ("by_coin", "coin")):
        for s in SCOPES:
            groups = sorted({g for v in o["vs"].values() for g in v[s][key]})
            lines += ["", f"{s}: diff per trade by {title} [95%]:", "",
                      "| Variant | " + " | ".join(groups) + " |", "|---" * (len(groups) + 1) + "|"]
            for k, v in o["vs"].items():
                g_ = v[s][key]
                lines.append(f"| {k} | " + " | ".join(
                    f"{f(g_[g]['diff'])} [{f(g_[g]['lo'], 2)}, {f(g_[g]['hi'], 2)}] (n={g_[g]['n']})"
                    if g in g_ else "-" for g in groups) + " |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
