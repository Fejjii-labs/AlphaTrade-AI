"""Option 2: plain level instructions rest on BloFin DEMO as trigger (algo) orders.

A fake BloFin reproduces the payload shapes measured on the practice account on
7 Dec 2026 (docs/blofin_trigger_orders.md): ``order-algo`` answers ``{algoId,
clientOrderId, code}``; a trigger equal to the last price is refused inside
``data`` with ``algoId`` null (102071); the market order BloFin makes when it
fires has an EMPTY clientOrderId and names ours in ``algoClientOrderId``; the
attached stop becomes its own TP/SL with ``sourceOrderId``. Postgres, no network.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import func, select

from app.db.models import BotRiskSettings, ExecutionAccount, ExecutionCommand, JournalTrade
from app.db.telegram_trade_instructions import TelegramTradeInstructionRow
from app.providers.exchange.blofin_client import BloFinClient
from app.providers.exchange.governed_blofin import GovernedBloFinDemoProvider
from app.schemas.risk import KillSwitchMutationRequest
from app.services.audit_service import AuditService
from app.services.demo_account_history import has_demo_entry_history
from app.services.demo_data_mode import demo_data_mode_enabled
from app.services.governed_blofin_demo import GovernedBloFinDemoLoop
from app.services.risk.kill_switch import KillSwitchService
from app.signal_fusion.memory import FrozenClock
from app.telegram_trade_instructions.contracts import TradeInstruction
from app.telegram_trade_instructions.executor import GovernedDemoInstructionExecutor
from app.telegram_trade_instructions.inbound import (
    InstructionRecipient,
    StageClock,
    TradeInstructionInbound,
)
from app.telegram_trade_instructions.levels import StructureLevels
from app.telegram_trade_instructions.parser import parse
from app.telegram_trade_instructions.store import InstructionStore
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
ALGO_ID = "1000123"
FIRED_ORDER = "2000456"
# Measured 7 Dec 2026: the fired order's attachAlgoOrders carried one tpslId and the
# TP/SL BloFin actually rested another (linked to the order only by sourceOrderId).
TPSL_ID = "10004840071"
ATTACH_ID = "639db3f7d63e41b78acf53bb9a3bdc26"


def _ms(at: datetime) -> str:
    return str(int(at.timestamp() * 1000))


class Clock:
    def __init__(self) -> None:
        self.now = EVALUATED_AT

    def __call__(self) -> datetime:
        return self.now


@dataclass
class TriggerVenue(Venue):
    """The governed demo fake plus BloFin's algo endpoints (measured shapes)."""

    clock: Clock = field(default_factory=Clock)
    algo_posts: list[dict[str, Any]] = field(default_factory=list)
    algo_cancels: list[dict[str, Any]] = field(default_factory=list)
    algo: dict[str, Any] | None = None
    algo_state: str = "live"
    fired: dict[str, Any] | None = None
    tpsl: dict[str, Any] | None = None
    refuse_code: str | None = None
    fire_on_cancel: bool = False
    # The owner's own algo order on the same coin: never ours, never touched.
    foreign_algo: bool = True
    closed_by_stop: bool = False
    tpsl_cancelled: bool = False
    # A busy coin: this many other orders and algo orders in the histories (paged).
    noise: int = 0
    fill_price: str = "61000.5"
    # "lost": the order-algo response is lost and nothing was placed;
    # "lost_landed": the response is lost but the order rests on BloFin.
    algo_post: str = "ok"
    closes: list[dict[str, Any]] = field(default_factory=list)
    # BloFin's clock this many ms behind ours (its createTime is earlier than our plan).
    skew_ms: int = 0
    # False: BloFin accepted the slippage close but it has not filled yet.
    close_fills: bool = True
    # Contracts of another trade on the same coin (one net position on BloFin).
    other_position: int = 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST" and path == "/api/v1/trade/order-algo":
            body = json.loads(request.content)
            self.algo_posts.append(body)
            if self.refuse_code is not None:
                data = {
                    "algoId": None,
                    "clientOrderId": body["clientOrderId"],
                    "code": self.refuse_code,
                    "msg": "The trigger price cannot be equal to the latest transaction price.",
                }
                return httpx.Response(200, json={"code": "0", "data": data})
            if self.algo_post == "lost":
                raise httpx.ReadTimeout("Response lost", request=request)
            created = str(int(_ms(self.clock())) - self.skew_ms)
            self.algo = {**body, "algoId": ALGO_ID, "createTime": created}
            self.algo_state = "live"
            if self.algo_post == "lost_landed":
                raise httpx.ReadTimeout("Response lost", request=request)
            data = {"algoId": ALGO_ID, "clientOrderId": body["clientOrderId"], "code": "0"}
            return httpx.Response(200, json={"code": "0", "data": data})
        if request.method == "POST" and path == "/api/v1/trade/cancel-algo":
            body = json.loads(request.content)
            self.algo_cancels.append(body)
            assert body == {"instId": "BTC-USDT", "algoId": ALGO_ID, "orderType": "trigger"}
            if self.fire_on_cancel:
                self.fire()  # the price touched the level just before the cancel landed
            elif self.algo_state == "live":
                self.algo_state = "canceled"
            data = {"algoId": ALGO_ID, "clientOrderId": self.algo and self.algo["clientOrderId"]}
            return httpx.Response(200, json={"code": "0", "data": {**data, "code": "0"}})
        if request.method == "POST" and path == "/api/v1/trade/order":
            body = json.loads(request.content)
            # Only the reduce-only slippage close; never an entry on this route.
            assert body["reduceOnly"] == "true" and body["orderType"] == "market", body
            assert self.position_open(), "a reduce-only close on a flat position"
            self.closes.append(body)
            return self._ok([{"orderId": "5000222", "clientOrderId": body["clientOrderId"]}])
        if request.method == "GET" and path == "/api/v1/account/positions":
            if not self.position_open():
                return self._ok([])
            assert self.algo is not None
            total = int(self.algo["size"]) + self.other_position
            size = str(total) if self.algo["side"] == "buy" else f"-{total}"
            row = {
                "instId": "BTC-USDT",
                "positions": size,
                "positionSide": "net",
                "marginMode": self.algo["marginMode"],
            }
            return self._ok([row])
        if request.method == "POST" and path == "/api/v1/trade/cancel-tpsl":
            body = json.loads(request.content)
            assert self.tpsl is not None
            assert body == [{"instId": "BTC-USDT", "tpslId": TPSL_ID}]
            self.tpsl_cancelled = True
            return self._ok([{"tpslId": TPSL_ID, "code": "0"}])
        if request.method == "GET" and path == "/api/v1/trade/orders-algo-pending":
            assert request.url.params["orderType"] == "trigger"
            rows = [self._algo_row()] if self.algo is not None and self.algo_state == "live" else []
            return self._page(request, rows + self._foreign(), "algoId")
        if request.method == "GET" and path == "/api/v1/trade/orders-algo-history":
            assert request.url.params["orderType"] == "trigger"
            rows = []
            if self.algo is not None and self.algo_state != "live":
                row = self._algo_row()
                if self.algo_state == "effective":
                    row["actualSize"] = self.algo["size"]
                rows.append(row)
            noise = [
                {"algoId": str(800000 - i), "clientOrderId": f"attest{i}", "state": "canceled"}
                for i in range(self.noise)
            ]
            begin = int(request.url.params.get("begin", "0"))
            rows = [r for r in rows if int(r["createTime"]) >= begin]
            return self._page(request, rows + noise, "algoId")
        if request.method == "GET" and path == "/api/v1/trade/orders-history":
            rows = [] if self.fired is None else [self.fired]
            if self.closed_by_stop:
                rows = [self._stop_close(), *rows]
            if self.closes and self.close_fills:
                rows = [self._slippage_close(), *rows]
            # Other activity on the coin before the fill (the exit proof starts at the
            # fired order, so these are never read as part of this trade).
            armed = int(self.algo["createTime"]) if self.algo is not None else 0
            noise = [
                {
                    "orderId": str(1000 - i),
                    "clientOrderId": f"own{i}",
                    "instId": "BTC-USDT",
                    "state": "canceled",
                    "createTime": str(armed + 1000),
                }
                for i in range(self.noise)
            ]
            begin = int(request.url.params.get("begin", "0"))
            rows = [r for r in rows + noise if int(r["createTime"]) >= begin]
            return self._page(request, rows, "orderId")
        if request.method == "GET" and path == "/api/v1/trade/orders-pending":
            return self._ok([])
        if request.method == "GET" and path == "/api/v1/trade/orders-tpsl-pending":
            live = self.tpsl is not None and self.position_open() and not self.tpsl_cancelled
            return self._ok([self.tpsl] if live else [])
        if request.method == "GET" and path == "/api/v1/trade/orders-tpsl-history":
            assert self.tpsl is not None and self.algo is not None
            row = {**self.tpsl, "state": "effective", "actualSize": self.algo["size"]}
            params = request.url.params
            # BloFin filters by the id asked for; the attached stop has a blank client id.
            if params.get("clientOrderId", "") != row["clientOrderId"] and (
                params.get("tpslId") != row["tpslId"]
            ):
                return self._ok([])
            return self._ok([row])
        if request.method == "GET" and path == "/api/v1/trade/fills-history":
            order_id = request.url.params["orderId"]
            return self._ok([self._fill(order_id)])
        if request.method == "GET" and path == "/api/v1/trade/order-detail":
            raise AssertionError("A fired trigger is never read by its (empty) client id")
        return super().handle(request)

    def _ok(self, data: object) -> httpx.Response:
        return httpx.Response(200, json={"code": "0", "data": data})

    def position_open(self) -> bool:
        # BloFin removes the attached TP/SL when the position closes.
        closed = bool(self.closes) and self.close_fills
        return self.fired is not None and not self.closed_by_stop and not closed

    def _slippage_close(self) -> dict[str, Any]:
        assert self.fired is not None and self.tpsl is not None
        return {
            "orderId": "5000222",
            "clientOrderId": self.closes[0]["clientOrderId"],
            "instId": "BTC-USDT",
            "orderCategory": "normal",
            "orderType": "market",
            "side": self.tpsl["side"],
            "positionSide": "net",
            "marginMode": self.tpsl["marginMode"],
            "reduceOnly": "true",
            "size": self.closes[0]["size"],
            "filledSize": self.closes[0]["size"],
            "state": "filled",
            "createTime": str(int(self.fired["updateTime"]) + 60_000),
        }

    def _page(self, request: httpx.Request, rows: list[dict[str, Any]], key: str) -> httpx.Response:
        """BloFin's paging: ``limit`` rows after the ``after`` id, newest first."""

        limit = int(request.url.params.get("limit", "100"))
        after = request.url.params.get("after")
        if after is not None:
            ids = [row[key] for row in rows]
            rows = rows[ids.index(after) + 1 :]
        self.pages = getattr(self, "pages", 0) + 1
        return self._ok(rows[:limit])

    def _algo_row(self) -> dict[str, Any]:
        assert self.algo is not None
        return {
            "algoId": ALGO_ID,
            "clientOrderId": self.algo["clientOrderId"],
            "instId": "BTC-USDT",
            "orderType": "trigger",
            "side": self.algo["side"],
            "size": self.algo["size"],
            "triggerPrice": self.algo["triggerPrice"],
            "state": self.algo_state,
            "attachAlgoOrders": self.algo["attachAlgoOrders"],
            "createTime": self.algo["createTime"],
        }

    def _foreign(self) -> list[dict[str, Any]]:
        if not self.foreign_algo:
            return []
        return [
            {
                "algoId": "999",
                "clientOrderId": "attest20261207sol",
                "instId": "BTC-USDT",
                "orderType": "trigger",
                "state": "live",
            }
        ]

    def fire(self) -> None:
        """The last price touched the level: BloFin's market order ~37 ms later."""

        assert self.algo is not None and self.algo_state == "live"
        self.algo_state = "effective"
        at = self.clock()
        attached = self.algo["attachAlgoOrders"][0]
        self.fired = {
            "orderId": FIRED_ORDER,
            "clientOrderId": "",
            "algoClientOrderId": self.algo["clientOrderId"],
            "algoId": ALGO_ID,
            "instId": "BTC-USDT",
            "orderCategory": "normal",
            "orderType": "market",
            "side": self.algo["side"],
            "positionSide": "net",
            "marginMode": self.algo["marginMode"],
            "size": self.algo["size"],
            "filledSize": self.algo["size"],
            "averagePrice": self.fill_price,
            "state": "filled",
            "createTime": _ms(at),
            "updateTime": str(int(_ms(at)) + 37),
            "attachAlgoOrders": [{**attached, "tpslId": ATTACH_ID}],
        }
        self.tpsl = {
            "tpslId": TPSL_ID,
            "sourceOrderId": FIRED_ORDER,
            "clientOrderId": "",
            "instId": "BTC-USDT",
            "side": "sell" if self.algo["side"] == "buy" else "buy",
            "positionSide": "net",
            "marginMode": self.algo["marginMode"],
            "size": self.algo["size"],
            "reduceOnly": "true",
            "state": "live",
            "slTriggerPrice": attached["slTriggerPrice"],
            "slOrderPrice": "-1",
            "tpTriggerPrice": attached.get("tpTriggerPrice", ""),
            "tpOrderPrice": attached.get("tpOrderPrice", ""),
            "createTime": _ms(at),
        }

    def _fill(self, order_id: str) -> dict[str, Any]:
        assert self.fired is not None and self.algo is not None
        closing = order_id in {"4000111", "5000222"}
        price = self.algo["attachAlgoOrders"][0]["slTriggerPrice"] if closing else self.fill_price
        return {
            "orderId": order_id,
            "tradeId": "t-" + order_id,
            "instId": "BTC-USDT",
            "side": self.tpsl["side"] if closing else self.algo["side"],  # type: ignore[index]
            "positionSide": "net",
            "fillPrice": price,
            "fillSize": self.algo["size"],
            "fee": "0.03",
            "feeCurrency": "USDT",
            "fillPnl": "-100" if closing else None,
            "ts": str(int(self.fired["updateTime"]) + (60_000 if closing else 0)),
        }

    def _stop_close(self) -> dict[str, Any]:
        """The attached stop fired: a reduce-only market order naming the TP/SL."""

        assert self.fired is not None and self.tpsl is not None
        return {
            "orderId": "4000111",
            "clientOrderId": "",
            "algoId": TPSL_ID,
            "instId": "BTC-USDT",
            "orderCategory": "sl",
            "orderType": "market",
            "side": self.tpsl["side"],
            "positionSide": "net",
            "marginMode": self.tpsl["marginMode"],
            "reduceOnly": "true",
            "size": self.algo["size"],  # type: ignore[index]
            "filledSize": self.algo["size"],  # type: ignore[index]
            "state": "filled",
            "createTime": str(int(self.fired["updateTime"]) + 60_000),
        }


