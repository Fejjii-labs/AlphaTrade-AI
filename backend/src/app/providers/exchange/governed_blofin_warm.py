"""Governed BloFin DEMO snapshot from reads made ahead of time (Telegram "now" fast path).

``GovernedBloFinDemoProvider.snapshot`` reads 11 endpoints before an entry. The
Telegram path keeps the same reads warm instead and builds the identical
``DemoVenueSnapshot`` with the same checks (``demo_instrument_terms``,
``check_demo_*``, ``parse_demo_book``), in two groups:

- account (everything an operator or another client can change at any time):
  API key permissions, NET position mode, account margin mode, leverage-info
  for every listed coin (one ``batch-leverage-info`` GET), positions, pending
  orders, pending TP/SL and the USDT balance. Read together, concurrently, and
  stamped with the time taken just before the reads, as ``snapshot`` stamps
  ``account_observed_at``;
- instrument (public contract terms and position tiers per coin, in the
  account's margin mode), which change only with a venue listing change.

The send still applies the provider's own reuse rule (snapshot and account
reads under ``REUSED_SNAPSHOT_MAX_AGE_SECONDS``) and the POST keeps its 10 s
staleness rule, so nothing here loosens a check: it only moves the reads before
the message. Every function raises like ``snapshot`` does; the caller then takes
the full read path, whose refusal is the one shown.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from app.providers.exchange.base import AccountLeverageInfo, ExchangeBalance
from app.providers.exchange.blofin_account import _batch_inst_row, _to_decimal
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

MAX_BATCH_LEVERAGE_INSTRUMENTS = 20  # docs.blofin.com, GET Multiple Leverage


@dataclass(frozen=True, slots=True)
class WarmInstrument:
    instrument: str
    tick: Decimal
    lot: Decimal
    minimum: Decimal
    multiplier: Decimal
    maximum: Decimal
    margin_mode: str
    maintenance_tiers: tuple[tuple[Decimal, Decimal], ...]


@dataclass(frozen=True, slots=True)
class WarmAccount:
    observed_at: datetime
    native_account_uid: str | None
    margin_mode: str
    leverage: dict[str, Decimal]  # instrument -> leverage read in ``margin_mode``
    positions: tuple[dict[str, Any], ...]
    pending_orders: tuple[dict[str, Any], ...]
    pending_protection: tuple[dict[str, Any], ...]
    balance: ExchangeBalance


def read_account(
    provider: GovernedBloFinDemoProvider, *, instruments: tuple[str, ...]
) -> WarmAccount:
    """8 GETs, the first 7 concurrently: permissions, NET mode, margin mode, positions,
    pending orders, pending TP/SL, balance; then leverage-info for every coin at once."""

    if len(instruments) > MAX_BATCH_LEVERAGE_INSTRUMENTS:
        raise ValueError("Too many coins for one leverage-info read.")
    client = provider._client
    observed_at = provider._clock()

    def position_mode() -> None:
        if provider._account.get_position_mode().position_mode != "net_mode":
            raise ValueError("Governed demo requires the existing NET account mode.")

    def rows(endpoint: str, *, signed_params: dict[str, str] | None = None) -> Any:
        return demo_account_rows(client.request("GET", endpoint, params=signed_params, signed=True))

    with ThreadPoolExecutor(max_workers=7, thread_name_prefix="telegram-warm") as pool:
        permissions = pool.submit(provider.verify_permissions)
        mode = pool.submit(position_mode)
        margin = pool.submit(provider._account.get_account_margin_mode)
        positions = pool.submit(rows, "/api/v1/account/positions")
        pending = pool.submit(rows, "/api/v1/trade/orders-pending", signed_params={"limit": "100"})
        protection = pool.submit(
            rows, "/api/v1/trade/orders-tpsl-pending", signed_params={"limit": "100"}
        )
        balance = pool.submit(provider._read_usdt_balance)
        permissions.result()
        mode.result()
        margin_mode = demo_account_margin_mode(margin.result(), None)
        account_rows = (positions.result(), pending.result(), protection.result())
        usdt = balance.result()
    leverage = read_leverage(provider, instruments=instruments, margin_mode=margin_mode)
    return WarmAccount(
        observed_at=observed_at,
        native_account_uid=provider._account.native_account_uid,
        margin_mode=margin_mode,
        leverage=leverage,
        positions=tuple(account_rows[0]),
        pending_orders=tuple(account_rows[1]),
        pending_protection=tuple(account_rows[2]),
        balance=usdt,
    )


def read_leverage(
    provider: GovernedBloFinDemoProvider, *, instruments: tuple[str, ...], margin_mode: str
) -> dict[str, Decimal]:
    """One ``batch-leverage-info`` GET; each row must repeat the account's margin mode."""

    if not instruments:
        return {}
    data = provider._client.request(
        "GET",
        "/api/v1/account/batch-leverage-info",
        params={"instId": ",".join(instruments), "marginMode": margin_mode},
        signed=True,
    )
    leverage: dict[str, Decimal] = {}
    for instrument in instruments:
        row = _batch_inst_row(data, instrument)
        venue_mode = row.get("marginMode")
        supplied = venue_mode not in (None, "")
        info = AccountLeverageInfo(
            inst_id=instrument,
            margin_mode=str(venue_mode).lower() if supplied else "",
            leverage=_to_decimal(row.get("leverage", "0")),
            margin_mode_supplied=supplied,
        )
        check_demo_leverage(info, observed_mode=margin_mode, required_leverage=None)
        leverage[instrument] = info.leverage
    return leverage


def read_instrument(
    provider: GovernedBloFinDemoProvider, *, symbol: str, margin_mode: str
) -> WarmInstrument:
    """2 public GETs: instrument terms and position tiers (in the account's mode)."""

    instrument = to_blofin_inst_id(symbol)
    client = provider._client
    tick, lot, minimum, multiplier, maximum = demo_instrument_terms(
        client.request("GET", "/api/v1/market/instruments", params={"instId": instrument}),
        symbol=symbol,
    )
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
        margin_mode=margin_mode,
        maintenance_tiers=tuple((tier_notional_floor(size), rate) for size, rate in tiers),
    )


def assemble_snapshot(
    *,
    account: WarmAccount,
    instrument: WarmInstrument,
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

    check_demo_margin_mode(account.margin_mode, margin_mode)
    if instrument.margin_mode != account.margin_mode:
        raise ValueError("Demo position tiers were read in another margin mode.")
    leverage = account.leverage.get(instrument.instrument)
    if leverage is None:
        raise ValueError("Demo leverage-info unavailable for the instrument.")
    check_demo_required_leverage(leverage, required_leverage)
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
        native_account_uid=account.native_account_uid,
        account_leverage=leverage,
        margin_mode=account.margin_mode,
        maintenance_tiers=instrument.maintenance_tiers,
    )
