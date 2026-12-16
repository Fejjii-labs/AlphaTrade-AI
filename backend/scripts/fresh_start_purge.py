"""Fresh-start purge of old trading history on the Render staging Postgres.

Owner approval: Sofien, 2026-11-22 (erase all trade history; keep users/orgs/auth,
strategy definitions and versions, bot/autonomy/risk settings, exchange
connections, schema, configuration and reference data). Safety additions approved
by Sofien on 2026-12-14 (risk carry-over, process/order guards, chat memory
sanitizing).

Every live table has exactly one disposition, each with a one-line reason:

- ``PURGE``: truncated (one ``TRUNCATE ... RESTRICT``, never ``CASCADE``).
- ``KEEP``: untouched; locked ``IN SHARE MODE``; its row count must not change.
- ``CARRY``: risk state that must survive a same-day reset. Not truncated; after the
  truncate the rows are sanitized in the same transaction (reservations held by wiped
  commands are released) and today's realised loss, lock and equity-stop baseline stay.
- ``SANITIZE``: rows kept but cleaned after the truncate in the same transaction
  (owner chat memory: pending cleared, turns citing erased or unverifiable trades dropped).

Dry-run by default: prints exact row counts for every table in a read-only
transaction, every guard below, plus any live table this script does not classify.
``--execute --confirm FRESH-START-2026-11-22`` runs the whole reset in a single
transaction; it rolls back if a KEEP or CARRY count changes, a PURGE table is not
empty afterwards, or a sanitize check fails.

``--execute`` refuses (exit 2), each with its own override:

- open rows in ``positions`` / ``journal_trades``: ``--allow-open-positions``. The
  override never keeps an open trade's chat: Telegram threads, messages and memory turns
  about it are purged like any other (owner decision, 2026-12-15);
- live or resting venue orders the database knows about (resting ``orders`` /
  ``exchange_orders``, live execution projections, in-flight venue submit effects,
  armed Telegram triggers, a latest BloFin demo snapshot that still shows a position):
  ``--allow-resting-venue-orders``. Stop, OCO and TP/SL orders are not stored as rows;
- resting orders, algo/TP-SL orders or positions on BloFin demo itself, read with the
  app's GET-only demo client before any lock (``BLOFIN_READONLY_API_*`` and
  ``BLOFIN_DEMO_REST_BASE_URL`` in the environment): ``--allow-resting-venue-orders``. If
  BloFin demo cannot be read (no credentials, HTTP error, nonzero BloFin code, timeout,
  more than ``VENUE_MAX_PAGES`` pages), it FAILS CLOSED. ``--skip-venue-check`` (banner,
  receipted) proceeds only when the read was attempted in the same run and FAILED, with
  ``--manual-venue-check CHECKED-BLOFIN-DEMO-BY-HAND`` and ``--skip-venue-reason``; a
  venue that answered is never skipped;
- a same-day loss, daily lock, tripped equity stop or open breaker window that the
  purge cannot carry (paper ``risk_policy_breaker_*`` and ``daily_risk_states`` are
  recomputed from the wiped trade tables; a losing close in ``positions`` /
  ``journal_trades`` refuses too, even if no derived row shows it):
  ``--allow-same-day-risk-reset``. The demo
  risk ledger (``account_risk_accounting_states``) is always carried and is never
  reset by this flag;
- a running trading worker, Telegram runtime, watcher, Binance coordinator, legacy
  worker, or another session on this database of any role (the API writes no heartbeat;
  its connection pool shows up here): ``--allow-running-processes``. A live process could
  send a queued Telegram alert or re-create rows mid-reset, so stop the API and workers.
  Heartbeat windows follow each writer's slowest allowed interval (``LIVENESS_WINDOWS``,
  up to 9 h for the supervised loop): a just-stopped worker still refuses until its
  window passes, so verify it is stopped and override.

``--execute`` requires ``--operator <name>``. A reset that commits under any override flag
writes one ``audit_logs`` row (KEEP; action ``FRESH_START_PURGE_OVERRIDE``, metadata: the
flags, every guard count, the operator and OS user, and for a skip the reason, the failed
read's error and timestamp) in the same transaction and prints ``OVERRIDE RECEIPT:
audit_logs id=...``. Refused runs leave none.

Guest demo sandboxes hold sample rows only: they never block the purge.

Run the migrations to head first (at least ``c10tgmemory001``): the update replay ledger
(``telegram_update_replay_ledger``, KEEP) must exist, or ``--execute`` refuses, because an
update re-delivered after the wipe is recognised only by it. ``SOFT_REFERENCES`` lists the
kept rows that hold ids of purged rows without a foreign key (dry-run prints them).

TRUNCATE bypasses the row-level append-only DELETE guards on canonical
candidates, plan revisions and demo lifecycle resolutions. That is
intentional for this one owner-approved reset.

Reads the URL from ``ALPHATRADE_STAGING_PG_URL`` and never prints it. Refuses
any host other than the staging database. ``purge_transaction`` is the
connection-level seam the tests use against a disposable database.

    uv run python scripts/fresh_start_purge.py                 # dry-run
    uv run python scripts/fresh_start_purge.py --execute --confirm FRESH-START-2026-11-22
        --operator <name>
        [--allow-open-positions] [--allow-resting-venue-orders]
        [--allow-same-day-risk-reset] [--allow-running-processes]
        [--skip-venue-check --manual-venue-check CHECKED-BLOFIN-DEMO-BY-HAND
         --skip-venue-reason "<why the read failed; what the manual check showed>"]
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

URL_ENV = "ALPHATRADE_STAGING_PG_URL"
STAGING_HOST = "dpg-d8fuok57vvec739lm0u0-a"
CONFIRM_TOKEN = "FRESH-START-2026-11-22"

# Children first: every table precedes the PURGE tables it references.
PURGE_TABLES: dict[str, str] = {
    "paper_validation_session_results": "results of old paper run sessions",
    "paper_validation_session_observations": "observations of old paper run sessions",
    "paper_validation_run_sessions": "run sessions from old paper plans",
    "paper_signal_orchestration_decisions": "orchestration decisions for old signals",
    "venue_submit_effects": "old venue submit effects",
    "tradingview_signals": "old inbound TradingView alert signals",
    "risk_reservations": "exposure reservations of old commands",
    "plan_entry_execution_claims": "old one-entry-per-plan claims",
    "paper_validation_run_plans": "run plans from old paper candidates",
    "learning_attribution_events": "events of old learning attributions",
    "governed_demo_lifecycle_resolutions": "old governed demo exit proofs",
    "execution_transitions": "old execution receipt transitions",
    "execution_projections": "old execution receipt projections",
    "execution_fill_facts": "old venue fill facts",
    "paper_validation_candidates": "candidates from old paper drafts",
    "market_watcher_bridge_decisions": "watcher to paper bridge decisions",
    "manual_demo_lifecycle_resolutions": "old manual demo exit proofs",
    "learning_attribution_records": "learning attribution of old journal trades",
    "journal_trade_venue_corrections": "journal venue corrections",
    "journal_trade_rule_checks": "journal rule checks",
    "journal_trade_observations": "journal observations",
    "journal_trade_evidence": "journal evidence",
    "journal_trade_attachments": "journal attachments",
    "journal_projection_receipts": "journal projector receipts",
    "journal_lifecycle_events": "journal lifecycle events",
    "execution_receipts": "old execution receipts",
    "exchange_fills": "old BloFin demo fills",
    "paper_validation_drafts": "drafts from old paper alerts",
    "market_watcher_observations": "watcher observations (evidence)",
    "loss_reviews": "weekly loss reviews of old trades",
    "loss_review_summaries": "weekly loss review summaries",
    "research_day_reviews": "Research day reviews computed from old setups",
    "journal_trades": "journal trades (P&L, calendar)",
    "execution_idempotency_bindings": "old execution idempotency bindings",
    "execution_commands": "old execute-plan commands",
    "exchange_orders": "old orders mirrored to BloFin demo",
    "paper_validation_metric_snapshots": "metric snapshots of old paper trades",
    "paper_validation_alerts": "paper validation alerts",
    "paper_trade_events": "paper trade lifecycle events",
    "orders": "old orders",
    "approval_authorizations": "authorizations for old plans",
    "paper_trades": "simulated paper trades",
    "lesson_candidates": "lessons derived from old journals",
    "canonical_trade_plan_lineage": "old plan lineage",
    "canonical_trade_plan_idempotency_keys": "old plan idempotency keys",
    "approvals": "approval requests for old plans",
    "trade_plan_revisions": "old trade plan revisions",
    "strategy_brain_setup_events": "event history of old brain setups",
    "paper_validation_sample_windows": "sample windows of old paper runs",
    "paper_validation_runtime_history": "runtime history of old paper runs",
    "paper_validation_observability_events": "observability events of old paper runs",
    "paper_signals": "paper validation detected setups",
    "journals": "trade journal rows",
    "strategy_brain_setups": "old live setups tracked by strategy brain",
    "risk_policy_trade_records": "per-trade effective-risk records",
    "positions": "old positions",
    "paper_validation_runs": "paper validation runs",
    "canonical_trade_plan_roots": "old canonical plan roots",
    "watcher_subscription_eval_attempts": "watcher subscription evaluation attempts",
    "watcher_source_fetch_attempts": "watcher source fetch attempts",
    "trade_proposals": "old trade proposals",
    "setup_detections": "worker setup detections (alerts)",
    "canonical_candidate_transition_keys": "old candidate transition keys",
    "blofin_activity_facts": "imported BloFin demo activity",
    "watcher_scheduled_scans": "watcher scheduled scans",
    "watcher_scan_attempts": "watcher scan attempts",
    "telegram_paper_messages": "messages in old Telegram trade threads",
    "telegram_trade_instructions": "owner trade instructions from Telegram (demo)",
    "telegram_paper_confirmations": "confirmations of old trade actions",
    "strategy_signals": "old strategy signals",
    "strategy_performance_daily": "per-strategy daily P&L rollup",
    "setup_performance": "per-setup win/loss/P&L stats",
    "setup_lifetime_pins": "trigger pins of old setup lifetimes",
    "risk_events": "risk-rule trigger history",
    "position_exit_events": "old position exit events",
    "performance_snapshots": "account performance aggregates",
    "market_watcher_scan_records": "watcher scan summaries",
    "market_scan_runs": "worker scan cycles",
    "journal_import_batches": "journal import batches",
    "canonical_candidate_transitions": "old candidate transitions",
    "canonical_candidate_creation_keys": "old candidate creation keys",
    "blofin_demo_sync_snapshots": "BloFin demo account/position snapshots",
    "action_eligibility_evaluations": "eligibility verdicts on old candidates",
    "daily_risk_states": "daily P&L plus lock flag",
    "risk_policy_breaker_states": "drawdown/loss breaker latches",
    "risk_policy_breaker_intervals": "breaker window history",
    "risk_policy_breaker_resets": "human breaker resets",
    "risk_policy_calibration_samples": "past-trade R samples for grader",
    "risk_policy_grade_bindings": "first grade per setup",
    "watcher_symbol_status": "latest per-symbol watcher status",
    "market_monitor_snapshots": "latest monitor state",
    "watcher_scan_lineages": "watcher scan lineages",
    "watcher_observability_events": "watcher observability events",
    "watcher_health_snapshots": "watcher health snapshots",
    "trade_candidate_summaries": "retention summaries of old candidates",
    "telegram_security_outbox": "Telegram delivery outbox",
    "telegram_paper_threads": "Telegram threads about old trades",
    "telegram_paper_notifications": "Telegram trade alert notifications",
    "paper_evaluation_observations": "per-candidate evaluation outcomes and P&L",
    "canonical_candidates": "old trade candidates",
    "action_eligibility_identity_bindings": "eligibility identity bindings",
}

KEEP_TABLES: dict[str, str] = {
    "alembic_version": "schema version",
    "organizations": "orgs",
    "users": "users",
    "memberships": "org membership",
    "organization_invitations": "invitations",
    "organization_quotas": "per-org limits",
    "refresh_tokens": "auth sessions",
    "password_reset_tokens": "auth",
    "email_verification_tokens": "auth",
    "user_two_factor": "2FA enrolment (encrypted TOTP secret)",
    "two_factor_recovery_codes": "2FA recovery codes (hashed)",
    "two_factor_trusted_devices": "2FA remembered devices",
    "two_factor_used_pending_tokens": "2FA single-use sign-in tokens",
    "sfp_spotter_decisions": "owner Take/Skip labels on SFP setups (research data)",
    "research_setup_feedback": "owner Good call / Bot was wrong labels (research data)",
    "research_week_notes": "owner's written week conclusions (research data, kept for good)",
    "research_ideas": "owner rule-change ideas for the nightly lab (research data)",
    "research_idea_draft_requests": "daily cap log of model drafts for owner ideas",
    "research_idea_apply_requests": "owner requests to apply a passed idea (research data)",
    "agent_memory_notes": "the user's confirmed agent memory notes",
    "telegram_security_bindings": "Telegram account binding",
    "telegram_security_enrollment_challenges": "Telegram enrollment",
    "telegram_security_action_nonces": "Telegram replay protection",
    "telegram_security_action_receipts": "Telegram security receipts",
    "telegram_security_authorization_intents": "Telegram authorization intents",
    "telegram_security_audit_events": "Telegram security audit",
    "telegram_activation_send_ledger": "Telegram activation idempotency",
    "telegram_activation_inbound_cursors": "Telegram update cursor",
    "telegram_update_replay_ledger": "owner update replay claims (no trade ids; pruned by age)",
    "setup_definitions": "setup definitions",
    "global_setup_templates": "setup templates",
    "compiled_setup_definitions": "compiled strategy artifacts",
    "setup_migration_runs": "setup migration reports",
    "user_strategies": "strategy library",
    "user_strategy_versions": "strategy versions",
    "strategy_lifecycle_events": "strategy approval history",
    "strategy_conversation_proposals": "strategy rule drafts",
    "strategy_version_conversation_links": "strategy version provenance",
    "bot_risk_settings": "bot risk settings",
    "user_risk_settings": "user risk settings",
    "autonomous_trading_settings": "autonomy settings",
    "autonomous_paper_switches": "autonomy switch",
    "kill_switch_states": "kill switch",
    "paper_validation_scheduler_configs": "scheduler config",
    "user_notification_preferences": "notification settings",
    "risk_policy_proposals": "risk policy requests",
    "risk_policy_versions": "applied risk profiles",
    "risk_policy_version_cancellations": "risk profile cancellations",
    "risk_policy_promotion_reports": "grader promotion reports",
    "watcher_policy_versions": "watcher policy config",
    "watcher_strategy_assignments": "watcher assignments",
    "watcher_assignment_receipts": "assignment idempotency",
    "watcher_watchlists": "watcher watchlists",
    "watchlist_items": "user watchlist",
    "manual_chart_levels": "user chart levels",
    "manual_level_revisions": "user chart level history",
    "exchange_accounts": "exchange connections",
    "execution_accounts": "paper/demo account identity",
    "blofin_activity_accounts": "BloFin account binding",
    "blofin_live_account_snapshots": (
        "latest live BloFin balance, venue figures only (no trade ids; overwritten each cycle)"
    ),
    "historical_candles": "market data",
    "market_snapshots": "market data",
    "indicator_snapshots": "market data",
    "public_market_observations": "public OHLCV",
    "backtest_datasets": "backtest datasets",
    "documents": "knowledge base",
    "chunks": "knowledge base",
    "knowledge_indexing_jobs": "knowledge base",
    "worker_heartbeats": "worker liveness",
    "worker_runtime_state": "worker runtime",
    "controlled_runtime_status": "runtime status",
    "binance_rest_coordination": "REST coordination",
    "watcher_heartbeats": "watcher liveness",
    "watcher_worker_leases": "watcher leases",
    "billing_customers": "billing",
    "billing_events": "billing",
    "subscriptions": "billing",
    "webhook_events": "billing webhooks",
    "usage_events": "usage metering",
    "usage_export_batches": "usage metering",
    "model_call_attempts": "LLM telemetry",
    "agent_saved_entries": "user notes",
    "agent_capture_sources": "capture dedupe",
    "voice_session_reservations": "voice quota",
    "account_safety_epochs": "kill-switch safety epoch per account (no trade ids)",
    # Trade-derived, but kept by owner decision (2026-11-22): audit, import
    # cursors, research and chat.
    "audit_logs": "audit trail includes old trade audit rows",
    "blofin_activity_cursors": "import cursors (stop re-import)",
    "backtest_runs": "backtest research",
    "backtest_trades": "simulated backtest trades",
    "experiments": "experiment definitions",
    "experiment_versions": "experiment configs",
    "experiment_events": "experiment history",
    "experiment_samples": "experiment evidence samples",
    "trendpulse_screening_runs": "research screening evidence",
    "conversations": "agent chat",
    "conversation_messages": "agent chat",
    "agent_chat_attachments": "agent chat attachments (unbound uploads pruned after 24h)",
}
# Risk state that must survive a same-day reset (see the module docstring).
CARRY_TABLES: dict[str, str] = {
    "account_risk_accounting_states": (
        "demo risk ledger: today's realised loss, lock and equity-stop baseline carried; "
        "reservations of wiped commands released"
    ),
}

# Rows kept but cleaned after the truncate, in the same transaction.
SANITIZE_TABLES: dict[str, str] = {
    "telegram_conversation_state": (
        "owner chat memory: pending cleared; turns citing erased or unverifiable trades dropped"
    ),
}

# Must exist before --execute: without the replay ledger, an update re-delivered after the
# wipe would no longer be recognised (the instruction rows that fenced it are purged).
REQUIRED_TABLES: tuple[str, ...] = ("telegram_update_replay_ledger",)

DISPOSITIONS: dict[str, dict[str, str]] = {
    "PURGE": PURGE_TABLES,
    "KEEP": KEEP_TABLES,
    "CARRY": CARRY_TABLES,
    "SANITIZE": SANITIZE_TABLES,
}

# PURGE tables that track open paper/demo positions. Enums are stored by name.
OPEN_POSITION_TABLES: tuple[str, ...] = ("positions", "journal_trades")

# Live foreign keys between public tables: (child, parent).
_FK_SQL = """
SELECT DISTINCT c.relname, p.relname
FROM pg_constraint k
JOIN pg_class c ON c.oid = k.conrelid
JOIN pg_class p ON p.oid = k.confrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE k.contype = 'f' AND n.nspname = 'public'
"""

_TABLES_SQL = """
SELECT table_name FROM information_schema.tables
WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
"""

_TODAY = "(now() AT TIME ZONE 'UTC')::date"


class PurgeRefusedError(RuntimeError):
    """A guard refused the run. The message never contains the URL."""


def dispositions_of(table: str) -> list[str]:
    """Every disposition that lists ``table`` (exactly one when classified correctly)."""
    return [name for name, tables in DISPOSITIONS.items() if table in tables]


def reason_of(table: str) -> str:
    for tables in DISPOSITIONS.values():
        if table in tables:
            return tables[table]
    return ""


def classified() -> set[str]:
    return {t for tables in DISPOSITIONS.values() for t in tables}


def check_staging_url(raw_url: str | None) -> str:
    """Return a psycopg SQLAlchemy URL for the staging host, or refuse."""
    from sqlalchemy.engine import make_url

    if not raw_url:
        raise PurgeRefusedError(f"{URL_ENV} is not set")
    try:
        url = make_url(raw_url.strip())
    except Exception:  # parser errors can echo the URL
        raise PurgeRefusedError(f"{URL_ENV} is not a valid database URL") from None
    if url.get_backend_name() not in {"postgres", "postgresql"}:
        raise PurgeRefusedError(f"{URL_ENV} is not a PostgreSQL URL")
    host = (url.host or "").lower()
    if host != STAGING_HOST and not host.startswith(STAGING_HOST + "."):
        raise PurgeRefusedError(f"{URL_ENV} host is not the Render staging database")
    return url.set(drivername="postgresql+psycopg").render_as_string(hide_password=False)


def classification_errors(
    live_tables: Sequence[str], fk_edges: Sequence[tuple[str, str]]
) -> list[str]:
    """Problems that make ``--execute`` unsafe. Empty means safe to truncate."""
    errors: list[str] = []
    every = [t for tables in DISPOSITIONS.values() for t in tables]
    doubled = sorted({t for t in every if every.count(t) > 1})
    if doubled:
        errors.append(
            "tables in more than one disposition: "
            + ", ".join(f"{t} ({'/'.join(dispositions_of(t))})" for t in doubled)
        )
    live = set(live_tables)
    unknown = sorted(live - classified())
    if unknown:
        errors.append(f"unclassified live tables: {unknown}")
    missing = sorted(set(PURGE_TABLES) - live)
    if missing:
        errors.append(f"PURGE tables missing from database: {missing}")
    required = sorted(set(REQUIRED_TABLES) - live)
    if required:
        errors.append(f"required tables missing (run the migrations first): {required}")
    for queue in OUTBOUND_QUEUE_TABLES:
        if queue not in PURGE_TABLES:
            errors.append(f"outbound queue {queue} must be PURGE (emptied with the trades)")
    for child, parent in sorted(set(fk_edges)):
        if parent in PURGE_TABLES and child not in PURGE_TABLES:
            errors.append(f"KEEP/unclassified table {child} references PURGE table {parent}")
    return errors


def _safe_name(name: str) -> bool:
    return name.replace("_", "").isalnum()


def truncate_sql(tables: Sequence[str]) -> str:
    for name in tables:
        if name not in PURGE_TABLES or not _safe_name(name):
            raise PurgeRefusedError(f"refusing to truncate non-PURGE table {name!r}")
    return "TRUNCATE TABLE " + ", ".join(f'"{t}"' for t in tables) + " RESTRICT"


def lock_keep_sql(tables: Sequence[str]) -> str:
    """Block writes to KEEP tables so the before/after comparison is exact."""
    for name in tables:
        if name not in KEEP_TABLES or not _safe_name(name):
            raise PurgeRefusedError(f"refusing to lock non-KEEP table {name!r}")
    return "LOCK TABLE " + ", ".join(f'"{t}"' for t in tables) + " IN SHARE MODE"


def lock_rewrite_sql(tables: Sequence[str]) -> str:
    """CARRY and SANITIZE tables are rewritten in place: block every other writer."""
    for name in tables:
        if (name not in CARRY_TABLES and name not in SANITIZE_TABLES) or not _safe_name(name):
            raise PurgeRefusedError(f"refusing to lock non-CARRY/SANITIZE table {name!r}")
    return "LOCK TABLE " + ", ".join(f'"{t}"' for t in tables) + " IN EXCLUSIVE MODE"


_GUEST_ROW = (
    "EXISTS (SELECT 1 FROM organizations o WHERE o.id = t.organization_id AND o.is_guest_sandbox)"
)
GUEST_FLAG_SQL = (
    "SELECT count(*) FROM information_schema.columns WHERE table_schema = 'public' "
    "AND table_name = 'organizations' AND column_name = 'is_guest_sandbox'"
)
GUEST_SANDBOX_COUNT_SQL = "SELECT count(*) FROM organizations WHERE is_guest_sandbox"


def _scope(guest: bool | None) -> str:
    return "" if guest is None else f" AND {'' if guest else 'NOT '}{_GUEST_ROW}"


def open_positions_sql(table: str, *, guest: bool | None = None) -> str:
    """Count open rows. ``guest=False``: real organizations only; ``guest=True``: guest demo
    sandboxes only (sample rows); ``None``: every row (database without the guest flag)."""
    if table not in OPEN_POSITION_TABLES:
        raise PurgeRefusedError(f"not an open-position table: {table!r}")
    return f"SELECT count(*) FROM \"{table}\" t WHERE upper(t.status::text) = 'OPEN'{_scope(guest)}"


def open_position_errors(open_counts: Mapping[str, int], *, allow: bool) -> list[str]:
    """Refuse ``--execute`` while positions are open, unless overridden."""
    if allow:
        return []
    return [
        f"{t} has {n} open row(s); close them or pass --allow-open-positions"
        for t, n in open_counts.items()
        if n
    ]


# ---------------------------------------------------------------- same-day risk (part 1)

# Same-day risk state the purge cannot carry: the paper equity stop and the daily P&L
# cache are recomputed from the wiped trade tables, so a reset would hand the bot a
# fresh allowance. ``day`` in daily_risk_states is the user's local day: one day either
# side of the UTC day covers every timezone.
SAME_DAY_RISK_CHECKS: dict[str, str] = {
    "daily_risk_states": (
        "SELECT count(*) FROM daily_risk_states t "
        f"WHERE t.day BETWEEN {_TODAY} - 1 AND {_TODAY} + 1 "
        "AND (t.realized_pnl < 0 OR t.locked)"
    ),
    "risk_policy_breaker_states": (
        "SELECT count(*) FROM risk_policy_breaker_states t WHERE t.drawdown_latched "
        "OR t.daily_paused_until > now() OR t.consecutive_paused_until > now() "
        f"OR t.equity_stop_tripped_on >= {_TODAY} "
        f"OR (t.day_start_on = {_TODAY} AND t.last_equity < t.day_start_equity)"
    ),
    "risk_policy_breaker_intervals": (
        "SELECT count(*) FROM risk_policy_breaker_intervals t WHERE t.phase = 'open' "
        "AND NOT EXISTS (SELECT 1 FROM risk_policy_breaker_intervals c "
        "WHERE c.organization_id = t.organization_id AND c.account_id = t.account_id "
        "AND c.kind = t.kind AND c.phase = 'close' AND c.occurred_at >= t.occurred_at)"
    ),
}


# The same loss read from the trade rows themselves (C4): the derived rows above are only
# written by ``record_after_position_close`` and the breaker sweep, so a close that never
# reached them would slip past. These are the rows the paper equity stop and daily P&L sum
# (``DailyRiskAccounting``: ``positions.realized_pnl`` of closed/liquidated positions and
# ``journal_trades.net_pnl`` of closed trades). Any losing close in the same +/-1 day window
# refuses (conservative: winners are not netted against it).
_CLOSED_NEAR_TODAY = f"::date BETWEEN {_TODAY} - 1 AND {_TODAY} + 1"
SAME_DAY_LOSS_SOURCE_CHECKS: dict[str, str] = {
    "positions": (
        "SELECT count(*) FROM positions t WHERE upper(t.status::text) IN "
        "('CLOSED', 'LIQUIDATED') AND t.realized_pnl < 0 "
        f"AND (t.closed_at AT TIME ZONE 'UTC'){_CLOSED_NEAR_TODAY}"
    ),
    "journal_trades": (
        "SELECT count(*) FROM journal_trades t WHERE upper(t.status::text) = 'CLOSED' "
        f"AND t.net_pnl < 0 AND (t.exit_time AT TIME ZONE 'UTC'){_CLOSED_NEAR_TODAY}"
    ),
}
LOSS_SOURCE_SUFFIX = " (closed at a loss)"


def same_day_risk_sql(table: str, *, guest: bool | None = None, source: bool = False) -> str:
    checks = SAME_DAY_LOSS_SOURCE_CHECKS if source else SAME_DAY_RISK_CHECKS
    if table not in checks:
        raise PurgeRefusedError(f"not a same-day risk table: {table!r}")
    head, _, condition = checks[table].partition(" WHERE ")
    return f"{head} WHERE ({condition}){_scope(guest)}"


def same_day_risk_errors(counts: Mapping[str, int], *, allow: bool) -> list[str]:
    if allow:
        return []
    return [
        f"{t} has {n} row(s) with a same-day loss, lock, trip or open breaker that the "
        "purge cannot carry; wait for the next UTC day or pass --allow-same-day-risk-reset"
        for t, n in counts.items()
        if n
    ]


_OVERRIDE_RISK = " (override: --allow-same-day-risk-reset)"
_OVERRIDE_ORDERS = " (override: --allow-resting-venue-orders)"
_OVERRIDE_PROCESSES = " (override: --allow-running-processes)"

SAME_DAY_RESET_BANNER = (
    "!!! --allow-same-day-risk-reset: today's paper loss, daily lock and breaker state "
    "will be WIPED. The paper bot gets a fresh daily allowance for the rest of the UTC "
    "day. The demo risk ledger is still carried. !!!"
)


# ---------------------------------------------------------------- running processes

# A heartbeat newer than its window means the process may still be alive. Each window is
# derived from the slowest interval its writer can have while alive (the largest value its
# Settings field allows), so a slow but running process is never read as stopped. The
# processes write no "stopped" row on shutdown, so after stopping them either wait out the
# window or pass --allow-running-processes (receipted). Leases count while unexpired.
#
# Supervised loop (paper worker, exit monitor, watcher, Telegram runtime): one beat per
# cycle, sleeping ``watcher_paper_poll_interval_seconds`` (le=3600) times the failure
# backoff (``paper_worker._FAILURE_BACKOFF_MAX_MULTIPLIER`` = 8), plus the cycle itself,
# which has no bound in the app; one hour of margin is assumed for it.
POLL_INTERVAL_MAX_SECONDS = 3600
FAILURE_BACKOFF_MAX = 8
CYCLE_MARGIN_SECONDS = 3600
SUPERVISED_LOOP_WINDOW_SECONDS = POLL_INTERVAL_MAX_SECONDS * FAILURE_BACKOFF_MAX + (
    CYCLE_MARGIN_SECONDS
)
# Binance coordinator: own timer thread, ``binance_market_lease_heartbeat_seconds`` le=300.
BINANCE_HEARTBEAT_WINDOW_SECONDS = 2 * 300
# Legacy scan worker: ``worker_scan_interval_seconds`` le=86400, plus the cycle margin.
LEGACY_SCAN_WINDOW_SECONDS = 86400 + CYCLE_MARGIN_SECONDS


def _fresh(seconds: int) -> str:
    return f"now() - interval '{seconds} seconds'"


_LOOP = _fresh(SUPERVISED_LOOP_WINDOW_SECONDS)

# label -> (window seconds, the writer it is derived from)
LIVENESS_WINDOWS: dict[str, tuple[int, str]] = {
    "trading worker / exit monitor / watcher heartbeat": (
        SUPERVISED_LOOP_WINDOW_SECONDS,
        "services/worker_heartbeat.py, workers/watcher_paper.py: one beat per supervised cycle",
    ),
    "Telegram runtime lease or heartbeat": (
        SUPERVISED_LOOP_WINDOW_SECONDS,
        "telegram_activation/runtime.py: beat per cycle; 30 s lease renewed per cycle",
    ),
    "paper worker runtime state": (
        SUPERVISED_LOOP_WINDOW_SECONDS,
        "persistence/worker_runtime_state.py: written with each worker/watcher cycle",
    ),
    "watcher worker lease": (
        SUPERVISED_LOOP_WINDOW_SECONDS,
        "watcher/orchestrator.py: lease per scan (TTL le=3600); counted while unexpired",
    ),
    "watcher heartbeat": (
        SUPERVISED_LOOP_WINDOW_SECONDS,
        "watcher/orchestrator.py: beats per scan; scans run inside the supervised cycle",
    ),
    "Binance REST coordinator lease": (
        BINANCE_HEARTBEAT_WINDOW_SECONDS,
        "workers/binance_gate_coordination.py: own thread, heartbeat le=300 s, TTL le=900 s",
    ),
    "legacy scan worker heartbeat": (
        LEGACY_SCAN_WINDOW_SECONDS,
        "workers/service.py: beat per scan, worker_scan_interval_seconds le=86400",
    ),
}

# (label, table it reads, count of live signals). The API writes no heartbeat; its
# connection pool shows up as another session of this database.
LIVENESS_CHECKS: tuple[tuple[str, str, str], ...] = (
    (
        "trading worker / exit monitor / watcher heartbeat",
        "controlled_runtime_status",
        "SELECT count(*) FROM controlled_runtime_status WHERE component IN "
        f"('paper_worker', 'paper_exit_monitor', 'watcher') AND heartbeat_at > {_LOOP}",
    ),
    (
        "Telegram runtime lease or heartbeat",
        "controlled_runtime_status",
        "SELECT count(*) FROM controlled_runtime_status WHERE component = 'telegram' "
        f"AND (lease_expires_at > now() OR heartbeat_at > {_LOOP})",
    ),
    (
        "paper worker runtime state",
        "worker_runtime_state",
        f"SELECT count(*) FROM worker_runtime_state WHERE heartbeat_at > {_LOOP}",
    ),
    (
        "watcher worker lease",
        "watcher_worker_leases",
        f"SELECT count(*) FROM watcher_worker_leases WHERE owner_id IS NOT NULL "
        f"AND expires_at > {_LOOP}",
    ),
    (
        "watcher heartbeat",
        "watcher_heartbeats",
        f"SELECT count(*) FROM watcher_heartbeats WHERE last_beat_at > {_LOOP}",
    ),
    (
        "Binance REST coordinator lease",
        "binance_rest_coordination",
        "SELECT count(*) FROM binance_rest_coordination WHERE lease_owner <> '' AND "
        "(lease_expires_at > now() OR lease_heartbeat_at > "
        f"{_fresh(BINANCE_HEARTBEAT_WINDOW_SECONDS)})",
    ),
    (
        "legacy scan worker heartbeat",
        "worker_heartbeats",
        "SELECT count(*) FROM worker_heartbeats WHERE last_beat_at > "
        f"{_fresh(LEGACY_SCAN_WINDOW_SECONDS)}",
    ),
)

# Every client session on this database, of ANY role (the API, workers, shells, a pooler
# logging in as another user). A role without superuser or pg_read_all_stats still sees
# the database and role name of other roles' sessions, but not their backend_type: those
# rows are counted too (a little conservative), and the dry run prints a warning.
OTHER_SESSIONS_LABEL = "other sessions on this database, any role (API, workers, shells)"
OTHER_SESSIONS_SQL = (
    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
    "AND pid <> pg_backend_pid() AND (backend_type = 'client backend' "
    "OR (backend_type IS NULL AND usename IS NOT NULL))"
)
FULL_VISIBILITY_SQL = (
    "SELECT coalesce((SELECT rolsuper FROM pg_roles WHERE rolname = current_user), false) "
    "OR pg_has_role(current_user, 'pg_read_all_stats', 'USAGE')"
)


def other_sessions_note(*, full_visibility: bool) -> str:
    if full_visibility:
        return "database sessions: every role visible"
    return (
        "WARNING: this role cannot read other roles' session details (no superuser or "
        "pg_read_all_stats); every session of this database with a role name is counted"
    )


def liveness_errors(counts: Mapping[str, int], *, allow: bool) -> list[str]:
    if allow:
        return []
    return [
        f"{label}: {n} live; stop the API and workers or pass --allow-running-processes"
        for label, n in counts.items()
        if n
    ]


RUNNING_PROCESSES_BANNER = (
    "!!! --allow-running-processes: a live API or worker can send a queued Telegram "
    "alert from memory or write new trade rows while the reset runs. !!!"
)

# ---------------------------------------------------------------- resting venue orders

# Orders the database still shows as live or resting on BloFin. Stop, OCO and TP/SL algo
# orders are not stored as rows (the exit code reads them from the venue), so the latest
# demo snapshot still showing a position is the signal for those. ``ACKNOWLEDGED`` with
# nothing remaining is a filled order; ``SEND_ATTEMPTED`` is a normal sent effect.
RESTING_ORDER_CHECKS: dict[str, str] = {
    "orders": (
        "SELECT count(*) FROM orders t "
        "WHERE upper(t.status::text) IN ('PENDING', 'OPEN', 'PARTIALLY_FILLED')"
    ),
    "exchange_orders": (
        "SELECT count(*) FROM exchange_orders t WHERE lower(t.status) "
        "IN ('live', 'partially_filled', 'submitted', 'new', 'open', 'pending')"
    ),
    "execution_projections": (
        "SELECT count(*) FROM execution_projections t WHERE t.state IN ('SUBMITTING', "
        "'PARTIALLY_FILLED', 'RECONCILIATION_REQUIRED', 'ABSENCE_PENDING', "
        "'RESUBMIT_AUTHORIZED', 'OPERATOR_HOLD') "
        "OR (t.state = 'ACKNOWLEDGED' AND t.remaining_quantity > 0)"
    ),
    "venue_submit_effects": (
        "SELECT count(*) FROM venue_submit_effects t WHERE t.state IN "
        "('CREATED', 'LEASED', 'DISPATCH_AUTHORIZED', 'SEND_AMBIGUOUS', 'RECONCILING')"
    ),
    "telegram_trade_instructions": (
        "SELECT count(*) FROM telegram_trade_instructions t WHERE t.state IN "
        "('armed', 'triggered') AND (t.venue_algo_id IS NOT NULL "
        "OR (t.plan::jsonb ->> 'route') = 'venue')"
    ),
    "blofin_demo_sync_snapshots": (
        "SELECT count(*) FROM (SELECT DISTINCT ON (s.organization_id, s.user_id) "
        "s.organization_id, s.position_count FROM blofin_demo_sync_snapshots s "
        "ORDER BY s.organization_id, s.user_id, s.synced_at DESC, s.id DESC) t "
        "WHERE t.position_count > 0"
    ),
}
# These rows carry no organization id: they cannot be guest-scoped (no guest seed
# writes them).
_UNSCOPED_ORDER_TABLES = frozenset({"execution_projections", "venue_submit_effects"})


def resting_orders_sql(table: str, *, guest: bool | None = None) -> str:
    if table not in RESTING_ORDER_CHECKS:
        raise PurgeRefusedError(f"not a venue order table: {table!r}")
    if table in _UNSCOPED_ORDER_TABLES:
        guest = None
    head, _, condition = RESTING_ORDER_CHECKS[table].rpartition(" WHERE ")
    return f"{head} WHERE ({condition}){_scope(guest)}"


def resting_order_errors(counts: Mapping[str, int], *, allow: bool) -> list[str]:
    if allow:
        return []
    return [
        f"{t} shows {n} live or resting venue order(s)/position(s); cancel or close them "
        "on BloFin demo, or pass --allow-resting-venue-orders"
        for t, n in counts.items()
        if n
    ]


# ---------------------------------------------------------------- BloFin demo venue (C2)

# The database cannot see everything resting on BloFin demo (stop, OCO and TP/SL algo
# orders are not stored as rows), so ``--execute`` also asks the venue, read-only, through
# the app's GET-only ``BloFinReadOnlyClient`` (demo host asserted on every request; it has
# no order, cancel or live capability). Anything resting there refuses unless
# ``--allow-resting-venue-orders``. If the venue cannot be asked (no credentials, live or
# missing host, an HTTP error or nonzero BloFin code, a timeout, the page cap) the purge
# FAILS CLOSED; only ``--skip-venue-check`` proceeds without it, and only after that read
# failed in the same run, with the manual-check confirmation and a reason (receipted).
VENUE_TIMEOUT_SECONDS = 60
VENUE_POSITIONS_PATH = "/api/v1/account/positions"
VENUE_PENDING_PATHS: dict[str, str] = {
    "open_orders": "/api/v1/trade/orders-pending",
    "algo_orders": "/api/v1/trade/orders-algo-pending",
    "tpsl_orders": "/api/v1/trade/orders-tpsl-pending",
}
# BloFin lists algo orders per ``orderType`` (docs.blofin.com, GET Active Algo Orders:
# required, ``trigger`` or ``trailing_stop``); each kind is read. TP/SL has its own path.
VENUE_ALGO_ORDER_TYPES: tuple[str, ...] = ("trigger", "trailing_stop")
# kind -> (cursor field, one params set per read). Lists page with ``after`` = the last id
# (newest first, at most 100 per page, BloFin's default is 20 so ``limit`` is always sent).
_VENUE_READS: dict[str, tuple[str, tuple[dict[str, str], ...]]] = {
    "open_orders": ("orderId", ({},)),
    "algo_orders": ("algoId", tuple({"orderType": t} for t in VENUE_ALGO_ORDER_TYPES)),
    "tpsl_orders": ("tpslId", ({},)),
}
# Hard page cap per read: more than this many resting rows cannot be proven complete, so
# the read FAILS CLOSED instead of reading a truncated list as the whole account.
VENUE_PAGE_SIZE = 100
VENUE_MAX_PAGES = 10


@dataclass(frozen=True)
class VenueState:
    """What BloFin demo shows right now (non-flat positions, every resting order kind)."""

    open_orders: int
    algo_orders: int
    tpsl_orders: int
    positions: int

    def counts(self) -> dict[str, int]:
        return asdict(self)


VenueReader = Callable[[], VenueState]

SKIP_VENUE_CHECK_BANNER = (
    "!!! --skip-venue-check: honoured only if the BloFin demo read FAILS in this run. Open "
    "orders, algo/TP-SL orders and positions are then NOT verified by this script; the "
    "operator confirmed a manual check of BloFin demo. Anything resting there survives the "
    "wipe with no database record. !!!"
)
# ``--skip-venue-check`` needs ``--manual-venue-check`` with exactly this text and a
# ``--skip-venue-reason``; both are written to the override receipt.
MANUAL_VENUE_CHECK_TOKEN = "CHECKED-BLOFIN-DEMO-BY-HAND"
_MAX_REASON = 200
_MAX_OPERATOR = 80
_VENUE_FIX = (
    "fix the BloFin demo read-only credentials (BLOFIN_READONLY_API_*, "
    "BLOFIN_DEMO_REST_BASE_URL) or the network and retry, or check BloFin demo by hand "
    f"and pass --skip-venue-check --manual-venue-check {MANUAL_VENUE_CHECK_TOKEN} "
    "--skip-venue-reason '...'"
)


def query_venue(
    reader: VenueReader | None, *, timeout_seconds: float = VENUE_TIMEOUT_SECONDS
) -> tuple[VenueState | None, str]:
    """``(state, "")`` or ``(None, refusal)``. Never raises; never echoes the exception text
    (client errors can carry hosts or key material)."""

    if reader is None:
        return None, f"BloFin demo could not be queried (no venue reader); {_VENUE_FIX}"
    box: dict[str, Any] = {}

    def call() -> None:
        try:
            box["state"] = reader()
        except BaseException as exc:  # reported by type only
            box["error"] = type(exc).__name__

    worker = threading.Thread(target=call, name="fresh-start-venue-check", daemon=True)
    worker.start()
    worker.join(timeout_seconds)
    if worker.is_alive():
        return None, (
            f"BloFin demo could not be queried (timed out after {timeout_seconds:g}s); "
            + _VENUE_FIX
        )
    if "error" in box:
        return None, f"BloFin demo could not be queried ({box['error']}); {_VENUE_FIX}"
    state = box.get("state")
    if not isinstance(state, VenueState):
        return None, f"BloFin demo could not be queried (unexpected answer); {_VENUE_FIX}"
    return state, ""


def venue_errors(state: VenueState, *, allow: bool) -> list[str]:
    if allow:
        return []
    return [
        f"BloFin demo shows {n} {kind.replace('_', ' ')}; cancel or close them on BloFin "
        "demo, or pass --allow-resting-venue-orders"
        for kind, n in state.counts().items()
        if n
    ]


def blofin_demo_venue_state(*, settings: Any = None, transport: Any = None) -> VenueState:
    """Read BloFin demo with the app's GET-only demo client. Raises when it cannot prove
    the account state (the caller fails closed)."""

    from app.core.blofin_readonly_access import get_readonly_client
    from app.core.config import Settings
    from app.providers.exchange.governed_blofin import demo_account_rows

    client = get_readonly_client(
        settings if settings is not None else Settings(),
        transport=transport,
        activity_history=True,  # the dedicated read-only key, without the sync flag
    )

    # ``/account/positions`` takes no cursor: 100 rows or more (or a malformed list) cannot
    # prove completeness and raises.
    position_rows = demo_account_rows(client.request("GET", VENUE_POSITIONS_PATH, signed=True))
    positions = sum(1 for row in position_rows if Decimal(str(row.get("positions"))) != 0)
    pending = {
        kind: sum(
            len(venue_pages(client, VENUE_PENDING_PATHS[kind], cursor=cursor, params=params))
            for params in reads
        )
        for kind, (cursor, reads) in _VENUE_READS.items()
    }
    return VenueState(positions=positions, **pending)


def venue_pages(
    client: Any, path: str, *, cursor: str, params: Mapping[str, str]
) -> list[dict[str, Any]]:
    """Every row of one BloFin demo list, page by page (``after`` = the last id).

    A full page asks for the next one. A malformed page, a row without a usable cursor,
    a repeated id or more than ``VENUE_MAX_PAGES`` pages raises: none of them proves the
    account holds nothing more."""

    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    query = {**params, "limit": str(VENUE_PAGE_SIZE)}
    for _ in range(VENUE_MAX_PAGES):
        page = client.request("GET", path, params=query, signed=True)
        if (
            not isinstance(page, list)
            or len(page) > VENUE_PAGE_SIZE
            or any(not isinstance(row, dict) for row in page)
        ):
            raise ValueError("BloFin demo page malformed")
        for row in page:
            key = row.get(cursor)
            if not isinstance(key, str) or not key or key in seen:
                raise ValueError("BloFin demo page cursor missing or repeated")
            seen.add(key)
            rows.append(row)
        if len(page) < VENUE_PAGE_SIZE:
            return rows
        query = {**query, "after": page[-1][cursor]}
    raise ValueError("BloFin demo page cap reached")


def skip_option_errors(options: Any) -> list[str]:
    """``--skip-venue-check`` needs the manual-check confirmation and a reason; neither
    means anything without it."""

    manual = options.manual_venue_check
    reason = options.skip_venue_reason
    if not options.skip_venue_check:
        if manual or reason:
            return [
                "--manual-venue-check / --skip-venue-reason are only valid with --skip-venue-check"
            ]
        return []
    errors = []
    if manual != MANUAL_VENUE_CHECK_TOKEN:
        errors.append(
            f"--skip-venue-check requires --manual-venue-check {MANUAL_VENUE_CHECK_TOKEN} "
            "(you checked BloFin demo by hand: no open orders, algo/TP-SL orders or positions)"
        )
    if not _clean_text(reason, _MAX_REASON):
        errors.append(
            f"--skip-venue-check requires --skip-venue-reason (printable, 1-{_MAX_REASON} "
            "chars): why the read failed and what the manual check showed"
        )
    return errors


def operator_errors(options: Any) -> list[str]:
    if not options.execute or _clean_text(options.operator, _MAX_OPERATOR):
        return []
    return [
        f"--execute requires --operator <name> (printable, 1-{_MAX_OPERATOR} chars): the "
        "person running the reset, recorded in the override receipt"
    ]


def _clean_text(value: str, limit: int) -> bool:
    return bool(value.strip()) and len(value) <= limit and value.isprintable()


# ---------------------------------------------------------------- override receipts (C5)

# Every override flag. A reset that commits with any of them writes one ``audit_logs`` row
# (KEEP) in the same transaction, after the KEEP counts were verified, and prints its id.
# A refused or rolled-back run leaves none. Enum columns store member names.
OVERRIDE_FLAGS: dict[str, str] = {
    "allow_open_positions": "--allow-open-positions",
    "allow_resting_venue_orders": "--allow-resting-venue-orders",
    "allow_same_day_risk_reset": "--allow-same-day-risk-reset",
    "allow_running_processes": "--allow-running-processes",
    "skip_venue_check": "--skip-venue-check",
}
RECEIPT_ACTION = "FRESH_START_PURGE_OVERRIDE"  # AuditEventType.FRESH_START_PURGE_OVERRIDE
RECEIPT_SQL = (
    "INSERT INTO audit_logs (id, actor, actor_type, action, resource_type, resource_id, "
    "result, severity, redacted_metadata, event_at) VALUES (gen_random_uuid(), :actor, "
    "'SYSTEM', :action, 'fresh_start_purge', :resource_id, 'WARNING', 'HIGH', "
    "CAST(:metadata AS json), now()) RETURNING id"
)


def overrides_used(options: Any) -> list[str]:
    return [flag for name, flag in OVERRIDE_FLAGS.items() if getattr(options, name)]


def _os_user() -> str:
    try:
        return getpass.getuser()[:_MAX_OPERATOR]
    except Exception:  # no login name in this environment
        return "unknown"


def receipt_identity(operator: str) -> dict[str, str]:
    """Who ran it: the explicit ``--operator`` and the OS login (neither authenticated)."""
    return {"operator": operator, "os_user": _os_user()}


def receipt_actor(operator: str) -> str:
    who = receipt_identity(operator)
    return f"fresh_start_purge:{who['operator']} (os:{who['os_user']})"[:128]


# ---------------------------------------------------------------- outbound queues

# Every durable queue that can still deliver a Telegram alert or notification about a
# trade. They must be PURGE so they are emptied by the same TRUNCATE as the trades they
# describe. In-memory send queues (``services/safety_alerts.py``) live only while a
# process runs: the running-process guard covers them.
OUTBOUND_QUEUE_TABLES: tuple[str, ...] = (
    "telegram_security_outbox",
    "telegram_paper_notifications",
    "paper_validation_alerts",
)


# ---------------------------------------------------------------- soft references


# Ids of PURGE rows held by kept rows WITHOUT a foreign key. After the purge they point
# at nothing. Each is kept on purpose (owner decision 2026-11-22: audit, research and chat
# survive); readers must treat a missing target as "erased". ``count_sql`` counts kept
# rows holding such an id (reported in dry-run); JSON paths are documented only.
@dataclass(frozen=True)
class SoftReference:
    table: str
    location: str
    target: str
    note: str
    count_sql: str | None = None


SOFT_REFERENCES: tuple[SoftReference, ...] = (
    SoftReference(
        "sfp_spotter_decisions",
        "setup_id",
        "strategy_brain_setups",
        "owner Take/Skip research labels",
        "SELECT count(*) FROM sfp_spotter_decisions",
    ),
    SoftReference(
        "sfp_spotter_decisions",
        "candidate_id",
        "canonical_candidates",
        "owner Take/Skip research labels",
        "SELECT count(*) FROM sfp_spotter_decisions WHERE candidate_id IS NOT NULL",
    ),
    SoftReference(
        "audit_logs",
        "resource_id / trace_id (by resource_type)",
        "journal_trades, positions, execution_commands, risk_reservations, ...",
        "audit trail of old trades",
        "SELECT count(*) FROM audit_logs WHERE resource_type IN ('journal_trade', 'position', "
        "'manual_demo_test', 'experiment_execution', 'setup_lifetime_pin', "
        "'paper_validation_alert', 'blofin_demo_sync_snapshot', 'risk_reservation', "
        "'lesson_candidate')",
    ),
    SoftReference(
        "telegram_security_action_nonces",
        "resource_id",
        "canonical_candidates",
        "Telegram replay protection",
        "SELECT count(*) FROM telegram_security_action_nonces WHERE resource_type = 'candidate'",
    ),
    SoftReference(
        "telegram_security_authorization_intents",
        "resource_id",
        "canonical_candidates",
        "Telegram authorization history",
        "SELECT count(*) FROM telegram_security_authorization_intents",
    ),
    SoftReference(
        "experiment_samples",
        "source_record_id, proof.ownership_command_id",
        "execution_commands",
        "experiment evidence",
        "SELECT count(*) FROM experiment_samples",
    ),
    SoftReference("agent_saved_entries", "sources.trade_id (JSON)", "journal_trades", "user notes"),
    SoftReference(
        "conversation_messages",
        "payload.interactive_agent / payload.paper_execution ids (JSON)",
        "journal_trades, execution_commands, trade_plan_revisions, canonical_candidates",
        "agent chat",
    ),
    SoftReference(
        "strategy_conversation_proposals",
        "context_refs governed_learning / governed_validation_001 ids (JSON)",
        "journal_trades, journal_trade_observations, paper_validation_runs",
        "strategy rule drafts",
    ),
    SoftReference(
        "strategy_lifecycle_events",
        "evidence_snapshot.paper_validation_run_id (JSON)",
        "paper_validation_runs",
        "strategy approval history",
    ),
    SoftReference(
        "telegram_activation_send_ledger",
        "idempotency_key (natural key of outbox rows)",
        "telegram_security_outbox",
        "a re-created alert with the same key is treated as already sent (suppressed)",
    ),
)


# ---------------------------------------------------------------- sanitize (chat memory)

# A turn survives only if it carries a ``trade_ids`` array and every reference still
# exists after the truncate, in the row's organization (instructions: also the row's
# owner). ``[]`` (an independent turn) survives; a legacy turn without ``trade_ids`` or a
# malformed one is dropped. Pending is always cleared. The app's read path applies the
# same rule (``app/telegram_conversation/trade_refs.py`` + ``state.py``).
_TURN_SURVIVES = """
json_typeof(e.t -> 'trade_ids') = 'array'
AND NOT EXISTS (
  SELECT 1 FROM json_array_elements(e.t -> 'trade_ids') AS r(ref)
  WHERE NOT (
    (r.ref ->> 'kind' = 'journal_trade' AND EXISTS (
      SELECT 1 FROM journal_trades j
      WHERE j.id::text = r.ref ->> 'id' AND j.organization_id = s.organization_id))
    OR (r.ref ->> 'kind' = 'telegram_instruction' AND EXISTS (
      SELECT 1 FROM telegram_trade_instructions x
      WHERE x.id::text = r.ref ->> 'id' AND x.organization_id = s.organization_id
        AND x.user_id = s.user_id))
  )
)
"""

SANITIZE_SQL: dict[str, str] = {
    "telegram_conversation_state": (
        "UPDATE telegram_conversation_state s SET pending = NULL, pending_expires_at = NULL, "
        "turns = COALESCE((SELECT json_agg(e.t ORDER BY e.i) "
        "FROM json_array_elements(s.turns) WITH ORDINALITY AS e(t, i) "
        f"WHERE {_TURN_SURVIVES}), '[]'::json), "
        "version = version + 1, updated_at = now()"
    ),
}

SANITIZE_CHECK_SQL: dict[str, str] = {
    "telegram_conversation_state": (
        "SELECT count(*) FROM telegram_conversation_state s WHERE s.pending IS NOT NULL "
        "OR s.pending_expires_at IS NOT NULL OR EXISTS (SELECT 1 FROM "
        "json_array_elements(s.turns) AS e(t) WHERE NOT (" + _TURN_SURVIVES + "))"
    ),
}

# Dry-run prediction: every reference kind points at a PURGE table, so after the wipe
# only turns with ``trade_ids = []`` can survive.
SANITIZE_REPORT_SQL = (
    "SELECT count(*) FILTER (WHERE s.pending IS NOT NULL), "
    "coalesce(sum(json_array_length(s.turns)), 0), "
    "coalesce(sum((SELECT count(*) FROM json_array_elements(s.turns) AS e(t) "
    "WHERE json_typeof(e.t -> 'trade_ids') IS DISTINCT FROM 'array')), 0), "
    "coalesce(sum((SELECT count(*) FROM json_array_elements(s.turns) AS e(t) "
    "WHERE json_typeof(e.t -> 'trade_ids') = 'array' "
    "AND json_array_length(e.t -> 'trade_ids') = 0)), 0) "
    "FROM telegram_conversation_state s"
)


# ---------------------------------------------------------------- carry (part 1)


def carry_sql(*, release_actual_exposure: bool) -> list[str]:
    """Sanitize the demo risk ledger after the truncate (same transaction).

    Kept: ``actual_daily_loss`` and ``demo_loss_utc_date`` (the demo daily-loss budget,
    ``demo_risk_v2.demo_v2_claim_refusal``), the demo equity-stop baseline, last reading
    and trip day (``enforce_demo_equity_stop``), ``daily_locked``, trade-slot counts and the
    limits. Released: reservations whose ``risk_reservations`` rows are wiped (nothing could
    release them later). Open exposure (``actual_notional``) is released only when no open
    position or resting order was found; under an override it stays charged.
    """
    exposure = ", actual_notional = 0, symbol_actual = '{}'" if release_actual_exposure else ""
    return [
        "UPDATE account_risk_accounting_states SET reserved_notional = 0, "
        "reserved_daily_loss = 0, reserved_trade_slots = 0, symbol_reserved = '{}', "
        f"demo_reserved_daily_loss = 0{exposure}, version = version + 1, updated_at = now()"
    ]


CARRY_CHECK_SQL = (
    "SELECT count(*) FROM account_risk_accounting_states WHERE reserved_notional <> 0 "
    "OR reserved_daily_loss <> 0 OR reserved_trade_slots <> 0 OR demo_reserved_daily_loss <> 0"
)

CARRY_REPORT_SQL = (
    "SELECT count(*) FILTER (WHERE demo_loss_utc_date = "
    f"{_TODAY} AND actual_daily_loss > 0), "
    f"count(*) FILTER (WHERE demo_equity_baseline_date = {_TODAY}), "
    f"count(*) FILTER (WHERE demo_equity_stop_tripped_on = {_TODAY} OR daily_locked) "
    "FROM account_risk_accounting_states"
)


def count_errors(
    before: Mapping[str, int], after: Mapping[str, int], keep: Sequence[str]
) -> list[str]:
    errors = [
        f"KEEP table {t} changed: {before.get(t)} -> {after.get(t)}"
        for t in keep
        if before.get(t) != after.get(t)
    ]
    errors += [f"PURGE table {t} not empty: {after.get(t)}" for t in PURGE_TABLES if after.get(t)]
    return errors


def _counts(conn: Any, tables: Sequence[str]) -> dict[str, int]:
    from sqlalchemy import text

    return {t: int(conn.execute(text(f'SELECT count(*) FROM "{t}"')).scalar_one()) for t in tables}


def _print_counts(
    label: str,
    tables: Sequence[str],
    before: Mapping[str, int],
    after: Mapping[str, int] | None = None,
) -> None:
    total = 0
    print(f"== {label} ({len(tables)} tables) ==")
    for t in tables:
        total += before[t]
        tail = f" after={after[t]}" if after is not None else ""
        print(f"{t:<42} rows={before[t]:>9}{tail}  # {reason_of(t)}")
    print(f"{label} total rows={total}")


@dataclass(frozen=True)
class PurgeOptions:
    execute: bool = False
    allow_open_positions: bool = False
    allow_resting_venue_orders: bool = False
    allow_same_day_risk_reset: bool = False
    allow_running_processes: bool = False
    skip_venue_check: bool = False
    operator: str = ""
    manual_venue_check: str = ""
    skip_venue_reason: str = ""


@dataclass
class PurgeOutcome:
    """What ``purge_transaction`` did. ``code``: 0 ok, 1 dry-run with guard errors,
    2 refused, 3 verification failed and rolled back."""

    code: int
    errors: list[str] = field(default_factory=list)
    guards: dict[str, dict[str, int]] = field(default_factory=dict)


def _scalar(conn: Any, sql: str) -> int:
    from sqlalchemy import text

    return int(conn.execute(text(sql)).scalar_one())


def purge_transaction(
    conn: Any,
    options: PurgeOptions,
    *,
    out: Callable[[str], None] = print,
    venue_reader: VenueReader | None = None,
) -> PurgeOutcome:
    """The whole reset on one open connection, inside one transaction it begins and ends.

    Commits only with ``options.execute`` and when every guard and check passes; otherwise
    rolls back. Tests call this against a disposable database with a fake ``venue_reader``;
    ``run`` calls it against staging after the host guard with the BloFin demo reader.
    Without a reader, ``--execute`` refuses. ``--skip-venue-check`` is honoured only when
    the reader was called in this run and failed (and the manual-check confirmation and a
    reason are given); a venue that answered is never skipped.
    """
    from sqlalchemy import text

    # Ask the venue before any lock is taken: a slow venue must not hold staging locks.
    # The read is attempted even under --skip-venue-check: the skip needs a failed read.
    venue_state: VenueState | None = None
    venue_error = ""
    venue_read_at = ""
    if options.execute or venue_reader is not None or options.skip_venue_check:
        venue_state, venue_error = query_venue(venue_reader)
        venue_read_at = datetime.now(UTC).isoformat()
        out(
            "BloFin demo venue: "
            + (
                " ".join(f"{k}={n}" for k, n in venue_state.counts().items())
                if venue_state is not None
                else (
                    f"READ FAILED at {venue_read_at}: {venue_error}"
                    if venue_reader is not None
                    else f"NOT QUERIED: {venue_error}"
                )
            )
            + (_OVERRIDE_ORDERS if options.allow_resting_venue_orders else "")
        )

    with conn.begin() as tx:
        out(f"database={conn.execute(text('SELECT current_database()')).scalar_one()}")
        out(f"mode={'EXECUTE' if options.execute else 'DRY-RUN (read-only transaction)'}")
        live = [r[0] for r in conn.execute(text(_TABLES_SQL))]
        edges = [(r[0], r[1]) for r in conn.execute(text(_FK_SQL))]
        errors = classification_errors(live, edges)
        purge = [t for t in PURGE_TABLES if t in live]
        keep = [t for t in KEEP_TABLES if t in live]
        rewrite = [t for t in [*CARRY_TABLES, *SANITIZE_TABLES] if t in live]
        unknown = sorted(set(live) - classified())
        absent_keep = sorted((set(KEEP_TABLES) | set(rewrite)) - set(live))
        if options.execute and not errors:
            conn.execute(text(lock_keep_sql(keep)))
            if rewrite:
                conn.execute(text(lock_rewrite_sql(rewrite)))
        before = _counts(conn, purge + keep + rewrite + unknown)
        flagged = bool(_scalar(conn, GUEST_FLAG_SQL))
        scope: bool | None = False if flagged else None
        guards: dict[str, dict[str, int]] = {}
        guards["venue"] = venue_state.counts() if venue_state is not None else {}

        def open_rows(guest: bool | None) -> dict[str, int]:
            return {
                t: _scalar(conn, open_positions_sql(t, guest=guest))
                for t in OPEN_POSITION_TABLES
                if t in live
            }

        # Guest demo sandboxes hold sample rows only: they never block the purge.
        guards["open_positions"] = open_counts = open_rows(scope)
        out(
            "open positions: "
            + (" ".join(f"{t}={n}" for t, n in open_counts.items()) or "none tracked")
            + (" (override: --allow-open-positions)" if options.allow_open_positions else "")
        )
        guards["same_day_risk"] = risk_counts = {
            t: _scalar(conn, same_day_risk_sql(t, guest=scope))
            for t in SAME_DAY_RISK_CHECKS
            if t in live
        } | {
            t + LOSS_SOURCE_SUFFIX: _scalar(conn, same_day_risk_sql(t, guest=scope, source=True))
            for t in SAME_DAY_LOSS_SOURCE_CHECKS
            if t in live
        }
        out(
            "same-day risk state not carried: "
            + (" ".join(f"{t}={n}" for t, n in risk_counts.items()) or "none tracked")
            + (_OVERRIDE_RISK if options.allow_same_day_risk_reset else "")
        )
        guards["resting_venue_orders"] = order_counts = {
            t: _scalar(conn, resting_orders_sql(t, guest=scope))
            for t in RESTING_ORDER_CHECKS
            if t in live
        }
        out(
            "live or resting venue orders (database only): "
            + (" ".join(f"{t}={n}" for t, n in order_counts.items()) or "none tracked")
            + (_OVERRIDE_ORDERS if options.allow_resting_venue_orders else "")
        )
        liveness: dict[str, int] = {}
        for label, table, sql in LIVENESS_CHECKS:
            if table in live:
                liveness[label] = liveness.get(label, 0) + _scalar(conn, sql)
        liveness[OTHER_SESSIONS_LABEL] = _scalar(conn, OTHER_SESSIONS_SQL)
        out(other_sessions_note(full_visibility=bool(_scalar(conn, FULL_VISIBILITY_SQL))))
        guards["running_processes"] = liveness
        out(
            "running processes (windows per signal: "
            + ", ".join(f"{label} {w}s" for label, (w, _) in LIVENESS_WINDOWS.items())
            + "): "
            + " ".join(f"[{label}]={n}" for label, n in liveness.items())
            + (_OVERRIDE_PROCESSES if options.allow_running_processes else "")
        )
        for ref in SOFT_REFERENCES:
            held = _scalar(conn, ref.count_sql) if ref.count_sql and ref.table in live else None
            out(
                f"soft reference kept: {ref.table}.{ref.location} -> {ref.target}"
                + ("" if held is None else f" rows={held}")
                + f"  # {ref.note}"
            )
        if "telegram_conversation_state" in live:
            pending, turns, legacy, independent = conn.execute(text(SANITIZE_REPORT_SQL)).one()
            out(
                f"chat memory sanitize: rows with pending={pending} turns={turns} "
                f"legacy turns without trade ids={legacy}; predicted surviving "
                f"(independent) turns={independent}"
            )
        if "account_risk_accounting_states" in live:
            loss, baseline, locked = conn.execute(text(CARRY_REPORT_SQL)).one()
            out(
                f"carried demo risk ledger: accounts with a loss today={loss} "
                f"baseline set today={baseline} tripped or locked={locked}"
            )
        if flagged:
            sandboxes = _scalar(conn, GUEST_SANDBOX_COUNT_SQL)
            sample = " ".join(f"{t}={n}" for t, n in open_rows(True).items())
            out(
                f"guest demo sandboxes: {sandboxes} (sample data). Their rows are included "
                f"in the table counts below; open sample rows, not counted above: "
                f"{sample or 'none tracked'}"
            )
        if not options.execute:
            _print_dry_run(purge, keep, rewrite, unknown, absent_keep, before)
            out("guard errors:" if errors else "guard errors: none")
            for e in errors:
                out(f"  - {e}")
            tx.rollback()
            return PurgeOutcome(1 if errors else 0, errors, guards)
        errors += open_position_errors(open_counts, allow=options.allow_open_positions)
        errors += same_day_risk_errors(risk_counts, allow=options.allow_same_day_risk_reset)
        errors += resting_order_errors(order_counts, allow=options.allow_resting_venue_orders)
        errors += liveness_errors(liveness, allow=options.allow_running_processes)
        errors += operator_errors(options)
        errors += skip_option_errors(options)
        if venue_state is not None:
            errors += venue_errors(venue_state, allow=options.allow_resting_venue_orders)
            if options.skip_venue_check:
                errors.append(
                    "--skip-venue-check refused: BloFin demo was read successfully in this run, "
                    "so it is not skipped; drop the flag and resolve what the venue shows"
                )
        elif not options.skip_venue_check:
            errors.append(venue_error)  # fail closed; --allow-resting-venue-orders can't
        elif venue_reader is None:
            errors.append(
                "--skip-venue-check refused: no BloFin demo read was attempted in this run; "
                "the skip is only for a read that was tried and failed"
            )
        overrides = overrides_used(options)
        if overrides and "audit_logs" not in keep:
            errors.append("audit_logs is missing: an override cannot be receipted")
        if errors:
            for e in errors:
                out(f"REFUSED: {e}")
            tx.rollback()
            return PurgeOutcome(2, errors, guards)
        if options.allow_same_day_risk_reset and any(risk_counts.values()):
            out(SAME_DAY_RESET_BANNER)
        if options.allow_running_processes and any(liveness.values()):
            out(RUNNING_PROCESSES_BANNER)
        if options.skip_venue_check:
            out(SKIP_VENUE_CHECK_BANNER)
        conn.execute(text(truncate_sql(purge)))
        # Unknown venue state (skipped) is not "clear": keep the exposure charged.
        exposure_clear = (
            not any(open_counts.values())
            and not any(order_counts.values())
            and venue_state is not None
            and not any(venue_state.counts().values())
        )
        if "account_risk_accounting_states" in rewrite:
            for sql in carry_sql(release_actual_exposure=exposure_clear):
                conn.execute(text(sql))
            if not exposure_clear:
                out(
                    "WARNING: open positions or resting orders were overridden (or the venue was "
                    "not checked); the demo ledger keeps their exposure charged "
                    "(actual_notional) until reconciled by hand"
                )
        for table, sql in SANITIZE_SQL.items():
            if table in rewrite:
                conn.execute(text(sql))
        after = _counts(conn, purge + keep + rewrite)
        problems = count_errors(before, after, keep + rewrite)
        if "account_risk_accounting_states" in rewrite and _scalar(conn, CARRY_CHECK_SQL):
            problems.append("account_risk_accounting_states still holds reservations")
        for table, sql in SANITIZE_CHECK_SQL.items():
            if table in rewrite and _scalar(conn, sql):
                problems.append(f"{table} still holds pending or unverifiable turns")
        _print_counts("PURGE", purge, before, after)
        _print_counts("KEEP", keep, before, after)
        if rewrite:
            _print_counts("CARRY/SANITIZE", rewrite, before, after)
        if problems:
            for p in problems:
                out(f"REFUSED: {p}")
            tx.rollback()
            out("rolled back; nothing changed")
            return PurgeOutcome(3, problems, guards)
        receipt = None
        if overrides:
            metadata: dict[str, Any] = {
                "overrides": overrides,
                "guards": guards,
                "venue_checked": venue_state is not None,
                **receipt_identity(options.operator),
            }
            if options.skip_venue_check:
                metadata["venue_skip"] = {
                    "reason": options.skip_venue_reason,
                    "failed_read_error": venue_error,
                    "failed_read_at": venue_read_at,
                    "manual_check_confirmation": options.manual_venue_check,
                }
            receipt = conn.execute(
                text(RECEIPT_SQL),
                {
                    "actor": receipt_actor(options.operator),
                    "action": RECEIPT_ACTION,
                    "resource_id": CONFIRM_TOKEN,
                    "metadata": json.dumps(metadata, sort_keys=True),
                },
            ).scalar_one()
    out("committed")
    if receipt is not None:
        out(
            f"OVERRIDE RECEIPT: audit_logs id={receipt} action={RECEIPT_ACTION} "
            f"overrides={' '.join(overrides)} (committed with the reset)"
        )
    return PurgeOutcome(0, [], guards)


def _print_dry_run(
    purge: Sequence[str],
    keep: Sequence[str],
    rewrite: Sequence[str],
    unknown: Sequence[str],
    absent_keep: Sequence[str],
    before: Mapping[str, int],
) -> None:
    _print_counts("PURGE", purge, before)
    _print_counts("KEEP", keep, before)
    if rewrite:
        _print_counts("CARRY/SANITIZE", rewrite, before)
    if unknown:
        _print_counts("UNCLASSIFIED", unknown, before)
    if absent_keep:
        print(f"KEEP/CARRY/SANITIZE tables not present in database: {list(absent_keep)}")


def run(options: PurgeOptions) -> int:
    from sqlalchemy import create_engine

    url = check_staging_url(os.environ.get(URL_ENV))
    pg_options = "-c statement_timeout=300000 -c lock_timeout=10000"
    if not options.execute:
        pg_options += " -c default_transaction_read_only=on"
    engine = create_engine(url, connect_args={"options": pg_options}, pool_pre_ping=False)
    with engine.connect() as conn:
        return purge_transaction(conn, options, venue_reader=blofin_demo_venue_state).code


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="count rows only (default)")
    mode.add_argument("--execute", action="store_true", help="run the reset")
    parser.add_argument("--confirm", default="", help=f"must equal {CONFIRM_TOKEN} with --execute")
    parser.add_argument(
        "--allow-open-positions",
        action="store_true",
        help="with --execute, truncate even if positions/journal_trades have open rows",
    )
    parser.add_argument(
        "--allow-same-day-risk-reset",
        action="store_true",
        help="with --execute, wipe today's paper loss/lock/breaker state (printed loudly)",
    )
    parser.add_argument(
        "--allow-resting-venue-orders",
        action="store_true",
        help="with --execute, truncate even if the database shows live/resting venue orders",
    )
    parser.add_argument(
        "--allow-running-processes",
        action="store_true",
        help="with --execute, run while a worker/runtime/API looks alive (printed loudly)",
    )
    parser.add_argument(
        "--skip-venue-check",
        action="store_true",
        help="with --execute, proceed when the BloFin demo read FAILS in this run (refused if "
        "the read succeeds); needs --manual-venue-check and --skip-venue-reason (loud)",
    )
    parser.add_argument(
        "--manual-venue-check",
        default="",
        metavar="TEXT",
        help=f"with --skip-venue-check: exactly {MANUAL_VENUE_CHECK_TOKEN}, confirming you "
        "checked BloFin demo by hand (receipted)",
    )
    parser.add_argument(
        "--skip-venue-reason",
        default="",
        metavar="TEXT",
        help="with --skip-venue-check: why the read failed and what the manual check showed "
        "(receipted)",
    )
    parser.add_argument(
        "--operator",
        default="",
        metavar="NAME",
        help="required with --execute: who runs the reset (receipted with the OS user)",
    )
    args = parser.parse_args(argv)
    if args.execute and args.confirm != CONFIRM_TOKEN:
        print(f"REFUSED: --execute requires --confirm {CONFIRM_TOKEN}")
        return 2
    options = PurgeOptions(
        execute=args.execute,
        allow_open_positions=args.allow_open_positions,
        allow_same_day_risk_reset=args.allow_same_day_risk_reset,
        allow_resting_venue_orders=args.allow_resting_venue_orders,
        allow_running_processes=args.allow_running_processes,
        skip_venue_check=args.skip_venue_check,
        operator=args.operator,
        manual_venue_check=args.manual_venue_check,
        skip_venue_reason=args.skip_venue_reason,
    )
    option_errors = operator_errors(options) + skip_option_errors(options)
    if option_errors:
        for e in option_errors:
            print(f"REFUSED: {e}")
        return 2
    if options.allow_same_day_risk_reset:
        print(SAME_DAY_RESET_BANNER)
    if options.allow_running_processes:
        print(RUNNING_PROCESSES_BANNER)
    if options.skip_venue_check:
        print(SKIP_VENUE_CHECK_BANNER)
    try:
        return run(options)
    except PurgeRefusedError as exc:
        print(f"REFUSED: {exc}")
        return 2
    except Exception as exc:  # driver messages may include host details
        print(f"FAILED: {type(exc).__name__} (details suppressed; nothing committed)")
        return 4


if __name__ == "__main__":
    sys.exit(main())
