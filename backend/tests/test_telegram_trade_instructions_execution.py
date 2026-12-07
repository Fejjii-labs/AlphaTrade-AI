"""Telegram "now" trades on the governed BloFin demo path (simulated venue, Postgres).

Owner instruction -> owner plan -> TELEGRAM approval -> unchanged claim -> one demo
POST -> governed reconcile -> Journal labelled "Telegram instruction".
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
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


def _world(*, venue: Venue | None = None, **settings_updates: object):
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
    venue = venue or Venue(PRICE, leverage="10", margin_mode="isolated")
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


# --------------------------------------------------------------- second review (#648)


def _loop(factory, settings, provider, *, at=EVALUATED_AT) -> GovernedBloFinDemoLoop:
    from app.runtime.canonical import build_production_canonical_runtime
    from app.signal_fusion.memory import UtcClock

    runtime = build_production_canonical_runtime(factory, settings=settings, clock=UtcClock())
    return GovernedBloFinDemoLoop(runtime, settings, FrozenClock(at), provider=provider)


class _Watcher:
    def __init__(self) -> None:
        self.watched: dict[object, object] = {}

    def watch(self, instruction_id: object, instrument: str, watched: object) -> None:
        self.watched[instruction_id] = watched

    def forget(self, instruction_id: object) -> None:
        self.watched.pop(instruction_id, None)


def test_daily_loss_lock_refuses_before_any_order() -> None:
    from app.db.models import AccountRiskAccountingState

    factory, _settings, venue, _provider, executor = _world()
    with factory() as session:
        accounting = session.scalar(select(AccountRiskAccountingState))
        assert accounting is not None
        # 5% daily stop of the 10,000 demo equity is 500; 450 is already lost today.
        accounting.actual_daily_loss = Decimal("450")
        session.commit()
    result = executor.arm(
        _armed("long BTC now sl 59400"),
        instruction_id=uuid4(),
        risk_usd=Decimal("100"),
        stages=StageClock(),
    )
    assert (result.state, result.reason) == ("refused", "insufficient_daily_loss_allocation")
    assert result.message == "Not sent: the daily loss limit is reached."
    assert venue.post_count == 0


def test_a_stale_dollar_risk_at_trigger_is_blocked_not_resized() -> None:
    """Armed at 1% (100 USD); the owner lowers risk to 0.25% before it triggers."""

    from app.telegram_trade_instructions.conditions import Decision

    factory, _settings, venue, _provider, executor = _world()
    watcher = _Watcher()
    events: list[tuple[object, str | None]] = []
    executor.attach_monitor(watcher)
    executor.attach_events(lambda i, r, reason: events.append((i, r.reason)))
    executor.attach_trigger(lambda _identity: True)
    risk = executor.risk_budget(RiskSpec())
    assert risk == Decimal("100")
    identity = uuid4()
    armed = executor.arm(
        _armed("long BTC @59900 sl 59400"),
        instruction_id=identity,
        risk_usd=risk,
        stages=StageClock(),
    )
    assert armed.state == "armed" and identity in watcher.watched
    with factory() as session:
        config = session.get(BotRiskSettings, 1)
        assert config is not None
        config.risk_per_trade_pct = Decimal("0.25")
        session.commit()
    executor.on_condition_met(identity, Decision(True, "conditions_met"))
    assert events == [(identity, "demo_depth_exceeds_risk_limit")]
    assert venue.post_count == 0
    with factory() as session:
        from app.services.mappers.trade_plan_mapper import trade_plan_revision_to_schema

        row = session.scalar(select(PlanRow))
        assert row is not None
        # The plan carries the armed dollar risk; the claim refused it, nothing shrank it.
        # (lot-rounded ~99.7 USD, four times the new 25 USD cap).
        assert trade_plan_revision_to_schema(row).risk_and_exits.risk_budget.value > 99


def test_restart_mid_send_reconciles_by_client_id_and_never_resends() -> None:
    """The POST's response is lost (timeout), the process restarts and the trigger
    fires again: the same command is reused, nothing is re-sent, and the governed
    reconcile finds the order by its client id."""

    venue = Venue(PRICE, behavior="restart", leverage="10", margin_mode="isolated")
    factory, settings, venue, provider, executor = _world(venue=venue)
    identity = uuid4()
    plan = _armed("long BTC now sl 59400")
    first = executor.enter_now(
        plan, instruction_id=identity, risk_usd=Decimal("100"), stages=StageClock()
    )
    assert first.state == "failed" and first.reason == "send_not_confirmed", first
    assert venue.post_count == 1
    # A new process (empty memory) re-enters the same instruction.
    restarted = GovernedDemoInstructionExecutor(
        settings=settings,
        session_factory=factory,
        provider_factory=lambda: provider,
        levels=StructureLevels(fetch=lambda *_: []),
        clock=lambda: EVALUATED_AT,
    )
    again = restarted.enter_now(
        plan, instruction_id=identity, risk_usd=Decimal("100"), stages=StageClock()
    )
    assert again.state != "entered"
    assert venue.post_count == 1
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(ExecutionCommand)) == 1
        loop = _loop(factory, settings, provider)
        loop.reconcile_pending(session)
        loop.reconcile_pending(session)
        trade = session.scalar(select(JournalTrade))
        assert trade is not None and trade.strategy_label == "Telegram instruction"
    assert venue.post_count == 1


def test_owner_plan_exit_closes_the_journal_like_a_bot_trade() -> None:
    from app.db.models import AccountRiskAccountingState, GovernedDemoLifecycleResolution
    from app.schemas.common import JournalTradeStatus
    from tests.test_governed_demo_lifecycle import ClosingVenue

    venue = ClosingVenue(PRICE, leverage="10", margin_mode="isolated")
    factory, settings, venue, provider, executor = _world(venue=venue)
    result = executor.arm(
        _armed("long BTC now sl 59400"),
        instruction_id=uuid4(),
        risk_usd=Decimal("100"),
        stages=StageClock(),
    )
    assert result.state == "entered", result
    with factory() as session:
        command = session.scalar(select(ExecutionCommand))
        assert command is not None
        loop = _loop(factory, settings, provider)
        loop.reconcile_command(session, command_id=command.id)
        trade = session.scalar(select(JournalTrade))
        assert trade is not None and trade.status is JournalTradeStatus.OPEN
        venue.exited = True  # TP, stop or a manual close on BloFin (fill 1 s after entry)
        provider._clock = lambda: EVALUATED_AT + timedelta(seconds=2)
        later = _loop(factory, settings, provider, at=EVALUATED_AT + timedelta(seconds=2))
        assert later.reconcile_command(session, command_id=command.id) == "demo_closed_reconciled"
        session.refresh(trade)
        assert trade.status is JournalTradeStatus.CLOSED
        assert trade.strategy_label == "Telegram instruction"
        assert session.scalar(select(GovernedDemoLifecycleResolution)) is not None
        accounting = session.scalar(select(AccountRiskAccountingState))
        assert accounting is not None
        assert accounting.reserved_notional == 0 and accounting.reserved_daily_loss == 0
    assert venue.post_count == 1


def test_recover_trigger_reads_the_claim_and_the_send() -> None:
    """Final review D4: a row left triggered is resolved from the claim and its send."""

    factory, settings, venue, _provider, executor = _world()
    assert executor.recover_trigger(uuid4()) == ("unsent", None)  # no claim was made
    sent = uuid4()
    result = executor.enter_now(
        _armed("long BTC now sl 59400"),
        instruction_id=sent,
        risk_usd=Decimal("100"),
        stages=StageClock(),
    )
    assert result.state == "entered"
    assert executor.recover_trigger(sent) == ("entered", result.execution_command_id)
    # A claim the kill switch blocked never sent anything.
    factory, settings, venue, _provider, executor = _world()
    with factory() as session:
        KillSwitchService(session, AuditService(session), settings).activate(
            organization_id=ORG,
            actor_user_id=USER,
            payload=KillSwitchMutationRequest(confirm=True, reason="Simulated operator stop"),
        )
        session.commit()
    blocked = uuid4()
    refused = executor.enter_now(
        _armed("long BTC now sl 59400"),
        instruction_id=blocked,
        risk_usd=Decimal("100"),
        stages=StageClock(),
    )
    assert refused.reason == "safety_epoch_blocking"
    assert executor.recover_trigger(blocked) == ("unsent", None)
    assert venue.post_count == 0


def test_recover_trigger_waits_while_an_ambiguous_send_is_reconciled() -> None:
    venue = Venue(PRICE, behavior="restart", leverage="10", margin_mode="isolated")
    _factory, _settings, venue, _provider, executor = _world(venue=venue)
    identity = uuid4()
    executor.enter_now(
        _armed("long BTC now sl 59400"),
        instruction_id=identity,
        risk_usd=Decimal("100"),
        stages=StageClock(),
    )
    outcome, command = executor.recover_trigger(identity)
    assert outcome in {"pending", "entered"} and command is not None
    assert venue.post_count == 1


def test_a_slow_entry_cannot_claim_or_send_after_its_deadline() -> None:
    """Final re-review M1: entries abort well before the 120 s recovery."""

    from app.db.models import VenueSubmitEffect
    from app.schemas.execution_protocol import VenueSubmitEffectState
    from app.telegram_trade_instructions.executor import ENTRY_DEADLINE_SECONDS

    factory, _settings, venue, _provider, executor = _world()
    late = EVALUATED_AT - timedelta(seconds=1)
    before_claim = uuid4()
    result = executor.enter_now(
        _armed("long BTC now sl 59400"),
        instruction_id=before_claim,
        risk_usd=Decimal("100"),
        stages=StageClock(),
        deadline=late,
    )
    assert (result.state, result.reason) == ("refused", "entry_deadline")
    assert executor.recover_trigger(before_claim) == ("unsent", None)
    # The claim itself is slow (lock waits): it ends past the deadline, so the new
    # command is fenced before any lease, authorization or POST.
    original = executor._claim
    times = {"now": EVALUATED_AT}
    executor._clock = lambda: times["now"]

    def slow_claim(*args: Any, **kwargs: Any) -> Any:
        claimed = original(*args, **kwargs)
        times["now"] = EVALUATED_AT + timedelta(seconds=ENTRY_DEADLINE_SECONDS + 5)
        return claimed

    executor._claim = slow_claim
    slow = uuid4()
    result = executor.enter_now(
        _armed("long BTC now sl 59400"),
        instruction_id=slow,
        risk_usd=Decimal("100"),
        stages=StageClock(),
        deadline=EVALUATED_AT + timedelta(seconds=ENTRY_DEADLINE_SECONDS),
    )
    assert (result.state, result.reason) == ("refused", "entry_deadline")
    with factory() as session:
        effect = session.scalar(select(VenueSubmitEffect))
        assert effect is not None and effect.state is VenueSubmitEffectState.PROVEN_UNSENT
    assert executor.recover_trigger(slow) == ("unsent", None)
    assert venue.post_count == 0


def test_recovery_fences_before_saying_unsent_so_the_entry_cannot_post() -> None:
    """The race: recovery runs while the entry sits between its claim and dispatch."""

    _factory, _settings, venue, _provider, executor = _world()
    identity = uuid4()
    original = executor._dispatch
    seen: list[tuple[str, object]] = []

    def dispatch_after_recovery(*args: Any, **kwargs: Any) -> Any:
        seen.append(executor.recover_trigger(identity))  # another replica's sweep
        return original(*args, **kwargs)

    executor._dispatch = dispatch_after_recovery
    result = executor.enter_now(
        _armed("long BTC now sl 59400"),
        instruction_id=identity,
        risk_usd=Decimal("100"),
        stages=StageClock(),
    )
    assert seen == [("unsent", None)]  # fenced first, then reported
    assert result.state != "entered"
    assert venue.post_count == 0


def test_an_ambiguous_send_is_resolved_by_client_id_after_the_absence_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.providers.exchange import demo_reconciliation

    for trace, expected in (
        (None, "unsent"),
        ("order_detail", "entered"),
        ("pending_orders_unreadable", "pending"),  # a full page proves nothing
    ):
        venue = Venue(PRICE, behavior="restart", leverage="10", margin_mode="isolated")
        _factory, _settings, venue, _provider, executor = _world(venue=venue)
        identity = uuid4()
        executor.enter_now(
            _armed("long BTC now sl 59400"),
            instruction_id=identity,
            risk_usd=Decimal("100"),
            stages=StageClock(),
        )
        assert executor.recover_trigger(identity)[0] == "pending"  # inside the window
        monkeypatch.setattr(
            demo_reconciliation, "venue_order_trace", lambda client, _t=trace, **_: _t
        )
        executor._clock = lambda: EVALUATED_AT + timedelta(minutes=10)
        outcome, _command = executor.recover_trigger(identity)
        assert outcome == expected
        assert venue.post_count == 1  # never re-sent


class _LinkVenue(Venue):
    """The simulated venue, answering for LINK-USDT (a coin never traded: leverage 5)."""

    def handle(self, request: httpx.Request) -> httpx.Response:
        response = super().handle(request)
        text = (
            response.text.replace("BTC-USDT", "LINK-USDT")
            .replace('"baseCurrency":"BTC"', '"baseCurrency":"LINK"')
            .replace('"baseCurrency": "BTC"', '"baseCurrency": "LINK"')
        )
        return httpx.Response(response.status_code, content=text.encode())


def _link_plan(text: str) -> ArmedPlan:
    instruction = parse(text, frozenset({"LINK"}))
    assert isinstance(instruction, TradeInstruction), instruction
    reference = MarketReference(price=PRICE, observed_at=EVALUATED_AT, source="test", is_live=True)
    plan = validate(instruction, reference=reference, now=EVALUATED_AT, limits=LIMITS)
    assert isinstance(plan, ArmedPlan), plan
    return plan


def test_never_traded_coin_gets_the_configured_leverage_then_enters() -> None:
    venue = _LinkVenue(PRICE, leverage="5", margin_mode="isolated")
    factory, _settings, venue, _provider, executor = _world(venue=venue)
    result = executor.arm(
        _link_plan("long LINK now sl 59400"),
        instruction_id=uuid4(),
        risk_usd=Decimal("100"),
        stages=StageClock(),
    )
    assert result.state == "entered", (result, venue.account_writes)
    writes = [(path, body) for path, body in venue.account_writes]
    assert [p for p, _ in writes] == ["/api/v1/account/set-leverage"]
    assert writes[0][1]["instId"] == "LINK-USDT" and writes[0][1]["leverage"] == "10"
    assert venue.leverage == "10" and venue.post_count == 1
    assert venue.order is not None and venue.order["instId"] == "LINK-USDT"
    from app.db.models import AuditLog

    with factory() as session:
        audited = session.scalars(select(AuditLog)).all()
        assert any(e.resource_type == "blofin_demo_leverage" for e in audited)


def test_matching_leverage_is_never_rewritten() -> None:
    _f, _s, venue, _p, executor = _world()
    result = executor.arm(
        _armed("long BTC now sl 59400"),
        instruction_id=uuid4(),
        risk_usd=Decimal("100"),
        stages=StageClock(),
    )
    assert result.state == "entered" and venue.account_writes == []


def test_leverage_write_off_refuses_with_a_clear_message_and_sends_nothing() -> None:
    venue = _LinkVenue(PRICE, leverage="5", margin_mode="isolated")
    _f, _s, venue, _p, executor = _world(
        venue=venue, governed_demo_auto_leverage_write_enabled=False
    )
    result = executor.arm(
        _link_plan("long LINK now sl 59400"),
        instruction_id=uuid4(),
        risk_usd=Decimal("100"),
        stages=StageClock(),
    )
    assert result.state == "refused" and result.reason == "leverage_not_set"
    assert "Set LINK to 10x isolated" in result.message
    assert venue.account_writes == [] and venue.post_count == 0


def test_kill_switch_stops_the_leverage_write() -> None:
    venue = _LinkVenue(PRICE, leverage="5", margin_mode="isolated")
    factory, settings, venue, _p, executor = _world(venue=venue)
    with factory() as session:
        KillSwitchService(session, AuditService(session), settings).activate(
            organization_id=ORG,
            actor_user_id=USER,
            payload=KillSwitchMutationRequest(confirm=True, reason="Simulated operator stop"),
        )
        session.commit()
    result = executor.arm(
        _link_plan("long LINK now sl 59400"),
        instruction_id=uuid4(),
        risk_usd=Decimal("100"),
        stages=StageClock(),
    )
    assert result.state == "refused"
    assert venue.account_writes == [] and venue.post_count == 0


class _NotFlatProvider:
    """A provider whose leverage write is refused because the account is not flat."""

    def apply_configured_leverage(self, **_kw: object) -> dict[str, str]:
        raise ValueError("Demo position already open or unreadable; new entry refused.")


@pytest.mark.parametrize(
    ("open_coins", "expected"),
    [
        (["SOL"], "you have an open SOL position on BloFin"),
        (["ETH", "SOL"], "you have an open ETH and SOL position on BloFin"),
        ([], "you have an open position on another market on BloFin"),
    ],
)
def test_not_flat_leverage_refusal_names_the_coin_that_has_the_position(
    monkeypatch: pytest.MonkeyPatch, open_coins: list[str], expected: str
) -> None:
    _f, _s, _venue, _p, executor = _world(venue=_LinkVenue(PRICE, leverage="5"))
    monkeypatch.setattr(executor, "_provider", _NotFlatProvider())
    monkeypatch.setattr(executor, "_open_trade_coins", lambda _org: open_coins)
    words = executor._apply_leverage("LINK", Decimal("10"), "isolated")
    assert words is not None and expected in words
    # The coin being armed is only named as the one to set, never as the open position.
    assert "Set LINK" not in words and "set LINK to 10x isolated on BloFin yourself" in words
    if "LINK" not in open_coins:
        assert "open LINK" not in words
