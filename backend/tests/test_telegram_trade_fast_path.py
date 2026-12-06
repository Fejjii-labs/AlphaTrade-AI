"""Telegram "now" trade fast path: warm governed reads + WebSocket book -> one POST.

Simulated BloFin demo venue on Postgres. The order client and the warm-state
client are counted separately: the message itself must cost one POST, and any
stale or refused warm read falls back to the full read path.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.providers.exchange.blofin_client import BloFinClient
from app.providers.exchange.governed_blofin import GovernedBloFinDemoProvider
from app.schemas.risk import KillSwitchMutationRequest
from app.services.audit_service import AuditService
from app.services.risk.kill_switch import KillSwitchService
from app.telegram_trade_instructions.contracts import RiskSpec
from app.telegram_trade_instructions.feed import BloFinCandleFeed
from app.telegram_trade_instructions.inbound import StageClock
from app.telegram_trade_instructions.warm_state import ACCOUNT_MAX_AGE, WarmDemoState
from tests.support.phase5_market import EVALUATED_AT
from tests.support.postgres_persistence import requires_postgres
from tests.test_governed_blofin_demo import _TS
from tests.test_telegram_trade_instructions_execution import PRICE, _armed, _world
from tests.test_watcher_paper_runtime import ORG, USER

POST = "POST /api/v1/trade/order"


class _Mono:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _ws_book(size: str = "1000000", *, received_at: datetime = EVALUATED_AT) -> Any:
    row = {
        "instId": "BTC-USDT",
        "asks": [[str(PRICE + Decimal("0.1")), size]],
        "bids": [[str(PRICE), size]],
        "ts": _TS,
    }
    return [row], received_at


def _fast_world(*, warm_positions: list[dict[str, Any]] | None = None, **settings: object):
    factory, config, venue, _provider, executor = _world(**settings)
    warm_calls: list[str] = []

    def counted(request: httpx.Request) -> httpx.Response:
        warm_calls.append(f"{request.method} {request.url.path}")
        if warm_positions is not None and request.url.path.endswith("/account/positions"):
            return httpx.Response(200, json={"code": "0", "data": warm_positions})
        return venue.handle(request)

    warm_client = BloFinClient(
        base_url=config.blofin_demo_rest_base_url,
        api_key="simulated-key",
        api_secret="simulated-secret",
        api_passphrase="simulated-pass",
        transport=httpx.MockTransport(counted),
        sleeper=lambda _: None,
        keep_alive=True,
    )
    warm_provider = GovernedBloFinDemoProvider(warm_client, clock=lambda: EVALUATED_AT)
    mono = _Mono()
    warm = WarmDemoState(
        provider_factory=lambda: warm_provider,
        instruments=("BTC-USDT",),
        keep_warm=executor.keep_warm,
        monotonic=mono,
    )
    books: dict[str, Any] = {"BTC-USDT": _ws_book()}
    executor.attach_warm(warm, books=books.get)
    warm.refresh()
    return factory, venue, executor, warm, warm_calls, books, mono


def _now_trade(executor: Any) -> Any:
    stages = StageClock()
    result = executor.arm(
        _armed("long BTC now sl 59400"),
        instruction_id=uuid4(),
        risk_usd=Decimal("100"),
        stages=stages,
    )
    return result, stages


@requires_postgres
def test_a_now_trade_costs_one_post_and_sends_the_same_order_as_the_full_path() -> None:
    _f, _s, full_venue, _p, full_executor = _world()
    # Reference: the full read path (11 GETs + POST) for the same message.
    full_venue.calls.clear()  # type: ignore[attr-defined]
    full, _ = _now_trade(full_executor)
    assert full.state == "entered"
    _factory, venue, executor, _warm, warm_calls, _books, _mono = _fast_world()
    assert len(warm_calls) == 10  # settings 3 + instrument 3 + account 4
    # The risk budget reads the warm balance: no venue request.
    venue.calls.clear()
    assert executor.risk_budget(RiskSpec()) == Decimal("100")
    result, stages = _now_trade(executor)
    assert result.state == "entered", result
    assert venue.calls == [POST]  # the message cost exactly one request
    assert venue.post_count == 1
    assert {"snapshot", "planned", "claimed", "order_acknowledged"} <= set(stages.stages)
    same = ("instId", "side", "size", "slTriggerPrice", "tpTriggerPrice", "marginMode")
    assert venue.order is not None and full_venue.order is not None
    assert {k: venue.order.get(k) for k in same} == {k: full_venue.order.get(k) for k in same}


@requires_postgres
def test_a_stale_account_read_takes_the_full_path() -> None:
    _factory, venue, executor, _warm, _calls, _books, mono = _fast_world()
    mono.now += ACCOUNT_MAX_AGE + 0.5  # the warm thread stalled
    venue.calls.clear()
    result, _ = _now_trade(executor)
    assert result.state == "entered"
    assert venue.calls[-1] == POST
    assert len(venue.calls) == 12  # the full governed read set, then the POST


@pytest.mark.parametrize(
    "book",
    [
        _ws_book(received_at=EVALUATED_AT - timedelta(seconds=3)),  # older than 2 s
        _ws_book(size="5"),  # 5 contracts: too thin for a 100 USD risk at a 600 stop
        None,  # no WebSocket book for the coin
    ],
)
@requires_postgres
def test_a_stale_or_thin_websocket_book_reads_the_rest_book_once(book: Any) -> None:
    _factory, venue, executor, _warm, _calls, books, _mono = _fast_world()
    books["BTC-USDT"] = book
    venue.calls.clear()
    result, _ = _now_trade(executor)
    assert result.state == "entered"
    assert venue.calls == ["GET /api/v1/market/books", POST]


@requires_postgres
def test_a_refusal_on_warm_reads_is_decided_by_a_fresh_full_read() -> None:
    """The warm read saw a position (maybe closed since): the full path decides."""

    _factory, venue, executor, _warm, _calls, _books, _mono = _fast_world(
        warm_positions=[{"instId": "BTC-USDT", "positions": "1"}]
    )
    venue.calls.clear()
    result, _ = _now_trade(executor)
    assert result.state == "entered"  # the venue is flat now
    assert len(venue.calls) == 12


@requires_postgres
def test_the_claim_block_stays_final_on_the_fast_path() -> None:
    factory, venue, executor, _warm, _calls, _books, _mono = _fast_world()
    with factory() as session:
        KillSwitchService(session, AuditService(session), executor._settings).activate(
            organization_id=ORG,
            actor_user_id=USER,
            payload=KillSwitchMutationRequest(confirm=True, reason="Simulated operator stop"),
        )
        session.commit()
    venue.calls.clear()
    result, _ = _now_trade(executor)
    assert (result.state, result.reason) == ("refused", "safety_epoch_blocking")
    assert venue.post_count == 0 and venue.calls == []


@pytest.mark.parametrize("enabled", [False, True])
def test_composition_wires_the_fast_path_only_when_enabled(
    monkeypatch: pytest.MonkeyPatch, enabled: bool
) -> None:
    from app.telegram_trade_instructions import composition
    from tests.test_governed_blofin_demo import demo_settings

    started: list[str] = []
    monkeypatch.setattr(BloFinCandleFeed, "start", lambda self: started.append("feed"))
    monkeypatch.setattr(WarmDemoState, "start", lambda self: started.append("warm"))
    settings = demo_settings(
        str(uuid4()),
        telegram_trade_instructions_enabled=True,
        telegram_trade_fast_path_enabled=enabled,
        telegram_trade_coins=["BTC", "ETH"],
    )
    executor: Any = composition.build_governed_executor(settings, session_factory=None)  # type: ignore[arg-type]
    assert started == (["warm", "feed"] if enabled else ["feed"])
    assert (executor._warm is not None) is enabled
    feed = executor._monitor.feed
    assert feed._book_subscriptions == ({"BTC-USDT", "ETH-USDT"} if enabled else set())
    assert settings.model_copy().telegram_trade_warm_account_seconds == 1.5


def test_reads_age_from_their_start_and_a_mode_change_drops_instrument_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.telegram_trade_instructions import warm_state as module
    from app.telegram_trade_instructions.warm_state import _SETTINGS_INTERVAL

    mono = _Mono()
    modes = iter(["isolated", "cross"])
    instrument_reads: list[str] = []

    def slow_settings(provider: object) -> Any:
        mono.now += 1.0  # the read itself takes a second
        return module.WarmSettings("uid", next(modes))

    def instrument(provider: object, *, symbol: str, margin_mode: str) -> Any:
        instrument_reads.append(margin_mode)
        return object()

    monkeypatch.setattr(module, "read_settings", slow_settings)
    monkeypatch.setattr(module, "read_instrument", instrument)
    monkeypatch.setattr(module, "read_account", lambda provider: None)
    warm = WarmDemoState(
        provider_factory=lambda: Any,  # type: ignore[arg-type,return-value]
        instruments=("BTC-USDT",),
        monotonic=mono,
    )
    warm.refresh()
    assert warm.ages()["settings"] == 1.0  # stamped when the read started
    mono.now += _SETTINGS_INTERVAL + 1
    warm.refresh()  # margin mode changed: leverage and tiers are read again
    assert instrument_reads == ["isolated", "cross"]


def test_warm_reads_that_fail_leave_nothing_usable() -> None:
    def broken() -> GovernedBloFinDemoProvider:
        raise RuntimeError("no demo credentials")

    warm = WarmDemoState(provider_factory=broken, instruments=("BTC-USDT",))
    warm.refresh()
    assert warm.equity() is None
    assert warm.ages() == {"account": None, "settings": None}


def test_keep_warm_runs_on_its_own_interval() -> None:
    pings: list[float] = []
    mono = _Mono()

    def broken() -> GovernedBloFinDemoProvider:
        raise RuntimeError("offline")

    warm = WarmDemoState(
        provider_factory=broken,
        instruments=(),
        keep_warm=lambda: pings.append(mono.now),
        monotonic=mono,
    )
    warm.refresh()
    mono.now += 5
    warm.refresh()
    mono.now += 20
    warm.refresh()
    assert pings == [1000.0, 1025.0]


def test_feed_keeps_the_books5_top_of_book_in_the_rest_shape() -> None:
    from tests.test_telegram_trade_instructions_conditions import FakeConnection, _Clock

    clock = _Clock(EVALUATED_AT)
    connection = FakeConnection([])
    feed = BloFinCandleFeed(connect=lambda url: connection, clock=clock, backfill=lambda *_: [])
    feed.subscribe_book("BTC-USDT")
    assert feed.order_book("BTC-USDT") is None  # not connected
    feed._set_connection(connection)
    push = {
        "arg": {"channel": "books5", "instId": "BTC-USDT"},
        "action": "snapshot",
        "data": {
            "asks": [["60000.1", "10", "0", "1"]],
            "bids": [["60000", "12", "0", "2"]],
            "ts": _TS,
            "prevSeqId": "0",
            "seqId": "1",
        },
    }
    feed.handle_message(json.dumps(push))
    book = feed.order_book("BTC-USDT")
    assert book is not None
    rows, received_at = book
    assert rows == [
        {"instId": "BTC-USDT", "asks": [["60000.1", "10"]], "bids": [["60000", "12"]], "ts": _TS}
    ]
    assert received_at == EVALUATED_AT
    reference = feed.book_reference("BTC-USDT")
    assert reference.price == Decimal("60000.05") and reference.is_live
    clock.now = EVALUATED_AT + timedelta(seconds=11)
    assert not feed.book_reference("BTC-USDT").is_live
    # A reconnect drops the old socket's book until a new push arrives.
    with pytest.raises(ConnectionError):
        feed.run_session()
    assert json.loads(connection.sent[-1])["args"] == [{"channel": "books5", "instId": "BTC-USDT"}]
    assert feed.order_book("BTC-USDT") is None
