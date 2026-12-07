"""Build and store an owner-instruction BloFin demo plan (D1, approved 6 Dec 2026).

Sizing follows the bot's demo risk v2 plans: the risk budget is the dollar
risk the inbound handler resolved (the configured risk per trade, or less),
contracts are sized on the executable demo book at the worst price of the
widened entry zone, and every refusal the bot's planner applies (fees eat more
than a fifth of the stop distance, margin above available, liquidation inside
the stop, size below the venue minimum, reward/risk below 1:1) refuses here
too. The claim re-checks the risk caps under lock and its BLOCK is final.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from uuid import UUID, uuid4, uuid5

from sqlalchemy.orm import Session

from app.db.models import TradePlanRevision as PlanRow
from app.db.models import TradeProposal
from app.providers.exchange.governed_blofin import (
    CONFIGURED_DEMO_MARGIN_ASSUMPTION,
    DemoVenueSnapshot,
)
from app.schemas.common import ProposalStatus, RiskSeverity, TradeDirection
from app.schemas.trade_plan import AuthorizationChannel, EntrySide, TradePlanRevisionSemantic
from app.services.canonical_serialization import canonical_sha256
from app.services.governed_blofin_demo import (
    _DEMO_FEE_ALLOWANCE_RATE,
    _DEMO_SLIPPAGE_ALLOWANCE_RATE,
    DEMO_ENTRY_ZONE_ALLOWANCE_BPS,
    DEMO_POLICY,
    _widened_zone,
)
from app.services.owner_instruction_plans import (
    OWNER_INSTRUCTION_AUTHORITY,
    OWNER_INSTRUCTION_LABEL,
    OWNER_INSTRUCTION_ROOT_KIND,
    OWNER_INSTRUCTION_SCHEMA,
)
from app.services.planned_reward_risk import PlannedRewardRiskError, planned_reward_risk

# Entry allowance for a BloFin trigger (Option 2), in basis points of the level: the
# risk is sized as if the market order fills this far past the level (bot market
# entries: DEMO_ENTRY_ZONE_ALLOWANCE_BPS, 10). docs/blofin_trigger_orders.md.
TRIGGER_ENTRY_ALLOWANCE_BPS = Decimal("30")
_NAMESPACE = UUID("4a3c1f0e-9b8d-4e2a-8f6b-1d2c3e4f5a6b")


@dataclass(frozen=True, slots=True)
class OwnerPlanRequest:
    instruction_id: UUID
    organization_id: UUID
    user_id: UUID
    account_id: UUID
    side: EntrySide
    stop: Decimal
    targets: tuple[tuple[Decimal, Decimal], ...]  # (price, fraction)
    runner_fraction: Decimal
    runner_lookback_bars: int
    risk_usd: Decimal
    leverage: Decimal
    margin_mode: str  # "isolated" | "cross"
    now: datetime
    valid_for: timedelta
    # Option 2: (level, "rises_to" | "falls_to") when the plan rests on BloFin as a
    # trigger order. Sized as a market entry at the level, valid until the expiry.
    trigger: tuple[Decimal, str] | None = None


def snapshot_at_level(snapshot: DemoVenueSnapshot, level: Decimal) -> DemoVenueSnapshot:
    """The governed snapshot with its book moved to the trigger level.

    The executable depth is today's book shape, shifted so its best price is the
    level: the fill BloFin's market order would get if the book looks the same then.
    Equity, margin, leverage and contract terms are the fresh reads, unchanged.
    """

    delta = level - snapshot.price
    book = replace(
        snapshot.book,
        bids=tuple((price + delta, size) for price, size in snapshot.book.bids),
        asks=tuple((price + delta, size) for price, size in snapshot.book.asks),
    )
    return replace(snapshot, price=level, book=book)


def _tick(value: Decimal, tick: Decimal, *, toward_entry_long: bool) -> Decimal:
    rounding = ROUND_FLOOR if toward_entry_long else ROUND_CEILING
    return (value / tick).to_integral_value(rounding=rounding) * tick


def build_owner_plan(
    request: OwnerPlanRequest, snapshot: DemoVenueSnapshot
) -> TradePlanRevisionSemantic | str:
    """The exact demo plan, or the refusal code the bot's planner would use."""

    from app.services.demo_leverage_config import demo_liquidation_refusal
    from app.services.demo_risk_v2 import demo_stop_sized_contracts, valid_demo_equity
    from app.services.risk_policy.plan_sizing import (
        PAPER_DEMO_TAKER_FEE_RATE,
        reserved_maximum_loss,
    )

    if not valid_demo_equity(snapshot.venue_equity):
        return "demo_equity_unverified"
    if snapshot.book.side is not request.side:
        return "demo_quote_side_mismatch"
    if not 0 <= (request.now - snapshot.observed_at).total_seconds() < 10:
        return "demo_quote_stale"
    is_long = request.side is EntrySide.BUY
    tick = snapshot.tick
    if request.trigger is not None:
        level = (request.trigger[0] / tick).to_integral_value() * tick
        if level <= 0:
            return "demo_price_invalidates_setup"
        snapshot = snapshot_at_level(snapshot, level)
    stop = _tick(request.stop, tick, toward_entry_long=is_long)
    entry = snapshot.price
    if (is_long and not stop < entry) or (not is_long and not stop > entry):
        return "demo_price_invalidates_setup"
    # A trigger's market order fills after the touch, in whatever market that is:
    # it is sized and zoned with a wider allowance than a market entry read just now.
    allowance_bps = (
        DEMO_ENTRY_ZONE_ALLOWANCE_BPS if request.trigger is None else TRIGGER_ENTRY_ALLOWANCE_BPS
    )
    allowance = allowance_bps / Decimal("10000")
    raw = demo_stop_sized_contracts(snapshot, stop=stop, risk=request.risk_usd, allowance=allowance)
    quantity = (raw / snapshot.lot).to_integral_value(rounding=ROUND_FLOOR) * snapshot.lot
    if quantity < snapshot.minimum or quantity * snapshot.multiplier * entry < Decimal("5"):
        return "demo_size_below_minimum"
    try:
        worst = snapshot.book.worst_price(
            quantity, lot=snapshot.lot, minimum=snapshot.minimum, maximum=snapshot.maximum
        )
    except ValueError:
        return "demo_quote_depth_insufficient"
    lower, upper = _widened_zone(min(entry, worst), max(entry, worst), tick, rate_bps=allowance_bps)
    base = quantity * snapshot.multiplier
    adverse = upper if is_long else lower
    nearest = lower if is_long else upper
    if (upper + stop) * PAPER_DEMO_TAKER_FEE_RATE > abs(nearest - stop) / 5:
        return "demo_fees_exceed_risk_limit"
    if base * (upper / request.leverage + upper * PAPER_DEMO_TAKER_FEE_RATE) > snapshot.available:
        return "demo_margin_exceeds_available"
    if base * abs(adverse - stop) > request.risk_usd:
        return "demo_depth_exceeds_risk_limit"
    liquidation = demo_liquidation_refusal(
        entry=adverse,
        stop=stop,
        direction="long" if is_long else "short",
        leverage=request.leverage,
        notional=base * adverse,
        maintenance_tiers=snapshot.maintenance_tiers,
    )
    if liquidation is not None:
        return liquidation
    targets = [
        (_tick(price, tick, toward_entry_long=is_long), fraction)
        for price, fraction in request.targets
    ]
    maximum_loss = reserved_maximum_loss(
        size=base, adverse_entry=adverse, stop=stop, worse_price=upper, profile_costs=False
    )
    semantic = _semantic(
        request,
        snapshot,
        quantity=quantity,
        raw=raw,
        zone=(lower, upper),
        stop=stop,
        targets=targets,
        risk_budget=base * abs(adverse - stop),
        maximum_loss=maximum_loss,
        fee_allowance=base * upper * _DEMO_FEE_ALLOWANCE_RATE,
        slippage_allowance=base * upper * _DEMO_SLIPPAGE_ALLOWANCE_RATE,
    )
    try:
        planned_reward_risk(semantic)
    except PlannedRewardRiskError as exc:
        return exc.reason
    return semantic


