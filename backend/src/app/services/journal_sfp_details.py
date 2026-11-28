"""Owner-entered "SFP details" on Journal trades tagged ``sfp`` (28 Nov 2026).

A trade counts as SFP when a tag is ``sfp`` (any case) or its strategy tag names
SFP ("SFP", "SFP 1h", "Swing Failure Pattern"). The details are research notes
for later analysis of which SFP setups the owner takes; they change no venue
fact and no order. ``sfp_details_text`` is the plain line the in-app agent reads.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from app.db.models import JournalTrade

_SFP_LABEL = re.compile(r"\bsfp\b|swing\s+failure", re.IGNORECASE)
_LEVELS = {
    "daily_high": "daily high",
    "daily_low": "daily low",
    "weekly_high": "weekly high",
    "weekly_low": "weekly low",
    "poc": "POC",
    "vah": "VAH",
    "val": "VAL",
    "vwap": "VWAP",
}
_TRIGGERS = {
    "reclaim_close": "reclaim close",
    "ltf_bos": "LTF break of structure",
    "volume_spike": "volume spike",
    "retest": "retest",
}
_SESSIONS = {"asia": "Asia", "london": "London", "new_york": "New York", "other": "other"}


def is_sfp_trade(trade: JournalTrade) -> bool:
    tags = [str(tag).strip().lower() for tag in trade.tags or []]
    return "sfp" in tags or bool(_SFP_LABEL.search(trade.strategy_label or ""))


def sfp_details_text(details: Mapping[str, object] | None) -> str | None:
    """One plain line from the stored details, or None when there are none."""

    if not details:
        return None
    parts: list[str] = []
    level = _LEVELS.get(str(details.get("level_type") or ""))
    if level:
        extras = [
            f"{details['level_timeframe']}" if details.get("level_timeframe") else "",
            f"{details['level_age_days']} days old" if details.get("level_age_days") else "",
            f"tested {details['level_tests']} times" if details.get("level_tests") else "",
        ]
        extra = ", ".join(e for e in extras if e)
        parts.append(f"level {level}" + (f" ({extra})" if extra else ""))
    if details.get("htf_bias"):
        parts.append(f"higher-timeframe bias {details['htf_bias']}")
    when = [_SESSIONS.get(str(details.get("session") or ""), "")]
    if details.get("time_tunis"):
        when.append(f"{details['time_tunis']} Tunis")
    if any(when):
        parts.append("session " + " ".join(w for w in when if w))
    raw_triggers = details.get("triggers")
    listed = raw_triggers if isinstance(raw_triggers, list) else []
    triggers = [_TRIGGERS.get(str(t), str(t)) for t in listed]
    if triggers:
        parts.append("trigger " + " + ".join(triggers))
    for key, label in (
        ("entry_timeframe", "entry timeframe"),
        ("order_type", "order type"),
        ("planned_r", "planned R"),
        ("stop_reason", "stop because"),
        ("target_reason", "target because"),
        ("management_notes", "management"),
        ("screenshot", "screenshot"),
    ):
        if details.get(key):
            parts.append(f"{label}: {details[key]}")
    return "; ".join(parts) or None
