"""The comparison table of the entry and target candidates of 6 Dec 2026, from stored dev results.

  python -I research/lab/entry_targets_report.py [--out research/lab/results/entry_targets_dev.md]

PREREG_entry_targets_2026-12-06.md. Reads ``results/<key12>_dev.json`` of the four candidates
(written by run.py) and nothing else: no candles, no trade set, never the holdout. Every number is
at the primary slippage (3 bps). Deterministic.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import schema  # noqa: E402
import store  # noqa: E402

CANDIDATES = ["tp2-gap-03r", "entry-far-skip-05r", "entry-far-retest-05r-n4", "planned-reward-next-level"]


def f(x: float, digits: int = 3) -> str:
    return f"{x:+.{digits}f}"


def ci(row: dict) -> str:
    return f"{f(row['diff_per_trade'])} [{f(row['diff_ci_low'])}, {f(row['diff_ci_high'])}]"


def load(lab: str, cid: str, config: dict, config_sha: str) -> dict | None:
    cand = schema.load_candidate(os.path.join(lab, "candidates", f"{cid}.json"))
    stem = store.result_stem(schema.candidate_hash(cand), "dev", config, config_sha)
    path = os.path.join(lab, "results", stem + ".json")
    if not os.path.exists(path):
        return None
    with open(path) as handle:
        return json.load(handle)


def render(results: dict[str, dict]) -> str:
    out = ["# Entry and target candidates on dev v2 (6 Dec 2026)", "",
           "From the stored dev results, at 3 bps. Difference = candidate minus baseline, in R per slot, "
           "with a 95% interval (mean +/- 1.96 standard errors). A slot is a trade of the set, or a refused "
           "signal the candidate admits (0 R for the baseline).", ""]
    out += ["| Candidate | Slots | All | Nested | D-line | Trades base -> cand | Losers fixed | Winners broken | Dev bar |",
            "|---|---|---|---|---|---|---|---|---|"]
    for cid, r in results.items():
        p = r["levels"][str(r["primary_slippage_bps"])]
        fam = p["by_family"]
        out.append(
            f"| `{cid}` | {r['slots']} | {ci(p)} | {ci(fam['nested']) if 'nested' in fam else '-'} | "
            f"{ci(fam['dline']) if 'dline' in fam else '-'} | "
            f"{p['baseline']['trades']} -> {p['candidate']['trades']} | "
            f"{p['losers_fixed']['count']} ({f(p['losers_fixed']['delta_r'], 1)}R) | "
            f"{p['winners_broken']['count']} ({f(p['winners_broken']['delta_r'], 1)}R) | "
            f"{'PASS' if r['passed'] else 'fail'} |")
    out.append("")
    for cid, r in results.items():
        p = r["levels"][str(r["primary_slippage_bps"])]
        b, c = p["baseline"], p["candidate"]
        out += [f"## `{cid}` ({r['candidate_hash'][:12]})", "",
                f"- Net R: baseline {f(b['net_r'], 1)}, candidate {f(c['net_r'], 1)} "
                f"({f(p['diff_net_r'], 1)}R over {r['slots']} slots). Win rate {b['win_rate']:.1%} -> "
                f"{c['win_rate']:.1%}. Max drawdown {b['max_drawdown_r']:.1f}R -> {c['max_drawdown_r']:.1f}R.",
                f"- Baseline losers: {p['losers']}. Better with the candidate: {p['losers_fixed']['count']} "
                f"({f(p['losers_fixed']['delta_r'], 1)}R), of which skipped {p['skipped_losers']['count']} "
                f"({f(p['skipped_losers']['delta_r'], 1)}R); worse: {p['losers_worse']['count']} "
                f"({f(p['losers_worse']['delta_r'], 1)}R).",
                f"- Baseline winners: {p['winners']}. Worse with the candidate: {p['winners_broken']['count']} "
                f"({f(p['winners_broken']['delta_r'], 1)}R), of which skipped {p['skipped_winners']['count']} "
                f"({f(p['skipped_winners']['delta_r'], 1)}R); better: {p['winners_improved']['count']} "
                f"({f(p['winners_improved']['delta_r'], 1)}R).",
                f"- Not taken, by reason: {r['not_taken_reasons'] or 'none'}.",
                f"- Better in {r['periods_better']} of {r['periods_scored']} periods."
                + (" Failed because: " + "; ".join(r["fail_reasons"]) + "." if r["fail_reasons"] else "")]
        ext = r.get("extension") or {}
        if "refused_sha256" in ext:
            k = ext["by_slippage"][str(r["primary_slippage_bps"])]
            out.append(f"- Refused signals: {ext['refused_trades']}; admitted {ext['admitted_slots']}; taken "
                       f"{k['admitted_taken']}; blocked by an open position "
                       f"{k['admitted_blocked_by_open_position']}; trades of the set displaced "
                       f"{k['set_trades_displaced']}.")
        out.append("")
        groups = [("by_period", "Period"), ("by_coin", "Coin"), ("by_family", "Family"),
                  ("by_timeframe", "Timeframe"), ("by_slot", "Slot")]
        for key, title in groups:
            if key not in p:
                continue
            out += [f"| {title} | slots | base R/slot | cand R/slot | diff [95%] | diff net R | count change |",
                    "|---|---|---|---|---|---|---|"]
            for lab, v in p[key].items():
                out.append(f"| {lab} | {v['slots']} | {f(v['base_r_per_slot'])} | {f(v['cand_r_per_slot'])} | "
                           f"{ci(v)} | {f(v['diff_net_r'], 1)} | {v['trade_count_change']:+d} |")
            out.append("")
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.path.join(HERE, "results", "entry_targets_dev.md"))
    a = ap.parse_args(argv)
    config, config_sha = store.load_config(os.path.join(HERE, "config.json"))
    results = {}
    for cid in CANDIDATES:
        r = load(HERE, cid, config, config_sha)
        if r is None:
            print(f"no stored dev result for {cid}", file=sys.stderr)
            return 2
        results[cid] = r
    text = render(results)
    with open(a.out, "w") as handle:
        handle.write(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