def _semantic(
    request: OwnerPlanRequest,
    snapshot: DemoVenueSnapshot,
    *,
    quantity: Decimal,
    raw: Decimal,
    zone: tuple[Decimal, Decimal],
    stop: Decimal,
    targets: list[tuple[Decimal, Decimal]],
    risk_budget: Decimal,
    maximum_loss: Decimal,
    fee_allowance: Decimal,
    slippage_allowance: Decimal,
) -> TradePlanRevisionSemantic:
    from app.providers.exchange.governed_blofin_trigger import trigger_input
    from app.services.partial_exits.runner import RUNNER_RULE_ID, RUNNER_RULE_VERSION

    def amount(value: Decimal | str) -> dict[str, Decimal | str]:
        return {"value": value, "unit": "USDT"}

    derivation = {"formula_id": "owner-telegram-instruction", "formula_version": "1"}
    runner: dict[str, object] = {
        "enabled": False,
        "remaining_quantity_fraction": "0",
        "rule_id": "owner-instruction-no-runner",
        "rule_version": "1",
        "expression": "targets close the whole position",
    }
    if request.runner_fraction > 0:
        runner = {
            "enabled": True,
            "activation_target_order": len(targets),
            "remaining_quantity_fraction": request.runner_fraction,
            "rule_id": RUNNER_RULE_ID,
            "rule_version": RUNNER_RULE_VERSION,
            "expression": f"lookback_bars={request.runner_lookback_bars}",
        }
    base_currency = snapshot.instrument.split("-", 1)[0]
    triggers = (
        []
        if request.trigger is None
        # The level (tick-rounded): the plan rests on BloFin as a trigger order.
        else [trigger_input(snapshot.price, request.trigger[1])]
    )
    return TradePlanRevisionSemantic.model_validate(
        {
            "schema_version": OWNER_INSTRUCTION_SCHEMA,
            "plan_id": uuid4(),
            "revision_id": uuid4(),
            "organization_id": request.organization_id,
            "user_id": request.user_id,
            "account_id": request.account_id,
            "exchange_account_id": None,
            # No strategy or Candidate (services/owner_instruction_plans.py).
            "strategy_version_id": None,
            "setup_definition_id": None,
            "candidate_id": None,
            "permission_attestation_id": uuid5(
                _NAMESPACE, f"demo-permission:{request.account_id}:{snapshot.observed_at}"
            ),
            "permission_attestation_version": "verified-demo-read-trade/v1",
            "evidence_ids": [uuid5(_NAMESPACE, f"instruction:{request.instruction_id}")],
            "evidence_venue": "BLOFIN_DEMO",
            "evidence_market": "PERPETUAL",
            "evidence_instrument": snapshot.instrument,
            "evidence_observed_at": snapshot.observed_at,
            "evidence_freshness_seconds": 10,
            "evidence_is_live": True,
            "evidence_fallback_used": False,
            "evidence_sequence_complete": True,
            "evidence_final": True,
            "execution_venue": "BLOFIN_DEMO",
            "execution_market": "PERPETUAL",
            "execution_instrument": snapshot.instrument,
            "timeframe": "owner",
            "instrument_mapping_version": "blofin-linear-usdt/v1",
            "side": request.side,
            "quantity": {"value": quantity, "unit": "CONTRACTS"},
            "quantity_unit": "CONTRACTS",
            "order_type": "MARKET",
            "time_in_force": "IOC",
            "limit_price": None,
            "market_marker": True,
            "entry_zone": {"lower": zone[0], "upper": zone[1], "price_unit": "USDT"},
            "entry_zone_derivation": derivation,
            "slippage_policy": {
                "policy_id": "blofin-demo-conservative",
                "policy_version": "1",
                "maximum_bps": "10",
            },
            "margin_mode": request.margin_mode.upper(),
            "position_mode": "NET",
            "instrument_rules": {
                "contract_multiplier": snapshot.multiplier,
                "contract_type": "LINEAR",
                "base_currency": base_currency,
                "quote_currency": "USDT",
                "settlement_currency": "USDT",
                "tick_size": snapshot.tick,
                "lot_size": snapshot.lot,
                "minimum_quantity": snapshot.minimum,
                "minimum_notional": "5",
                "rules_version": "blofin-observed-linear/v1",
            },
            "basis_policy": {
                "policy_id": "owner-instruction-same-venue-quote",
                "policy_version": "1",
                "evidence_price": amount(snapshot.price),
                "execution_price": amount(snapshot.price),
                "formula": "same venue demo quote; the owner's instruction is the evidence",
                "timestamp": snapshot.observed_at,
                "tolerance_bps": "20",
                "freshness_seconds": 10,
            },
            "risk_and_exits": {
                "risk_budget": amount(risk_budget),
                "maximum_loss": amount(maximum_loss),
                "fee_allowance": amount(fee_allowance),
                "slippage_allowance": amount(slippage_allowance),
                "funding_allowance": amount("0"),
                "stop": amount(stop),
                "targets": [
                    {
                        "order": index,
                        "price": amount(price),
                        "quantity_fraction": fraction,
                        "derivation": derivation,
                    }
                    for index, (price, fraction) in enumerate(targets, start=1)
                ],
                "runner": runner,
                "leverage": format(request.leverage, "f"),
                "margin_assumption_id": CONFIGURED_DEMO_MARGIN_ASSUMPTION,
                "margin_assumption_version": "2",
            },
            "valid_from": request.now,
            "valid_until": request.now + request.valid_for,
            "calculation_inputs": [
                {
                    "name": "rounded_contract_quantity",
                    "input_value": raw,
                    "result_value": quantity,
                    "unit": "CONTRACTS",
                    "formula_id": "floor-to-venue-lot",
                    "formula_version": "1",
                    "precision": 12,
                    "rounding_mode": "ROUND_FLOOR",
                    "conservative_remainder": raw - quantity,
                },
                *triggers,
            ],
            "execution_policy_version": DEMO_POLICY,
        }
    )


