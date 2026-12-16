"""Leaderboard, holdout lock, trade-set integrity and the pass rule. Stdlib only."""

from __future__ import annotations

import csv
import hashlib
import json
import os
from datetime import UTC, datetime

COLUMNS = [
    "timestamp_utc", "candidate_id", "candidate_hash", "set", "set_sha12", "config_sha12",
    "slippage_bps", "slots", "trades_base", "trades_cand", "r_per_slot_base", "r_per_slot_cand",
    "diff_per_trade", "ci_low", "ci_high", "net_r_base", "net_r_cand", "max_dd_base",
    "max_dd_cand", "win_rate_base", "win_rate_cand", "losers_fixed", "winners_broken",
    "periods_better", "periods_total", "passed",
]


class LabError(RuntimeError):
    """A refusal: the run must stop and say why (exit code 2)."""


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_config(path: str) -> tuple[dict, str]:
    with open(path) as handle:
        cfg = json.load(handle)
    return cfg, sha256_file(path)


REGISTER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "trade_sets.json")


def check_config_registered(config_sha: str, register: str | None = None) -> None:
    """Refuse any config that is not the register's ``current_config``.

    A copied config that drops ``locked`` or ``set_version``, or loosens the pass rule, has another
    SHA-256 and never runs: not on dev, not on the holdout. Only a maintainer changes the register.
    """
    with open(register or REGISTER) as handle:
        current = json.load(handle).get("current_config")
    if not current or config_sha[:12] != current:
        raise LabError(f"config {config_sha[:12]} is not the registered current config ({current}, "
                       "trade_sets.json). Refusing to run.")


def registered_set(set_version: int, set_name: str, register: str | None = None) -> dict | None:
    """The entry of one set in ``trade_sets.json`` ({"sha256", "trades", ...}), or None."""
    with open(register or REGISTER) as handle:
        versions = json.load(handle)["versions"]
    for entry in versions:
        if entry["set_version"] == set_version:
            return entry["sets"].get(set_name)
    return None


def load_trade_set(data: str, set_name: str, config: dict, register: str | None = None) -> tuple[list[dict], str]:
    """Trades of one set, verified against ``<data>/trades/manifest.json`` (written by build_trades).

    When the config names a ``set_version`` for the set (config version 3 and later), the file must
    also be the one registered for that version in ``trade_sets.json``: a rebuilt data folder has
    to reproduce the set exactly, and a set of another version is never run by mistake.
    """
    folder = os.path.join(data, "trades")
    name = config["sets"][set_name]["file"]
    path = os.path.join(folder, name)
    manifest_path = os.path.join(folder, "manifest.json")
    if not os.path.exists(path):
        raise LabError(f"trade set missing: {path} (build it with build_trades.py)")
    if not os.path.exists(manifest_path):
        raise LabError(f"{manifest_path} missing: sets must be built by build_trades.py")
    with open(manifest_path) as handle:
        manifest = json.load(handle)
    actual = sha256_file(path)
    if manifest.get(name) != actual:
        raise LabError(f"{name} does not match the manifest: the set was edited. Refusing to run.")
    version = config["sets"][set_name].get("set_version")
    if version is not None:
        entry = registered_set(int(version), set_name, register)
        if not entry or not entry.get("sha256"):
            raise LabError(f"set version {version} of {set_name!r} has no fingerprint in trade_sets.json. "
                           "Refusing to run.")
        if entry["sha256"] != actual:
            raise LabError(f"{name} ({actual[:12]}) is not the registered set version {version} "
                           f"({entry['sha256'][:12]}, trade_sets.json). Rebuild the data folder as "
                           "AGENT_LOOP.md says; do not edit the register. Refusing to run.")
    with open(path) as handle:
        return json.load(handle), actual


COMPANIONS = ("entry_detail", "refused_planned_reward")


def registered_companion(set_version: int, set_name: str, kind: str, register: str | None = None) -> dict | None:
    """The register entry of one companion file of a set (``sets.<name>.companions.<kind>``)."""
    entry = registered_set(set_version, set_name, register)
    return ((entry or {}).get("companions") or {}).get(kind)


