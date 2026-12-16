"""GET /dashboard/open-positions: the dashboard's open positions, from saved data only.

- Owner only; a trader member and a missing token are refused.
- Organization scoped: an owner never sees another organization's positions.
- A guest sandbox gets its own seeded sample trades with a sample price; no saved
  market price or BloFin snapshot is read for it.
- Bot ladder trades show partial target fills and a moved stop from the recorded exits.
- Hand-placed BloFin demo trades are labelled Manual and priced from the saved demo mark.
- A missing or old price is reported as stale and no P&L is computed from it.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
import structlog
from sqlalchemy import select

from app.db.models import JournalTrade
from app.db.position_exit_events import PositionExitEventRow
from app.schemas.blofin_sync import BloFinSyncSnapshotItem
from app.schemas.common import (
    BloFinSyncHealthStatus,
    JournalTradeSource,
    JournalTradeStatus,
    TradeDirection,
)
from app.schemas.dashboard_open_positions import OpenPositionPrice
from app.services.dashboard import open_positions as module
from tests.test_demo_close_requests_api import ACCOUNT, _seed_trade, _trader_headers
from tests.test_guest_demo import SOFIEN_ORG, SOFIEN_USER, Env, _make_env
from tests.test_market_monitor_persisted import T0, _fresh_snapshot, _persist

PATH = "/dashboard/open-positions"
D = Decimal


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> Iterator[Env]:
    monkeypatch.setattr(module, "partial_exits_enabled", lambda settings, venue: True)
    yield from _make_env(
        governed_blofin_demo_organization_id=str(SOFIEN_ORG),
        governed_blofin_demo_user_id=str(SOFIEN_USER),
        governed_blofin_demo_account_id=str(ACCOUNT),
    )


def _feed(monkeypatch: pytest.MonkeyPatch, price: str | None, *, stale: bool = False) -> None:
    """Saved market monitor price for every coin (None: the monitor has none)."""

    def feed(self: object, symbol: str) -> OpenPositionPrice | None:
        if price is None:
            return None
        return OpenPositionPrice(
            value=D(price), source="market_feed", as_of=datetime.now(UTC), stale=stale
        )

    monkeypatch.setattr(module._Prices, "_feed", feed)


def _bot_trade(env: Env, *, size: str = "1.000", **kwargs: Any) -> tuple[uuid.UUID, uuid.UUID]:
    """A governed demo trade (entry 100, stop 95, TP1-4 at 110..140) with its size."""

    command_id = _seed_trade(env, **kwargs)
    with env.factory() as session:
        trade = session.scalars(
            select(JournalTrade).where(JournalTrade.execution_lifecycle_id == command_id)
        ).one()
        trade.size = D(size)
        session.commit()
        return command_id, trade.id


def _exit(env: Env, command_id: uuid.UUID, key: str, minutes: int, **fields: Any) -> None:
    with env.factory() as session:
        session.add(
            PositionExitEventRow(
                organization_id=SOFIEN_ORG,
                execution_lifecycle_id=command_id,
                venue="BLOFIN_DEMO",
                event_key=key,
                occurred_at=datetime.now(UTC) - timedelta(minutes=minutes),
                **fields,
            )
        )
        session.commit()


def _manual_trade(env: Env, *, symbol: str = "TAOUSDT", entry: str = "200") -> uuid.UUID:
    with env.factory() as session:
        trade = JournalTrade(
            organization_id=SOFIEN_ORG,
            user_id=SOFIEN_USER,
            source=JournalTradeSource.BLOFIN_DEMO_MANUAL,
            status=JournalTradeStatus.OPEN,
            symbol=symbol,
            exchange="BLOFIN_DEMO",
            timeframe="manual",
            direction=TradeDirection.SHORT,
            entry_price=D(entry),
            entry_time=datetime.now(UTC) - timedelta(hours=2),
            size=D("2"),
            external_ref="blofin-demo-open:9001:1765000000000",
        )
        session.add(trade)
        session.commit()
        return trade.id


def _demo_snapshot(monkeypatch: pytest.MonkeyPatch, *, age_seconds: int, mark: str) -> None:
    """The saved BloFin demo snapshot holds a TAO short marked at ``mark``."""

    snapshot = BloFinSyncSnapshotItem(
        id=uuid.uuid4(),
        organization_id=SOFIEN_ORG,
        synced_at=datetime.now(UTC) - timedelta(seconds=age_seconds),
        health_status=BloFinSyncHealthStatus.OK,
        provider="blofin_demo",
        exchange_mode="paper_internal",
        account_snapshot={"balances": []},
        positions_snapshot={
            "items": [{"symbol": "TAOUSDT", "side": "short", "size": "20", "mark_price": mark}]
        },
        provenance={"read_only": True, "order_mutations": False},
    )
    monkeypatch.setattr("app.api.routes.dashboard.demo_account_active", lambda settings: True)
    monkeypatch.setattr(module.BloFinSyncService, "latest", lambda self, **kwargs: snapshot)


def _items(env: Env) -> list[dict[str, Any]]:
    response = env.client.get(PATH, headers=env.sofien_headers())
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    body = response.json()
    assert body["sample"] is False
    return list(body["items"])


def test_requires_a_signed_in_owner(env: Env) -> None:
    _bot_trade(env)
    assert env.client.get(PATH).status_code == 401
    assert env.client.get(PATH, headers=_trader_headers(env)).status_code == 403


def test_empty_when_nothing_is_open(env: Env) -> None:
    _bot_trade(env, status=JournalTradeStatus.CLOSED)
    assert _items(env) == []


def test_bot_trade_with_a_fresh_price(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    _, trade_id = _bot_trade(env)
    _feed(monkeypatch, "104")
    [item] = _items(env)
    assert (item["trade_id"], item["symbol"], item["direction"]) == (
        str(trade_id),
        "SOLUSDT",
        "long",
    )
    assert (item["kind"], item["strategy"], item["can_close"]) == ("bot", "Bot", True)
    assert item["price"]["source"] == "market_feed" and item["price"]["stale"] is False
    assert D(item["unrealized_pnl"]) == D("4.00")
    assert D(item["unrealized_pnl_percent"]) == D("4.00")
    assert D(item["unrealized_r"]) == D("0.80")  # $4 against the $5 risked at entry
    assert D(item["stop_price"]) == D("95") and item["stop_moved"] is False
    assert D(item["stop_distance_percent"]) == D("8.65")
    assert D(item["risk_from_here"]) == D("9.00")
    assert item["realized_pnl"] is None
    assert [(t["label"], D(t["size_percent"]), t["status"]) for t in item["targets"]] == [
        ("TP1", D("30"), "open"),
        ("TP2", D("20"), "open"),
        ("TP3", D("20"), "open"),
        ("TP4", D("10"), "open"),
        ("Runner", D("20"), "open"),
    ]
    assert [t["pnl_if_hit"] and D(t["pnl_if_hit"]) for t in item["targets"]] == [
        D("3.00"),
        D("4.00"),
        D("6.00"),
        D("4.00"),
        None,
    ]


def test_partial_target_fills_and_a_moved_stop(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    command_id, _ = _bot_trade(env)
    fill = {"event_kind": "fill", "fill_kind": "target"}
    _exit(env, command_id, "f1", 30, **fill, leg_order=1, quantity=D("0.3"), price=D("110"))
    _exit(env, command_id, "f2", 10, **fill, leg_order=2, quantity=D("0.1"), price=D("120"))
    _exit(
        env,
        command_id,
        "breakeven",
        29,
        event_kind="stop_move",
        stop_reason="breakeven",
        previous_stop=D("95"),
        new_stop=D("100.5"),
        tightened=True,
    )
    _feed(monkeypatch, "115")
    [item] = _items(env)
    assert item["stop_price"] == "100.5" and item["targets"][0]["price"] == "110"
    assert D(item["quantity"]) == D("0.6")
    assert D(item["realized_pnl"]) == D("5.00")
    assert D(item["unrealized_pnl"]) == D("9.00")  # 15 a coin on the 0.6 still open
    assert D(item["unrealized_r"]) == D("1.80")
    assert D(item["stop_price"]) == D("100.5") and item["stop_moved"] is True
    assert D(item["stop_distance_percent"]) == D("12.61")
    assert D(item["risk_from_here"]) == D("8.70")
    tp1, tp2, tp3 = item["targets"][:3]
    assert (tp1["status"], D(tp1["realized_pnl"]), tp1["pnl_if_hit"]) == ("filled", D("3"), None)
    assert (tp2["status"], D(tp2["realized_pnl"]), D(tp2["pnl_if_hit"])) == (
        "partial",
        D("2"),
        D("2"),
    )
    assert (tp3["status"], tp3["realized_pnl"]) == ("open", None)


def test_stored_figures_are_plain_decimals() -> None:
    assert str(module._stored(D("100.000000000000000005"))) == "100"
    assert str(module._stored(D("0.300000000000000004"))) == "0.3"


def test_without_a_price_it_is_stale_and_no_pnl_is_given(env: Env) -> None:
    _bot_trade(env)  # the market monitor does not follow this coin and no snapshot is saved
    [item] = _items(env)
    assert item["price"] == {"value": None, "source": None, "as_of": None, "stale": True}
    for key in ("unrealized_pnl", "unrealized_pnl_percent", "unrealized_r", "risk_from_here"):
        assert item[key] is None
    assert D(item["stop_price"]) == D("95") and len(item["targets"]) == 5


def test_an_old_price_is_stale(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    _manual_trade(env)
    _feed(monkeypatch, "190", stale=True)
    _demo_snapshot(monkeypatch, age_seconds=600, mark="191")
    [item] = _items(env)
    assert item["price"]["stale"] is True and D(item["price"]["value"]) == D("190")
    assert item["unrealized_pnl"] is None and item["unrealized_pnl_percent"] is None


def test_manual_demo_trade_uses_the_saved_demo_mark(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    trade_id = _manual_trade(env)
    _feed(monkeypatch, None)
    _demo_snapshot(monkeypatch, age_seconds=20, mark="190")
    [item] = _items(env)
    assert (item["trade_id"], item["kind"], item["strategy"]) == (str(trade_id), "manual", "Manual")
    assert item["direction"] == "short" and item["can_close"] is False
    assert item["price"]["source"] == "blofin_demo_mark" and item["price"]["stale"] is False
    assert D(item["unrealized_pnl"]) == D("20.00")
    assert D(item["unrealized_pnl_percent"]) == D("5.00")
    assert item["unrealized_r"] is None and item["stop_price"] is None and item["targets"] == []


def test_price_comes_from_the_saved_market_monitor_row(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    _manual_trade(env, symbol="BTCUSDT", entry="101000")
    # A stand-in logger: the app's logging setup caches a module logger on first use, and
    # the monitor's own tests capture that module's log lines later in the same run.
    monkeypatch.setattr("app.market_monitor.persisted.logger", structlog.get_logger("test"))
    _persist(env.factory, _fresh_snapshot(T0), T0)
    monkeypatch.setattr(module, "_now", lambda: T0)
    [item] = _items(env)
    assert item["price"]["source"] == "market_feed" and item["price"]["stale"] is False
    assert D(item["price"]["value"]) == D("101234.7")
    assert D(item["unrealized_pnl"]) == D("-469.40")  # short 2 coins, 234.7 against
    monkeypatch.setattr(module, "_now", lambda: T0 + timedelta(minutes=10))
    [later] = _items(env)
    assert later["price"]["stale"] is True and later["unrealized_pnl"] is None


def test_guest_gets_its_own_sample_positions_and_no_real_data(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, sofien_trade = _bot_trade(env)
    _manual_trade(env)

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("a guest sandbox must not read real prices or snapshots")

    monkeypatch.setattr(module.BloFinSyncService, "latest", refuse)
    monkeypatch.setattr(module.PersistedMarketMonitorReader, "view", refuse)
    guest = env.start_guest()
    response = env.client.get(PATH, headers=env.headers(guest))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["sample"] is True
    items = body["items"]
    by_symbol = {i["symbol"]: i for i in items}
    assert sorted(by_symbol) == ["BTCUSDT", "ETHUSDT", "HYPEUSDT"]
    assert str(sofien_trade) not in {i["trade_id"] for i in items}
    assert all(i["price"]["source"] == "sample" and not i["price"]["stale"] for i in items)
    assert all(i["can_close"] is False for i in items)
    # A long in profit after TP1 with its stop at entry, a short a little against it, and
    # a hand-placed trade.
    long, short, manual = by_symbol["ETHUSDT"], by_symbol["BTCUSDT"], by_symbol["HYPEUSDT"]
    assert (long["direction"], long["strategy"], long["kind"]) == ("long", "Nested", "bot")
    assert long["stop_moved"] is True and D(long["stop_price"]) == D(long["entry_price"])
    assert long["targets"][0]["status"] == "filled" and D(long["targets"][0]["realized_pnl"]) > 0
    assert D(long["unrealized_pnl"]) > 0 and D(long["risk_from_here"]) > 0
    assert (short["direction"], short["strategy"]) == ("short", "D-line")
    assert D("-0.5") < D(short["unrealized_r"]) < 0 and short["realized_pnl"] is None
    assert (manual["kind"], manual["strategy"]) == ("manual", "Manual")
    assert D(manual["unrealized_pnl"]) > 0 and len(manual["targets"]) == 1
    with env.factory() as session:
        guest_org = session.get(JournalTrade, uuid.UUID(items[0]["trade_id"])).organization_id
    assert str(guest_org) == guest["organization"]["id"] != str(SOFIEN_ORG)


def test_owner_never_sees_another_organizations_positions(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, trade_id = _bot_trade(env)
    env.start_guest()  # another organization with open trades of its own
    monkeypatch.setattr(module.PersistedMarketMonitorReader, "view", lambda self, symbol: 1 / 0)
    _feed(monkeypatch, None)
    assert [item["trade_id"] for item in _items(env)] == [str(trade_id)]
