"""Governed BloFin DEMO snapshot from reads made ahead of time (Telegram "now" fast path).

``GovernedBloFinDemoProvider.snapshot`` reads 11 endpoints before an entry. The
Telegram path keeps the same reads warm instead, in three groups with their own
age bounds, and builds the identical ``DemoVenueSnapshot`` with the same checks
(``demo_instrument_terms``, ``check_demo_*``, ``parse_demo_book``):

- settings: API key permissions, NET position mode, account margin mode;
- instrument: contract terms, leverage-info and position tiers per coin;
- account: positions, pending orders, pending TP/SL (the flat proof) and the
  USDT balance, stamped with the time taken just before the reads, as
  ``snapshot`` stamps ``account_observed_at``.

The send still applies the provider's own reuse rule (snapshot and account
reads under ``REUSED_SNAPSHOT_MAX_AGE_SECONDS``) and the POST keeps its 10 s
staleness rule, so nothing here loosens a check: it only moves the reads before
the message. Every function raises ``ValueError`` like ``snapshot`` does; the
caller then takes the full read path, whose refusal is the one shown.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from app.providers.exchange.base import ExchangeBalance
from app.providers.exchange.demo_order_book import parse_demo_book
from app.providers.exchange.governed_blofin import (
    DemoVenueSnapshot,
    GovernedBloFinDemoProvider,
    _tier_sizes,
    check_demo_flat_positions,
    check_demo_leverage,
    check_demo_margin_mode,
    check_demo_no_pending,
    check_demo_required_leverage,
    demo_account_margin_mode,
    demo_account_rows,
    demo_instrument_terms,
    tier_notional_floor,
)
from app.providers.exchange.mapping import to_blofin_inst_id
from app.schemas.trade_plan import EntrySide


@dataclass(frozen=True, slots=True)
class WarmSettings:
    native_account_uid: str | None
    margin_mode: str


@dataclass(frozen=True, slots=True)
class WarmInstrument:
    instrument: str
    tick: Decimal
    lot: Decimal
    minimum: Decimal
    multiplier: Decimal
    maximum: Decimal
    leverage: Decimal
    margin_mode: str
    maintenance_tiers: tuple[tuple[Decimal, Decimal], ...]


@dataclass(frozen=True, slots=True)
class WarmAccount:
    observed_at: datetime
    positions: tuple[dict[str, Any], ...]
    pending_orders: tuple[dict[str, Any], ...]
    pending_protection: tuple[dict[str, Any], ...]
    balance: ExchangeBalance


def read_settings(provider: GovernedBloFinDemoProvider) -> WarmSettings:
    """3 GETs: permissions (read/trade only, pinned account), NET mode, margin mode."""

    provider.verify_permissions()
    if provider._account.get_position_mode().position_mode != "net_mode":
        raise ValueError("Governed demo requires the existing NET account mode.")
    mode = demo_account_margin_mode(provider._account.get_account_margin_mode(), None)
    return WarmSettings(provider._account.native_account_uid, mode)


def read_instrument(
    provider: GovernedBloFinDemoProvider, *, symbol: str, margin_mode: str
) -> WarmInstrument:
    """3 GETs: instrument terms, leverage-info (in the account's mode), position tiers."""

    instrument = to_blofin_inst_id(symbol)
    client = provider._client
    tick, lot, minimum, multiplier, maximum = demo_instrument_terms(
        client.request("GET", "/api/v1/market/instruments", params={"instId": instrument}),
        symbol=symbol,
    )
    leverage = provider._account.get_leverage_info(inst_id=instrument, margin_mode=margin_mode)
    check_demo_leverage(leverage, observed_mode=margin_mode, required_leverage=None)
    tiers = _tier_sizes(
        client.request(
            "GET",
            "/api/v1/market/position-tiers",
            params={"instId": instrument, "marginMode": margin_mode},
        )
    )
    return WarmInstrument(
        instrument=instrument,
        tick=tick,
        lot=lot,
        minimum=minimum,
        multiplier=multiplier,
        maximum=maximum,
        leverage=leverage.leverage,
        margin_mode=margin_mode,
        maintenance_tiers=tuple((tier_notional_floor(size), rate) for size, rate in tiers),
    )


def read_account(provider: GovernedBloFinDemoProvider) -> WarmAccount:
    """4 GETs: positions, pending orders, pending TP/SL, USDT balance (rows kept whole)."""

    client = provider._client
    observed_at = provider._clock()
    positions = demo_account_rows(client.request("GET", "/api/v1/account/positions", signed=True))
    pending = [
        demo_account_rows(
            client.request("GET", f"/api/v1/trade/{endpoint}", params={"limit": "100"}, signed=True)
        )
        for endpoint in ("orders-pending", "orders-tpsl-pending")
    ]
    balance = provider._read_usdt_balance()
    return WarmAccount(
        observed_at=observed_at,
        positions=tuple(positions),
        pending_orders=tuple(pending[0]),
        pending_protection=tuple(pending[1]),
        balance=balance,
    )


def assemble_snapshot(
    *,
    settings: WarmSettings,
    instrument: WarmInstrument,
    account: WarmAccount,
    book: Any,
    received_at: datetime,
    side: EntrySide,
    required_leverage: Decimal | None,
    margin_mode: str | None,
    flat_per_instrument: bool,
    quantity: Decimal | None = None,
    request_duration_ms: float = 0.0,
) -> DemoVenueSnapshot:
    """The same checks ``snapshot`` runs, on reads made earlier and a book given here."""

    check_demo_margin_mode(settings.margin_mode, margin_mode)
    if instrument.margin_mode != settings.margin_mode:
        raise ValueError("Demo leverage-info margin mode does not match the account.")
    check_demo_required_leverage(instrument.leverage, required_leverage)
    scope = instrument.instrument if flat_per_instrument else None
    check_demo_flat_positions(list(account.positions), scope)
    check_demo_no_pending(list(account.pending_orders), scope)
    check_demo_no_pending(list(account.pending_protection), scope)
    parsed = parse_demo_book(
        book,
        instrument=instrument.instrument,
        side=side,
        tick=instrument.tick,
        lot=instrument.lot,
        received_at=received_at,
        request_duration_ms=request_duration_ms,
    )
    parsed.worst_price(
        instrument.minimum if quantity is None else quantity,
        lot=instrument.lot,
        minimum=instrument.minimum,
        maximum=instrument.maximum,
    )
    balance = account.balance
    return DemoVenueSnapshot(
        instrument=instrument.instrument,
        price=parsed.price,
        observed_at=parsed.observed_at,
        tick=instrument.tick,
        lot=instrument.lot,
        minimum=instrument.minimum,
        multiplier=instrument.multiplier,
        equity=balance.total,
        available=balance.available,
        venue_equity=balance.equity,
        maximum=instrument.maximum,
        book=parsed,
        account_observed_at=account.observed_at,
        native_account_uid=settings.native_account_uid,
        account_leverage=instrument.leverage,
        margin_mode=settings.margin_mode,
        maintenance_tiers=instrument.maintenance_tiers,
    )