class Replier:
    def __init__(self) -> None:
        self.sent: list[str] = []

    def send(self, *, text: str, keyboard: dict[str, object] | None = None) -> bool:
        self.sent.append(text)
        return True

    def answer_callback(self, *, callback_query_id: str, text: str) -> None:
        self.sent.append(f"[callback] {text}")

    def edit(self, *, message_id: str, text: str) -> None:
        self.sent.append(f"[edit] {text}")


@dataclass
class World:
    factory: Any
    settings: Any
    venue: TriggerVenue
    provider: GovernedBloFinDemoProvider
    executor: GovernedDemoInstructionExecutor
    inbound: TradeInstructionInbound
    replier: Replier
    clock: Clock

    def restart(self) -> World:
        """A new process: fresh executor, provider and handler; same DB and venue."""

        return _world(venue=self.venue, factory=self.factory, seeded=True)

    def loop(self) -> GovernedBloFinDemoLoop:
        from app.runtime.canonical import build_production_canonical_runtime
        from app.signal_fusion.memory import UtcClock

        runtime = build_production_canonical_runtime(
            self.factory, settings=self.settings, clock=UtcClock()
        )
        return GovernedBloFinDemoLoop(
            runtime, self.settings, FrozenClock(self.clock()), provider=self.provider
        )

    def reconcile(self, *, latest: bool = False) -> str:
        order = ExecutionCommand.created_at.desc() if latest else ExecutionCommand.created_at
        with self.factory() as session:
            command = session.scalar(select(ExecutionCommand).order_by(order))
            assert command is not None
            return self.loop().reconcile_command(session, command_id=command.id)

    def row(self) -> TelegramTradeInstructionRow:
        with self.factory() as session:
            rows = list(
                session.scalars(
                    select(TelegramTradeInstructionRow).where(
                        TelegramTradeInstructionRow.outcome == "instruction"
                    )
                )
            )
            assert len(rows) >= 1
            return rows[0]

    def send(self, text: str, update_id: int = 1) -> str:
        assert self.inbound.handle_message(update_id=update_id, message_id="m", text=text)
        return self.replier.sent[-1]

    def entry_claimed(self) -> bool:
        with self.factory() as session:
            account = session.scalar(select(ExecutionAccount))
            assert account is not None
            return has_demo_entry_history(session, organization_id=ORG, account_id=account.id)


