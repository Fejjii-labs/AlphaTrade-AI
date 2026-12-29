"""The worker's effective bot settings, published for the API to read.

The ``GOVERNED_DEMO_*`` bot keys are set on the worker service only; the API
process runs on code defaults for them. The worker therefore publishes the
non-secret values it actually runs on, as one JSON string on a row of
``worker_runtime_state`` (same table and approach as the trading scope row, no
migration). Readers use the snapshot with its timestamp and never fall back to
their own ``Settings`` for these keys. Only the fields listed below are
published: operator-chosen flags, percentages and timeframes, never a secret.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Literal

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.worker_runtime_state import WORKER_BOT_SETTINGS_COMPONENT, WorkerRuntimeStateRow

# Older than this the worker is treated as not reporting (it publishes every cycle).
BOT_SETTINGS_STALE_AFTER_SECONDS = 15 * 60

_LISTS = (
    "governed_demo_dline_timeframes",
    "governed_demo_nested_timeframes",
    "governed_demo_nested_htf_trend_timeframes",
    "governed_demo_ladder_families",
)
_DECIMALS = (
    "governed_demo_dline_min_stop_distance_percent",
    "governed_demo_sfp_risk_percent",
    "governed_demo_dline_risk_percent",
    "governed_demo_stop_loss_min_percent",
    "governed_demo_stop_loss_max_percent",
    "governed_demo_ladder_tp1_r",
    "account_equity_stop_threshold_percent",
)
_BOOLS = (
    "governed_demo_sfp_enabled",
    "governed_demo_partial_exits_enabled",
    "governed_demo_ladder_backup_stop",
    "governed_demo_ladder_breakeven",
    "governed_demo_data_mode_enabled",
)
_STRINGS = ("governed_demo_nested_min_stage", "governed_demo_nested_ladder_targets")
_DATE = "governed_demo_sfp_forward_test_start"
# Optional decimals: published as null when unset. A snapshot from an older worker
# lacks the key; it reads as unset instead of making the whole snapshot missing.
_OPTIONAL_DECIMALS = frozenset({"governed_demo_dline_risk_percent"})
BOT_SETTING_FIELDS = (*_LISTS, *_DECIMALS, *_BOOLS, *_STRINGS, _DATE)


def snapshot_payload(settings: Settings) -> str:
    """JSON text of the published fields."""

    values: dict[str, object] = {}
    for name in BOT_SETTING_FIELDS:
        value = getattr(settings, name)
        if name in _LISTS:
            values[name] = [str(item) for item in value]
        elif name in _DECIMALS:
            values[name] = None if value is None else str(value)
        elif name == _DATE:
            values[name] = value.isoformat() if value is not None else None
        else:
            values[name] = value
    return json.dumps(values, sort_keys=True)


def _decode(values: dict[str, object]) -> dict[str, object] | None:
    out: dict[str, object] = {}
    try:
        for name in BOT_SETTING_FIELDS:
            if name in _OPTIONAL_DECIMALS and name not in values:
                out[name] = None
                continue
            raw = values[name]  # a missing key means a partial snapshot
            if name in _LISTS:
                if not isinstance(raw, list) or not all(isinstance(i, str) for i in raw):
                    return None
                out[name] = list(raw)
            elif name in _DECIMALS:
                if raw is None and name in _OPTIONAL_DECIMALS:
                    out[name] = None
                    continue
                if not isinstance(raw, str):
                    return None
                out[name] = Decimal(raw)
            elif name in _BOOLS:
                if not isinstance(raw, bool):
                    return None
                out[name] = raw
            elif name == _DATE:
                if raw is not None and not isinstance(raw, str):
                    return None
                out[name] = date.fromisoformat(raw) if raw else None
            else:
                if not isinstance(raw, str):
                    return None
                out[name] = raw
    except (KeyError, ValueError, InvalidOperation):
        return None
    return out


@dataclass(frozen=True)
class BotSettingsSnapshot:
    """``settings`` is set only when the state is ``fresh``."""

    state: Literal["fresh", "stale", "missing"]
    reported_at: datetime | None = None
    settings: Settings | None = None


def load_bot_settings_snapshot(
    session: Session,
    base: Settings,
    *,
    now: datetime | None = None,
    stale_after_seconds: int = BOT_SETTINGS_STALE_AFTER_SECONDS,
) -> BotSettingsSnapshot:
    """Read the worker's snapshot. Database errors propagate to the caller."""

    moment = now or datetime.now(UTC)
    row = session.get(WorkerRuntimeStateRow, WORKER_BOT_SETTINGS_COMPONENT)
    if row is None:
        return BotSettingsSnapshot("missing")
    stored = row.watchlist
    values: object = None
    if isinstance(stored, list) and len(stored) == 1 and isinstance(stored[0], str):
        try:
            values = json.loads(stored[0])
        except ValueError:
            values = None
    decoded = _decode(values) if isinstance(values, dict) else None
    if decoded is None:
        return BotSettingsSnapshot("missing")
    reported = row.heartbeat_at
    if reported.tzinfo is None:
        reported = reported.replace(tzinfo=UTC)
    if (moment - reported).total_seconds() > stale_after_seconds:
        return BotSettingsSnapshot("stale", reported_at=reported)
    return BotSettingsSnapshot(
        "fresh", reported_at=reported, settings=base.model_copy(update=decoded)
    )
