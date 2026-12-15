"""Nested limit entry on the governed BloFin demo (GOVERNED_DEMO_NESTED_LIMIT_ENTRY).

The order rests at the signal price until the signal expires; unfilled means no trade.
Owner approval 9 Dec 2026; docs/blofin_limit_entries.md. Fake venue only: no BloFin call.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.db.models import (
    AuditLog,
    BotRiskSettings,
    ExecutionAccount,
    ExecutionCommand,
    JournalTrade,
    Organization,
    RiskReservation,
    TradePlanRevision,
    User,
)
from app.providers.exchange.blofin_client import BloFinClient
from app.providers.exchange.demo_reconciliation import reconcile_native
from app.providers.exchange.governed_blofin import GovernedBloFinDemoProvider
from app.providers.exchange.governed_blofin_limit import (
    VenueLimit,
    limit_inputs,
    limit_price,
    limit_sized_contracts,
    venue_limit,
)
from app.schemas.common import JournalTradeStatus, TradeDirection
from app.schemas.execution_protocol import RiskReservationReleaseState
from app.schemas.nested_continuation import NestedContinuationSpec
from app.schemas.risk import KillSwitchMutationRequest
from app.schemas.trade_plan import CalculationInput, EntrySide
from app.services import demo_leverage_config
from app.services.audit_service import AuditService
from app.services.demo_account_history import has_demo_entry_history
from app.services.demo_limit_entry import FILLED, PLACED, UNFILLED, page_text
from app.services.governed_blofin_demo import GovernedBloFinDemoLoop
from app.services.mappers.trade_plan_mapper import trade_plan_revision_to_schema
from app.services.risk.kill_switch import KillSwitchService
from app.signal_fusion.memory import FrozenClock
from tests import test_strategy_brain_nested as nested
from tests.support.postgres_persistence import phase7_plan_session_factory, requires_postgres
from tests.test_governed_blofin_demo import demo_settings, seed_band_ledger_headroom
from tests.test_governed_demo_lifecycle import ClosingVenue
from tests.test_watcher_paper_runtime import ORG, USER

REST_UNTIL = datetime(2026, 12, 9, 14, 0, tzinfo=UTC)


def _inputs(price: str = "61000.5") -> list[CalculationInput]:
    return [
        CalculationInput.model_validate(row)
        for row in limit_inputs(
            signal_close=Decimal("61000.54"), price=Decimal(price), rest_until=REST_UNTIL
        )
    ]


def _plan(inputs: list[CalculationInput], schema: str = "CanonicalTradePlanContentV1") -> Any:
    return SimpleNamespace(schema_version=schema, calculation_inputs=inputs)


# --- plan terms -------------------------------------------------------------------------


def test_flag_is_off_by_default_and_strict() -> None:
    assert Settings(_env_file=None).governed_demo_nested_limit_entry is False
    assert Settings(_env_file=None, governed_demo_nested_limit_entry="true")
    with pytest.raises(ValueError):
        Settings(_env_file=None, governed_demo_nested_limit_entry="yes")


def test_limit_price_rounds_to_the_tick_never_worse_than_the_signal() -> None:
    tick = Decimal("0.1")
    assert limit_price(Decimal("61000.57"), tick, is_long=True) == Decimal("61000.5")
    assert limit_price(Decimal("61000.51"), tick, is_long=False) == Decimal("61000.6")
    assert limit_price(Decimal("61000.5"), tick, is_long=True) == Decimal("61000.5")


def test_plan_carries_the_limit_as_hash_bound_inputs() -> None:
    limit = venue_limit(_plan(_inputs()))
    assert limit == VenueLimit(Decimal("61000.5"), REST_UNTIL)
    # Other plans (no inputs, a Telegram instruction plan) are market entries.
    assert venue_limit(_plan([])) is None
    assert venue_limit(_plan(_inputs(), "OwnerInstructionTradePlanV1")) is None
    # Half a limit, or two, is never guessed at.
    with pytest.raises(ValueError):
        venue_limit(_plan(_inputs()[:1]))
    with pytest.raises(ValueError):
        venue_limit(_plan([*_inputs(), *_inputs()]))


def test_limit_sizing_uses_the_limit_price_not_book_depth() -> None:
    size = limit_sized_contracts(
        Decimal("100"),
        stop=Decimal("99"),
        risk=Decimal("100"),
        allowance=Decimal("0.001"),
        multiplier=Decimal("1"),
        lot=Decimal("0.01"),
        maximum=Decimal("1000"),
    )
    # 100 / (1 + 0.1) = 90.909... -> 90.90 contracts.
    assert size == Decimal("90.90")


# --- pages ------------------------------------------------------------------------------


def test_pages_are_short_plain_and_carry_no_ids() -> None:
    plan = SimpleNamespace(execution_instrument="BTC-USDT", side=EntrySide.BUY)
    limit = VenueLimit(Decimal("61000.5"), REST_UNTIL)
    assert page_text(PLACED, plan, limit, {}) == (
        "Limit entry placed: BTC long at 61000.5. It rests on BloFin until 09 Dec 14:00 UTC."
    )
    assert page_text(FILLED, plan, limit, {"average_price": "61000.5", "partial": "false"}) == (
        "Limit entry filled: BTC long at 61000.5, filled at 61000.5."
    )
    assert page_text(UNFILLED, plan, limit, {"reason": "expired"}) == (
        "Limit entry expired unfilled: BTC long at 61000.5. No trade."
    )
    short = SimpleNamespace(execution_instrument="ETH-USDT", side=EntrySide.SELL)
    assert page_text(UNFILLED, short, limit, {"reason": "kill_switch_active"}) == (
        "Limit entry cancelled unfilled: ETH short at 61000.5 (the kill switch is on). No trade."
    )


# --- reconciliation reads ---------------------------------------------------------------


def _read(order: dict[str, Any], tpsl: list[dict[str, Any]], fills: list[dict[str, Any]]) -> Any:
    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        data: object = (
            [order]
            if path.endswith("order-detail")
            else tpsl
            if path.endswith("orders-tpsl-pending")
            else fills
        )
        return httpx.Response(200, json={"code": "0", "data": data})

    return BloFinClient(
        base_url="https://demo-trading-openapi.blofin.com",
        api_key="simulated-key",
        api_secret="simulated-secret",
        api_passphrase="simulated-pass",
        transport=httpx.MockTransport(handle),
        sleeper=lambda _: None,
    )


def _limit_plan(ladder: bool) -> Any:
    target = SimpleNamespace(price=SimpleNamespace(value=Decimal("120")), quantity_fraction=1)
    exits = SimpleNamespace(
        margin_assumption_id="configured-demo-leverage",
        stop=SimpleNamespace(value=Decimal("90")),
        targets=(target, target) if ladder else (target,),
        runner=SimpleNamespace(enabled=False),
    )
    return SimpleNamespace(
        schema_version="CanonicalTradePlanContentV1",
        calculation_inputs=[
            CalculationInput.model_validate(row)
            for row in limit_inputs(
                signal_close=Decimal("100"), price=Decimal("100"), rest_until=REST_UNTIL
            )
        ],
        risk_and_exits=exits,
        margin_mode=SimpleNamespace(value="isolated"),
        side=EntrySide.BUY,
        quantity=SimpleNamespace(value=Decimal("2")),
        execution_instrument="BTC-USDT",
        valid_from=REST_UNTIL - timedelta(hours=2),
    )


_CREATED = str(int((REST_UNTIL - timedelta(hours=1)).timestamp() * 1000))
_FILLED_AT = str(int((REST_UNTIL - timedelta(minutes=30)).timestamp() * 1000))


def _order(**changes: str) -> dict[str, Any]:
    return {
        "orderId": "o-1",
        "clientOrderId": "c-1",
        "instId": "BTC-USDT",
        "side": "buy",
        "size": "2",
        "price": "100",
        "positionSide": "net",
        "marginMode": "isolated",
        "orderType": "limit",
        "filledSize": "2",
        "state": "filled",
        "createTime": _CREATED,
        **changes,
    }


_FILL = {
    "orderId": "o-1",
    "tradeId": "t-1",
    "instId": "BTC-USDT",
    "side": "buy",
    "positionSide": "net",
    "fillSize": "2",
    "fillPrice": "100",
    "fee": "0.04",
    "feeCurrency": "USDT",
    "ts": _FILLED_AT,
}
# BloFin rests the attached stop after the fill: blank client id, linked by sourceOrderId.
_ATTACHED_STOP = {
    "tpslId": "t-9",
    "sourceOrderId": "o-1",
    "clientOrderId": "",
    "instId": "BTC-USDT",
    "side": "sell",
    "positionSide": "net",
    "marginMode": "isolated",
    "state": "live",
    "reduceOnly": "true",
    "slTriggerPrice": "90",
    "slOrderPrice": "-1",
    "size": "2",
    "createTime": _FILLED_AT,
}


def _evidence(order: dict[str, Any], tpsl: list[dict[str, Any]], ladder: bool = True) -> Any:
    fills = [_FILL] if Decimal(order["filledSize"]) else []
    return reconcile_native(
        _read(order, tpsl, fills),
        plan=_limit_plan(ladder),
        client_order_id="c-1",
        clock=lambda: REST_UNTIL,
    )


def test_a_filled_limit_links_its_attached_stop_by_source_order() -> None:
    evidence = _evidence(_order(), [_ATTACHED_STOP])
    assert evidence.status == "filled" and evidence.protected
    assert evidence.native_tpsl_id == "t-9"
    assert [fill.price for fill in evidence.fills] == [Decimal("100")]


def test_a_resting_limit_reads_live_with_no_fill() -> None:
    evidence = _evidence(_order(filledSize="0", state="live"), [])
    assert evidence.status == "live" and not evidence.fills and not evidence.protected


@pytest.mark.parametrize("changes", [{"orderType": "market"}, {"price": "100.1"}])
def test_an_order_that_is_not_the_planned_limit_is_refused(changes: dict[str, str]) -> None:
    from app.providers.exchange.demo_reconciliation import DemoReconciliationError

    with pytest.raises(DemoReconciliationError):
        _evidence(_order(**changes), [_ATTACHED_STOP])


def test_a_stop_from_another_order_is_not_this_entrys_protection() -> None:
    evidence = _evidence(_order(), [{**_ATTACHED_STOP, "sourceOrderId": "o-2"}])
    assert not evidence.protected


# --- governed demo loop (Postgres) ------------------------------------------------------


@dataclass
class LimitVenue(ClosingVenue):
    """A BloFin demo that rests the limit: ``state`` decides what the order shows."""

    state: str = "live"
    cancels: int = 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        endpoint = request.url.path.rsplit("/", 1)[1]
        if request.method == "POST" and endpoint == "cancel-order":
            assert self.order is not None
            self.cancels += 1
            self.state = {"live": "canceled", "partial": "partial_cancel"}.get(
                self.state, self.state
            )
            if self.state == "partial_cancel":
                self.behavior = "partial_cancel"  # the exit history shows it cancelled
            return httpx.Response(200, json={"code": "0", "data": [{"orderId": "demo-1"}]})
        if endpoint == "order-detail" and self.order is not None:
            row = {
                **self.order,
                "orderId": "demo-1",
                "filledSize": self.filled,
                "state": {"partial": "partially_filled", "partial_cancel": "canceled"}.get(
                    self.state, self.state
                ),
                "createTime": self.quote_ts,
            }
            return httpx.Response(200, json={"code": "0", "data": [row]})
        if endpoint == "fills-history" and request.url.params.get("orderId") == "demo-1":
            assert self.order is not None
            data = [
                {
                    "orderId": "demo-1",
                    "tradeId": "fill-1",
                    "instId": self.order["instId"],
                    "side": self.order["side"],
                    "positionSide": "net",
                    "fillPrice": self.order["price"],
                    "fillSize": self.filled,
                    "fee": "0.01",
                    "feeCurrency": "USDT",
                    "ts": self.quote_ts,
                }
            ]
            return httpx.Response(
                200, json={"code": "0", "data": data if Decimal(self.filled) else []}
            )
        if endpoint == "orders-tpsl-pending" and not self.exited and self.order is not None:
            data = (
                [
                    {
                        **self.order,
                        "tpslId": "protect-1",
                        "sourceOrderId": "demo-1",
                        "clientOrderId": "",
                        "side": self.opposite,
                        "reduceOnly": "true",
                        "size": self.filled,
                        "state": "live",
                        "createTime": self.quote_ts,
                    }
                ]
                if Decimal(self.filled)
                else []
            )
            return httpx.Response(200, json={"code": "0", "data": data})
        return super().handle(request)

    @property
    def filled(self) -> str:
        assert self.order is not None
        size = Decimal(self.order["size"])
        share = {"filled": 1, "partial": Decimal("0.5"), "partial_cancel": Decimal("0.5")}
        return str(size * share.get(self.state, 0))


def _world(monkeypatch: pytest.MonkeyPatch, direction: TradeDirection) -> SimpleNamespace:
    factory = phase7_plan_session_factory()
    session = factory()
    session.add_all(
        [
            Organization(id=ORG, name="Nested limit demo"),
            User(id=USER, email="nested-limit@example.com", hashed_password="unused"),
        ]
    )
    session.commit()
    original_approved, original_bars = nested.approved, nested.bars

    def approve_requested(db, org, user, spec=None):  # type: ignore[no-untyped-def]
        return original_approved(
            db, org, user, spec or NestedContinuationSpec(symbol="BTCUSDT", direction=direction)
        )

    def requested_bars(*args, **kwargs):  # type: ignore[no-untyped-def]
        return original_bars(*args, **{**kwargs, "bearish": direction is TradeDirection.SHORT})

    monkeypatch.setattr(nested, "approved", approve_requested)
    monkeypatch.setattr(nested, "bars", requested_bars)
    runtime, _held, _template, now = nested.nested_runtime_world((session, ORG, USER), monkeypatch)
    account = session.scalar(select(ExecutionAccount))
    settings = demo_settings(str(account.id)).model_copy(
        update={
            "governed_demo_nested_timeframes": ["15m", "30m", "1h"],
            "governed_demo_nested_min_stage": "N1",
            "governed_demo_nested_limit_entry": True,
            "governed_demo_data_mode_enabled": True,
            "risk_model_v2_enabled": True,
        }
    )
    seed_band_ledger_headroom(session, account.id)
    session.add(
        BotRiskSettings(
            id=1,
            risk_per_trade_pct=Decimal("1"),
            daily_stop_pct=Decimal("5"),
            leverage=2,
            margin_mode="isolated",
        )
    )
    session.commit()
    monkeypatch.setattr(
        demo_leverage_config,
        "load_demo_leverage_config",
        lambda *_a, **_k: demo_leverage_config.DemoLeverageConfig(2, "isolated", "account"),
    )
    price = Decimal(186 if direction is TradeDirection.SHORT else 114)
    venue = LimitVenue(price, quote_ts=str(int(now.timestamp() * 1000)))
    client = BloFinClient(
        base_url=settings.blofin_demo_rest_base_url,
        api_key="simulated-key",
        api_secret="simulated-secret",
        api_passphrase="simulated-pass",
        transport=httpx.MockTransport(venue.handle),
        sleeper=lambda _: None,
    )
    provider = GovernedBloFinDemoProvider(client, clock=lambda: now + timedelta(seconds=2))
    monkeypatch.setattr(GovernedBloFinDemoLoop, "_get_provider", lambda _: provider)
    runtime._settings = settings
    report = runtime.run_cycle()
    assert report.scans and venue.post_count == 1, report
    command = session.scalar(select(ExecutionCommand))
    plan = trade_plan_revision_to_schema(session.get(TradePlanRevision, command.revision_id))

    def loop(at: datetime) -> GovernedBloFinDemoLoop:
        # A fresh loop each time: what a worker restart sees (state from DB and BloFin).
        return GovernedBloFinDemoLoop(
            runtime._canonical_runtime, settings, FrozenClock(at), provider=provider
        )

    return SimpleNamespace(
        session=session,
        venue=venue,
        now=now,
        plan=plan,
        command=command,
        account=account,
        loop=loop,
    )


def _steps(world: SimpleNamespace) -> dict[str, dict[str, Any]]:
    world.session.expire_all()
    rows = world.session.scalars(
        select(AuditLog).where(AuditLog.resource_type == "demo_limit_entry")
    ).all()
    return {row.redacted_metadata["operation"]: row.redacted_metadata for row in rows}


def _open_entry(world: SimpleNamespace) -> bool:
    return has_demo_entry_history(world.session, organization_id=ORG, account_id=world.account.id)


@requires_postgres
@pytest.mark.parametrize("direction", [TradeDirection.LONG, TradeDirection.SHORT])
def test_limit_rests_then_fills_with_the_same_protection_and_closes(
    monkeypatch: pytest.MonkeyPatch, direction: TradeDirection
) -> None:
    world = _world(monkeypatch, direction)
    order, plan = world.venue.order, world.plan
    limit = venue_limit(plan)
    assert limit is not None and limit.rest_until > world.now
    # One plain limit at the signal close, with the stop and target attached.
    assert order["orderType"] == "limit" and order["price"] == str(limit.price)
    assert order["slTriggerPrice"] == str(plan.risk_and_exits.stop.value)
    assert order["tpTriggerPrice"] == str(plan.risk_and_exits.targets[0].price.value)
    assert plan.basis_policy.execution_price.value == limit.price
    # Resting: no trade yet, but it counts as this coin's open entry and keeps its risk.
    assert world.session.scalar(select(JournalTrade)) is None
    assert _open_entry(world)
    assert PLACED in _steps(world)
    later = world.now + timedelta(minutes=5)
    assert world.loop(later).reconcile_pending(world.session) == ("demo_limit_resting",)
    assert world.venue.cancels == 0
    # BloFin fills it (the worker could have been down): adopted like any entry.
    world.venue.state = "filled"
    assert world.loop(later).reconcile_pending(world.session) == ("demo_filled_protected",)
    trade = world.session.scalar(select(JournalTrade))
    assert trade.status is JournalTradeStatus.OPEN and trade.entry_price == limit.price
    filled = _steps(world)[FILLED]
    assert filled["partial"] == "false" and filled["after_expiry"] == "false"
    assert world.venue.post_count == 1  # never re-sent
    world.venue.exited = True
    assert world.loop(later).reconcile_pending(world.session) == ("demo_closed_reconciled",)
    assert not _open_entry(world)


@requires_postgres
def test_unfilled_limit_is_cancelled_at_the_signal_expiry_and_frees_the_coin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _world(monkeypatch, TradeDirection.LONG)
    limit = venue_limit(world.plan)
    assert limit is not None
    expired = limit.rest_until + timedelta(seconds=1)
    assert world.loop(expired).reconcile_pending(world.session) == ("demo_limit_cancel_requested",)
    assert world.venue.cancels == 1
    assert _open_entry(world)  # until BloFin shows it cancelled
    assert world.loop(expired).reconcile_pending(world.session) == ("demo_cancelled_unfilled",)
    steps = _steps(world)
    assert steps[UNFILLED]["reason"] == "expired" and FILLED not in steps
    assert world.session.scalar(select(JournalTrade)) is None
    assert not _open_entry(world)
    reservation = world.session.scalar(select(RiskReservation))
    assert reservation.release_state is RiskReservationReleaseState.RELEASED
    # Finished: never read again, never re-sent.
    assert world.loop(expired).reconcile_pending(world.session) == ()
    assert world.venue.post_count == 1 and world.venue.cancels == 1


@requires_postgres
def test_kill_switch_cancels_a_resting_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _world(monkeypatch, TradeDirection.LONG)
    KillSwitchService(
        world.session, AuditService(world.session), Settings(_env_file=None)
    ).activate(
        organization_id=ORG,
        actor_user_id=USER,
        payload=KillSwitchMutationRequest(confirm=True, reason="test"),
        source="test",
    )
    world.session.commit()
    later = world.now + timedelta(minutes=5)
    assert world.loop(later).reconcile_pending(world.session) == ("demo_limit_cancel_requested",)
    assert world.loop(later).reconcile_pending(world.session) == ("demo_cancelled_unfilled",)
    assert _steps(world)[UNFILLED]["reason"] == "kill_switch_active"
    assert not _open_entry(world)


@requires_postgres
def test_partial_fill_keeps_the_filled_part_and_cancels_the_rest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _world(monkeypatch, TradeDirection.LONG)
    world.venue.state = "partial"
    later = world.now + timedelta(minutes=5)
    assert world.loop(later).reconcile_pending(world.session) == ("demo_limit_cancel_requested",)
    assert world.venue.cancels == 1
    steps = _steps(world)
    assert steps[FILLED]["partial"] == "true"
    assert steps["limit_entry_cancel_requested"]["reason"] == "partial_fill"
    assert world.loop(later).reconcile_pending(world.session) == ("demo_cancelled_after_fill",)
    trade = world.session.scalar(select(JournalTrade))
    assert trade.status is JournalTradeStatus.OPEN
    assert _open_entry(world)  # the filled half is an open trade
    assert UNFILLED not in _steps(world)


# --- provider: the one POST and the cancel ---------------------------------------------


def _provider(requests: list[tuple[str, dict[str, Any]]], at: datetime) -> Any:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            requests.append((request.url.path, json.loads(request.content)))
            return httpx.Response(
                200, json={"code": "0", "data": [{"orderId": "o-1", "clientOrderId": "c-1"}]}
            )
        if request.url.path.endswith("query-apikey"):
            return httpx.Response(200, json={"code": "0", "data": {"readOnly": 0}})
        raise AssertionError(request.url.path)

    client = BloFinClient(
        base_url="https://demo-trading-openapi.blofin.com",
        api_key="simulated-key",
        api_secret="simulated-secret",
        api_passphrase="simulated-pass",
        transport=httpx.MockTransport(handle),
        sleeper=lambda _: None,
    )
    return GovernedBloFinDemoProvider(client, clock=lambda: at)


def _sendable(plan: Any, at: datetime) -> Any:
    plan.basis_policy = SimpleNamespace(
        execution_price=SimpleNamespace(value=Decimal("100")),
        evidence_price=SimpleNamespace(value=Decimal("100.05")),
        tolerance_bps=Decimal("20"),
    )
    plan.entry_zone = SimpleNamespace(lower=Decimal("99.9"), upper=Decimal("100.1"))
    plan.risk_and_exits.margin_assumption_version = "1"
    plan.valid_until = at + timedelta(seconds=60)
    return plan


@pytest.mark.parametrize("ladder", [True, False])
def test_the_limit_post_carries_the_stop_and_only_a_single_target(ladder: bool) -> None:
    at = REST_UNTIL - timedelta(hours=1)
    sent: list[tuple[str, dict[str, Any]]] = []
    plan = _sendable(_limit_plan(ladder), at)
    order_id = _provider(sent, at)._submit_limit(
        plan,
        venue_limit(plan),
        snapshot=SimpleNamespace(price=Decimal("100.1"), observed_at=at),
        client_order_id="c-1",
        before_post=lambda: None,
        ladder=ladder,
    )
    assert order_id == "o-1"
    [(path, body)] = sent
    assert path == "/api/v1/trade/order"
    assert body["orderType"] == "limit" and body["price"] == "100"
    assert body["slTriggerPrice"] == "90" and body["slOrderPrice"] == "-1"
    # A ladder's targets stay bot-managed; a single target rides on the order.
    assert ("tpTriggerPrice" in body) is not ladder


@pytest.mark.parametrize(
    "price,at,reason",
    [
        (Decimal("90"), REST_UNTIL - timedelta(hours=1), "reached the stop"),
        (Decimal("100.1"), REST_UNTIL, "window already ended"),
        (Decimal("101"), REST_UNTIL - timedelta(hours=1), "basis"),
    ],
)
def test_the_limit_is_not_sent_past_its_stop_window_or_basis(
    price: Decimal, at: datetime, reason: str
) -> None:
    sent: list[tuple[str, dict[str, Any]]] = []
    plan = _sendable(_limit_plan(False), at)
    with pytest.raises(ValueError, match=reason):
        _provider(sent, at)._submit_limit(
            plan,
            venue_limit(plan),
            snapshot=SimpleNamespace(price=price, observed_at=at),
            client_order_id="c-1",
            before_post=lambda: None,
            ladder=False,
        )
    assert sent == []


def test_cancel_asks_blofin_by_order_id_for_a_limit_plan_only() -> None:
    sent: list[tuple[str, dict[str, Any]]] = []
    provider = _provider(sent, REST_UNTIL)
    resting = SimpleNamespace(status="live", order_id="o-1")
    provider.cancel_limit_entry(plan=_limit_plan(False), evidence=resting)
    assert sent == [("/api/v1/trade/cancel-order", {"instId": "BTC-USDT", "orderId": "o-1"})]
    market = SimpleNamespace(schema_version="CanonicalTradePlanContentV1", calculation_inputs=[])
    with pytest.raises(ValueError):
        provider.cancel_limit_entry(plan=market, evidence=resting)
    with pytest.raises(ValueError):
        provider.cancel_limit_entry(
            plan=_limit_plan(False), evidence=SimpleNamespace(status="filled", order_id="o-1")
        )
