"""owner_instruction plan authority for Telegram trade instructions (BloFin demo)

Approved by Sofien on 6 Dec 2026 (docs/plans/2026-12-06-telegram-trade-instructions.md,
section 11, D1). An owner's Telegram instruction becomes a demo plan with
``plan_authority='owner_instruction'`` (and its root ``plan_root_kind`` of the
same name): no Candidate, no strategy approval, the unchanged risk claim.

Seven existing CHECK constraints list the allowed authorities, root kinds and
plan schemas and must be widened to admit the new value (schema
``OwnerInstructionTradePlanV1``: no strategy/Candidate lineage, BloFin demo
only, governed demo policy only). PostgreSQL cannot alter a CHECK, so each is
dropped and created again with the wider expression in the same transaction.
No row is read, changed or deleted, and every existing row satisfies the new
expressions: they only add one allowed value or one new branch.

Revision ID: c5ownerinstr001
Revises: c4telegraminstr001
Create Date: 2026-12-06 18:00:00
"""

# destructive-ok: drop_constraint only widens seven CHECKs (re-created at once); no data touched

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c5ownerinstr001"
down_revision: str | None = "c4telegraminstr001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PROPOSAL_CHECKS_NEW = {
    "ck_trade_proposals_plan_root_kind": (
        "plan_root_kind IN ('analysis_proposal', 'canonical_plan_root', 'manual_demo_test', "
        "'owner_instruction')"
    ),
    "ck_trade_proposals_manual_origin": (
        "(plan_root_kind IN ('manual_demo_test', 'owner_instruction') AND strategy_id IS NULL "
        "AND signal_id IS NULL AND user_strategy_id IS NULL) OR "
        "(plan_root_kind NOT IN ('manual_demo_test', 'owner_instruction') "
        "AND strategy_id IS NOT NULL)"
    ),
}
_PROPOSAL_CHECKS_OLD = {
    "ck_trade_proposals_plan_root_kind": (
        "plan_root_kind IN ('analysis_proposal', 'canonical_plan_root', 'manual_demo_test')"
    ),
    "ck_trade_proposals_manual_origin": (
        "(plan_root_kind = 'manual_demo_test' AND strategy_id IS NULL "
        "AND signal_id IS NULL AND user_strategy_id IS NULL) OR "
        "(plan_root_kind <> 'manual_demo_test' AND strategy_id IS NOT NULL)"
    ),
}
_PLAN_CHECKS_NEW = {
    "ck_plan_schema_v1": (
        "schema_version IN ('CanonicalTradePlanContentV1', 'ManualDemoTradePlanV1', "
        "'OwnerInstructionTradePlanV1')"
    ),
    "ck_tpr_manual_origin": (
        "(plan_authority = 'manual_demo_test' AND schema_version = "
        "'ManualDemoTradePlanV1' AND strategy_version_id IS NULL AND "
        "setup_definition_id IS NULL AND candidate_id IS NULL AND execution_venue = "
        "'BLOFIN_DEMO' AND execution_policy_version = 'manual-blofin-demo/v1') OR "
        "(plan_authority = 'owner_instruction' AND schema_version = "
        "'OwnerInstructionTradePlanV1' AND strategy_version_id IS NULL AND "
        "setup_definition_id IS NULL AND candidate_id IS NULL AND execution_venue = "
        "'BLOFIN_DEMO' AND execution_policy_version = 'governed-blofin-demo/v1') OR "
        "(plan_authority NOT IN ('manual_demo_test', 'owner_instruction') AND schema_version = "
        "'CanonicalTradePlanContentV1' AND strategy_version_id IS NOT NULL AND "
        "setup_definition_id IS NOT NULL AND candidate_id IS NOT NULL)"
    ),
    "ck_tpr_plan_authority": (
        "plan_authority IN ('paper_validation', 'canonical', 'manual_demo_test', "
        "'owner_instruction')"
    ),
    "ck_tpr_canonical_candidate_bind": (
        "(plan_authority IN ('paper_validation', 'manual_demo_test', 'owner_instruction') AND "
        "canonical_candidate_id IS NULL) OR (plan_authority = 'canonical' AND "
        "canonical_candidate_id IS NOT NULL AND canonical_candidate_id = candidate_id)"
    ),
    "ck_tpr_compiled_setup_bind": (
        "(plan_authority IN ('paper_validation', 'manual_demo_test', 'owner_instruction') AND "
        "compiled_setup_definition_id IS NULL) OR (plan_authority = 'canonical' AND "
        "compiled_setup_definition_id IS NOT NULL AND compiled_setup_definition_id = "
        "setup_definition_id)"
    ),
}
_PLAN_CHECKS_OLD = {
    "ck_plan_schema_v1": (
        "schema_version IN ('CanonicalTradePlanContentV1', 'ManualDemoTradePlanV1')"
    ),
    "ck_tpr_manual_origin": (
        "(plan_authority = 'manual_demo_test' AND schema_version = "
        "'ManualDemoTradePlanV1' AND strategy_version_id IS NULL AND "
        "setup_definition_id IS NULL AND candidate_id IS NULL AND execution_venue = "
        "'BLOFIN_DEMO' AND execution_policy_version = 'manual-blofin-demo/v1') OR "
        "(plan_authority <> 'manual_demo_test' AND schema_version = "
        "'CanonicalTradePlanContentV1' AND strategy_version_id IS NOT NULL AND "
        "setup_definition_id IS NOT NULL AND candidate_id IS NOT NULL)"
    ),
    "ck_tpr_plan_authority": (
        "plan_authority IN ('paper_validation', 'canonical', 'manual_demo_test')"
    ),
    "ck_tpr_canonical_candidate_bind": (
        "(plan_authority IN ('paper_validation', 'manual_demo_test') AND "
        "canonical_candidate_id IS NULL) OR (plan_authority = 'canonical' AND "
        "canonical_candidate_id IS NOT NULL AND canonical_candidate_id = candidate_id)"
    ),
    "ck_tpr_compiled_setup_bind": (
        "(plan_authority IN ('paper_validation', 'manual_demo_test') AND "
        "compiled_setup_definition_id IS NULL) OR (plan_authority = 'canonical' AND "
        "compiled_setup_definition_id IS NOT NULL AND compiled_setup_definition_id = "
        "setup_definition_id)"
    ),
}


def _replace(table: str, checks: dict[str, str]) -> None:
    for name, expression in checks.items():
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, expression)


def upgrade() -> None:
    _replace("trade_proposals", _PROPOSAL_CHECKS_NEW)
    _replace("trade_plan_revisions", _PLAN_CHECKS_NEW)


def downgrade() -> None:
    bind = op.get_bind()
    owned = bind.execute(
        sa.text(
            "SELECT 1 FROM trade_plan_revisions WHERE plan_authority = 'owner_instruction' "
            "UNION ALL SELECT 1 FROM trade_proposals WHERE plan_root_kind = 'owner_instruction' "
            "LIMIT 1"
        )
    ).first()
    if owned is not None:
        raise RuntimeError(
            "Owner-instruction plans exist; use forward recovery, never delete evidence."
        )
    _replace("trade_plan_revisions", _PLAN_CHECKS_OLD)
    _replace("trade_proposals", _PROPOSAL_CHECKS_OLD)