def _world(
    *,
    venue: TriggerVenue | None = None,
    factory: Any = None,
    seeded: bool = False,
    **settings_updates: object,
) -> World:
    if not seeded:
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
    with factory() as session:
        account = session.scalar(select(ExecutionAccount))
        assert account is not None
        account_id = account.id
    # Staging: one entry per coin (Option 2 needs it; an account-wide one-entry gate
    # would let a resting trigger block every bot entry).
    settings_updates.setdefault("governed_demo_data_mode_enabled", True)
    settings = demo_settings(
        str(account_id),
        risk_model_v2_enabled=True,
        telegram_trade_instructions_enabled=True,
        telegram_trade_venue_triggers_enabled=True,
        telegram_bot_token="123456:simulated-token-value",
        **settings_updates,
    )
    venue = venue or TriggerVenue(PRICE, leverage="10", margin_mode="isolated")
    clock = venue.clock
    client = BloFinClient(
        base_url=settings.blofin_demo_rest_base_url,
        api_key="simulated-key",
        api_secret="simulated-secret",
        api_passphrase="simulated-pass",
        transport=httpx.MockTransport(venue.handle),
        sleeper=lambda _: None,
        keep_alive=True,
    )
    provider = GovernedBloFinDemoProvider(
        client, clock=clock, partial_exits=settings.governed_demo_partial_exits_enabled
    )
    provider.flat_per_instrument = demo_data_mode_enabled(settings)
    executor = GovernedDemoInstructionExecutor(
        settings=settings,
        session_factory=factory,
        provider_factory=lambda: provider,
        levels=StructureLevels(fetch=lambda *_: []),
        clock=clock,
    )
    replier = Replier()
    inbound = TradeInstructionInbound(
        settings=settings,
        store=InstructionStore(factory),
        replier=replier,
        recipient=InstructionRecipient(
            organization_id=ORG, user_id=USER, bot_id="bot", chat_id="42"
        ),
        executor=executor,
        clock=clock,
    )
    executor.attach_trigger(inbound.try_trigger)
    return World(factory, settings, venue, provider, executor, inbound, replier, clock)


