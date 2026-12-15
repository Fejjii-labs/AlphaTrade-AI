"""Replay a candidate on a trade set and score it against the baseline.

  python -I research/lab/run.py --candidate research/lab/candidates/x.json --set dev --data <dir>

<dir> holds klines/ klines1m/ funding/ (CSV candles, outside the repo) and trades/ (the sets and
manifest.json written by build_trades.py). Outputs: results/<key12>_<set>.json and .md, one
row appended to leaderboard.csv and, for an unlocked set, results/<key12>_<set>_detail.json
(the most-changed trades for the web app's charts; display only). <key12> = store.result_stem:
the candidate hash under config version 1, a hash of candidate and config from version 2, so a
re-run under a changed config never overwrites the earlier record. Deterministic; no LLM, no API key, no network.
Exit codes: 0 ran; 2 refused (holdout locked, set edited, bad candidate).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import detail  # noqa: E402
import schema  # noqa: E402
import stats  # noqa: E402
import store  # noqa: E402
from replay import Market, replay_trade  # noqa: E402

BASELINE = schema.normalize({"id": "baseline", "hypothesis": "baseline: the live rules unchanged"})


def ms_of(day: str) -> int:
    return int(datetime.fromisoformat(day).replace(tzinfo=UTC).timestamp() * 1000)


def assign_periods(trades: list[dict], periods: list[dict]) -> tuple[list[dict], list[str], int]:
    """Keep trades inside a period of their source; return (trades, labels, dropped)."""
    kept, labels, dropped = [], [], 0
    spans = [(p["name"], p["source"], ms_of(p["from"]), ms_of(p["to"])) for p in periods]
    for t in trades:
        for name, source, lo, hi in spans:
            if t["source"] == source and lo <= t["signal_ms"] < hi:
                kept.append(t)
                labels.append(name)
                break
        else:
            dropped += 1
    return kept, labels, dropped


def replay_all(trades, cand, data, slips, markets, baseline_rules=None, set_rules=None):
    """results[slip] = list of replay dicts, one per trade (same order).

    ``baseline_rules`` = ``config["baseline_rules"]`` (None = the flags stored on the trades);
    ``set_rules`` = ``config["trade_set_rules"]`` (read only by a retest entry).
    """
    out = {s: [] for s in slips}
    for t in trades:
        sym = t["symbol"]
        if sym not in markets:
            markets[sym] = Market.load(data, sym)
        for s in slips:
            out[s].append(replay_trade(t, cand, markets[sym], s, baseline_rules, set_rules))
    return out


def attach_entry_detail(trades: list[dict], detail: dict) -> list[dict]:
    """Copies of the trades with their entry detail under ``x`` (in memory; the set is untouched).

    Every historical trade must have one: the side file was built for exactly this set. Live demo
    trades have none and the entry rules leave them alone.
    """
    out = []
    for t in trades:
        x = detail.get(t["id"])
        if x is None and t.get("source") == "hist":
            raise store.LabError(f"no entry detail for trade {t['id']}: the side file does not cover the set")
        out.append({**t, "x": x} if x is not None else t)
    return out


def admit_refused(trades, labels, base, new, refused, refused_labels, base_ref, new_ref, slips):
    """Add the refused trades a candidate admits, under one position per coin.

    PREREG_entry_targets_2026-12-06.md. ``refused`` = the companion set inside the periods;
    ``base_ref`` / ``new_ref`` = its replays (the baseline never takes a refused trade). A refused
    trade is a slot only when the candidate admits it (its replay is not ``not_admitted``). Per coin, in entry order
    (a set trade before a refused one at the same time): an admitted trade is not taken while any
    position the candidate holds on the coin is open; a set trade is not taken while an admitted
    trade is open (live could not have opened it). Exit times are the candidate's own at each
    slippage level. Returns (trades, labels, base, new, kinds, counts).
    """
    keep = [k for k in range(len(refused)) if new_ref[slips[0]][k]["reason"] != "not_admitted"]
    all_trades = [*trades, *(refused[k] for k in keep)]
    all_labels = [*labels, *(refused_labels[k] for k in keep)]
    kinds = ["set"] * len(trades) + ["admitted"] * len(keep)
    out_base = {s: [*base[s], *(base_ref[s][k] for k in keep)] for s in slips}
    out_new = {}
    order = sorted(range(len(all_trades)),
                   key=lambda i: (all_trades[i]["symbol"], all_trades[i]["entry_ms"], kinds[i] != "set", i))
    counts = {}
    for s in slips:
        res = [*new[s], *(new_ref[s][k] for k in keep)]
        busy_any: dict = {}
        busy_admitted: dict = {}
        blocked = displaced = 0
        for i in order:
            t, r = all_trades[i], res[i]
            if not r["taken"]:
                continue
            sym = t["symbol"]
            if kinds[i] == "set":
                if t["entry_ms"] < busy_admitted.get(sym, 0):
                    res[i] = {"taken": False, "reason": "position_open_admitted_trade", "r": 0.0,
                              "exit_ms": None, "hits": 0, "mfe_r": 0.0}
                    displaced += 1
                    continue
            elif t["entry_ms"] < busy_any.get(sym, 0):
                res[i] = {"taken": False, "reason": "position_open_on_coin", "r": 0.0,
                          "exit_ms": None, "hits": 0, "mfe_r": 0.0}
                blocked += 1
                continue
            else:
                busy_admitted[sym] = max(busy_admitted.get(sym, 0), r["exit_ms"])
            busy_any[sym] = max(busy_any.get(sym, 0), r["exit_ms"])
        out_new[s] = res
        counts[str(s)] = {"admitted_taken": sum(1 for i, r in enumerate(res) if kinds[i] == "admitted" and r["taken"]),
                          "admitted_blocked_by_open_position": blocked, "set_trades_displaced": displaced}
    return all_trades, all_labels, out_base, out_new, kinds, counts


def score(trades, labels, base, new, slips, kinds=None) -> dict:
    """levels[str(slip)] = stats.compare of the candidate against the baseline.

    ``kinds`` (a candidate that admits refused trades only): "set" / "admitted" per slot, as ``by_slot``.
    """
    groups = {"period": labels, "coin": [t["symbol"] for t in trades],
              "family": [t["family"] for t in trades], "timeframe": [t["tf"] for t in trades]}
    if kinds is not None:
        groups["slot"] = kinds
    levels = {}
    for s in slips:
        b, c = base[s], new[s]
        levels[str(s)] = stats.compare(
            [x["r"] for x in b], [x["r"] for x in c], [x["taken"] for x in b], [x["taken"] for x in c],
            [x["exit_ms"] or 0 for x in b], [x["exit_ms"] or 0 for x in c], groups)
    return levels


def write_detail(stem: str, trades, labels, base, new, result: dict) -> None:
    """``<stem>_detail.json``: the most-changed trades at the primary slippage (detail.py)."""
    primary = result["primary_slippage_bps"]
    meta = {k: result[k] for k in ("candidate_hash", "set", "set_sha256", "config_sha256", "run_at")}
    meta["slippage_bps"] = primary
    payload = detail.build(trades, labels, base[primary], new[primary], meta=meta)
    tmp = stem + "_detail.json.tmp"  # written whole, then renamed: never a half-written file
    with open(tmp, "w") as handle:
        json.dump(payload, handle, sort_keys=True, separators=(",", ":"))
    os.replace(tmp, stem + "_detail.json")


def run(candidate_path, set_name, data, config_path=None, leaderboard=None, out_dir=None, quiet=False,
        register=None):
    """``register`` = another trade_sets.json. Only the tests pass one; the command line cannot."""
    config_path = config_path or os.path.join(HERE, "config.json")
    default_leaderboard = os.path.join(HERE, "leaderboard.csv")
    leaderboard = leaderboard or default_leaderboard
    out_dir = out_dir or os.path.join(HERE, "results")
    config, config_sha = store.load_config(config_path)
    store.check_config_registered(config_sha, register)  # before anything else: no other config runs
    if set_name not in config["sets"]:
        raise store.LabError(f"unknown set {set_name!r}")
    try:
        cand = schema.load_candidate(candidate_path)
    except schema.CandidateError as exc:
        raise store.LabError(f"bad candidate: {exc}") from exc
    chash = schema.candidate_hash(cand)
    rows = store.read_leaderboard(leaderboard)
    if config["sets"][set_name].get("locked"):  # the lock is checked before the set is even read
        if register is None and os.path.abspath(leaderboard) != os.path.abspath(default_leaderboard):
            raise store.LabError("a locked set is only run against the lab's own leaderboard.csv: "
                                 "--leaderboard cannot be used to open the holdout")
        store.check_holdout_allowed(rows, chash, config_sha)
    trades, set_sha = store.load_trade_set(data, set_name, config, register)
    periods = config["sets"][set_name]["periods"]
    trades, labels, dropped = assign_periods(trades, periods)
    if not trades:
        raise store.LabError("no trades in the set inside the configured periods")
    slips, primary = config["slippage_bps"], config["primary_slippage_bps"]
    markets: dict = {}
    rules = config.get("baseline_rules")
    set_rules = config.get("trade_set_rules")
    extension = None
    if schema.needs_entry_detail(cand):  # PREREG_entry_targets_2026-12-06.md: the registered side file
        side, side_sha = store.load_companion(data, set_name, config, "entry_detail", set_sha, register)
        trades = attach_entry_detail(trades, side["trades"])
        extension = {"entry_detail_sha256": side_sha}
    base = replay_all(trades, BASELINE, data, slips, markets, rules, set_rules)
    new = replay_all(trades, cand, data, slips, markets, rules, set_rules)
    kinds = None
    if schema.admits_refused(cand):  # the trades the live planned-reward check refused
        comp, comp_sha = store.load_companion(data, set_name, config, "refused_planned_reward", set_sha,
                                              register)
        refused, refused_labels, _ = assign_periods(comp["trades"], periods)
        base_ref = replay_all(refused, BASELINE, data, slips, markets, rules, set_rules)
        new_ref = replay_all(refused, cand, data, slips, markets, rules, set_rules)
        set_slots = len(trades)
        trades, labels, base, new, kinds, counts = admit_refused(
            trades, labels, base, new, refused, refused_labels, base_ref, new_ref, slips)
        extension.update({"refused_sha256": comp_sha, "refused_trades": len(refused),
                          "set_slots": set_slots, "admitted_slots": len(trades) - set_slots,
                          "by_slippage": counts})
    levels = score(trades, labels, base, new, slips, kinds)
    prim = levels[str(primary)]
    report_only = {p["name"] for p in periods if p.get("report_only")}
    rule = config["pass_rule"]["dev" if set_name == "dev" else "holdout"]
    passed, fails = store.evaluate_pass(rule, prim, prim["by_period"], report_only)
    reasons = {}
    for x in new[primary]:
        if not x["taken"]:
            reasons[x["reason"]] = reasons.get(x["reason"], 0) + 1
    scored = {k: v for k, v in prim["by_period"].items() if k not in report_only}
    better = sum(1 for v in scored.values() if v["diff_per_trade"] > 0)
    result = {
        "candidate": cand, "candidate_hash": chash, "set": set_name, "set_sha256": set_sha,
        "config_sha256": config_sha, "run_at": store.now_utc(), "slots": len(trades),
        "dropped_outside_periods": dropped, "primary_slippage_bps": primary,
        "pass_rule": rule, "passed": passed, "fail_reasons": fails, "not_taken_reasons": reasons,
        "periods_better": better, "periods_scored": len(scored), "levels": levels,
    }
    if extension is not None:  # only a candidate that uses the entry extension carries this block
        result["extension"] = extension
    after = [*rows, {"set": set_name, "candidate_hash": chash, "set_sha12": set_sha[:12]}]
    dev = {(r["candidate_hash"], r["set_sha12"]) for r in after if r["set"] == "dev"}
    # A candidate re-run on another trade set is another trial (it is another look at the data).
    result["dev_trials_so_far"] = len(dev)
    result["dev_trials_this_set"] = len({h for h, s in dev if s == set_sha[:12]})
    result["dev_candidates_so_far"] = len({h for h, _ in dev})
    result["holdout_trials_so_far"] = store.holdout_trials(after)
    row = {
        "timestamp_utc": result["run_at"], "candidate_id": cand["id"], "candidate_hash": chash,
        "set": set_name, "set_sha12": set_sha[:12], "config_sha12": config_sha[:12],
        "slippage_bps": primary, "slots": len(trades), "trades_base": prim["baseline"]["trades"],
        "trades_cand": prim["candidate"]["trades"],
        "r_per_slot_base": round(prim["baseline"]["r_per_slot"], 5),
        "r_per_slot_cand": round(prim["candidate"]["r_per_slot"], 5),
        "diff_per_trade": round(prim["diff_per_trade"], 5), "ci_low": round(prim["diff_ci_low"], 5),
        "ci_high": round(prim["diff_ci_high"], 5), "net_r_base": round(prim["baseline"]["net_r"], 3),
        "net_r_cand": round(prim["candidate"]["net_r"], 3),
        "max_dd_base": round(prim["baseline"]["max_drawdown_r"], 3),
        "max_dd_cand": round(prim["candidate"]["max_drawdown_r"], 3),
        "win_rate_base": round(prim["baseline"]["win_rate"], 4),
        "win_rate_cand": round(prim["candidate"]["win_rate"], 4),
        "losers_fixed": prim["losers_fixed"]["count"], "winners_broken": prim["winners_broken"]["count"],
        "periods_better": better, "periods_total": len(scored), "passed": 1 if passed else 0,
    }
    store.append_leaderboard(leaderboard, row)  # logged before anything is shown: every use counts
    os.makedirs(out_dir, exist_ok=True)
    stem = os.path.join(out_dir, store.result_stem(chash, set_name, config, config_sha))
    with open(stem + ".json", "w") as handle:
        json.dump(result, handle, sort_keys=True, separators=(",", ":"))  # one line: keeps diffs small
    md = markdown(result)
    with open(stem + ".md", "w") as handle:
        handle.write(md)
    if not config["sets"][set_name].get("locked"):  # the holdout never gets per-trade detail
        try:
            write_detail(stem, trades, labels, base, new, result)
        except Exception as exc:  # display data only: the run is already scored and logged
            print(f"WARNING: per-trade detail not written ({type(exc).__name__}: {exc})", file=sys.stderr)
    if not quiet:
        print(md)
    return result


def f(x, digits=3):
    return f"{x:+.{digits}f}"


def markdown(r: dict) -> str:
    p = r["levels"][str(r["primary_slippage_bps"])]
    c = r["candidate"]
    out = [f"# {c['id']} on {r['set']}: {'PASS' if r['passed'] else 'FAIL'} the {r['set']} bar",
           "", f"Hypothesis: {c['hypothesis']}", "",
           f"Candidate hash `{r['candidate_hash'][:12]}`; set `{r['set_sha256'][:12]}`; "
           f"{r['slots']} trades in the set; judged at {r['primary_slippage_bps']} bps.", ""]
    if r["fail_reasons"]:
        out += ["Failed because: " + "; ".join(r["fail_reasons"]), ""]
    out += ["| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R "
            "| base maxDD | cand maxDD | base win | cand win | trades base->cand |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for s, v in r["levels"].items():
        b, k = v["baseline"], v["candidate"]
        out.append(
            f"| {s} | {f(b['r_per_slot'])} | {f(k['r_per_slot'])} | {f(v['diff_per_trade'])} | "
            f"{f(v['diff_ci_low'])} to {f(v['diff_ci_high'])} | {f(b['net_r'], 1)} | {f(k['net_r'], 1)} | "
            f"{b['max_drawdown_r']:.1f} | {k['max_drawdown_r']:.1f} | {b['win_rate']:.1%} | "
            f"{k['win_rate']:.1%} | {b['trades']}->{k['trades']} |")
    out += ["", "R per trade averages over every baseline trade; a trade the candidate skips counts 0 R "
            "(so a filter is credited only for the losers it removes minus the winners it removes).", ""]
    out += [f"At {r['primary_slippage_bps']} bps:", "",
            f"- losers fixed: {p['losers_fixed']['count']} of {p['losers']} baseline losers, "
            f"{f(p['losers_fixed']['delta_r'], 1)}R; flipped to no loss: "
            f"{p['losers_flipped_to_nonloss']['count']}; made worse: {p['losers_worse']['count']} "
            f"({f(p['losers_worse']['delta_r'], 1)}R)",
            f"- winners broken: {p['winners_broken']['count']} of {p['winners']} baseline winners, "
            f"{f(p['winners_broken']['delta_r'], 1)}R; improved: {p['winners_improved']['count']} "
            f"({f(p['winners_improved']['delta_r'], 1)}R)",
            f"- skipped: {p['skipped_losers']['count']} losers ({f(p['skipped_losers']['delta_r'], 1)}R), "
            f"{p['skipped_winners']['count']} winners ({f(p['skipped_winners']['delta_r'], 1)}R); "
            f"reasons: {r['not_taken_reasons'] or 'none'}",
            f"- trade count change: {p['trade_count_change']:+d}", ""]
    ext = r.get("extension")
    if ext:  # PREREG_entry_targets_2026-12-06.md
        out += [f"Entry extension: entry detail `{ext['entry_detail_sha256'][:12]}`."]
        if "refused_sha256" in ext:
            c = ext["by_slippage"][str(r["primary_slippage_bps"])]
            out += [f"Refused by the live planned-reward check: {ext['refused_trades']} signals (companion set "
                    f"`{ext['refused_sha256'][:12]}`). The candidate admits {ext['admitted_slots']}; "
                    f"{c['admitted_taken']} are taken, {c['admitted_blocked_by_open_position']} find a position "
                    f"already open on the coin, and {c['set_trades_displaced']} trades of the set are not taken "
                    "because an admitted trade is open. The slots are the "
                    f"{ext['set_slots']} trades of the set plus the {ext['admitted_slots']} admitted ones "
                    "(the baseline takes none of them: 0 R)."]
        out.append("")
    for key, title in (("by_period", "Period"), ("by_coin", "Coin"), ("by_family", "Family"),
                       ("by_timeframe", "Timeframe"), ("by_slot", "Slot")):
        if key not in p:
            continue
        out += [f"| {title} | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |",
                "|---|---|---|---|---|---|---|"]
        for lab, v in p[key].items():
            out.append(f"| {lab} | {v['slots']} | {f(v['base_r_per_slot'])} | {f(v['cand_r_per_slot'])} | "
                       f"{f(v['diff_per_trade'])} | {f(v['diff_net_r'], 1)} | {v['trade_count_change']:+d} |")
        out.append("")
    out += [f"Better in {r['periods_better']} of {r['periods_scored']} scored periods. Multiple testing: "
            f"{r['dev_trials_so_far']} dev trials so far ({r.get('dev_candidates_so_far', '?')} distinct "
            f"candidates; one re-run on another trade set counts again; {r.get('dev_trials_this_set', '?')} "
            f"on this set) and {r['holdout_trials_so_far']} candidates on the holdout. A random candidate passes a "
            "one-sided 95% interval about 2.5% of the time by luck, so expect about "
            f"{0.025 * r['holdout_trials_so_far']:.2f} false holdout passes by now.", ""]
    return "\n".join(out)


def main(argv=None, register=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--candidate", required=True)
    ap.add_argument("--set", required=True, choices=["dev", "holdout"], dest="set_name")
    ap.add_argument("--data", required=True)
    ap.add_argument("--leaderboard")
    ap.add_argument("--out")
    ap.add_argument("--config", help="default: config.json next to this file. Any config that is not the "
                    "registered current one (trade_sets.json) is refused")
    a = ap.parse_args(argv)
    try:
        run(a.candidate, a.set_name, a.data, config_path=a.config, leaderboard=a.leaderboard, out_dir=a.out,
            register=register)
    except store.LabError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
