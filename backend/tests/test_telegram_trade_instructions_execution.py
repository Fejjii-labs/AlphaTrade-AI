"""Telegram "now" trades on the governed BloFin demo path (simulated venue, Postgres).

Owner instruction -> owner plan -> TELEGRAM approval -> unchanged claim -> one demo
POST -> governed reconcile -> Journal labelled "Telegram instruction".
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import func, select

from app.db.models import (
    ApprovalAuthorization,
    BotRiskSettings,
    ExecutionAccount,
    ExecutionCommand,
    JournalTrade,
)
from app.db.models import TradePlanRevision as PlanRow
from app.providers.exchange.blofin_client import BloFinClient
from app.providers.exchange.governed_blofin import GovernedBloFinDemoProvider
from app.schemas.execution_protocol import ExecutionCommandOutcome
from app.schemas.risk import KillSwitchMutationRequest
from app.services.audit_service import AuditService
from app.services.governed_blofin_demo import GovernedBloFinDemoLoop
from app.services.owner_instruction_plans import OWNER_INSTRUCTION_AUTHORITY
from app.services.risk.kill_switch import KillSwitchService
from app.signal_fusion.memory import FrozenClock
from app.telegram_trade_instructions.contracts import RiskSpec, TradeInstruction
from app.telegram_trade_instructions.executor import GovernedDemoInstructionExecutor
from app.telegram_trade_instructions.inbound import StageClock
from app.telegram_trade_instructions.levels import StructureLevels
from app.telegram_trade_instructions.parser import parse
from app.telegram_trade_instructions.validation import (
    ArmedPlan,
    InstructionLimits,
    MarketReference,
    validate,
)
from tests.support.phase5_market import EVALUATED_AT
from tests.support.postgres_persistence import phase7_plan_session_factory, requires_postgres
from tests.test_automated_paper_loop import _seed
from tests.test_governed_blofin_demo import Venue, demo_settings, seed_band_ledger_headroom
from tests.test_watcher_paper_runtime import ORG, USER

pytestmark = requires_postgres

PRICE = Decimal("60000")
LIMITS = InstructionLimits(
    max_distance_percent=Decimal("8"),
    max_stop_percent=Decimal("10"),
    max_expiry=timedelta(hours=72),
)


def _world(**settings_updates: object):
    factory = phase7_plan_session_factory()
    with factory() as session:
        _seed(session)
        account = session.scalar(select(ExecutionAccount))
        assert account is not None
        seed_band_ledger_headroom(session, account.id)
        session.add(
            BotRiskSettings(
                id=1,
                risk_per_trade_pct=Decimal("1"),
                daily_stop_pct=Decimal("5"),
                grade_risk_overrides={},
                grades_gate_entries=False,
                leverage=10,
                margin_mode="isolated",
            )
        )
        session.commit()
        account_id = account.id
    settings = demo_settings(
        str(account_id),
        risk_model_v2_enabled=True,
        telegram_trade_instructions_enabled=True,
        telegram_bot_token="123456:simulated-token-value",
        **settings_updates,
    )
    venue = Venue(PRICE, leverage="10", margin_mode="isolated")
    calls: list[str] = []

    def counted(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path}")
        return venue.handle(request)

    venue.calls = calls  # type: ignore[attr-defined]
    client = BloFinClient(
        base_url=settings.blofin_demo_rest_base_url,
        api_key="simulated-key",
        api_secret="simulated-secret",
        api_passphrase="simulated-pass",
        transport=httpx.MockTransport(counted),
        sleeper=lambda _: None,
        keep_alive=True,
    )
    provider = GovernedBloFinDemoProvider(client, clock=lambda: EVALUATED_AT)
    executor = GovernedDemoInstructionExecutor(
        settings=settings,
        session_factory=factory,
        provider_factory=lambda: provider,
        levels=StructureLevels(fetch=lambda *_: []),
        clock=lambda: EVALUATED_AT,
    )
    return factory, settings, venue, provider, executor


def _armed(text: str) -> ArmedPlan:
    instruction = parse(text)
    assert isinstance(instruction, TradeInstruction), instruction
    reference = MarketReference(price=PRICE, observed_at=EVALUATED_AT, source="test", is_live=True)
    plan = validate(instruction, reference=reference, now=EVALUATED_AT, limits=LIMITS)
    assert isinstance(plan, ArmedPlan), plan
    return plan


def test_now_trade_goes_through_claim_send_reconcile_and_journal() -> None:
    factory, settings, venue, provider, executor = _world()
    risk = executor.risk_budget(RiskSpec())
    assert risk == Decimal("100")  # 1% of the 10,000 demo equity
    stages = StageClock()
    instruction_id = uuid4()
    venue.calls.clear()  # type: ignore[attr-defined]
    result = executor.arm(
        _armed("long BTC now sl 59400"),
        instruction_id=instruction_id,
        risk_usd=risk,
        stages=stages,
    )
    assert result.state == "entered", result
    assert venue.post_count == 1
    # Latency route R5: one governed read set, reused by the send, then one POST.
    sent = venue.calls  # type: ignore[attr-defined]
    assert sent[-1] == "POST /api/v1/trade/order"
    assert sent.count("GET /api/v1/market/books") == 1, sent
    assert len(sent) <= 12, sent
    assert venue.order is not None and venue.order["side"] == "buy"
    # Stepped exits are off in these settings: one full target with attached TP/SL.
    assert Decimal(venue.order["slTriggerPrice"]) == Decimal("59400")
    assert result.plan is not None and result.plan.targets_source == "standard"
    assert {"snapshot", "planned", "claimed", "order_acknowledged"} <= set(stages.stages)
    with factory() as session:
        row = session.scalar(select(PlanRow))
        assert row is not None and row.plan_authority == OWNER_INSTRUCTION_AUTHORITY
        assert row.candidate_id is None and row.schema_version == "OwnerInstructionTradePlanV1"
        command = session.scalar(select(ExecutionCommand))
        assert command is not None and command.outcome is ExecutionCommandOutcome.ALLOW
        authorization = session.get(ApprovalAuthorization, command.authorization_id)
        assert authorization is not None and authorization.channel == "TELEGRAM"
        # The bot's governed reconcile picks the owner command up like a bot trade.
        from app.runtime.canonical import build_production_canonical_runtime
        from app.signal_fusion.memory import UtcClock

        runtime = build_production_canonical_runtime(factory, settings=settings, clock=UtcClock())
        loop = GovernedBloFinDemoLoop(
            runtime, settings, FrozenClock(EVALUATED_AT), provider=provider
        )
        reasons = (loop.reconcile_command(session, command_id=command.id),)
        trade = session.scalar(select(JournalTrade))
        assert trade is not None, reasons
        assert trade is not None
        assert trade.strategy_label == "Telegram instruction"
        assert trade.entry_price == PRICE + Decimal("0.1") or trade.entry_price == PRICE
        assert trade.execution_lifecycle_id == command.id
    # Same coin again: one position per coin, refused by the unchanged claim.
    again = executor.arm(
        _armed("long BTC now sl 59400"),
        instruction_id=uuid4(),
        risk_usd=risk,
        stages=StageClock(),
    )
    # BloFin shows the open order/protection: refused at the venue pre-check, never sent.
    assert (again.state, again.reason) == ("refused", "demo_preflight_refused")
    assert venue.post_count == 1


def test_kill_switch_blocks_before_any_order() -> None:
    factory, settings, venue, _provider, executor = _world()
    with factory() as session:
        KillSwitchService(session, AuditService(session), settings).activate(
            organization_id=ORG,
            actor_user_id=USER,
            payload=KillSwitchMutationRequest(confirm=True, reason="Simulated operator stop"),
        )
        session.commit()
    result = executor.arm(
        _armed("long BTC now sl 59400"),
        instruction_id=uuid4(),
        risk_usd=Decimal("100"),
        stages=StageClock(),
    )
    assert (result.state, result.reason) == ("refused", "safety_epoch_blocking")
    assert venue.post_count == 0
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(ExecutionCommand)) == 1


def test_non_demo_configuration_refuses_before_any_read() -> None:
    _factory, settings, venue, _provider, executor = _world()
    executor._settings = settings.model_copy(update={"exchange_mode": "paper_internal"})
    result = executor.arm(
        _armed("long BTC now sl 59400"),
        instruction_id=uuid4(),
        risk_usd=Decimal("100"),
        stages=StageClock(),
    )
    assert result.state == "refused"
    assert venue.post_count == 0 and venue.ticker_reads == 0


def test_low_reward_targets_are_refused_by_the_bot_rule() -> None:
    _factory, _settings, venue, _provider, executor = _world()
    result = executor.arm(
        _armed("long BTC now sl 59400 tp 60300"),
        instruction_id=uuid4(),
        risk_usd=Decimal("100"),
        stages=StageClock(),
    )
    assert (result.state, result.reason) == ("refused", "planned_reward_risk_below_minimum")
    assert venue.post_count == 0


@pytest.mark.parametrize("partial_exits", [True])
def test_structure_ladder_when_stepped_exits_are_on(partial_exits: bool) -> None:
    levels = StructureLevels(fetch=lambda *_: [])
    _factory, _settings, _venue, _provider, executor = _world(
        governed_demo_partial_exits_enabled=partial_exits,
        governed_demo_ladder_backup_stop=True,
    )
    executor._levels = levels
    final = executor._final_targets(_armed("long BTC now sl 59400"), entry=PRICE)
    # No chart level found: the bot's standard ladder (TP1 1R 15%, TP2 2R 70%, runner 15%).
    assert final.targets_source == "standard"
    assert [t.fraction for t in final.targets] == [Decimal("0.15"), Decimal("0.7")]
    assert final.runner_fraction == Decimal("0.15")