def insert_owner_plan(session: Session, semantic: TradePlanRevisionSemantic) -> PlanRow:
    """The plan root and the immutable revision, flushed (caller commits)."""

    is_long = semantic.side is EntrySide.BUY
    root = TradeProposal(
        id=semantic.plan_id,
        organization_id=semantic.organization_id,
        user_id=semantic.user_id,
        strategy_id=None,
        symbol=semantic.execution_instrument,
        timeframe="owner",
        plan_root_kind=OWNER_INSTRUCTION_ROOT_KIND,
        direction=TradeDirection.LONG if is_long else TradeDirection.SHORT,
        entry_price=semantic.basis_policy.execution_price.value,
        entry_low=semantic.entry_zone.lower,
        entry_high=semantic.entry_zone.upper,
        position_size=semantic.quantity.value * semantic.instrument_rules.contract_multiplier,
        leverage=semantic.risk_and_exits.leverage,
        stop_loss=semantic.risk_and_exits.stop.value,
        take_profits=[str(t.price.value) for t in semantic.risk_and_exits.targets],
        invalidation="Owner stop from the Telegram instruction",
        confidence=0,
        risk_level=RiskSeverity.LOW,
        rationale=OWNER_INSTRUCTION_LABEL,
        status=ProposalStatus.DRAFT,
        approval_required=True,
    )
    session.add(root)
    session.flush()
    row = PlanRow(
        id=semantic.revision_id,
        plan_id=semantic.plan_id,
        organization_id=semantic.organization_id,
        user_id=semantic.user_id,
        account_id=semantic.account_id,
        exchange_account_id=None,
        schema_version=semantic.schema_version,
        operation=semantic.operation,
        strategy_version_id=semantic.strategy_version_id,
        setup_definition_id=semantic.setup_definition_id,
        candidate_id=semantic.candidate_id,
        canonical_candidate_id=None,
        compiled_setup_definition_id=None,
        plan_authority=OWNER_INSTRUCTION_AUTHORITY,
        expected_account_mode=semantic.expected_account_mode,
        permission_attestation_id=semantic.permission_attestation_id,
        permission_attestation_version=semantic.permission_attestation_version,
        execution_venue=semantic.execution_venue,
        execution_instrument=semantic.execution_instrument,
        execution_policy_version=semantic.execution_policy_version,
        valid_from=semantic.valid_from,
        valid_until=semantic.valid_until,
        semantic_payload=semantic.model_dump(mode="json"),
        correlation_id=uuid4(),
        content_hash=canonical_sha256(semantic),
        presentation_metadata={
            "display_title": OWNER_INSTRUCTION_LABEL,
            "channel": AuthorizationChannel.TELEGRAM.value,
        },
    )
    session.add(row)
    session.flush()
    root.latest_plan_revision_id = row.id
    return row