def load_companion(data: str, set_name: str, config: dict, kind: str, set_sha: str,
                   register: str | None = None) -> tuple[dict, str]:
    """A companion file of a trade set (PREREG_entry_targets_2026-12-06.md), verified like a set.

    ``kind``: ``entry_detail`` (per-trade break level, confirmation close and ladder levels, keyed
    by trade id) or ``refused_planned_reward`` (the signals the live 1:1 planned-reward check
    refused, as trades). The file must match ``manifest.json``, be the one registered in
    ``trade_sets.json`` for this set version, and say it was built for exactly the set being run
    (``set_sha``). A companion is never run without the register: a config with no
    ``set_version`` is refused. Call it only after the set itself was loaded, so the holdout lock
    has already been checked.
    """
    if kind not in COMPANIONS:
        raise LabError(f"unknown companion {kind!r}")
    version = config["sets"][set_name].get("set_version")
    if version is None:
        raise LabError("the entry extension needs a registered set version (config version 3 or later)")
    entry = registered_companion(int(version), set_name, kind, register)
    if not entry or not entry.get("sha256") or not entry.get("file"):
        raise LabError(f"{kind} of set version {version} {set_name!r} has no fingerprint in trade_sets.json. "
                       "Refusing to run.")
    folder = os.path.join(data, "trades")
    path = os.path.join(folder, entry["file"])
    manifest_path = os.path.join(folder, "manifest.json")
    if not os.path.exists(path):
        raise LabError(f"companion file missing: {path} (build it with build_entry.py)")
    with open(manifest_path) as handle:
        manifest = json.load(handle)
    actual = sha256_file(path)
    if manifest.get(entry["file"]) != actual:
        raise LabError(f"{entry['file']} does not match the manifest: the file was edited. Refusing to run.")
    if entry["sha256"] != actual:
        raise LabError(f"{entry['file']} ({actual[:12]}) is not the registered {kind} of set version "
                       f"{version} ({entry['sha256'][:12]}, trade_sets.json). Rebuild it as AGENT_LOOP.md "
                       "says; do not edit the register. Refusing to run.")
    with open(path) as handle:
        payload = json.load(handle)
    if payload.get("kind") != kind or payload.get("for_set_sha256") != set_sha:
        raise LabError(f"{entry['file']} was not built for this trade set ({set_sha[:12]}). Refusing to run.")
    return payload, actual


def run_key(cand_hash: str, config_sha: str) -> str:
    """12 hex digits naming one candidate under one config (config version 2 and later)."""
    return hashlib.sha256(f"{cand_hash}:{config_sha[:12]}".encode()).hexdigest()[:12]


def result_stem(cand_hash: str, set_name: str, config: dict, config_sha: str) -> str:
    """File stem of a run's result files in ``results/``.

    Config version 1: ``<candidate hash12>_<set>``. From version 2: ``<run_key>_<set>``, so the
    same candidate re-run after a config change (same candidate hash) never overwrites the result
    stored under the earlier config. The candidate hash and config SHA are inside the file.
    """
    if int(config.get("version", 1)) < 2:
        return f"{cand_hash[:12]}_{set_name}"
    return f"{run_key(cand_hash, config_sha)}_{set_name}"


def read_leaderboard(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    with open(path, newline="") as handle:
        return list(csv.DictReader(handle))


def append_leaderboard(path: str, row: dict) -> None:
    new = not os.path.exists(path) or os.path.getsize(path) == 0
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "a", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS, extrasaction="raise")
        if new:
            writer.writeheader()
        writer.writerow({k: row.get(k, "") for k in COLUMNS})


def now_utc() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def holdout_trials(rows: list[dict]) -> int:
    """Number of distinct candidates that have used the holdout so far."""
    return len({r["candidate_hash"] for r in rows if r["set"] == "holdout"})


def check_holdout_allowed(rows: list[dict], cand_hash: str, config_sha: str) -> None:
    """The lock: a passing dev run under the CURRENT config must exist, and no holdout use yet."""
    if any(r["set"] == "holdout" and r["candidate_hash"] == cand_hash for r in rows):
        raise LabError("holdout already used by this candidate: one holdout run per candidate")
    ok = [r for r in rows if r["set"] == "dev" and r["candidate_hash"] == cand_hash
          and r["passed"] == "1" and r["config_sha12"] == config_sha[:12]
          and r["slippage_bps"] != ""]
    if not ok:
        raise LabError(
            "holdout is locked: this candidate (hash " + cand_hash[:12] + ") has no passing dev "
            "result on the leaderboard under the current config. Run it on --set dev first.")


def evaluate_pass(rule: dict, primary: dict, period_rows: dict, report_only: set) -> tuple[bool, list[str]]:
    """Apply the fixed pass rule. ``primary`` = compare() output at the primary slippage;
    ``period_rows`` = its by_period block. Returns (passed, reasons for failing)."""
    fails = []
    if primary["diff_per_trade"] < rule["min_diff_r_per_trade"]:
        fails.append(f"diff {primary['diff_per_trade']:+.4f}R < {rule['min_diff_r_per_trade']}R per trade")
    if rule["ci_low_must_exceed_zero"] and not primary["diff_ci_low"] > 0:
        fails.append(f"paired 95% interval low {primary['diff_ci_low']:+.4f} is not above zero")
    scored = {k: v for k, v in period_rows.items() if k not in report_only}
    better = sum(1 for v in scored.values() if v["diff_per_trade"] > 0)
    if better < rule["min_periods_better"]:
        fails.append(f"better in {better} of {len(scored)} periods; needs {rule['min_periods_better']}")
    return not fails, fails
