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


def _fast_world(
    *,
    warm_positions: list[dict[str, Any]] | None = None,
    warm_override: dict[str, Any] | None = None,
    **settings: object,
):
    factory, config, venue, _provider, executor = _world(**settings)
    warm_calls: list[str] = []
    override = warm_override if warm_override is not None else {}

    def counted(request: httpx.Request) -> httpx.Response:
        warm_calls.append(f"{request.method} {request.url.path}")
        if warm_positions is not None and request.url.path.endswith("/account/positions"):
            return httpx.Response(200, json={"code": "0", "data": warm_positions})
        for suffix, response in override.items():
            if request.url.path.endswith(suffix):
                return (
                    response
                    if isinstance(response, httpx.Response)
                    else httpx.Response(200, json={"code": "0", "data": response})
                )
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
    venue.warm_override = override  # type: ignore[attr-defined]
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
    # Account group 8 (permissions, NET mode, margin mode, positions, pending orders,
    # pending TP/SL, balance, batch leverage-info) + contract terms 2.
    assert len(warm_calls) == 10
    assert "GET /api/v1/account/batch-leverage-info" in warm_calls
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
    assert started == []  # built in the Watcher session too: never started there
    executor.activate()
    assert started == (["warm", "feed"] if enabled else ["feed"])
    assert (executor._warm is not None) is enabled
    feed = executor._monitor.feed
    assert feed._book_subscriptions == ({"BTC-USDT", "ETH-USDT"} if enabled else set())
    assert settings.model_copy().telegram_trade_warm_account_seconds == 1.5


def test_reads_age_from_their_start_and_a_mode_change_drops_instrument_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from app.telegram_trade_instructions import warm_state as module

    mono = _Mono()
    modes = iter(["isolated", "isolated", "cross"])
    instrument_reads: list[str] = []

    def slow_account(provider: object, *, instruments: tuple[str, ...]) -> Any:
        mono.now += 1.0  # the reads themselves take a second
        return SimpleNamespace(margin_mode=next(modes))

    def instrument(provider: object, *, symbol: str, margin_mode: str) -> Any:
        instrument_reads.append(margin_mode)
        return object()

    monkeypatch.setattr(module, "read_account", slow_account)
    monkeypatch.setattr(module, "read_instrument", instrument)
    warm = WarmDemoState(
        provider_factory=lambda: Any,  # type: ignore[arg-type,return-value]
        instruments=("BTC-USDT",),
        monotonic=mono,
    )
    warm.refresh()
    assert warm.ages()["account"] == 1.0  # stamped when the reads started
    warm.refresh()  # same mode: contract terms still fresh, not read again
    warm.refresh()  # margin mode changed: tiers are read again in the new mode
    assert instrument_reads == ["isolated", "cross"]


def test_warm_reads_that_fail_leave_nothing_usable() -> None:
    def broken() -> GovernedBloFinDemoProvider:
        raise RuntimeError("no demo credentials")

    warm = WarmDemoState(provider_factory=broken, instruments=("BTC-USDT",))
    warm.refresh()
    assert warm.equity() is None
    assert warm.ages() == {"account": None}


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


@requires_postgres
def test_an_out_of_band_leverage_change_is_set_back_on_the_full_path() -> None:
    """Final review D1 (reproduced 10x -> 25x): leverage is read with the account group,
    so the fast path never sends on it; the full path sets the configured leverage back
    on the flat instrument (the approved demo write) and then enters."""

    _factory, venue, executor, warm, _calls, _books, mono = _fast_world()
    venue.leverage = "25"  # changed on BloFin by hand; the bot is configured for 10x
    mono.now += 1.5
    warm.refresh()  # the next account pass (every 1.5 s) reads 25x
    venue.calls.clear()
    result, _ = _now_trade(executor)
    assert result.state == "entered", result
    assert venue.leverage == "10" and venue.post_count == 1
    assert [path for path, _ in venue.account_writes] == ["/api/v1/account/set-leverage"]


@requires_postgres
def test_a_planner_refusal_on_warm_reads_is_rechecked_on_a_fresh_full_read() -> None:
    """Warm balance said almost no margin; the venue has margin now: one full re-read."""

    tiny = [{"currency": "USDT", "balance": "10000", "available": "5", "equity": "10000"}]
    _factory, venue, executor, _warm, _calls, _books, _mono = _fast_world(
        warm_override={"/account/balance": tiny}
    )
    venue.calls.clear()
    result, _ = _now_trade(executor)
    assert result.state == "entered", result
    assert venue.calls[-1] == POST and len(venue.calls) == 12  # full read set, one POST