def _armed(text: str) -> ArmedPlan:
    instruction = parse(text)
    assert isinstance(instruction, TradeInstruction), instruction
    reference = MarketReference(price=PRICE, observed_at=EVALUATED_AT, source="test", is_live=True)
    plan = validate(instruction, reference=reference, now=EVALUATED_AT, limits=LIMITS)
    assert isinstance(plan, ArmedPlan), plan
    return plan


# ------------------------------------------------------------------- routing


def test_routing_plain_or_instant_levels_rest_on_blofin_guarded_ones_are_watched() -> None:
    world = _world()
    route = world.executor.venue_route
    # With the move into the level, no conditions: nothing to watch -> BloFin.
    assert route(_armed("long BTC @61000 sl 60400"))
    # Against the move (a dip into support): exhaustion guards by default -> the bot.
    assert not route(_armed("long BTC @59000 sl 58500"))
    # ``instant`` drops the guards -> BloFin.
    assert route(_armed("long BTC @59000 sl 58500 instant"))
    # Any stated condition -> the bot watches it.
    assert not route(_armed("long BTC @61000 sl 60400 if vol slows"))
    assert not route(_armed("long BTC now sl 59400"))
    off = world.executor
    off._settings = world.settings.model_copy(
        update={"telegram_trade_venue_triggers_enabled": False}
    )
    assert not off.venue_route(_armed("long BTC @61000 sl 60400"))


# ------------------------------------------------------------------- arm


def test_arm_claims_risk_and_rests_one_trigger_with_the_stop_attached() -> None:
    world = _world()
    reply = world.send("long BTC @61000 sl 60400")
    assert "✅ Armed: BTC long" in reply
    assert "Resting on BloFin at 61,000 (fills instantly when touched)" in reply
    assert world.venue.post_count == 0  # no market order: one algo order instead
    assert len(world.venue.algo_posts) == 1
    body = world.venue.algo_posts[0]
    with world.factory() as session:
        from app.db.models import TradePlanRevision as PlanRow
        from app.db.models import VenueSubmitEffect
        from app.providers.exchange.governed_blofin_trigger import trigger_client_order_id
        from app.services.mappers.trade_plan_mapper import trade_plan_revision_to_schema

        effect = session.scalar(select(VenueSubmitEffect))
        assert effect is not None
        plan = trade_plan_revision_to_schema(session.scalar(select(PlanRow)))
        # One venue id per instruction (a late fill can be adopted by a new command).
        client_order_id = trigger_client_order_id(plan)
        assert client_order_id.startswith("AT") and len(client_order_id) == 32
    assert body == {
        "instId": "BTC-USDT",
        "marginMode": "isolated",
        "positionSide": "net",
        "side": "buy",
        "size": body["size"],
        "orderType": "trigger",
        "triggerPrice": "61000",
        "triggerPriceType": "last",
        "orderPrice": "-1",
        "clientOrderId": client_order_id,
        # Stepped exits off: one full target, attached like a bot market entry.
        "attachAlgoOrders": [
            {
                "slTriggerPrice": "60400",
                "slOrderPrice": "-1",
                "tpTriggerPrice": body["attachAlgoOrders"][0]["tpTriggerPrice"],
                "tpOrderPrice": "-1",
            }
        ],
    }
    assert Decimal(body["size"]) > 0
    row = world.row()
    assert row.state == "armed" and row.venue_algo_id == ALGO_ID
    assert row.plan is not None and row.plan["route"] == "venue"
    assert row.execution_command_id is not None
    # Claimed at arming: the coin is taken and the risk reserved while it rests.
    assert world.entry_claimed()
    assert world.reconcile() == "demo_trigger_resting"
    # Never watched: a restart's resume skips it (no watch_lost, no feed needed).
    assert world.inbound.ensure_watching() == 0
    assert world.row().state == "armed"
    # One position per coin: a second instruction is refused by the unchanged claim.
    second = world.send("long BTC @61500 sl 60900", update_id=2)
    assert second.startswith("Not armed:")
    assert "already open" in second
    assert len(world.venue.algo_posts) == 1


def test_trigger_at_last_price_is_refused_and_nothing_stays_claimed() -> None:
    venue = TriggerVenue(PRICE, leverage="10", margin_mode="isolated", refuse_code="102071")
    world = _world(venue=venue)
    reply = world.send("long BTC @61000 sl 60400")
    assert reply == "Not armed: the price is exactly at your level right now; use 'now'."
    assert world.row().state == "refused"
    assert not world.entry_claimed()  # rejected: reservation released at once
    venue.refuse_code = None
    assert "Resting on BloFin" in world.send("long BTC @61000 sl 60400", update_id=2)


def test_level_already_passed_is_refused_before_any_claim() -> None:
    world = _world()
    plan = _armed("long BTC @61000 sl 60400")
    world.venue.price = Decimal("61200")  # moved through the level since validation
    result = world.executor.arm(
        plan, instruction_id=UUID(int=7), risk_usd=Decimal("100"), stages=StageClock()
    )
    assert (result.state, result.reason) == ("refused", "trigger_level_passed")
    assert world.venue.algo_posts == []
    with world.factory() as session:
        assert session.scalar(select(func.count()).select_from(ExecutionCommand)) == 0


# ------------------------------------------------------------------- fill / adopt


