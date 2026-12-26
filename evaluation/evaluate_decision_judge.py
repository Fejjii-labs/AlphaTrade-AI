#!/usr/bin/env python3
"""Decision-record judge evaluation and regression gate.

Default (replay): offline and deterministic. Reads recorded verdicts from the replay cache,
compares the overall mean score and per-criterion label agreement with the committed baseline,
and exits 1 on a regression or a stale/missing replay entry. No provider, no network.

--reference: grade with the offline reference grader (rules, not a model). No network.
--live: call the real judge model (Settings.judge_model). Opt-in only: needs --live AND
        DECISION_JUDGE_LIVE=1 in the environment, a non-mock provider mode,
        OPENAI_API_KEY, and --max-items. Billed. Never call the real model in tests or CI.
--record: write verdicts and live item failures into the replay cache.
--update-baseline: rewrite the baseline from the current replay metrics (a deliberate change).
        The pinned risk-fail item ids are kept (new ones are added, none are dropped).

Unreadable or malformed input (missing file, bad JSON, schema violation) prints a FAIL line and
exits 1.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend" / "src"))

from pydantic import ValidationError  # noqa: E402

from app.decision_judge.gate import (  # noqa: E402
    GoldenSet,
    ReplayCache,
    StaleReplayError,
    Tolerance,
    baseline_from,
    compute_metrics,
    expected_risk_failures,
    load_baseline,
    load_golden_set,
    load_replay,
    reference_verdict,
    replay_entry,
    replay_verdicts,
    run_gate,
    write_json,
)
from app.decision_judge.judge import JudgeVerdict  # noqa: E402

DATASETS = REPO_ROOT / "evaluation" / "datasets"
GOLDEN = DATASETS / "decision_golden_set.json"
REPLAY = DATASETS / "decision_judge_replay.json"
BASELINE = REPO_ROOT / "evaluation" / "baselines" / "decision_judge_baseline.json"
LIVE_ENV = "DECISION_JUDGE_LIVE"
DEFAULT_TOLERANCE = Tolerance(overall_mean=0.25, agreement=0.10)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--golden", type=Path, default=GOLDEN)
    parser.add_argument("--replay", type=Path, default=REPLAY)
    parser.add_argument("--baseline", type=Path, default=BASELINE)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--reference", action="store_true", help="Offline reference grader.")
    source.add_argument("--live", action="store_true", help="Real judge model (billed).")
    parser.add_argument("--max-items", type=int, help="Required with --live: item cap.")
    parser.add_argument("--record", action="store_true", help="Write verdicts to the replay.")
    parser.add_argument("--update-baseline", action="store_true")
    return parser


def _grade(
    golden: GoldenSet, args: argparse.Namespace
) -> tuple[dict[str, JudgeVerdict], dict[str, str]]:
    items = golden.items
    if args.reference:
        return {item.id: reference_verdict(item.record) for item in items}, {}
    if os.environ.get(LIVE_ENV) != "1" or not args.max_items or args.max_items < 1:
        raise SystemExit(f"--live needs {LIVE_ENV}=1 and --max-items N (N >= 1).")
    from app.core.config import Settings
    from app.decision_judge.judge import DecisionJudge, JudgeOutputError, JudgeUnavailableError
    from app.providers.llm import OpenAILLMProvider

    settings = Settings()
    if settings.provider_mode.strip().lower() == "mock":
        raise SystemExit("--live refuses the mock LLM provider; configure a real provider.")
    api_key = settings.openai_api_key.strip()
    if not api_key:
        raise SystemExit("--live requires a non-empty OPENAI_API_KEY.")
    llm = OpenAILLMProvider(
        api_key=api_key,
        base_url=settings.openai_base_url,
        model=settings.judge_model,
        fallback=None,
        fail_closed=True,
    )
    judge = DecisionJudge(llm, settings)
    selected = items[: args.max_items]
    print(f"Live judge: {len(selected)} item(s) with model {settings.judge_model}.", flush=True)
    verdicts = {}
    failures = {}
    for item in selected:
        try:
            verdicts[item.id] = judge.judge(item.record, correlation_id=f"judge:{item.id}")
        except JudgeUnavailableError as exc:
            failures[item.id] = str(exc)  # Router failure category, never provider text.
        except JudgeOutputError:
            failures[item.id] = "invalid_output"
        if item.id in failures:
            print(f"FAIL live judge for {item.id}: {failures[item.id]}.", file=sys.stderr)
    return verdicts, failures


def _record(
    golden: GoldenSet,
    path: Path,
    verdicts: dict[str, JudgeVerdict],
    failures: dict[str, str],
) -> None:
    existing = load_replay(path) if path.exists() else None
    entries = dict(existing.entries) if existing else {}
    recorded_failures = dict(existing.failures) if existing else {}
    for item in golden.items:
        if item.id in verdicts:
            entries[item.id] = replay_entry(item, verdicts[item.id])
            recorded_failures.pop(item.id, None)
        elif item.id in failures:
            entries.pop(item.id, None)
            recorded_failures[item.id] = failures[item.id]
    note = (
        "Recorded judge verdicts. provenance.producer 'reference' = offline reference grader "
        "(rules, not a model); 'model' = a live judge call with its prompt version and SHA-256."
    )
    write_json(
        path,
        ReplayCache(
            schema_version="decision-judge-replay/v1",
            note=note,
            entries=entries,
            failures=recorded_failures,
        ),
    )
    print(f"Recorded {len(verdicts)} verdict(s) and {len(failures)} item failure(s) to {path}.")


def _print_verdicts(verdicts: dict[str, JudgeVerdict]) -> None:
    for item_id, verdict in verdicts.items():
        status = "PASS" if verdict.overall_passed else "FAIL"
        print(f"{status} {item_id}: overall {verdict.overall_score:.2f}")


def _input_error(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"]) or "<root>"
        count = exc.error_count()
        return f"{exc.title}: {count} validation error(s); first at {where}: {first['msg']}"
    return f"{type(exc).__name__}: {exc}"


def main() -> int:
    args = _parser().parse_args()
    try:
        return _run(args)
    except StaleReplayError as exc:
        print(f"FAIL {exc}")
        print("\nDecision judge gate (replay): FAIL")
        return 1
    except (OSError, ValueError) as exc:  # ValidationError is a ValueError.
        print(f"FAIL malformed or unreadable input: {_input_error(exc)}")
        print("\nDecision judge gate (replay): FAIL")
        return 1


def _run(args: argparse.Namespace) -> int:
    golden = load_golden_set(args.golden)
    if args.reference or args.live:
        verdicts, failures = _grade(golden, args)
        _print_verdicts(verdicts)
        if args.record:
            _record(golden, args.replay, verdicts, failures)
        return int(bool(failures))
    if args.update_baseline:
        metrics = compute_metrics(golden, replay_verdicts(golden, load_replay(args.replay)))
        previous = load_baseline(args.baseline) if args.baseline.exists() else None
        tolerance = previous.tolerance if previous else DEFAULT_TOLERANCE
        # Never drop a pinned risk-fail id here; removing one is a hand edit of the baseline.
        pinned = list(previous.risk_fail_items) if previous else []
        pinned += [item_id for item_id in expected_risk_failures(golden) if item_id not in pinned]
        note = "Replay-mode metrics; refresh only on purpose (labels confirmed, prompt bumped)."
        write_json(args.baseline, baseline_from(metrics, tolerance, note, pinned))
        print(f"Baseline written to {args.baseline}.")
    result = run_gate(golden, load_replay(args.replay), load_baseline(args.baseline))
    if result.metrics is not None:
        print(json.dumps(result.metrics.model_dump(mode="json"), indent=2))
    for failure in result.failures:
        print(f"FAIL {failure}")
    print(f"\nDecision judge gate (replay): {'PASS' if result.passed else 'FAIL'}")
    return 0 if result.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
