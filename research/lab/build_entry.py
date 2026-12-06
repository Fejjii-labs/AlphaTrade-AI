"""Entry extension, step 2: the companion files of a trade set. Owner/maintainer only.

  python -I research/lab/build_entry.py --data <dir> --set dev|holdout

PREREG_entry_targets_2026-12-06.md. The trade sets stay exactly as they are (same files, same
fingerprints). This writes two more files next to a set, each with its own SHA-256 in
``manifest.json``, to be registered in ``trade_sets.json`` (``sets.<name>.companions``):

- ``<set stem>_entry.json`` (kind ``entry_detail``): per trade id, what the candidate rules of the
  entry extension need and the set does not store: ``break`` (the level the confirmation candle
  closed beyond), ``close`` (that candle's close), and for Nested ``levels`` (the candidate ladder
  levels before the planned-reward check: the measured move, then the swings of the chart 4x up,
  oldest first, exactly what the ladder was built from) and ``anchor``; for D-line ``extreme``
  (the structure extreme, where TP2 sits) and ``attempt``.
- ``<set stem>_refused_rr.json`` (kind ``refused_planned_reward``): the signals that passed every
  entry rule of the set and were refused only by the live 1:1 planned-reward check
  (``bt3y_common.live_checks`` = ``reward_below_risk``), as trades with their first-level ladder
  and the same detail under ``x``. They carry no result (no ``recorded_r``) and the one-position
  rule is not applied here: ``run.py`` applies it when a candidate admits them. The baseline
  never takes them.

How it stays the same set: the script repeats the build of ``build_trades.py`` from the same
signals and candles (same functions, same order, same one-position rule) and refuses to write
anything unless the trades it rebuilt serialize to the registered fingerprint of the set. It
never opens the set file, and it prints and stores counts only: no result of any trade, on the
holdout as on dev. ``<set stem>_entry_build.json`` holds those counts.

Cross-checks against the live code (the values come from ``entry_detail.py``, which calls the
bot's own detectors and compares every signal with the stored one):
- the break level and the confirmation close: ``backend/src/app/strategy_brain/detector.py``
  lines 151, 197 and 214 (Nested); ``backend/src/app/strategy_brain/dline/live.py`` lines 331,
  365 and 504 (D-line);
- the planned-reward check: ``backend/src/app/services/planned_reward_risk.py`` lines 56
  (the worst edge of the entry zone), 81-96 (full-position risk, size-weighted reward, the runner
  counts zero) and 115 (reward >= risk), called for every demo entry at
  ``backend/src/app/services/governed_blofin_demo.py`` line 1688, for every plan at
  ``backend/src/app/services/canonical_trade_plan.py`` line 282, and in the paper loop at
  ``backend/src/app/services/automated_paper_loop.py`` lines 512-515 (there for SFP, which records
  the skip); the lab's copy is ``research/backtests/bt3y_common.live_checks``
  (``reward_below_risk``), compared with the live function in ``tests/test_entry_extension.py``;
- the Nested first-level ladder: ``automated_paper_loop.first_level_ladder_legs`` (line 1646) and
  ``htf_swing_levels`` (line 1604); the lab's copies are ``bt3y_simulate.ladder_for`` and
  ``build_trades.htf_levels_live``. Every rebuilt ladder is compared with the one on the trade.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "backtests"))

import build_trades  # noqa: E402
import store  # noqa: E402
from bt3y_common import TICK, live_checks  # noqa: E402
from bt3y_simulate import ladder_for  # noqa: E402
from replay import Market, baseline_stop_mode, rebuilt_ladder, simulate  # noqa: E402
from run import ms_of  # noqa: E402

VERSION = 1
GAP_BUCKETS = [(0.3, "under_0.3R"), (0.5, "0.3R_to_0.5R"), (1.0, "0.5R_to_1R"), (float("inf"), "1R_or_more")]


class BuildError(RuntimeError):
    pass


def detail_of(row: dict, raw: dict | None, levels: list[float] | None) -> dict:
    """The stored entry detail of one signal (floats; ``raw`` = its entry_detail.py record)."""
    if raw is None:
        raise BuildError(f"no detector detail for the signal at {row['detected_at']} ({row['symbol']} "
                         f"{row['family']} {row['timeframe']}): run entry_detail.py first")
    x = {"break": float(raw["break_level"]), "close": float(raw["confirm_close"])}
    if row["family"] == "nested":
        x["levels"], x["anchor"] = [float(p) for p in levels], float(raw["anchor"])
    else:
        x["extreme"], x["attempt"] = float(raw["structure_extreme"]), int(raw["attempt"])
    return x


def nested_levels(row: dict, mk: Market, rules: dict) -> tuple[float, list[float], list]:
    """(entry, candidate levels, first-level ladder) of a Nested signal, as ``build_trades._build``."""
    tf, sign = row["timeframe"], 1 if row["direction"] == "long" else -1
    b, sig_ms = mk.bars[tf], build_trades.iso_ms(row["detected_at"])
    i = build_trades.bisect_left(b["t"], sig_ms)
    market, stop = float(b["o"][i]), float(row["stop"])
    htf = build_trades.htf_levels_live(b, tf, sig_ms, sign, rules["nested"]["htf_swing_trigger_candles"])
    levels = [float(row["target"]), *htf]
    risk = (market - stop) * sign
    ladder = ladder_for(sign, market, stop, market + sign * 0.75 * risk, levels, [], TICK[row["symbol"]])
    return market, levels, ladder


def gap_bucket(trade: dict) -> str:
    """Which bucket the TP1-to-TP2 gap of the first-level ladder falls in (a count, never a result)."""
    sign, risk = trade["sign"], (trade["entry"] - trade["stop"]) * trade["sign"]
    gap = (trade["ladder"][1][0] - trade["ladder"][0][0]) * sign / risk
    return next(name for limit, name in GAP_BUCKETS if gap < limit)


def build(data: str, set_name: str, config: dict, register: str | None = None) -> dict:
    """Rebuild the set in memory, check its fingerprint, and return the two payloads and counts."""
    spec = config["sets"][set_name]
    rules, set_rules = config.get("baseline_rules"), config.get("trade_set_rules")
    if not set_rules or spec.get("set_version") is None:
        raise BuildError("the entry extension is built for set version 2 and later (config trade_set_rules)")
    registered = store.registered_set(int(spec["set_version"]), set_name, register)
    if not registered or not registered.get("sha256"):
        raise BuildError(f"set version {spec['set_version']} of {set_name!r} is not registered")
    hist = [p for p in spec["periods"] if p["source"] == "hist"]
    lo, hi = min(ms_of(p["from"]) for p in hist), max(ms_of(p["to"]) for p in hist)
    rows, raw = [], {}
    for path in sorted(glob.glob(os.path.join(data, "signals", "*.json"))):
        with open(path) as handle:
            rows += json.load(handle)
    for path in sorted(glob.glob(os.path.join(data, "signal_detail", "*.json"))):
        with open(path) as handle:
            raw.update(json.load(handle))
    rows.sort(key=lambda r: (r["detected_at"], r["timeframe"], r["direction"], r["family"]))
    per_coin = set_rules["one_position_per"] == "coin"
    markets, trades, busy_until, side, refused = {}, [], {}, {}, []
    checks: dict = {}  # "<family> <timeframe>" -> live-check reason -> count
    for row in rows:
        sig = build_trades.iso_ms(row["detected_at"])
        if not lo <= sig < hi:
            continue
        sym = row["symbol"]
        if sym not in markets:
            markets[sym] = Market.load(data, sym)
        mk = markets[sym]
        t, reason = build_trades.build_one_reason(row, mk, set_rules)
        sid = f"{row['family']}-{sym}-{row['timeframe']}-{sig}-{row['direction']}"
        if t is None:
            if reason != "live_checks":
                continue
            cell = checks.setdefault(f"{row['family']} {row['timeframe']}", {})
            sign = 1 if row["direction"] == "long" else -1
            if row["family"] == "nested":
                market, levels, ladder = nested_levels(row, mk, set_rules)
            else:  # a D-line ladder plans more than 1R (TP2 at 2R or more): never refused for reward
                b = mk.bars[row["timeframe"]]
                market, levels = float(b["o"][build_trades.bisect_left(b["t"], sig)]), None
                ladder = [(float(p), float(f)) for p, f in row["targets"]]
            why = live_checks(sign, market, float(row["stop"]), ladder)
            cell[why] = cell.get(why, 0) + 1
            if why != "reward_below_risk":
                continue
            if row["family"] != "nested":
                raise BuildError(f"a D-line signal refused by planned reward ({sid}): not expected")
            refused.append({
                "id": sid, "source": "hist", "family": "nested", "symbol": sym, "tf": row["timeframe"],
                "sign": sign, "signal_ms": sig, "entry_ms": sig, "entry": market, "stop": float(row["stop"]),
                "ladder": [[p, f] for p, f in ladder], "be": False, "trail": 5, "stage": row.get("stage"),
                "refused": "reward_below_risk", "x": detail_of(row, raw.get(sid), levels)})
            continue
        key = sym if per_coin else (t["family"], sym)
        if t["entry_ms"] < busy_until.get(key, 0):
            continue
        t["recorded_r"] = {}
        for s in config["slippage_bps"]:  # as build_trades.main: the fingerprint covers these numbers
            res = simulate(mk, t["tf"], t["sign"], t["entry_ms"], t["entry"], t["stop"], t["ladder"],
                           stop_mode=baseline_stop_mode(t, rules), trail=t["trail"], slip_bps=s)
            if res is None:
                break
            t["recorded_r"][str(s)] = round(res["r"], 6)
            if s == 0:
                busy_until[key] = res["exit_ms"]
        else:
            trades.append(t)
            levels = nested_levels(row, mk, set_rules)[1] if t["family"] == "nested" else None
            side[t["id"]] = detail_of(row, raw.get(sid), levels)
    rebuilt = hashlib.sha256(json.dumps(trades, sort_keys=True).encode()).hexdigest()
    if rebuilt != registered["sha256"]:
        raise BuildError(f"the rebuilt {set_name} set ({rebuilt[:12]}) is not the registered one "
                         f"({registered['sha256'][:12]}): the data folder does not reproduce the set. "
                         "Nothing written.")
    for t in trades:  # the stored detail gives back the ladder on the trade, for every trade
        back = rebuilt_ladder({**t, "x": side[t["id"]]}, t["entry"])
        if [list(leg) for leg in back] != t["ladder"]:
            raise BuildError(f"the stored levels do not rebuild the ladder of {t['id']}. Nothing written.")
        x, sign = side[t["id"]], t["sign"]
        if not (x["close"] - x["break"]) * sign > 0 or not (x["break"] - t["stop"]) * sign > 0:
            raise BuildError(f"{t['id']}: the break level is not between the stop and the close")
    spans = [(p["name"], p["source"], ms_of(p["from"]), ms_of(p["to"])) for p in spec["periods"]]
    counts = {"timeframe": {}, "coin": {}, "period": {}, "tp1_tp2_gap": {}, "next_level": {}}
    for t in refused:
        period = next((n for n, src, a0, b0 in spans if src == t["source"] and a0 <= t["signal_ms"] < b0), "-")
        ref = rebuilt_ladder(t, t["entry"], skip_first=True)
        if isinstance(ref, str):
            nxt = "none_beyond_tp2"
        else:
            nxt = "check_passes_with_it" if live_checks(t["sign"], t["entry"], t["stop"], ref) is None \
                else "check_still_fails"
        for group, label in (("timeframe", t["tf"]), ("coin", t["symbol"]), ("period", period),
                             ("tp1_tp2_gap", gap_bucket(t)), ("next_level", nxt)):
            counts[group][label] = counts[group].get(label, 0) + 1
    common = {"version": VERSION, "set": set_name, "for_set_file": spec["file"],
              "for_set_sha256": registered["sha256"]}
    return {"entry_detail": {**common, "kind": "entry_detail", "trades": side},
            "refused_planned_reward": {**common, "kind": "refused_planned_reward", "trades": refused},
            "summary": {**common, "set_trades": len(trades), "refused_trades": len(refused),
                        "live_checks": checks, "refused_counts": counts}}  # counts only: never an outcome


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", required=True)
    ap.add_argument("--set", required=True, choices=["dev", "holdout"], dest="set_name")
    a = ap.parse_args()
    config, config_sha = store.load_config(os.path.join(HERE, "config.json"))
    store.check_config_registered(config_sha)
    try:
        built = build(a.data, a.set_name, config)
    except BuildError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    out_dir = os.path.join(a.data, "trades")
    stem = os.path.splitext(config["sets"][a.set_name]["file"])[0]
    names = {"entry_detail": f"{stem}_entry.json", "refused_planned_reward": f"{stem}_refused_rr.json"}
    manifest_path = os.path.join(out_dir, "manifest.json")
    with open(manifest_path) as handle:
        manifest = json.load(handle)
    for kind, name in names.items():
        path = os.path.join(out_dir, name)
        with open(path, "w") as handle:
            json.dump(built[kind], handle, sort_keys=True)
        manifest[name] = store.sha256_file(path)
    with open(manifest_path, "w") as handle:
        json.dump(manifest, handle, indent=1)
    summary = {**built["summary"], "files": {kind: {"file": name, "sha256": manifest[name]}
                                             for kind, name in names.items()}}
    with open(os.path.join(out_dir, f"{stem}_entry_build.json"), "w") as handle:
        json.dump(summary, handle, indent=1, sort_keys=True)
    print(f"{a.set_name}: set {summary['for_set_sha256'][:12]} reproduced ({summary['set_trades']} trades); "
          f"entry detail sha {manifest[names['entry_detail']][:12]}; "
          f"{summary['refused_trades']} refused by planned reward, sha "
          f"{manifest[names['refused_planned_reward']][:12]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
