"""Read-only report for PREREG_trade_set_v2_2026-12-05.md, on the DEV sets only.

  python -I research/lab/trade_set_v2_report.py --data <dir with dev_v2.json> --v1 <path to the v1 dev.json>

Writes results/trade_set_v2_dev.{json,md}:
- trade counts of dev v1 against dev v2 per family, timeframe, coin and period, and why the v2
  build dropped signals (from ``<data>/trades/dev_v2_build.json``);
- the baseline (config ``baseline_rules``: the live exits) replayed on both sets at the primary
  slippage: R per trade with its 95% interval for all, Nested and D-line, per timeframe and coin.
  The two sets hold different trades, so these are two separate readings, not a paired test;
- how many v2 trades have a stop wider than 4.5% of the entry (where the live liquidation buffer,
  which the lab does not model, would start to refuse at 10x);
- the re-test table: every candidate with a dev row on the v2 set, next to its latest row on v1.

It writes no leaderboard row. It never opens the holdout set: for the holdout it prints only the
counts registered in trade_sets.json. The v1 file is only read (its SHA-256 must be the registered
one); its candles are taken from ``--data``, so the v1 data folder is never written to.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import numpy as np  # noqa: E402

import stats  # noqa: E402
import store  # noqa: E402

WIDE_STOP_PCT = 4.5
TF_ORDER = ["15m", "30m", "1h"]


def reading(r) -> dict:
    m, lo, hi = stats.mean_ci(r)
    r = np.asarray(r, float)
    return {"n": int(len(r)), "r_per_trade": m, "lo": lo, "hi": hi, "net_r": float(r.sum()),
            "win_rate": float((r > 0).mean()) if len(r) else 0.0}


def baseline_table(trades: list[dict], res: list[dict]) -> dict:
    r = np.array([x["r"] for x in res], float)
    fam = np.array([t["family"] for t in trades])
    tf = np.array([t["tf"] for t in trades])
    coin = np.array([t["symbol"] for t in trades])
    out = {"all": reading(r), "nested": reading(r[fam == "nested"]), "dline": reading(r[fam == "dline"])}
    out["by_family_timeframe"] = {f"{f} {t}": reading(r[(fam == f) & (tf == t)])
                                  for f in ("nested", "dline") for t in TF_ORDER
                                  if ((fam == f) & (tf == t)).any()}
    out["by_coin"] = {c: reading(r[coin == c]) for c in sorted(set(coin.tolist()))}
    return out


def counts(trades: list[dict], labels: list[str]) -> dict:
    out: dict = {"trades": len(trades), "family": {}, "timeframe": {}, "coin": {}, "period": {},
                 "family_timeframe": {}}
    for t, period in zip(trades, labels, strict=True):
        for group, label in (("family", t["family"]), ("timeframe", t["tf"]), ("coin", t["symbol"]),
                             ("period", period), ("family_timeframe", f"{t['family']} {t['tf']}")):
            out[group][label] = out[group].get(label, 0) + 1
    return out


def retest(rows: list[dict], v1_sha12: str, v2_sha12: str) -> list[dict]:
    """One line per candidate with a dev row on v2: that row and its latest dev row on v1."""
    out = []
    for row in rows:
        if row["set"] != "dev" or row["set_sha12"] != v2_sha12:
            continue
        earlier = [r for r in rows if r["set"] == "dev" and r["set_sha12"] == v1_sha12
                   and r["candidate_hash"] == row["candidate_hash"]]
        old = earlier[-1] if earlier else None
        out.append({
            "candidate_id": row["candidate_id"], "hash12": row["candidate_hash"][:12],
            "v2": {k: float(row[k]) for k in ("diff_per_trade", "ci_low", "ci_high")}
            | {"periods_better": int(row["periods_better"]), "periods_total": int(row["periods_total"]),
               "passed": row["passed"] == "1", "trades": int(row["trades_base"]),
               "trades_cand": int(row["trades_cand"]), "config_sha12": row["config_sha12"]},
            "v1": None if old is None else {k: float(old[k]) for k in ("diff_per_trade", "ci_low", "ci_high")}
            | {"periods_better": int(old["periods_better"]), "passed": old["passed"] == "1",
               "config_sha12": old["config_sha12"], "v1_rows": len(earlier)},
        })
    return out


def family_diffs(results_dir: str, row: dict, config_sha: str) -> dict | None:
    """Paired difference per family of one stored v2 run (from its result file), or None."""
    path = os.path.join(results_dir, f"{store.run_key(row['hash_full'], config_sha)}_dev.json")
    if not os.path.exists(path):
        return None
    with open(path) as handle:
        res = json.load(handle)
    level = res["levels"][str(res["primary_slippage_bps"])]
    return {f: v["diff_per_trade"] for f, v in level["by_family"].items()}


def f3(x: float) -> str:
    return f"{x:+.3f}"


def cell(x: dict) -> str:
    return f"{f3(x['r_per_trade'])} [{f3(x['lo'])}, {f3(x['hi'])}] (n={x['n']}, net {x['net_r']:+.1f}R)"


def markdown(o: dict) -> str:
    c1, c2, b1, b2 = o["counts"]["v1"], o["counts"]["v2"], o["baseline"]["v1"], o["baseline"]["v2"]
    out = [f"# Trade set v2 against v1 on dev (set `{o['v2_sha12']}` vs `{o['v1_sha12']}`)", "",
           f"Baseline = the live exits (config `{o['config_sha12']}`, version {o['config_version']}), "
           f"{o['slippage_bps']} bps. Two separate readings: the sets hold different trades.", "",
           "## Trades kept", "", "| | v1 | v2 |", "|---|---|---|", f"| All | {c1['trades']} | {c2['trades']} |"]
    for group, order in (("family", ["nested", "dline"]),
                         ("family_timeframe", ["nested 15m", "nested 30m", "nested 1h", "dline 1h"]),
                         ("coin", sorted(c1["coin"])), ("period", sorted(c1["period"]))):
        for label in order:
            out.append(f"| {label} | {c1[group].get(label, 0)} | {c2[group].get(label, 0)} |")
    out += ["", f"Trades in both sets (same id): {o['common']['n']}; with the same ladder: "
            f"{o['common']['same_ladder']}.", ""]
    if o.get("dropped"):
        out += ["Why the v2 build dropped signals (dev period):", "", "| Signals of | Reason | Count |", "|---|---|---|"]
        for key in sorted(o["dropped"]):
            for reason, n in sorted(o["dropped"][key].items()):
                out.append(f"| {key} | {reason} | {n} |")
        out.append("")
    out += ["## Baseline R per trade [95% interval]", "", "| | v1 | v2 |", "|---|---|---|"]
    for key, label in (("all", "All"), ("nested", "Nested"), ("dline", "D-line")):
        out.append(f"| {label} | {cell(b1[key])} | {cell(b2[key])} |")
    for group in ("by_family_timeframe", "by_coin"):
        for label in b1[group]:
            if label in b2[group]:
                out.append(f"| {label} | {cell(b1[group][label])} | {cell(b2[group][label])} |")
    w = o["wide_stops"]
    out += ["", f"Stops wider than {WIDE_STOP_PCT}% of the entry on v2 (liquidation buffer not modelled): "
            f"{w['all']} of {c2['trades']} trades ({w['nested']} Nested, {w['dline']} D-line).", "",
            "## Re-test on dev v2 (paired difference vs the baseline, R per trade)", "",
            "| Candidate | v2 diff [95%] | periods better | v2 Nested / D-line | passed | latest v1 diff [95%] | v1 config |",
            "|---|---|---|---|---|---|---|"]
    for r in o["retest"]:
        v2, v1, fam = r["v2"], r["v1"], r.get("v2_by_family") or {}
        fam_text = " / ".join(f3(fam[k]) if k in fam else "-" for k in ("nested", "dline"))
        old = "-" if v1 is None else f"{f3(v1['diff_per_trade'])} [{f3(v1['ci_low'])}, {f3(v1['ci_high'])}]"
        out.append(f"| {r['candidate_id']} (`{r['hash12']}`) | {f3(v2['diff_per_trade'])} "
                   f"[{f3(v2['ci_low'])}, {f3(v2['ci_high'])}] | {v2['periods_better']}/{v2['periods_total']} | "
                   f"{fam_text} | {'yes' if v2['passed'] else 'no'} | {old} | "
                   f"{'-' if v1 is None else '`' + v1['config_sha12'] + '`'} |")
    h = o["holdout_v2"]
    out += ["", "## Holdout v2 (counts only; never run, never read here)", "",
            "Not built or not registered." if not h else
            f"Set `{h['sha256'][:12]}`: {h['trades']} trades; family {h['family']}; timeframe {h['timeframe']}; "
            f"coin {h['coin']}; period {h['period']}.", ""]
    return "\n".join(out)


def main() -> int:
    from run import BASELINE, assign_periods, replay_all

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", required=True, help="the v2 data folder (candles and trades/dev_v2.json)")
    ap.add_argument("--v1", required=True, help="path of the version 1 dev.json (read only)")
    a = ap.parse_args()
    config, config_sha = store.load_config(os.path.join(HERE, "config.json"))
    rules, slip = config.get("baseline_rules"), config["primary_slippage_bps"]
    periods = config["sets"]["dev"]["periods"]
    v2, v2_sha = store.load_trade_set(a.data, "dev", config)  # dev only; manifest and register checked
    v1_sha = store.sha256_file(a.v1)
    if v1_sha != store.registered_set(1, "dev")["sha256"]:
        raise SystemExit("--v1 is not the registered version 1 dev set")
    with open(a.v1) as handle:
        v1 = json.load(handle)
    markets: dict = {}
    out = {"v1_sha12": v1_sha[:12], "v2_sha12": v2_sha[:12], "config_sha12": config_sha[:12],
           "config_version": config["version"], "slippage_bps": slip, "counts": {}, "baseline": {}}
    for name, trades in (("v1", v1), ("v2", v2)):
        trades, labels, _ = assign_periods(trades, periods)
        res = replay_all(trades, BASELINE, a.data, [slip], markets, rules)[slip]
        out["counts"][name] = counts(trades, labels)
        out["baseline"][name] = baseline_table(trades, res)
    old = {t["id"]: t for t in v1}
    both = [t for t in v2 if t["id"] in old]
    out["common"] = {"n": len(both), "same_ladder": sum(t["ladder"] == old[t["id"]]["ladder"] for t in both)}
    wide = [t for t in v2 if abs(t["entry"] - t["stop"]) * 100 > t["entry"] * WIDE_STOP_PCT]
    out["wide_stops"] = {"all": len(wide), "nested": sum(t["family"] == "nested" for t in wide),
                         "dline": sum(t["family"] == "dline" for t in wide)}
    build = os.path.join(a.data, "trades", "dev_v2_build.json")
    if os.path.exists(build):
        with open(build) as handle:
            out["dropped"] = json.load(handle)["dropped"]
    rows = store.read_leaderboard(os.path.join(HERE, "leaderboard.csv"))
    out["retest"] = retest(rows, v1_sha[:12], v2_sha[:12])
    full = {r["candidate_hash"][:12]: r["candidate_hash"] for r in rows}
    for r in out["retest"]:
        r["v2_by_family"] = family_diffs(os.path.join(HERE, "results"), {"hash_full": full[r["hash12"]]}, config_sha)
    out["holdout_v2"] = store.registered_set(2, "holdout")  # counts registered at build time, nothing else
    path = os.path.join(HERE, "results", "trade_set_v2_dev")
    with open(path + ".json", "w") as handle:
        json.dump(out, handle, sort_keys=True, indent=1)
    text = markdown(out)
    with open(path + ".md", "w") as handle:
        handle.write(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