def test_rate_limit_and_auth_errors_back_off_exponentially(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Final review D3: 2 s doubling to a 60 s cap; the fast path falls back meanwhile."""

    from app.providers.exchange.errors import ExchangeAuthError, ExchangeRateLimitError
    from app.telegram_trade_instructions import warm_state as module

    mono = _Mono()
    reads: list[float] = []
    failures: list[Exception] = [ExchangeRateLimitError("429")] * 6 + [ExchangeAuthError("401")]

    def account(provider: object, *, instruments: tuple[str, ...]) -> Any:
        reads.append(mono.now)
        if failures:
            raise failures.pop(0)
        from types import SimpleNamespace

        return SimpleNamespace(margin_mode="isolated", balance=SimpleNamespace(equity=Decimal(1)))

    monkeypatch.setattr(module, "read_account", account)
    monkeypatch.setattr(module, "read_instrument", lambda provider, **_: object())
    warm = WarmDemoState(
        provider_factory=lambda: Any,  # type: ignore[arg-type,return-value]
        instruments=("BTC-USDT",),
        monotonic=mono,
    )
    delays = []
    for _ in range(7):
        warm.refresh()
        assert warm.backing_off and warm.equity() is None
        start = mono.now
        warm.refresh()  # skipped while backing off: no read
        while warm.backing_off:
            mono.now += 0.5
        delays.append(mono.now - start)
    assert delays == [2.0, 4.0, 8.0, 16.0, 32.0, 60.0, 60.0]
    assert len(reads) == 7
    warm.refresh()  # success resets the back-off
    assert not warm.backing_off and warm.equity() == Decimal(1)
    assert warm._backoff_delay == 0.0


def test_stopping_drops_every_warm_read() -> None:
    from types import SimpleNamespace

    warm = WarmDemoState(provider_factory=lambda: Any, instruments=())  # type: ignore[arg-type,return-value]
    warm._account = module_stamped(SimpleNamespace(balance=SimpleNamespace(equity=Decimal(5))))
    assert warm.equity() == Decimal(5)
    warm.stop()
    assert warm.equity() is None


def module_stamped(value: Any) -> Any:
    import time

    from app.telegram_trade_instructions.warm_state import _Stamped

    return _Stamped(value, time.monotonic())


def test_restart_churn_with_a_blocked_read_leaves_one_live_warm_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Final re-review M2 (reproduced: 2 live warm-state threads)."""

    import threading
    import time
    from types import SimpleNamespace

    from app.telegram_trade_instructions import warm_state as module

    release = threading.Event()
    calls: list[str] = []

    def account(provider: object, *, instruments: tuple[str, ...]) -> Any:
        name = threading.current_thread().name
        calls.append(name)
        if len(calls) == 1:
            release.wait(5)  # the first generation is stuck in a slow read
            return SimpleNamespace(margin_mode="isolated", balance=SimpleNamespace(equity=1))
        return SimpleNamespace(margin_mode="isolated", balance=SimpleNamespace(equity=Decimal(2)))

    monkeypatch.setattr(module, "read_account", account)
    monkeypatch.setattr(module, "read_instrument", lambda provider, **_: object())
    warm = WarmDemoState(
        provider_factory=lambda: Any,  # type: ignore[arg-type,return-value]
        instruments=(),
        account_interval=0.05,
    )
    warm.start()
    deadline = time.monotonic() + 3
    while not calls and time.monotonic() < deadline:
        time.sleep(0.01)
    first = warm._thread
    warm.stop()
    began = time.monotonic()
    warm.start()  # non-blocking although the old read is still running
    assert time.monotonic() - began < 0.5
    second = warm._thread
    assert first is not None and second is not None and first is not second
    deadline = time.monotonic() + 3
    while warm.equity() != Decimal(2) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert warm.equity() == Decimal(2)
    release.set()
    first.join(timeout=5)
    assert not first.is_alive()
    # The stuck read finished after its generation stopped: it stored nothing.
    assert warm.equity() == Decimal(2)
    live = [t for t in threading.enumerate() if t.name == "telegram-warm-state" and t.is_alive()]
    assert live == [second]
    warm.stop()
    second.join(timeout=5)
    assert not second.is_alive()