def test_fill_is_adopted_by_the_governed_loop_and_the_owner_is_told() -> None:
    world = _world()
    world.send("long BTC @61000 sl 60400")
    world.clock.now = EVALUATED_AT + timedelta(minutes=5)
    world.venue.fire()
    world.clock.now = EVALUATED_AT + timedelta(minutes=6)
    # The governed loop finds BloFin's market order by its algo link (empty client id).
    reason = world.reconcile()
    assert reason == "demo_filled_protected", reason
    with world.factory() as session:
        trade = session.scalar(select(JournalTrade))
        assert trade is not None and trade.strategy_label == "Telegram instruction"
        assert trade.entry_price == Decimal("61000.5")
    # The Telegram side adopts it once, with BloFin's fill time.
    assert world.inbound.reconcile_venue_triggers() == 1
    assert world.replier.sent[-1].startswith(
        "✅ Entered at 61,000.5 (BloFin trigger, filled in 37 ms)"
    )
    row = world.row()
    assert row.state == "entered" and row.latency_ms.get("venue_fill_ms") == 37
    assert world.inbound.reconcile_venue_triggers() == 0  # never twice


def test_attached_stop_closing_the_trade_is_proven_by_its_source_order() -> None:
    world = _world()
    world.send("long BTC @61000 sl 60400")
    world.clock.now = EVALUATED_AT + timedelta(minutes=5)
    world.venue.fire()
    world.clock.now = EVALUATED_AT + timedelta(minutes=6)
    assert world.reconcile() == "demo_filled_protected"
    world.venue.closed_by_stop = True
    world.clock.now = EVALUATED_AT + timedelta(minutes=8)
    assert world.reconcile() == "demo_closed_reconciled"
    assert not world.entry_claimed()


def test_restart_mid_fire_adopts_from_the_venue_and_never_double_enters() -> None:
    world = _world()
    world.send("long BTC @61000 sl 60400")
    # The worker is down when the price touches the level; BloFin fills anyway.
    world.clock.now = EVALUATED_AT + timedelta(minutes=5)
    world.venue.fire()
    restarted = world.restart()
    restarted.clock.now = EVALUATED_AT + timedelta(minutes=7)
    assert restarted.inbound.ensure_watching() == 0  # nothing to watch, nothing failed
    assert restarted.inbound.reconcile_venue_triggers() == 1
    assert restarted.row().state == "entered"
    assert "BloFin trigger, filled in 37 ms" in restarted.replier.sent[-1]
    assert len(world.venue.algo_posts) == 1 and world.venue.post_count == 0


# ------------------------------------------------------------------- cancel


def test_owner_cancel_cancels_on_blofin_reads_back_and_releases_the_claim() -> None:
    world = _world()
    world.send("long BTC @61000 sl 60400")
    reply = world.send("cancel BTC", update_id=2)
    assert reply.startswith("Cancelled: BTC long, rises to 61000 (on BloFin)")
    assert world.venue.algo_cancels == [
        {"instId": "BTC-USDT", "algoId": ALGO_ID, "orderType": "trigger"}
    ]
    assert world.venue.algo_state == "canceled"
    assert world.row().state == "cancelled"
    assert not world.entry_claimed()
    # The coin is free again for a new instruction.
    assert "Resting on BloFin" in world.send("long BTC @61000 sl 60400", update_id=3)


def test_cancel_racing_the_fire_adopts_the_fill() -> None:
    world = _world()
    world.send("long BTC @61000 sl 60400")
    world.venue.fire_on_cancel = True
    world.clock.now = EVALUATED_AT + timedelta(minutes=5)
    reply = world.send("cancel BTC", update_id=2)
    assert "Too late to cancel, it already triggered" in reply
    assert any(text.startswith("✅ Entered at 61,000.5") for text in world.replier.sent)
    assert world.row().state == "entered"
    assert world.entry_claimed()  # the governed loop owns the position now


def test_kill_switch_cancels_resting_triggers_from_both_sides() -> None:
    world = _world()
    world.send("long BTC @61000 sl 60400")
    with world.factory() as session:
        KillSwitchService(session, AuditService(session), world.settings).activate(
            organization_id=ORG,
            actor_user_id=USER,
            payload=KillSwitchMutationRequest(confirm=True, reason="Simulated operator stop"),
        )
        session.commit()
    # The governed loop (runs despite the kill switch) cancels it on BloFin...
    assert world.reconcile() == "demo_trigger_cancel_canceled"
    assert world.venue.algo_state == "canceled"
    # ...and its next pass releases the claim.
    assert world.reconcile() == "demo_cancelled_unfilled"
    assert not world.entry_claimed()
    # The Telegram runtime (lease held, kill switch on) closes the row and says why.
    assert world.inbound.cancel_venue_triggers("kill_switch") == 1
    assert world.replier.sent[-1].startswith(
        "Cancelled on BloFin: the kill switch is on. Nothing entered."
    )
    assert world.row().state == "cancelled" and world.row().reason == "kill_switch"


def test_kill_switch_from_the_telegram_side_alone_cancels_and_releases() -> None:
    world = _world()
    world.send("long BTC @61000 sl 60400")
    with world.factory() as session:
        KillSwitchService(session, AuditService(session), world.settings).activate(
            organization_id=ORG,
            actor_user_id=USER,
            payload=KillSwitchMutationRequest(confirm=True, reason="Simulated operator stop"),
        )
        session.commit()
    # Each sweep reads the hold first: the kill switch cancels every resting trigger.
    assert world.inbound.reconcile_venue_triggers() == 1
    assert world.venue.algo_state == "canceled"
    assert world.row().state == "cancelled"
    assert not world.entry_claimed()


def test_expiry_cancels_on_blofin() -> None:
    world = _world()
    world.send("long BTC @61000 sl 60400 exp 1h")
    world.clock.now = EVALUATED_AT + timedelta(hours=1, minutes=1)
    assert world.inbound.sweep_expired() == 1
    assert world.venue.algo_state == "canceled"
    assert world.row().state == "expired"
    assert world.replier.sent[-1].endswith("Removed from BloFin.")
    assert not world.entry_claimed()


def test_governed_loop_cancels_after_the_plan_expires() -> None:
    world = _world()
    world.send("long BTC @61000 sl 60400 exp 1h")
    world.clock.now = EVALUATED_AT + timedelta(hours=1, minutes=1)
    assert world.reconcile() == "demo_trigger_cancel_canceled"
    assert world.reconcile() == "demo_cancelled_unfilled"
    assert not world.entry_claimed()


