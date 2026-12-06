"""Export the lab leaderboard as static JSON for the web app's Research lab page.

  python -I research/lab/export_web.py           # rewrite the JSON
  python -I research/lab/export_web.py --check   # exit 1 when the committed JSON is stale

Also writes one small file per dev run, frontend/public/research-lab/runs/<key12>_<set>.json
(the name of the stored result, see ``result_names``), which the Results tab fetches when a run
is opened: the change in R per trade by coin, period and timeframe (from the stored result) and,
when results/<key12>_<set>_detail.json exists, the trades the candidate changed most (detail.py). No candles. Locked sets (the holdout) get no file.

Every run also carries ``setVersion`` and ``baselineVersion``: which trade set and which baseline
exits its row was scored on, looked up by the row's ``config_sha12`` in trade_sets.json (the
register of sets and configs). The same candidate re-tested after a set or baseline change is then
told apart on the page. A row whose config is not registered is an error, never a guess.

Reads leaderboard.csv, config.json, trade_sets.json, candidates/<id>.json, results/ and the owner-idea side files
idea_links.json (candidate id -> idea id or ids) and idea_outcomes.json (ideas the lab could not
express; append-only). Writes frontend/src/lib/research-lab/research-lab.json; each run carries
``ideaIds`` (the owner ideas linked to its candidate, usually none) and the top level carries
``ideaOutcomes``, so the web app's Ideas tab can match results by idea id. Deterministic (no
clock, no network, no
LLM, no exchange): the same inputs always give the same bytes, so a test can compare the
committed file with a fresh export. Run it after every run.py that appends a row.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sys
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
DEFAULT_OUT = os.path.join(REPO, "frontend", "src", "lib", "research-lab", "research-lab.json")

DEFAULT_RUNS_OUT = os.path.join(REPO, "frontend", "public", "research-lab", "runs")
RUN_FILE_RE = re.compile(r"^[0-9a-f]{12}_[a-z]+\.json$")
RUN_FILE_VERSION = 1
MAX_RUN_FILE_BYTES = 120_000  # size budget of one per-run file (docs/plans/research_results_charts.md)
TF_ORDER = ["15m", "30m", "1h", "2h", "4h"]

SET_LABELS = {"dev": "Two years of trades", "holdout": "Locked unseen data"}

# Id tokens shown to people. Unknown tokens pass through unchanged.
WORDS = {
    "be": "break-even",
    "struct": "structure",
    "htf": "higher timeframe",
    "tp": "TP",
    "tp1": "TP1",
    "tp2": "TP2",
    "tp3": "TP3",
    "1r": "1R",
}

# Short summaries of the written checks. Each names the document it comes from.
FINDINGS = [
    {
        "title": "Exits were not the weak point",
        "text": "About 7 in 10 losing Nested trades never reach the first target (TP1 at 0.75R)."
        " Moving targets to nearby support or resistance cannot rescue a trade that never"
        " gets there.",
        "source": "docs/strategies/tp_levels_check_2026-12-03.md",
    },
    {
        "title": "Structure stops after targets don't help",
        "text": "Moving the stop to the last swing after each target barely changed results:"
        " most of the position is closed before a usable swing exists (a swing existed at only"
        " 26 of 427 TP1 fills). None of the five variants passed the first stage.",
        "source": "docs/strategies/structure_stops_check_2026-12-03.md",
    },
    {
        "title": "Break-even after TP1 doesn't help Nested",
        "text": "On unseen 2020-2023 data no break-even variant beat the current stop in any"
        " Nested timeframe. It raises the win rate but cuts winners short by about as much.",
        "source": "docs/strategies/breakeven_check_2026-12-02.md",
    },
]


UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
IDEA_OUTCOMES = {"not_expressible"}


def _sha12(path: str) -> str:
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()[:12]


def _read_json(path: str, default: Any) -> Any:
    if not os.path.isfile(path):
        return default
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def idea_links(lab_dir: str) -> dict[str, list[str]]:
    """idea_links.json: {"<candidate id>": "<idea uuid>" | ["<idea uuid>", ...]}.

    A list links several owner ideas to one candidate (an idea that duplicates a candidate
    already tested shares its result). Missing file = no links. Returned sorted.
    """
    links = _read_json(os.path.join(lab_dir, "idea_links.json"), {})
    if not isinstance(links, dict):
        raise ValueError("idea_links.json must be an object of candidate id -> idea id(s)")
    out: dict[str, list[str]] = {}
    for cid in sorted(links):
        ideas = links[cid] if isinstance(links[cid], list) else [links[cid]]
        if not ideas or not all(isinstance(i, str) and UUID_RE.match(i) for i in ideas):
            raise ValueError(f"idea_links.json: bad entry {cid!r}: idea ids must be lowercase UUIDs")
        if len(set(ideas)) != len(ideas):
            raise ValueError(f"idea_links.json: entry {cid!r} repeats an idea id")
        out[cid] = sorted(ideas)
    return out


def idea_outcomes(lab_dir: str) -> list[dict[str, str]]:
    """idea_outcomes.json: append-only list of {ideaId, date, outcome, note}, in file order."""
    rows = _read_json(os.path.join(lab_dir, "idea_outcomes.json"), [])
    if not isinstance(rows, list):
        raise ValueError("idea_outcomes.json must be a list")
    out = []
    for row in rows:
        if not isinstance(row, dict) or set(row) - {"ideaId", "date", "outcome", "note"}:
            raise ValueError(f"idea_outcomes.json: bad entry {row!r}")
        idea, day, outcome = row.get("ideaId"), row.get("date"), row.get("outcome")
        note = row.get("note", "")
        if not isinstance(idea, str) or not UUID_RE.match(idea):
            raise ValueError(f"idea_outcomes.json: ideaId must be a lowercase UUID: {row!r}")
        if not isinstance(day, str) or not DATE_RE.match(day):
            raise ValueError(f"idea_outcomes.json: date must be YYYY-MM-DD: {row!r}")
        if outcome not in IDEA_OUTCOMES:
            raise ValueError(f"idea_outcomes.json: outcome must be one of {sorted(IDEA_OUTCOMES)}")
        if not isinstance(note, str):
            raise ValueError(f"idea_outcomes.json: note must be text: {row!r}")
        out.append({"ideaId": idea, "date": day, "outcome": outcome, "note": note})
    return out


def config_versions(lab_dir: str) -> dict[str, dict[str, int]]:
    """trade_sets.json ``configs``: config_sha12 -> {"set_version", "baseline_version", ...}."""
    register = _read_json(os.path.join(lab_dir, "trade_sets.json"), None)
    if not isinstance(register, dict) or not isinstance(register.get("configs"), dict):
        raise ValueError("trade_sets.json is missing or has no 'configs' object")
    return register["configs"]


def row_versions(versions: dict[str, dict[str, int]], row: dict[str, str]) -> dict[str, int]:
    """The set and baseline version one leaderboard row was scored on."""
    entry = versions.get(row["config_sha12"])
    if entry is None:
        raise ValueError(f"trade_sets.json: config {row['config_sha12']!r} is not registered")
    return {"setVersion": int(entry["set_version"]), "baselineVersion": int(entry["baseline_version"])}


def humanise(candidate_id: str) -> str:
    words = [WORDS.get(token, token) for token in candidate_id.split("-") if token]
    text = " ".join(words)
    return text[:1].upper() + text[1:]


def _period_span(periods: list[dict[str, Any]]) -> str:
    scored = [p for p in periods if not p.get("report_only")]
    first, last = scored[0]["from"], scored[-1]["to"]
    # "to" is exclusive (first day of the next month); show the last month included.
    year, month = int(last[:4]), int(last[5:7])
    year, month = (year - 1, 12) if month == 1 else (year, month - 1)
    return f"{first[:7]} to {year:04d}-{month:02d}"


def pass_rule(config: dict[str, Any]) -> dict[str, Any]:
    bps = config["primary_slippage_bps"]
    sets = []
    for name in ("dev", "holdout"):
        rule = config["pass_rule"][name]
        periods = config["sets"][name]["periods"]
        scored = len([p for p in periods if not p.get("report_only")])
        parts = [f"add at least +{rule['min_diff_r_per_trade']:g}R per trade"]
        if rule["ci_low_must_exceed_zero"]:
            parts.append("have the whole 95% interval above zero")
        parts.append(f"be better in at least {rule['min_periods_better']} of {scored} periods")
        text = ", ".join(parts[:-1]) + f" and {parts[-1]}"
        sets.append(
            {
                "set": name,
                "label": SET_LABELS[name],
                "span": _period_span(periods),
                "locked": bool(config["sets"][name].get("locked", False)),
                "minDiffRPerTrade": rule["min_diff_r_per_trade"],
                "ciLowMustExceedZero": rule["ci_low_must_exceed_zero"],
                "minPeriodsBetter": rule["min_periods_better"],
                "periodsScored": scored,
                "text": f"Against the current rules, after costs at {bps} bps slippage, a change"
                f" must {text}.",
            }
        )
    return {
        "primarySlippageBps": bps,
        "slippageBps": list(config["slippage_bps"]),
        "sets": sets,
    }


def _hypothesis(lab_dir: str, candidate_id: str) -> str | None:
    path = os.path.join(lab_dir, "candidates", f"{candidate_id}.json")
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as handle:
        value = json.load(handle).get("hypothesis")
    return value if isinstance(value, str) and value.strip() else None


def _num(value: str) -> float:
    return round(float(value), 5)


def result_names(row: dict[str, str]) -> list[str]:
    """Where run.py may have stored this row's result (store.result_stem), likeliest first.

    Config version 2 and later: 12 hex of SHA-256("<candidate hash>:<config sha12>") (a re-run
    under a changed config keeps the earlier file). Config version 1: the candidate hash12.
    """
    keyed = hashlib.sha256(f"{row['candidate_hash']}:{row['config_sha12']}".encode()).hexdigest()[:12]
    return [f"{keyed}_{row['set']}.json", f"{row['candidate_hash'][:12]}_{row['set']}.json"]


def _stored_result(
    lab_dir: str, row: dict[str, str], config: dict[str, Any]
) -> tuple[str, dict[str, Any]] | None:
    """(file name, stored result) of this leaderboard row, or None.

    None for a locked set (the holdout shows only what the leaderboard shows), when no result file
    exists, or when the file belongs to another run of the same candidate (a re-run under the same
    config overwrites it).
    """
    if config["sets"].get(row["set"], {"locked": True}).get("locked"):
        return None
    for name in result_names(row):
        result = _read_json(os.path.join(lab_dir, "results", name), None)
        if isinstance(result, dict) and _same_run(result, row):
            return name, result
    return None


def _same_run(result: dict[str, Any], row: dict[str, str]) -> bool:
    return (
        result.get("candidate_hash") == row["candidate_hash"]
        and result.get("set") == row["set"]
        and result.get("run_at") == row["timestamp_utc"]
        and str(result.get("set_sha256", "")).startswith(row["set_sha12"])
        and str(result.get("config_sha256", "")).startswith(row["config_sha12"])
        and str(result.get("primary_slippage_bps")) == row["slippage_bps"]
    )


def _stored_detail(lab_dir: str, name: str, result: dict[str, Any]) -> dict[str, Any] | None:
    """The ``_detail.json`` next to result file ``name`` when it belongs to exactly that result."""
    stem = name[: -len(".json")]
    try:
        detail = _read_json(os.path.join(lab_dir, "results", f"{stem}_detail.json"), None)
    except (OSError, ValueError) as exc:  # unreadable or not JSON: the run keeps its breakdowns
        print(f"warning: {stem}_detail.json skipped ({type(exc).__name__}: {exc})", file=sys.stderr)
        return None
    if not isinstance(detail, dict) or detail.get("version") != 1:
        return None
    keys = ("candidate_hash", "set", "set_sha256", "config_sha256", "run_at")
    if any(detail.get(k) != result[k] for k in keys):
        return None
    if detail.get("slippage_bps") != result["primary_slippage_bps"]:
        return None
    return detail


def _breakdown(rows: dict[str, Any], order: list[str]) -> list[dict[str, Any]]:
    rank = {label: i for i, label in enumerate(order)}
    out = []
    for label in sorted(rows, key=lambda lab: (rank.get(lab, len(rank)), lab)):
        row = rows[label]
        out.append(
            {
                "label": label,
                "trades": int(row["slots"]),
                "diff": round(float(row["diff_per_trade"]), 4),
                "diffNetR": round(float(row["diff_net_r"]), 2),
                "countChange": int(row["trade_count_change"]),
            }
        )
    return out


def _web_side(side: dict[str, Any]) -> dict[str, Any]:
    if not side["taken"]:
        return {"taken": False, "r": 0, "reason": side["reason"]}
    return {
        "taken": True,
        "r": side["r"],
        "targets": side["targets"],
        "fills": [[ms // 1000, fraction, price, kind] for ms, fraction, price, kind in side["fills"]],
        "exitTime": side["exit_ms"] // 1000,
    }


def _web_trade(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "symbol": row["symbol"],
        "tf": row["tf"],
        "family": row["family"],
        "direction": row["direction"],
        "period": row["period"],
        "entryTime": row["entry_ms"] // 1000,
        "entry": row["entry"],
        "stop": row["stop"],
        "delta": row["delta"],
        "base": _web_side(row["base"]),
        "cand": _web_side(row["cand"]),
    }


def run_file(lab_dir: str, row: dict[str, str], config: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """(file name, payload) of the per-run file of one leaderboard row, or None."""
    stored = _stored_result(lab_dir, row, config)
    if stored is None:
        return None
    file_name, result = stored
    primary = result["levels"][str(result["primary_slippage_bps"])]
    periods = [p["name"] for p in config["sets"][row["set"]]["periods"]]
    detail = _stored_detail(lab_dir, file_name, result)
    lists = None
    if detail is not None:
        try:
            lists = {
                "improvedTotal": int(detail["improved_total"]),
                "worsenedTotal": int(detail["worsened_total"]),
                "improved": [_web_trade(t) for t in detail["improved"]],
                "worsened": [_web_trade(t) for t in detail["worsened"]],
            }
        except (KeyError, TypeError, ValueError) as exc:  # malformed: the run keeps its breakdowns
            name = file_name.replace(".json", "_detail.json")
            print(f"warning: {name} skipped ({type(exc).__name__}: {exc})", file=sys.stderr)
            lists = None
    payload = {
        "version": RUN_FILE_VERSION,
        "fingerprint": row["candidate_hash"][:8],
        "set": row["set"],
        "slippageBps": result["primary_slippage_bps"],
        "trades": result["slots"],
        "breakdowns": {
            "coin": _breakdown(primary["by_coin"], []),
            "period": _breakdown(primary["by_period"], periods),
            "timeframe": _breakdown(primary["by_timeframe"], TF_ORDER),
        },
        "lists": lists,
    }
    return file_name, _fit(payload)


def _fit(payload: dict[str, Any]) -> dict[str, Any]:
    """Keep the file within MAX_RUN_FILE_BYTES: halve both trade lists until it fits.

    The lists are sorted biggest change first, so the trades dropped are the smallest changes;
    the totals are kept, and the page says "the N biggest of M".
    """
    lists = payload["lists"]
    while lists is not None and len(render_run_file(payload).encode("utf-8")) > MAX_RUN_FILE_BYTES:
        longest = max(len(lists["improved"]), len(lists["worsened"]))
        if longest == 0:
            break  # only the breakdowns are left; they are a few hundred bytes
        keep = longest // 2
        lists["improved"], lists["worsened"] = lists["improved"][:keep], lists["worsened"][:keep]
    return payload


def render_run_file(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"


def run_files(lab_dir: str = HERE) -> dict[str, str]:
    """Every per-run file: {file name: text}. A pure function of the committed lab files."""
    with open(os.path.join(lab_dir, "config.json"), encoding="utf-8") as handle:
        config = json.load(handle)
    with open(os.path.join(lab_dir, "leaderboard.csv"), encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    out: dict[str, str] = {}
    for row in rows:
        made = run_file(lab_dir, row, config)
        if made is not None:
            out[made[0]] = render_run_file(made[1])
    return dict(sorted(out.items()))


def stale_run_files(folder: str, files: dict[str, str]) -> list[str]:
    """Names that are missing, different or left over in ``folder``."""
    bad = []
    for name, text in files.items():
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as handle:
                if handle.read() != text:
                    bad.append(name)
        except FileNotFoundError:
            bad.append(name)
    present = os.listdir(folder) if os.path.isdir(folder) else []
    return bad + sorted(n for n in present if RUN_FILE_RE.match(n) and n not in files)


def write_run_files(folder: str, files: dict[str, str]) -> None:
    os.makedirs(folder, exist_ok=True)
    for name in os.listdir(folder):
        if RUN_FILE_RE.match(name) and name not in files:
            os.remove(os.path.join(folder, name))
    for name, text in files.items():
        with open(os.path.join(folder, name), "w", encoding="utf-8") as handle:
            handle.write(text)


def runs(lab_dir: str) -> list[dict[str, Any]]:
    with open(os.path.join(lab_dir, "leaderboard.csv"), encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    with open(os.path.join(lab_dir, "config.json"), encoding="utf-8") as handle:
        config = json.load(handle)
    links = idea_links(lab_dir)
    versions = config_versions(lab_dir)
    out = []
    for index, row in enumerate(rows):
        cid = row["candidate_id"]
        made = run_file(lab_dir, row, config)
        out.append(
            {
                "key": f"{index}:{cid}:{row['set']}",
                "timestamp": row["timestamp_utc"],
                "title": humanise(cid),
                "hypothesis": _hypothesis(lab_dir, cid),
                "set": row["set"],
                **row_versions(versions, row),
                "slippageBps": int(row["slippage_bps"]),
                # The slots the run was scored over: the trades of the set, plus the refused signals a
                # candidate of the entry extension admits (none for every other run, where this is
                # the number of baseline trades).
                "trades": int(row["slots"]),
                "tradesTaken": int(row["trades_cand"]),
                "rPerTradeBase": _num(row["r_per_slot_base"]),
                "rPerTradeCandidate": _num(row["r_per_slot_cand"]),
                "diff": _num(row["diff_per_trade"]),
                "ciLow": _num(row["ci_low"]),
                "ciHigh": _num(row["ci_high"]),
                "losersFixed": int(row["losers_fixed"]),
                "winnersBroken": int(row["winners_broken"]),
                "periodsBetter": int(row["periods_better"]),
                "periodsTotal": int(row["periods_total"]),
                "passed": row["passed"].strip() == "1",
                "fingerprint": row["candidate_hash"][:8],
                "ideaIds": links.get(cid, []),
                # The per-run file the page fetches on demand; "trades" = it has the trade lists.
                "detail": None if made is None else {"file": made[0], "trades": made[1]["lists"] is not None},
            }
        )
    # Newest first; rows logged in the same second keep their reverse log order.
    out.sort(key=lambda run: (run["timestamp"], int(run["key"].split(":")[0])), reverse=True)
    return out


def build(lab_dir: str = HERE) -> dict[str, Any]:
    with open(os.path.join(lab_dir, "config.json"), encoding="utf-8") as handle:
        config = json.load(handle)
    all_runs = runs(lab_dir)
    current = config_versions(lab_dir).get(_sha12(os.path.join(lab_dir, "config.json")))
    if current is None:
        raise ValueError("trade_sets.json: the current config.json is not registered")
    return {
        "source": "research/lab/leaderboard.csv",
        "updated": all_runs[0]["timestamp"] if all_runs else None,
        "passRule": pass_rule(config),
        # What a run logged today is scored on; older rows carry their own versions.
        "current": {"setVersion": int(current["set_version"]),
                    "baselineVersion": int(current["baseline_version"])},
        "runs": all_runs,
        "findings": FINDINGS,
        "ideaOutcomes": idea_outcomes(lab_dir),
    }


def render(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=DEFAULT_OUT)
    parser.add_argument("--runs-out", default=DEFAULT_RUNS_OUT, help="folder of the per-run files")
    parser.add_argument("--check", action="store_true", help="fail when --out or --runs-out is stale")
    args = parser.parse_args(argv)
    data = build()
    text = render(data)
    files = run_files()
    if args.check:
        try:
            with open(args.out, encoding="utf-8") as handle:
                current = handle.read()
        except FileNotFoundError:
            current = ""
        if current != text:
            print(f"stale: {args.out}; run python -I research/lab/export_web.py", file=sys.stderr)
            return 1
        stale = stale_run_files(args.runs_out, files)
        if stale:
            print(
                f"stale: {args.runs_out} ({', '.join(stale)}); run python -I research/lab/export_web.py",
                file=sys.stderr,
            )
            return 1
        return 0
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        handle.write(text)
    write_run_files(args.runs_out, files)
    print(f"wrote {args.out} ({len(data['runs'])} runs) and {len(files)} per-run files in {args.runs_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
