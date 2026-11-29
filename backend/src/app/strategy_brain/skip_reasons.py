"""Why confirmed setups were not traded: counts of the paper loop's recorded skip reasons.

Read-only. Each untraded setup that reached the paper/demo loop counts once, under the
reason on its latest ``paper_decision`` event (``attach_paper_result`` writes it). Setups
the loop never evaluated are not counted, and no reason is inferred for them.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.strategy_brain import BrainSetupEventRow, BrainSetupRow
from app.strategy_brain.records import NESTED_FAMILY, aware

_ELIGIBILITY_STATES = frozenset({"eligible", "blocked", "expired"})
_EVENT_LIMIT = 5000
UNKNOWN_REASON = "unknown"


def setup_skip_reason(payload: Mapping[str, Any]) -> str:
    """The paper loop's reason for one ``paper_decision`` payload.

    ``risk_state`` holds the loop's reason code when eligibility was not evaluated. When
    eligibility blocked, its first specific code is the reason. When it allowed the trade,
    the later refusal is the newest code that is neither a detector nor an eligibility code.
    """

    state = str(payload.get("risk_state") or "")
    risk_codes = [str(c) for c in payload.get("risk_reason_codes") or [] if c != "eligible"]
    if state and state not in _ELIGIBILITY_STATES and state != "not_evaluated":
        return state
    if state in {"blocked", "expired"}:
        return risk_codes[0] if risk_codes else state
    excluded = {
        "eligible",
        *risk_codes,
        *(str(c) for c in payload.get("rule_results") or []),
    }
    loop_codes = [str(c) for c in payload.get("reason_codes") or [] if str(c) not in excluded]
    return loop_codes[-1] if loop_codes else UNKNOWN_REASON


def skip_reason_counts(
    session: Session,
    *,
    organization_id: UUID,
    family: str | None = None,
    symbol: str | None = None,
    since: datetime | None = None,
) -> list[dict[str, Any]]:
    """``[{"reason_code", "count"}]`` for untraded setups in scope, most frequent first."""

    setups = select(BrainSetupRow.id).where(
        BrainSetupRow.organization_id == organization_id,
        BrainSetupRow.journal_trade_id.is_(None),
    )
    if symbol:
        setups = setups.where(BrainSetupRow.symbol == symbol.strip().upper())
    if family:
        stored = func.coalesce(BrainSetupRow.payload["family"].as_string(), NESTED_FAMILY)
        setups = setups.where(stored == family)
    if since:
        setups = setups.where(BrainSetupRow.observed_at >= aware(since))
    events = session.execute(
        select(BrainSetupEventRow.setup_id, BrainSetupEventRow.payload)
        .where(
            BrainSetupEventRow.organization_id == organization_id,
            BrainSetupEventRow.kind == "paper_decision",
            BrainSetupEventRow.setup_id.in_(setups.scalar_subquery()),
        )
        .order_by(BrainSetupEventRow.occurred_at.desc(), BrainSetupEventRow.id.desc())
        .limit(_EVENT_LIMIT)
    ).all()
    latest: dict[UUID, Any] = {}
    for setup_id, payload in events:  # newest first: keep each setup's latest decision
        latest.setdefault(setup_id, payload)
    counts = Counter(setup_skip_reason(payload or {}) for payload in latest.values())
    return [
        {"reason_code": code, "count": count}
        for code, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    ]