def test_flag_off_cancels_the_resting_trigger() -> None:
    world = _world()
    world.send("long BTC @61000 sl 60400")
    world.settings = world.settings.model_copy(
        update={"telegram_trade_venue_triggers_enabled": False}
    )
    assert world.reconcile() == "demo_trigger_cancel_canceled"


def test_ladder_trigger_attaches_only_the_stop() -> None:
    world = _world(governed_demo_partial_exits_enabled=True, governed_demo_ladder_backup_stop=True)
    reply = world.send("long BTC @61000 sl 60400 tp 61700 tp 62400")
    assert "Resting on BloFin" in reply, reply
    attached = world.venue.algo_posts[0]["attachAlgoOrders"]
    # The bot's ladder manages the targets; only the stop rides on the trigger.
    assert attached == [{"slTriggerPrice": "60400", "slOrderPrice": "-1"}]


def test_ladder_trade_closed_by_the_attached_stop_is_proven() -> None:
    """The attached stop fired before the bot's backup stop replaced it: still ours."""

    world = _world(governed_demo_partial_exits_enabled=True, governed_demo_ladder_backup_stop=True)
    world.send("long BTC @61000 sl 60400 tp 61700 tp 62400")
    world.clock.now = EVALUATED_AT + timedelta(minutes=5)
    world.venue.fire()
    world.venue.closed_by_stop = True
    world.clock.now = EVALUATED_AT + timedelta(minutes=8)
    assert world.reconcile() == "demo_closed_reconciled"
    assert not world.entry_claimed()


def test_attached_stop_is_cancelled_once_the_backup_stop_rests() -> None:
    from app.db.models import TradePlanRevision as PlanRow
    from app.db.models import VenueSubmitEffect
    from app.services.mappers.trade_plan_mapper import trade_plan_revision_to_schema

    world = _world(governed_demo_partial_exits_enabled=True, governed_demo_ladder_backup_stop=True)
    world.send("long BTC @61000 sl 60400 tp 61700 tp 62400")
    world.clock.now = EVALUATED_AT + timedelta(minutes=5)
    world.venue.fire()
    world.clock.now = EVALUATED_AT + timedelta(minutes=6)
    with world.factory() as session:
        plan = trade_plan_revision_to_schema(session.scalar(select(PlanRow)))
        client_order_id = session.scalar(select(VenueSubmitEffect.client_order_id))
    evidence = world.provider.reconcile(plan=plan, client_order_id=client_order_id)
    assert evidence is not None and evidence.native_tpsl_id == TPSL_ID
    assert evidence.order_id == FIRED_ORDER and evidence.protected
    backup: list[object] = [None]

    class _Ladder:
        def backup_stop(self) -> object:
            return backup[0]

    world.provider.partial_exit_venue = lambda *_a, **_k: _Ladder()  # type: ignore[method-assign]
    loop = world.loop()
    loop._retire_trigger_stop(plan, evidence)
    assert not world.venue.tpsl_cancelled  # no backup stop yet: the attached one stays
    backup[0] = ("bs-1", Decimal("60400"))
    loop._retire_trigger_stop(plan, evidence)
    assert world.venue.tpsl_cancelled  # one stop per trade, as for a bot ladder


def test_process_dying_mid_arming_leaves_no_orphan_trigger() -> None:
    """The order rested but the process died before the row was armed and answered."""

    world = _world()
    claim = world.inbound.claim_update(99)
    assert claim is not None
    store = InstructionStore(world.factory)
    identity = store.claim_update(
        instruction_id=claim.instruction_id,
        organization_id=ORG,
        user_id=USER,
        bot_id="bot",
        update_id=99,
        message_id=None,
        received_at=world.clock(),
        raw_text="long BTC @61000 sl 60400",
    )
    assert identity is not None
    result = world.executor.arm(
        _armed("long BTC @61000 sl 60400"),
        instruction_id=identity,
        risk_usd=Decimal("100"),
        stages=StageClock(),
    )
    assert result.state == "armed" and result.route == "venue"
    # (crash here: _after_arm never ran, the row stays ``received``)
    assert world.reconcile() == "demo_trigger_resting"  # an arming may still be finishing
    world.clock.now = EVALUATED_AT + timedelta(minutes=3)
    assert world.reconcile() == "demo_trigger_cancel_canceled"
    assert world.reconcile() == "demo_cancelled_unfilled"
    assert not world.entry_claimed()


# ------------------------------------------------------------------- review of #662


def test_busy_coin_pages_every_history_and_still_adopts_and_closes() -> None:
    """150 other orders and algo orders on the coin since arming (pages of 100)."""

    world = _world()
    world.venue.noise = 150
    world.send("long BTC @61000 sl 60400")
    world.clock.now = EVALUATED_AT + timedelta(minutes=5)
    world.venue.fire()
    world.clock.now = EVALUATED_AT + timedelta(minutes=6)
    assert world.reconcile() == "demo_filled_protected"
    assert world.inbound.reconcile_venue_triggers() == 1
    assert world.row().state == "entered"
    # The exit proof starts at the fired order, so the earlier activity is not read.
    world.venue.closed_by_stop = True
    world.clock.now = EVALUATED_AT + timedelta(minutes=8)
    assert world.reconcile() == "demo_closed_reconciled"


def test_outside_data_mode_levels_are_watched_by_the_bot() -> None:
    world = _world(governed_demo_data_mode_enabled=False)
    assert not world.executor.venue_route(_armed("long BTC @61000 sl 60400"))
    assert not world.executor.venue_route(_armed("long BTC @59000 sl 58500 instant"))


def test_attached_stop_is_matched_by_source_order_not_by_the_attach_id() -> None:
    world = _world()
    world.send("long BTC @61000 sl 60400")
    world.clock.now = EVALUATED_AT + timedelta(minutes=5)
    world.venue.fire()
    world.clock.now = EVALUATED_AT + timedelta(minutes=6)
    assert world.venue.fired is not None
    assert world.venue.fired["attachAlgoOrders"][0]["tpslId"] == ATTACH_ID != TPSL_ID
    # Protected: the resting TP/SL (another id) is linked by its sourceOrderId.
    assert world.reconcile() == "demo_filled_protected"


