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
from app.telegram_trade_instructions.store import InstructionStore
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
    """In-memory stand-in for ``InstructionStore`` with the same unique update rule."""

    def __init__(self) -> None:
        self.rows: dict[UUID, _Row] = {}

    def claim_update(self, *, update_id: int, **_kw: object) -> UUID | None:
        if any(row.update_id == update_id for row in self.rows.values()):
            return None
        row = _Row(id=uuid4(), update_id=update_id)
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
    ) -> bool:
        row = self.rows.get(instruction_id)
        if row is None or organization_id != ORG or row.state not in tuple(from_states):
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
    values: dict[str, object] = {
        "_env_file": None,
        "environment": "local",
        "execution_mode": "paper",
        "enable_real_trading": False,
        "exchange_mode": "paper_exchange_demo",
        "blofin_demo_enabled": True,
        "blofin_api_key": "simulated-key",
        "blofin_api_secret": "simulated-secret",
        "blofin_api_passphrase": "simulated-pass",
        "blofin_demo_rest_base_url": "https://demo-trading-openapi.blofin.com",
        "governed_blofin_demo_organization_id": str(ORG),
        "governed_blofin_demo_user_id": str(USER),
        "governed_blofin_demo_account_id": str(uuid4()),
        "telegram_trade_instructions_enabled": True,
        "telegram_bot_token": "123456:simulated-token-value",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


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
