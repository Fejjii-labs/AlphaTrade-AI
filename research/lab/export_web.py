"""Export the lab leaderboard as static JSON for the web app's Research lab page.

  python -I research/lab/export_web.py           # rewrite the JSON
  python -I research/lab/export_web.py --check   # exit 1 when the committed JSON is stale

Reads leaderboard.csv, config.json, candidates/<id>.json and the owner-idea side files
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
import json
import os
import re
import sys
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
DEFAULT_OUT = os.path.join(REPO, "frontend", "src", "lib", "research-lab", "research-lab.json")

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


def runs(lab_dir: str) -> list[dict[str, Any]]:
    with open(os.path.join(lab_dir, "leaderboard.csv"), encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    links = idea_links(lab_dir)
    out = []
    for index, row in enumerate(rows):
        cid = row["candidate_id"]
        out.append(
            {
                "key": f"{index}:{cid}:{row['set']}",
                "timestamp": row["timestamp_utc"],
                "title": humanise(cid),
                "hypothesis": _hypothesis(lab_dir, cid),
                "set": row["set"],
                "slippageBps": int(row["slippage_bps"]),
                "trades": int(row["trades_base"]),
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
            }
        )
    # Newest first; rows logged in the same second keep their reverse log order.
    out.sort(key=lambda run: (run["timestamp"], int(run["key"].split(":")[0])), reverse=True)
    return out


def build(lab_dir: str = HERE) -> dict[str, Any]:
    with open(os.path.join(lab_dir, "config.json"), encoding="utf-8") as handle:
        config = json.load(handle)
    all_runs = runs(lab_dir)
    return {
        "source": "research/lab/leaderboard.csv",
        "updated": all_runs[0]["timestamp"] if all_runs else None,
        "passRule": pass_rule(config),
        "runs": all_runs,
        "findings": FINDINGS,
        "ideaOutcomes": idea_outcomes(lab_dir),
    }


def render(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=DEFAULT_OUT)
    parser.add_argument("--check", action="store_true", help="fail when --out is stale")
    args = parser.parse_args(argv)
    data = build()
    text = render(data)
    if args.check:
        try:
            with open(args.out, encoding="utf-8") as handle:
                current = handle.read()
        except FileNotFoundError:
            current = ""
        if current != text:
            print(f"stale: {args.out}; run python -I research/lab/export_web.py", file=sys.stderr)
            return 1
        return 0
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        handle.write(text)
    print(f"wrote {args.out} ({len(data['runs'])} runs)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
