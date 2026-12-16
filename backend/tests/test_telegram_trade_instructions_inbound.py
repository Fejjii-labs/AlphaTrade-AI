"""Inbound handling of Telegram trade instructions with fake store, executor and Telegram."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, cast
from uuid import UUID, uuid4

import pytest

from app.core.config import Settings
from app.db.telegram_trade_instructions import OPEN_STATES
from app.telegram_trade_instructions.composition import (
    build_trade_instruction_inbound,
    execution_refusal,
)
from app.telegram_trade_instructions.contracts import RiskSpec
from app.telegram_trade_instructions.inbound import (
    ArmResult,
    InstructionRecipient,
    StageClock,
    TradeInstructionInbound,
)
from app.telegram_trade_instructions.messages import InstructionView, cancel_callback_data
from app.telegram_trade_instructions.store import ArmedRow, InstructionStore
from app.telegram_trade_instructions.validation import (
    ArmedPlan,
    MarketReference,
    Refusal,
    risk_budget_usd,
)

D = Decimal
NOW = datetime(2026, 12, 6, 14, 30, tzinfo=UTC)
ORG = uuid4()
USER = uuid4()
RECIPIENT = InstructionRecipient(organization_id=ORG, user_id=USER, bot_id="bot", chat_id="42")


@dataclass
class _Row:
    id: UUID
    update_id: int
    state: str = "received"
    fields: dict[str, Any] = field(default_factory=dict)
    latency: dict[str, int] = field(default_factory=dict)


class FakeStore:
    """In-memory stand-in for ``InstructionStore``: a row per reserved instruction id
    (replays are refused earlier, by the replay ledger)."""

    def __init__(self) -> None:
        self.rows: dict[UUID, _Row] = {}

    def claim_update(
        self,
        *,
        instruction_id: UUID,
        update_id: int,
        received_at: datetime | None = None,
        **_kw: object,
    ) -> UUID | None:
        if instruction_id in self.rows:
            return None
        row = _Row(id=instruction_id, update_id=update_id)
        row.fields["received_at"] = received_at
        self.rows[row.id] = row
        return row.id

    def record(self, instruction_id: UUID, **fields: Any) -> None:
        row = self.rows[instruction_id]
        if "state" in fields:
            row.state = fields.pop("state")
        row.fields.update(fields)

    def transition(
        self,
        instruction_id: UUID,
        *,
        organization_id: UUID,
        from_states: Iterable[str],
        to_state: str,
        at: datetime,
        reason: str | None = None,
        finished: bool = False,
        unexpired_at: datetime | None = None,
        received_after: datetime | None = None,
    ) -> bool:
        row = self.rows.get(instruction_id)
        if row is None or organization_id != ORG or row.state not in tuple(from_states):
            return False
        if unexpired_at is not None and row.fields["expires_at"] <= unexpired_at:
            return False
        received = row.fields.get("received_at")
        if received_after is not None and (received is None or received <= received_after):
            return False
        row.state = to_state
        row.fields["reason"] = reason
        return True

    def add_latency(self, instruction_id: UUID, stages: dict[str, int]) -> None:
        self.rows[instruction_id].latency.update(stages)

    def _view(self, row: _Row) -> InstructionView:
        f = row.fields
        return InstructionView(
            instruction_id=row.id,
            coin=f["coin"],
            side=f["side"],
            kind=f["kind"],
            level=f.get("level"),
            stop=f["stop"],
            trigger_direction=f.get("trigger_direction"),
            expires_at=f["expires_at"],
            state=row.state,
        )

    def open_views(
        self, organization_id: UUID, *, coin: str | None = None
    ) -> list[InstructionView]:
        return [
            self._view(row)
            for row in self.rows.values()
            if row.state in OPEN_STATES and (coin is None or row.fields.get("coin") == coin)
        ]

    def view(self, instruction_id: UUID, *, organization_id: UUID) -> InstructionView | None:
        row = self.rows.get(instruction_id)
        if row is None or "stop" not in row.fields or "expires_at" not in row.fields:
            return None
        return self._view(row)

    def armed_rows(self, organization_id: UUID, *, now: datetime) -> list[ArmedRow]:
        return [
            ArmedRow(
                instruction_id=row.id,
                parsed=row.fields.get("parsed"),
                plan=row.fields.get("plan"),
                trigger_direction=row.fields.get("trigger_direction"),
                expires_at=row.fields["expires_at"],
                armed_at=row.fields.get("armed_at"),
                risk_usd=row.fields.get("risk_usd"),
                venue_algo_id=row.fields.get("venue_algo_id"),
                received_at=row.fields.get("received_at"),
            )
            for row in self.rows.values()
            if row.state == "armed" and row.fields["expires_at"] > now
        ]

    def stale_triggered(
        self,
        organization_id: UUID,
        *,
        before: datetime,
        after: tuple[datetime, UUID] | None = None,
        limit: int = 20,
    ) -> list[tuple[UUID, datetime]]:
        rows = sorted(
            (row.fields.get("triggered_at", NOW), row.id)
            for row in self.rows.values()
            if row.state == "triggered" and row.fields.get("triggered_at", NOW) <= before
        )
        if after is not None:
            rows = [item for item in rows if item > after]
        return [(identity, at) for at, identity in rows[:limit]]

    def due_expired(self, *, now: datetime, limit: int = 50) -> list[tuple[UUID, UUID]]:
        return [
            (row.id, ORG)
            for row in self.rows.values()
            if row.state in OPEN_STATES and row.fields["expires_at"] <= now
        ]


class FakeReplier:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, object] | None]] = []
        self.answers: list[str] = []
        self.edits: list[str] = []

    def send(self, *, text: str, keyboard: dict[str, object] | None = None) -> bool:
        self.sent.append((text, keyboard))
        return True

    def answer_callback(self, *, callback_query_id: str, text: str) -> None:
        self.answers.append(text)

    def edit(self, *, message_id: str, text: str) -> None:
        self.edits.append(text)


class FakeExecutor:
    def __init__(self, *, price: str = "3150", state: str = "armed", cancel_ok: bool = True):
        self.price = D(price)
        self.state = state
        self.cancel_ok = cancel_ok
        self.armed: list[ArmedPlan] = []
        self.cancelled: list[UUID] = []
        self.observed_at = NOW

    def reference(self, instrument: str) -> MarketReference:
        return MarketReference(
            price=self.price, observed_at=self.observed_at, source="fake", is_live=True
        )

    def risk_budget(self, risk: RiskSpec) -> Decimal | Refusal:
        return risk_budget_usd(risk, equity=D("10000"), risk_per_trade_percent=D("0.5"))

    def arm(
        self, plan: ArmedPlan, *, instruction_id: UUID, risk_usd: Decimal, stages: StageClock
    ) -> ArmResult:
        self.armed.append(plan)
        stages.mark("order_sent")
        if self.state == "refused":
            return ArmResult(state="refused", reason="safety_epoch_blocking", message="kill switch")
        return ArmResult(state=self.state, venue_algo_id="algo-1")

    def cancel(self, view: InstructionView) -> bool:
        self.cancelled.append(view.instruction_id)
        return self.cancel_ok


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


def _settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "_env_file": None,
        "environment": "local",
        "telegram_trade_instructions_enabled": True,
        "telegram_bot_token": "123456:simulated-token-value",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


@dataclass
class World:
    inbound: TradeInstructionInbound
    store: FakeStore
    replier: FakeReplier
    executor: FakeExecutor | None
    clock: Clock


def _world(executor: FakeExecutor | None = None, **settings: object) -> World:
    store, replier, clock = FakeStore(), FakeReplier(), Clock()
    inbound = TradeInstructionInbound(
        settings=_settings(**settings),
        store=cast(InstructionStore, store),
        replier=replier,
        recipient=RECIPIENT,
        executor=executor,
        clock=clock,
    )
    return World(inbound, store, replier, executor, clock)


def _send(world: World, text: str, update_id: int = 1) -> bool:
    return world.inbound.handle_message(update_id=update_id, message_id="m", text=text)


def test_chat_is_left_for_the_agent() -> None:
    world = _world(FakeExecutor())
    assert _send(world, "should I long ETH?") is False
    assert world.store.rows == {} and world.replier.sent == []


def test_level_trade_arms_immediately_with_cancel_button() -> None:
    world = _world(FakeExecutor())
    assert _send(world, "long ETH @3180 sl 3120 tp 3240") is True
    (row,) = world.store.rows.values()
    assert row.state == "armed"
    assert row.fields["venue_algo_id"] == "algo-1"
    assert row.fields["risk_usd"] == D("50")
    text, keyboard = world.replier.sent[-1]
    assert text.startswith("✅ Armed: ETH long")
    assert keyboard is not None
    assert {"parsed", "validated", "armed", "replied", "order_sent"} <= set(row.latency)


def test_entered_reply_has_no_cancel_button() -> None:
    world = _world(FakeExecutor(state="entered"))
    _send(world, "long ETH now sl 3120")
    text, keyboard = world.replier.sent[-1]
    assert text.startswith("✅ Entered") and keyboard is None


def test_replayed_update_neither_arms_nor_replies_twice() -> None:
    executor = FakeExecutor()
    world = _world(executor)
    assert _send(world, "long ETH now sl 3120", update_id=7)
    assert _send(world, "long ETH now sl 3120", update_id=7)
    assert len(executor.armed) == 1
    assert len(world.replier.sent) == 1
    assert len(world.store.rows) == 1


def test_missing_stop_asks_and_arms_nothing() -> None:
    executor = FakeExecutor()
    world = _world(executor)
    _send(world, "long ETH 3180")
    assert executor.armed == []
    (row,) = world.store.rows.values()
    assert (row.state, row.fields["reason"]) == ("refused", "needs_stop")
    assert "A stop is required" in world.replier.sent[-1][0]


def test_without_executor_nothing_is_armed() -> None:
    world = _world(None)
    _send(world, "long ETH now sl 3120")
    (row,) = world.store.rows.values()
    assert (row.state, row.fields["reason"]) == ("refused", "execution_unavailable")
    assert world.replier.sent[-1][0] == "Not armed: trading from Telegram isn't switched on yet."


def test_flag_off_refuses_even_with_executor() -> None:
    executor = FakeExecutor()
    world = _world(executor, telegram_trade_instructions_enabled=False)
    _send(world, "long ETH now sl 3120")
    assert executor.armed == []


def test_validation_refusal_and_claim_block_are_final() -> None:
    executor = FakeExecutor()
    world = _world(executor)
    _send(world, "long ETH now sl 3200", update_id=1)
    assert executor.armed == []
    assert "stop must be below" in world.replier.sent[-1][0]
    blocked = _world(FakeExecutor(state="refused"))
    _send(blocked, "long ETH now sl 3120")
    (row,) = blocked.store.rows.values()
    assert (row.state, row.fields["reason"]) == ("refused", "safety_epoch_blocking")
    assert blocked.replier.sent[-1][0] == "Not armed: kill switch"


def test_stale_price_refuses() -> None:
    executor = FakeExecutor()
    executor.observed_at = NOW - timedelta(seconds=60)
    world = _world(executor)
    _send(world, "long ETH now sl 3120")
    assert executor.armed == []
    assert world.replier.sent[-1][0].startswith("Not armed: The current price")


def test_risk_above_configured_refuses() -> None:
    executor = FakeExecutor()
    world = _world(executor)
    _send(world, "long ETH now sl 3120 risk $500")
    assert executor.armed == []
    assert "above your normal risk" in world.replier.sent[-1][0]


def test_list_cancel_coin_and_cancel_all() -> None:
    executor = FakeExecutor()
    world = _world(executor)
    _send(world, "long ETH @3180 sl 3120", update_id=1)
    _send(world, "short BTC @3200 sl 3260", update_id=2)
    _send(world, "list", update_id=3)
    listing = world.replier.sent[-1][0]
    assert "1. ETH long, rises to 3180" in listing and "2. BTC short" in listing
    _send(world, "cancel eth", update_id=4)
    assert world.replier.sent[-1][0].startswith("Cancelled: ETH long")
    _send(world, "cancel all", update_id=5)
    assert world.replier.sent[-1][0].startswith("Cancelled: BTC short")
    _send(world, "cancel all", update_id=6)
    assert world.replier.sent[-1][0] == "Nothing to cancel."
    _send(world, "list", update_id=7)
    assert world.replier.sent[-1][0] == "No open instructions."
    assert len(executor.cancelled) == 2


def test_cancel_waits_for_venue_read_back() -> None:
    executor = FakeExecutor(cancel_ok=False)
    world = _world(executor)
    _send(world, "long ETH @3180 sl 3120", update_id=1)
    _send(world, "cancel eth", update_id=2)
    assert "could not be cancelled on BloFin" in world.replier.sent[-1][0]
    assert next(iter(world.store.rows.values())).state == "armed"


def test_cancel_button_is_idempotent() -> None:
    world = _world(FakeExecutor())
    _send(world, "long ETH @3180 sl 3120")
    (row,) = world.store.rows.values()
    data = cancel_callback_data(row.id)
    world.inbound.handle_callback(message_id="900", callback_query_id="cb", data=data)
    world.inbound.handle_callback(message_id="900", callback_query_id="cb", data=data)
    assert world.replier.answers == ["Cancelled.", "Already cancelled."]
    assert world.replier.edits[0].startswith("Cancelled: ETH long")
    world.inbound.handle_callback(message_id="900", callback_query_id="cb", data="ti1:c:zz")
    assert world.replier.answers[-1] == "Not found."


def test_expiry_sweep() -> None:
    world = _world(FakeExecutor())
    _send(world, "long ETH @3180 sl 3120 exp 30m")
    assert world.inbound.sweep_expired() == 0
    world.clock.now = NOW + timedelta(minutes=31)
    assert world.inbound.sweep_expired() == 1
    (row,) = world.store.rows.values()
    assert row.state == "expired"
    assert world.replier.sent[-1][0].startswith("Expired, nothing entered: ETH long")
    assert world.inbound.sweep_expired() == 0


def _demo_settings(**overrides: object) -> Settings:
    """The governed demo worker arm (staging) plus the instructions flag."""

    from tests.test_governed_blofin_demo import demo_settings

    values: dict[str, object] = {
        "governed_blofin_demo_organization_id": str(ORG),
        "governed_blofin_demo_user_id": str(USER),
        "telegram_trade_instructions_enabled": True,
        "telegram_bot_token": "123456:simulated-token-value",
    }
    values.update(overrides)
    account = str(values.pop("governed_blofin_demo_account_id", uuid4()))
    return demo_settings(account, **values)


def test_execution_gate_is_demo_only() -> None:
    assert execution_refusal(_demo_settings()) is None
    assert execution_refusal(_demo_settings(telegram_trade_instructions_enabled=False)) == (
        "feature_disabled"
    )
    assert execution_refusal(_demo_settings(exchange_mode="paper_internal")) == (
        "exchange_mode_not_demo"
    )
    assert execution_refusal(_demo_settings(governed_blofin_demo_account_id="")) == (
        "governed_demo_account_unpinned"
    )
    assert execution_refusal(_demo_settings(governed_blofin_demo_enabled=False)) == (
        "governed_demo_worker_disarmed"
    )
    # Settings refuse a production host outright; a drifted copy is refused here too.
    drifted = _demo_settings().model_copy(
        update={"blofin_demo_rest_base_url": "https://openapi.blofin.com"}
    )
    assert execution_refusal(drifted) == "blofin_host_not_demo"
    real = _demo_settings().model_copy(update={"enable_real_trading": True})
    assert execution_refusal(real) == "real_trading_refused"


def test_builder_drops_an_executor_outside_the_demo_gate() -> None:
    factory = cast(Any, object())
    executor = FakeExecutor()
    off = build_trade_instruction_inbound(
        _demo_settings(telegram_trade_instructions_enabled=False),
        factory,
        organization_id=ORG,
        user_id=USER,
        bot_id="bot",
        chat_id="42",
        executor=executor,
    )
    assert off is None
    internal = build_trade_instruction_inbound(
        _demo_settings(exchange_mode="paper_internal"),
        factory,
        organization_id=ORG,
        user_id=USER,
        bot_id="bot",
        chat_id="42",
        executor=executor,
    )
    assert internal is not None and internal._executor is None
    other_org = build_trade_instruction_inbound(
        _demo_settings(),
        factory,
        organization_id=uuid4(),
        user_id=USER,
        bot_id="bot",
        chat_id="42",
        executor=executor,
    )
    assert other_org is not None and other_org._executor is None
    pinned = build_trade_instruction_inbound(
        _demo_settings(),
        factory,
        organization_id=ORG,
        user_id=USER,
        bot_id="bot",
        chat_id="42",
        executor=executor,
    )
    assert pinned is not None and pinned._executor is executor


def test_telegram_send_lag_is_recorded() -> None:
    world = _world(FakeExecutor())
    world.inbound.handle_message(
        update_id=3, message_id="m", text="list", sent_at_epoch=int(NOW.timestamp()) - 2
    )
    (row,) = world.store.rows.values()
    assert row.latency["telegram_to_received"] == 2000


def test_stage_clock_measures_from_receive() -> None:
    ticks = iter([10.0, 10.004, 10.25])
    clock = StageClock(clock=lambda: next(ticks))
    assert clock.mark("parsed") == 4
    assert clock.mark("order_sent") == 250


@pytest.mark.parametrize("text", ["list", "cancel all"])
def test_commands_are_recorded_for_audit(text: str) -> None:
    world = _world(FakeExecutor())
    _send(world, text)
    (row,) = world.store.rows.values()
    assert row.state == "answered"


def test_plan_payload_survives_replace() -> None:
    """Armed plans are frozen; executors get an exact copy, not a mutable view."""

    world = _world(FakeExecutor())
    _send(world, "long ETH @3180 sl 3120")
    plan = world.executor.armed[0]  # type: ignore[union-attr]
    with pytest.raises(AttributeError):
        plan.stop = D("1")  # type: ignore[misc]
    assert replace(plan, stop=D("3100")).stop == D("3100")


class _FakeMonitor:
    def __init__(self) -> None:
        self.watched: dict[UUID, object] = {}
        self.forgotten: list[UUID] = []

    def watch(self, instruction_id: UUID, instrument: str, watched: object) -> None:
        self.watched[instruction_id] = watched

    def forget(self, instruction_id: UUID) -> None:
        self.forgotten.append(instruction_id)

    def forget_all(self) -> None:
        self.forgotten.extend(self.watched)
        self.watched.clear()


def _level_executor() -> tuple[Any, _FakeMonitor, list[tuple[UUID, ArmResult, str]]]:
    from app.telegram_trade_instructions.executor import GovernedDemoInstructionExecutor
    from app.telegram_trade_instructions.levels import StructureLevels

    executor = GovernedDemoInstructionExecutor(
        settings=_demo_settings(),
        session_factory=cast(Any, None),
        provider_factory=cast(Any, None),
        levels=StructureLevels(fetch=lambda *_: []),
        clock=lambda: NOW,
    )
    monitor = _FakeMonitor()
    events: list[tuple[UUID, ArmResult, str]] = []
    executor.attach_monitor(monitor)
    executor.attach_events(lambda i, r, reason: events.append((i, r, reason)))
    return executor, monitor, events


def _armed_level(text: str) -> ArmedPlan:
    from app.telegram_trade_instructions.parser import parse
    from app.telegram_trade_instructions.validation import InstructionLimits, validate

    parsed = parse(text)
    reference = MarketReference(price=D("3150"), observed_at=NOW, source="t", is_live=True)
    limits = InstructionLimits(D("8"), D("10"), timedelta(hours=72))
    plan = validate(parsed, reference=reference, now=NOW, limits=limits)  # type: ignore[arg-type]
    assert isinstance(plan, ArmedPlan)
    return plan


def test_counter_move_level_is_watched_with_guards_and_enters_when_met() -> None:
    from app.telegram_trade_instructions.conditions import Decision

    executor, monitor, events = _level_executor()
    identity = uuid4()
    # Short as price rises to 3180: exhaustion guards by default.
    result = executor.arm(
        _armed_level("short ETH @3180 sl 3220"),
        instruction_id=identity,
        risk_usd=D("50"),
        stages=StageClock(),
    )
    assert result.state == "armed"
    watched = monitor.watched[identity]
    assert watched.conditions.volume_slows and watched.conditions.no_spike  # type: ignore[attr-defined]
    entered: list[UUID] = []

    def fake_enter(plan: ArmedPlan, **kw: Any) -> ArmResult:
        entered.append(kw["instruction_id"])
        return ArmResult(state="entered")

    executor.enter_now = fake_enter
    executor.on_condition_met(identity, Decision(True, "conditions_met"))
    executor.on_condition_met(identity, Decision(True, "conditions_met"))  # once only
    assert entered == [identity]
    assert [(i, r.state) for i, r, _ in events] == [(identity, "entered")]


def test_instant_breakout_level_has_no_guards_and_skips_are_reported() -> None:
    from app.telegram_trade_instructions.conditions import Decision

    executor, monitor, events = _level_executor()
    identity = uuid4()
    executor.arm(
        _armed_level("long ETH @3180 sl 3120 instant"),
        instruction_id=identity,
        risk_usd=D("50"),
        stages=StageClock(),
    )
    watched = monitor.watched[identity]
    assert not watched.conditions.any  # type: ignore[attr-defined]
    executor.on_condition_skipped(identity, Decision(False, "sliced_through", terminal=True))
    assert [(r.state, reason) for _, r, reason in events] == [("skipped", "sliced_through")]


def test_executor_event_updates_the_row_and_tells_the_owner() -> None:
    world = _world(FakeExecutor())
    _send(world, "short ETH @3180 sl 3220")
    (row,) = world.store.rows.values()
    world.inbound.executor_event(row.id, ArmResult(state="refused"), "sliced_through")
    assert row.state == "cancelled"
    assert "cut straight through the level" in world.replier.sent[-1][0]
    world.inbound.executor_event(row.id, ArmResult(state="entered"), "conditions_met")
    assert row.state == "cancelled"  # terminal: nothing reopens


def test_cancel_after_a_trigger_is_reported_too_late_not_undone() -> None:
    """Second review: cancel/expiry CAS from armed only; a trigger that won stays."""

    world = _world(FakeExecutor())
    _send(world, "long ETH @3180 sl 3120", update_id=1)
    (row,) = world.store.rows.values()
    assert world.inbound.try_trigger(row.id) is True
    assert world.inbound.try_trigger(row.id) is False  # fires once only
    _send(world, "cancel eth", update_id=2)
    assert world.replier.sent[-1][0].startswith("Too late to cancel, it already triggered")
    assert row.state == "triggered"
    world.inbound.handle_callback(
        message_id="9", callback_query_id="cb", data=cancel_callback_data(row.id)
    )
    assert world.replier.answers[-1] == "Too late: it already triggered."
    world.clock.now = NOW + timedelta(days=2)
    assert world.inbound.sweep_expired() == 0
    assert row.state == "triggered"


def test_trigger_loses_to_an_earlier_cancel() -> None:
    world = _world(FakeExecutor())
    _send(world, "long ETH @3180 sl 3120", update_id=1)
    (row,) = world.store.rows.values()
    _send(world, "cancel eth", update_id=2)
    assert row.state == "cancelled"
    assert world.inbound.try_trigger(row.id) is False


# --------------------------------------------------------------- second review (#648)


def _resting_level(world: World, text: str = "short ETH @3180 sl 3220") -> _Row:
    """An armed level row as the bot leaves it while watching (no venue order)."""

    _send(world, text)
    (row,) = world.store.rows.values()
    row.fields["venue_algo_id"] = None
    assert row.state == "armed"
    return row


def _resumed_executor(world: World) -> tuple[Any, _FakeMonitor, list[UUID]]:
    """A fresh process: a governed executor with an empty watch list, wired like composition."""

    executor, monitor, _events = _level_executor()
    executor.attach_events(world.inbound.executor_event)
    executor.attach_trigger(world.inbound.try_trigger)
    entered: list[UUID] = []

    def fake_enter(plan: ArmedPlan, **kw: Any) -> ArmResult:
        entered.append(kw["instruction_id"])
        return ArmResult(state="entered")

    executor.enter_now = fake_enter
    return executor, monitor, entered


def _rebind(world: World, executor: object) -> TradeInstructionInbound:
    world.inbound = TradeInstructionInbound(
        settings=_settings(),
        store=cast(InstructionStore, world.store),
        replier=world.replier,
        recipient=RECIPIENT,
        executor=cast(Any, executor),
        clock=world.clock,
    )
    return world.inbound


def test_a_trigger_that_fires_twice_enters_once() -> None:
    """Two watchers of one row (a feed tick twice, or two replicas): one CAS wins."""

    from app.telegram_trade_instructions.conditions import Decision

    world = _world(FakeExecutor())
    row = _resting_level(world)
    first, _, entered_first = _resumed_executor(world)
    second, _, entered_second = _resumed_executor(world)
    for executor in (first, second):
        _rebind(world, executor)
        assert world.inbound.ensure_watching() == 1
    first.on_condition_met(row.id, Decision(True, "conditions_met"))
    second.on_condition_met(row.id, Decision(True, "conditions_met"))
    first.on_condition_met(row.id, Decision(True, "conditions_met"))
    assert entered_first + entered_second == [row.id]
    assert row.state == "entered"
    assert sum(text.startswith("✅ Entered") for text, _ in world.replier.sent) == 1


def test_no_entry_once_the_row_is_cancelled_or_expired() -> None:
    from app.telegram_trade_instructions.conditions import Decision

    world = _world(FakeExecutor())
    row = _resting_level(world)
    executor, _, entered = _resumed_executor(world)
    _rebind(world, executor)
    assert world.inbound.ensure_watching() == 1
    world.clock.now = row.fields["expires_at"] + timedelta(seconds=1)  # expired, not yet swept
    executor.on_condition_met(row.id, Decision(True, "conditions_met"))
    assert entered == [] and row.state == "armed"

    world = _world(FakeExecutor())
    row = _resting_level(world)
    executor, _, entered = _resumed_executor(world)
    _rebind(world, executor)
    world.inbound.ensure_watching()
    row.state = "cancelled"  # the cancel CAS won first (e.g. on another replica)
    executor.on_condition_met(row.id, Decision(True, "conditions_met"))
    assert entered == []


def test_restart_resumes_armed_rows_with_their_guards_and_arming_time() -> None:
    from app.telegram_trade_instructions.conditions import Decision

    # Process A arms it with the governed executor (which adds the guards) ...
    world = _world()
    before, before_monitor, _ = _resumed_executor(world)
    fake = FakeExecutor()
    before.reference, before.risk_budget = fake.reference, fake.risk_budget
    _rebind(world, before)
    _send(world, "short ETH @3180 sl 3220 tp 3100")
    (row,) = world.store.rows.values()
    assert row.state == "armed" and row.id in before_monitor.watched
    # ... and restarts: process B has nothing in memory.
    world.clock.now = NOW + timedelta(minutes=30)
    executor, monitor, entered = _resumed_executor(world)
    _rebind(world, executor)
    assert world.inbound.ensure_watching() == 1
    assert world.inbound.ensure_watching() == 0  # already watched: not doubled
    watched = cast(Any, monitor.watched[row.id])
    assert watched.armed_at == row.fields["armed_at"] == NOW  # not the restart time
    assert watched.level == D("3180") and watched.stop == D("3220")
    # The guards the owner saw at arming (counter-move short: exhaustion) are kept.
    assert watched.conditions.volume_slows and watched.conditions.no_spike
    executor.on_condition_met(row.id, Decision(True, "conditions_met"))
    assert entered == [row.id] and row.state == "entered"


def test_an_instruction_that_cannot_be_watched_after_restart_says_so() -> None:
    world = _world(FakeExecutor())
    row = _resting_level(world)
    executor, _, _ = _resumed_executor(world)
    executor._monitor = None  # the demo price feed is off in the new process
    _rebind(world, executor)
    assert world.inbound.ensure_watching() == 0
    assert row.state == "failed" and row.fields["reason"] == "watch_lost"
    assert world.replier.sent[-1][0].startswith("Stopped watching: ETH short")
    assert world.inbound.ensure_watching() == 0  # told once


def test_an_unreadable_row_is_marked_not_silently_dropped() -> None:
    world = _world(FakeExecutor())
    row = _resting_level(world)
    row.fields["plan"] = {"targets": "garbage"}
    executor, monitor, _ = _resumed_executor(world)
    _rebind(world, executor)
    assert world.inbound.ensure_watching() == 0
    assert row.state == "failed" and monitor.watched == {}


def test_a_skip_on_one_replica_does_not_cancel_a_trigger_on_another() -> None:
    world = _world(FakeExecutor())
    row = _resting_level(world)
    assert world.inbound.try_trigger(row.id)
    world.inbound.executor_event(row.id, ArmResult(state="skipped"), "stop_traded")
    assert row.state == "triggered"


def test_the_parser_price_hint_comes_from_the_live_feed_only() -> None:
    executor, monitor, _ = _level_executor()
    assert executor.cached_price("SOL-USDT") is None  # no feed: no venue call either

    class _Feed:
        live = True

        def reference(self, instrument: str) -> MarketReference:
            if instrument != "SOL-USDT":
                raise LookupError(instrument)
            return MarketReference(price=D("182"), observed_at=NOW, source="ws", is_live=self.live)

    feed = _Feed()
    monitor.feed = feed  # type: ignore[attr-defined]
    assert executor.cached_price("SOL-USDT") == D("182")
    assert executor.cached_price("BTC-USDT") is None
    feed.live = False
    assert executor.cached_price("SOL-USDT") is None


# --------------------------------------------------------------- final review (D2, D4)


def test_an_inactive_replica_watches_nothing_and_cannot_trigger() -> None:
    from app.telegram_trade_instructions.conditions import Decision

    world = _world(FakeExecutor())
    row = _resting_level(world)
    executor, monitor, entered = _resumed_executor(world)
    calls: list[str] = []
    executor.attach_lifecycle(
        start=lambda: calls.append("start"), stop=lambda: calls.append("stop")
    )
    _rebind(world, executor)
    # Not active (lease elsewhere): a level is not armed here and rows are not resumed.
    plan = _armed_level("long ETH @3180 sl 3120")
    refused = executor.arm(plan, instruction_id=uuid4(), risk_usd=D("50"), stages=StageClock())
    assert refused.state == "refused" and refused.reason == "feed_unavailable"
    world.inbound.set_active(True)
    assert calls == ["start"]
    assert world.inbound.ensure_watching() == 1 and row.id in monitor.watched
    # Lease lost: every watch is dropped; a late feed callback cannot reach the CAS.
    world.inbound.set_active(False)
    assert calls == ["start", "stop"] and monitor.watched == {}
    executor.on_condition_met(row.id, Decision(True, "conditions_met"))
    assert entered == [] and row.state == "armed"  # the lease holder resumes it


class _Recovering(FakeExecutor):
    def __init__(self, outcome: str) -> None:
        super().__init__()
        self.outcome = outcome
        self.command = uuid4()

    def recover_trigger(self, instruction_id: UUID) -> tuple[str, UUID | None]:
        return self.outcome, (None if self.outcome == "unsent" else self.command)


@pytest.mark.parametrize("outcome", ["entered", "unsent", "pending"])
def test_a_row_left_triggered_is_adopted_or_failed_after_the_timeout(outcome: str) -> None:
    from app.telegram_trade_instructions.inbound import TRIGGER_RECOVERY_SECONDS

    executor = _Recovering(outcome)
    world = _world(executor)
    _send(world, "long ETH @3180 sl 3120")
    (row,) = world.store.rows.values()
    assert world.inbound.try_trigger(row.id)  # then the process died before the entry
    world.clock.now = NOW + timedelta(seconds=TRIGGER_RECOVERY_SECONDS - 1)
    row.fields["triggered_at"] = NOW
    assert world.inbound.recover_triggered() == 0 or outcome != "pending"
    world.clock.now = NOW + timedelta(seconds=TRIGGER_RECOVERY_SECONDS + 1)
    world.inbound.recover_triggered()
    if outcome == "entered":
        assert row.state == "entered"
        assert row.fields["execution_command_id"] == executor.command
        assert "the order had gone out" in world.replier.sent[-1][0]
    elif outcome == "unsent":
        assert row.state == "failed" and row.fields["reason"] == "entry_interrupted"
        assert "Nothing was sent" in world.replier.sent[-1][0]
    else:
        assert row.state == "triggered"  # still reconciling by client id


def test_rows_still_pending_cannot_starve_newer_stuck_rows() -> None:
    """Final re-review: oldest first, paged, so 25 pending rows do not hide the 26th."""

    from app.telegram_trade_instructions.inbound import TRIGGER_RECOVERY_SECONDS

    class _Mixed(FakeExecutor):
        def __init__(self) -> None:
            super().__init__()
            self.asked: list[UUID] = []

        def recover_trigger(self, instruction_id: UUID) -> tuple[str, UUID | None]:
            self.asked.append(instruction_id)
            return ("unsent", None) if instruction_id == newest else ("pending", uuid4())

    executor = _Mixed()
    world = _world(executor)
    for update in range(26):
        _send(world, "long ETH @3180 sl 3120", update_id=update + 1)
    rows = list(world.store.rows.values())
    for index, row in enumerate(rows):
        assert world.inbound.try_trigger(row.id)
        row.fields["triggered_at"] = NOW + timedelta(seconds=index)
    newest = rows[-1].id
    world.clock.now = NOW + timedelta(seconds=TRIGGER_RECOVERY_SECONDS + 60)
    assert world.inbound.recover_triggered() == 1
    assert len(executor.asked) == 26 and executor.asked[-1] == newest
    assert rows[-1].state == "failed"
