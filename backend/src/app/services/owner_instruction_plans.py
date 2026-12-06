"""Owner-instruction demo plans: the owner's own trade, on the bot's normal path.

Approved by Sofien on 6 Dec 2026 (docs/plans/2026-12-06-telegram-trade-instructions.md,
section 11, decision D1). A Telegram instruction from the bound owner becomes a
``trade_plan_revisions`` row with ``plan_authority='owner_instruction'``: no
Candidate, no strategy approval, no canonical lineage row. It is approved by
the owner on channel TELEGRAM, claimed through the unchanged
``PaperPlanClaimService`` (kill switch, safety epoch, demo risk v2 caps, daily
loss, one entry per coin) and sent and reconciled by the governed BloFin demo
loop like a bot trade (ladder, backup stop, journal, trade pages).

Its schema is ``OwnerInstructionTradePlanV1``: strategy, setup and Candidate
ids are NULL (enforced by the schema and a CHECK). Code that needs canonical
lineage (journal lineage hashes, learning attribution) checks
``is_owner_instruction``. The instruction row links to the command through
``telegram_trade_instructions.execution_command_id``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy.orm import Session

from app.db.models import TradePlanRevision as PlanRow
from app.schemas.trade_plan import TradePlanRevision

if TYPE_CHECKING:
    from app.runtime.canonical import ProductionCanonicalRuntime
    from app.schemas.canonical_trade_plan import CanonicalTradePlanRevision

OWNER_INSTRUCTION_AUTHORITY = "owner_instruction"
OWNER_INSTRUCTION_ROOT_KIND = "owner_instruction"
OWNER_INSTRUCTION_LABEL = "Telegram instruction"
OWNER_INSTRUCTION_SCHEMA = "OwnerInstructionTradePlanV1"


@dataclass(frozen=True, slots=True)
class OwnerPlanEnvelope:
    """The plan of an owner-instruction command (no canonical lineage)."""

    plan: TradePlanRevision


def is_owner_instruction(plan: object) -> bool:
    """True for an owner-instruction plan (schema) or envelope."""

    if isinstance(plan, OwnerPlanEnvelope):
        return True
    return getattr(plan, "schema_version", None) == OWNER_INSTRUCTION_SCHEMA


def load_plan_envelope(
    session: Session,
    runtime: ProductionCanonicalRuntime,
    revision_id: UUID,
    *,
    organization_id: UUID,
    user_id: UUID,
) -> CanonicalTradePlanRevision | OwnerPlanEnvelope:
    """The canonical envelope, or the owner-instruction plan for that authority."""

    row = session.get(PlanRow, revision_id)
    if (
        row is not None
        and getattr(row, "plan_authority", None) == OWNER_INSTRUCTION_AUTHORITY
        and row.organization_id == organization_id
        and row.user_id == user_id
    ):
        from app.services.mappers.trade_plan_mapper import trade_plan_revision_to_schema

        return OwnerPlanEnvelope(trade_plan_revision_to_schema(row))
    return runtime.plans.get_scoped(revision_id, organization_id=organization_id, user_id=user_id)