def test_lost_order_algo_response_that_never_landed_is_released_after_the_send_window() -> None:
    world = _world()
    world.venue.algo_post = "lost"
    reply = world.send("long BTC @61000 sl 60400")
    assert "BloFin has not confirmed it yet" in reply
    assert world.row().state == "armed" and world.entry_claimed()
    # Absence alone proves nothing yet: the row is kept and the claim held.
    assert world.inbound.reconcile_venue_triggers() == 0
    assert world.send("cancel BTC", update_id=2).endswith("Try again.")
    assert world.row().state == "armed"
    world.clock.now = EVALUATED_AT + timedelta(minutes=2)
    assert world.reconcile() == "demo_ambiguous_operator_hold"
    # Dispatch + 10 s + the 5 min venue margin, not the instruction's expiry.
    world.clock.now = EVALUATED_AT + timedelta(minutes=6)
    assert world.reconcile() == "demo_venue_absent_retired"
    assert not world.entry_claimed()
    assert world.inbound.reconcile_venue_triggers() == 1
    assert world.row().state == "cancelled" and world.row().reason == "venue_absent"
    assert "BloFin never received the order" in world.replier.sent[-1]


def test_lost_order_algo_response_that_landed_is_adopted() -> None:
    world = _world()
    world.venue.algo_post = "lost_landed"
    world.send("long BTC @61000 sl 60400")
    assert world.row().venue_algo_id is None
    assert world.reconcile() == "demo_trigger_resting"
    world.inbound.reconcile_venue_triggers()
    assert world.row().venue_algo_id == ALGO_ID
    world.clock.now = EVALUATED_AT + timedelta(minutes=10)
    assert world.reconcile() == "demo_trigger_resting"  # never released while it rests


def test_crash_between_claim_and_post_is_retired_after_the_window() -> None:
    world = _world()

    def crash(*_args: object, **_kwargs: object) -> bool:
        raise RuntimeError("worker died before the POST")

    world.executor._dispatch = crash  # type: ignore[method-assign]
    reply = world.send("long BTC @61000 sl 60400")
    assert reply.startswith("Not armed:")
    assert world.venue.algo_posts == [] and world.entry_claimed()
    world.clock.now = EVALUATED_AT + timedelta(minutes=6)
    assert world.reconcile() == "demo_orphan_retired"
    assert not world.entry_claimed()


def test_fill_beyond_the_stop_is_closed_at_once_and_the_owner_is_told() -> None:
    world = _world()
    world.send("long BTC @61000 sl 60400")
    world.venue.fill_price = "60350"  # a gap through level and stop
    world.clock.now = EVALUATED_AT + timedelta(minutes=5)
    world.venue.fire()
    world.clock.now = EVALUATED_AT + timedelta(minutes=6)
    assert world.reconcile() == "demo_trigger_fill_beyond_stop_closing"
    assert len(world.venue.closes) == 1
    close = world.venue.closes[0]
    assert close["side"] == "sell" and close["reduceOnly"] == "true"
    assert close["size"] == world.venue.algo["size"]  # type: ignore[index]
    world.clock.now = EVALUATED_AT + timedelta(minutes=8)
    assert world.reconcile() == "demo_closed_reconciled"  # the exit proof takes it on
    assert len(world.venue.closes) == 1
    world.inbound.reconcile_venue_triggers()
    assert "beyond your stop 60400" in world.replier.sent[-1]
    assert "The bot is closing it now." in world.replier.sent[-1]


def test_fill_past_the_zone_keeps_the_trade_and_reports_the_actual_r() -> None:
    world = _world()
    world.send("long BTC @61000 sl 60400")
    world.venue.fill_price = "61400"  # past the 0.3% allowance, still above the stop
    world.clock.now = EVALUATED_AT + timedelta(minutes=5)
    world.venue.fire()
    world.clock.now = EVALUATED_AT + timedelta(minutes=6)
    assert world.reconcile() == "demo_filled_protected"
    assert world.venue.closes == []
    world.inbound.reconcile_venue_triggers()
    text = world.replier.sent[-1]
    assert "The fill slipped past your planned entry." in text
    assert "Your stop is now 1.28R away (planned 1R)." in text


# ------------------------------------------------------------------- re-review of #662


def test_beyond_stop_close_is_not_resent_after_a_restart() -> None:
    world = _world()
    world.send("long BTC @61000 sl 60400")
    world.venue.fill_price = "60350"
    world.venue.close_fills = False  # accepted, not filled yet: the position is still open
    world.clock.now = EVALUATED_AT + timedelta(minutes=5)
    world.venue.fire()
    world.clock.now = EVALUATED_AT + timedelta(minutes=6)
    assert world.reconcile() == "demo_trigger_fill_beyond_stop_closing"
    # The process restarts; the attempt is a stored audit event, not process memory.
    restarted = world.restart()
    restarted.clock.now = EVALUATED_AT + timedelta(minutes=7)
    assert restarted.reconcile() == "demo_filled_protected"
    assert len(world.venue.closes) == 1


def test_stop_firing_first_means_no_slippage_close() -> None:
    world = _world()
    world.send("long BTC @61000 sl 60400")
    world.venue.fill_price = "60350"
    world.clock.now = EVALUATED_AT + timedelta(minutes=5)
    world.venue.fire()
    world.venue.closed_by_stop = True  # BloFin's attached stop fired at once
    world.clock.now = EVALUATED_AT + timedelta(minutes=8)
    assert world.reconcile() == "demo_closed_reconciled"
    assert world.venue.closes == []


def test_history_reads_start_before_the_plan_for_clock_skew() -> None:
    world = _world()
    world.venue.skew_ms = 2000  # BloFin stamps the trigger 2 s before our plan starts
    world.send("long BTC @61000 sl 60400")
    assert world.send("cancel BTC", update_id=2).startswith("Cancelled:")
    assert world.venue.algo_state == "canceled" and world.row().state == "cancelled"


def test_a_slow_send_past_the_window_never_posts() -> None:
    from app.services.venue_submit_dispatcher import VenueSubmitDispatcher

    world = _world()
    submit = world.provider.submit
    gate = VenueSubmitDispatcher._verify_demo_send_gate

    def slow_submit(**kwargs: object) -> str:
        world.clock.now += timedelta(seconds=4)  # the arming snapshot is not reused
        return submit(**kwargs)  # type: ignore[arg-type]

    def slow_gate(self: VenueSubmitDispatcher, **kwargs: object) -> None:
        world.clock.now += timedelta(seconds=7)  # authorized + 11 s; quote only 7 s old
        gate(self, **kwargs)  # type: ignore[arg-type]

    world.provider.submit = slow_submit  # type: ignore[method-assign]
    VenueSubmitDispatcher._verify_demo_send_gate = slow_gate  # type: ignore[method-assign]
    try:
        world.send("long BTC @61000 sl 60400")
    finally:
        VenueSubmitDispatcher._verify_demo_send_gate = gate  # type: ignore[method-assign]
    assert world.venue.algo_posts == []


def _released_after_lost_response(world: World, text: str = "long BTC @61000 sl 60400") -> None:
    world.venue.algo_post = "lost"
    world.send(text)
    world.clock.now = EVALUATED_AT + timedelta(minutes=6)
    assert world.reconcile() == "demo_venue_absent_retired"
    assert not world.entry_claimed()
    # The order lands on BloFin after all.
    body = world.venue.algo_posts[0]
    world.venue.algo = {**body, "algoId": ALGO_ID, "createTime": _ms(EVALUATED_AT)}
    world.venue.algo_state = "live"


def test_a_late_trigger_found_resting_is_cancelled() -> None:
    world = _world()
    _released_after_lost_response(world)
    with world.factory() as session:
        outcomes = world.loop().sweep_released_triggers(session, force=True)
    assert outcomes == ("demo_late_trigger_cancelled",)
    assert world.venue.algo_state == "canceled"
    with world.factory() as session:  # handled once
        assert world.loop().sweep_released_triggers(session, force=True) == ()
    assert not world.entry_claimed()


def test_a_late_trigger_that_filled_is_adopted_with_a_new_claim() -> None:
    world = _world()
    _released_after_lost_response(world)
    world.clock.now = EVALUATED_AT + timedelta(minutes=7)
    world.venue.fire()
    world.clock.now = EVALUATED_AT + timedelta(minutes=8)
    with world.factory() as session:
        outcomes = world.loop().sweep_released_triggers(session, force=True)
    assert outcomes == ("demo_late_trigger_adopted",)
    assert world.entry_claimed()
    # The new command reads the same BloFin order (one venue id per instruction).
    assert world.reconcile(latest=True) == "demo_filled_protected"
    with world.factory() as session:
        trade = session.scalar(select(JournalTrade))
        assert trade is not None and trade.strategy_label == "Telegram instruction"
    assert world.venue.closes == []


def test_turning_data_mode_off_cancels_resting_triggers() -> None:
    world = _world()
    world.send("long BTC @61000 sl 60400")
    world.settings = world.settings.model_copy(update={"governed_demo_data_mode_enabled": False})
    assert world.reconcile() == "demo_trigger_cancel_canceled"
    world.executor._settings = world.settings
    assert world.executor.venue_hold_reason() == "venue_triggers_disabled"


# ------------------------------------------------------------------- third review of #662


def test_a_late_fill_sweep_that_crashed_resumes_the_same_claim() -> None:
    from app.db.models import TradePlanRevision as PlanRow

    world = _world()
    _released_after_lost_response(world)
    world.clock.now = EVALUATED_AT + timedelta(minutes=7)
    world.venue.fire()
    world.clock.now = EVALUATED_AT + timedelta(minutes=8)
    loop = world.loop()

    def crash(*_args: object, **_kwargs: object) -> str:
        raise RuntimeError("worker died after the claim, before the outcome was stored")

    resolved = loop._late_resolved
    loop._late_resolved = crash  # type: ignore[method-assign]
    with world.factory() as session:
        assert loop.sweep_released_triggers(session, force=True) == ()
    loop._late_resolved = resolved  # type: ignore[method-assign]
    with world.factory() as session:
        assert loop.sweep_released_triggers(session, force=True) == ("demo_late_trigger_adopted",)
    with world.factory() as session:
        # One late plan and one late command: the second sweep resumed the first.
        assert session.scalar(select(func.count()).select_from(PlanRow)) == 2
        assert session.scalar(select(func.count()).select_from(ExecutionCommand)) == 2
    assert world.reconcile(latest=True) == "demo_filled_protected"


def test_the_sweep_still_runs_just_after_the_instruction_expires() -> None:
    world = _world()
    _released_after_lost_response(world, "long BTC @61000 sl 60400 exp 1h")
    world.clock.now = EVALUATED_AT + timedelta(hours=1, minutes=3)  # expired 3 min ago
    with world.factory() as session:
        assert world.loop().sweep_released_triggers(session, force=True) == (
            "demo_late_trigger_cancelled",
        )
    assert world.venue.algo_state == "canceled"


def test_a_blocked_late_fill_closes_only_its_own_quantity() -> None:
    world = _world()
    _released_after_lost_response(world)
    world.venue.other_position = 300  # another trade holds the same coin
    world.clock.now = EVALUATED_AT + timedelta(minutes=7)
    world.venue.fire()
    world.clock.now = EVALUATED_AT + timedelta(minutes=8)
    with world.factory() as session:  # the fresh claim is refused (kill switch on)
        KillSwitchService(session, AuditService(session), world.settings).activate(
            organization_id=ORG,
            actor_user_id=USER,
            payload=KillSwitchMutationRequest(confirm=True, reason="Simulated operator stop"),
        )
        session.commit()
    with world.factory() as session:
        assert world.loop().sweep_released_triggers(session, force=True) == (
            "demo_late_trigger_closed",
        )
    assert len(world.venue.closes) == 1
    close = world.venue.closes[0]
    assert close["reduceOnly"] == "true" and close["side"] == "sell"
    assert close["size"] == world.venue.algo["size"]  # type: ignore[index]  # not 300 more
    with world.factory() as session:  # handled once; never closed twice
        assert world.loop().sweep_released_triggers(session, force=True) == ()
    assert len(world.venue.closes) == 1
