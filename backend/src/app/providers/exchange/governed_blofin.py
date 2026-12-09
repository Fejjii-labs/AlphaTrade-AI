"""Strict BloFin demo adapter for the canonical durable execution protocol.

All prices and fills come from venue responses. Submission only acknowledges an
order: reconciliation reads fills and attached protection separately. No retry,
internal fill fallback, or real venue is supported. The only account-setting
mutation is ``apply_configured_leverage``: the owner-configured leverage and
margin mode, on the allowlisted demo host, on a flat account, read back exactly.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal
from time import monotonic
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from app.core.exchange_safety import BLOFIN_PRODUCTION_HOSTS, is_allowlisted_demo_host
from app.providers.exchange.base import ExchangeBalance
from app.providers.exchange.blofin_account import BloFinAccountProvider
from app.providers.exchange.blofin_client import BloFinClient
from app.providers.exchange.demo_order_book import DemoOrderBook, parse_demo_book, venue_decimal
from app.providers.exchange.demo_preflight import preflight_stage
from app.providers.exchange.errors import ExchangeRequestError
from app.providers.exchange.mapping import to_blofin_inst_id
from app.schemas.manual_demo import DemoReconciliationDiagnostic
from app.schemas.trade_plan import EntrySide, TradePlanRevision

if TYPE_CHECKING:
    from app.providers.exchange.governed_blofin_exit import VerifiedDemoExit
    from app.providers.exchange.governed_blofin_limit import VenueLimit
    from app.providers.exchange.governed_blofin_partial_exits import BloFinDemoReduceOnlyVenue
    from app.providers.exchange.governed_blofin_trigger import TriggerStatus, VenueTrigger


# Autonomous demo plans sized without a risk profile, at the owner-configured
# leverage and margin mode. The app sets and reads them back after the plan
# passes and before the entry (or, without the write, they already read back).
CONFIGURED_DEMO_MARGIN_ASSUMPTION = "configured-demo-leverage"
_DEMO_LEVERAGE_CEILING = Decimal("10")


def demo_order_margin_mode(margin_assumption_id: str, plan_margin_mode: str | None = None) -> str:
    """Profile plans send the isolated mode that was read. Configured plans send
    their stored mode. Every other plan (manual demo) stays cross.

    This is the existing order field. It is not a leverage or margin-mode setting call.
    """

    if margin_assumption_id == "verified-demo-read-leverage":
        return "isolated"
    if margin_assumption_id == "verified-demo-existing-leverage-isolated":
        return "isolated"
    if margin_assumption_id == CONFIGURED_DEMO_MARGIN_ASSUMPTION:
        mode = (plan_margin_mode or "").lower()
        if mode not in {"isolated", "cross"}:
            raise ValueError("Configured demo plan margin mode missing.")
        return mode
    return "cross"


def demo_ladder_refusal(plan: TradePlanRevision) -> str | None:
    """Why a ladder plan cannot be managed after entry, or None.

    Sized at the plan's quantity and execution price, so a ladder that cannot
    be split into lot-sized legs is refused before the entry, never after.
    """

    from app.schemas.common import TradeDirection
    from app.services.partial_exits.ladder import LadderRefusal
    from app.services.partial_exits.paper_terms import parse_partial_exit_terms

    terms = parse_partial_exit_terms(
        plan.model_dump(mode="json"),
        direction=TradeDirection.LONG if plan.side is EntrySide.BUY else TradeDirection.SHORT,
        entry_price=plan.basis_policy.execution_price.value,
        position_size=plan.quantity.value,
    )
    return terms.reason if isinstance(terms, LadderRefusal) else None


def demo_plan_leverage(plan: TradePlanRevision) -> tuple[Decimal | None, str]:
    """Leverage and margin mode the venue must already show before this plan's POST.

    Profile and configured plans require their stored leverage. Every other plan
    trades at the account's existing leverage (``None``) in the mode it was planned for.
    """

    assumption = plan.risk_and_exits.margin_assumption_id
    if assumption == "verified-demo-read-leverage":
        return plan.risk_and_exits.leverage, "isolated"
    if assumption == CONFIGURED_DEMO_MARGIN_ASSUMPTION:
        return plan.risk_and_exits.leverage, demo_order_margin_mode(
            assumption, str(plan.margin_mode.value)
        )
    return None, demo_order_margin_mode(assumption)


@dataclass(frozen=True)
class DemoVenueSnapshot:
    instrument: str
    price: Decimal
    observed_at: datetime
    tick: Decimal
    lot: Decimal
    minimum: Decimal
    multiplier: Decimal
    equity: Decimal
    available: Decimal
    maximum: Decimal
    book: DemoOrderBook
    account_observed_at: datetime
    venue_equity: Decimal | None = None
    native_account_uid: str | None = None
    # Read from the margin-mode endpoint and leverage-info. Written only by
    # apply_configured_leverage, after the plan passes and before the entry.
    account_leverage: Decimal = Decimal("1")
    margin_mode: str = "cross"
    # (notional floor, maintenance rate) from public position tiers. Empty refuses a profile plan.
    maintenance_tiers: tuple[tuple[Decimal, Decimal], ...] = ()


@dataclass(frozen=True)
class DemoFill:
    identity: str
    quantity: Decimal
    price: Decimal
    occurred_at: datetime
    fee: Decimal
    # Preserve the provider's explicit currency. Instrument settlement does not
    # prove the currency of an omitted historical fee.
    fee_currency: str | None = None


@dataclass(frozen=True)
class DemoOrderEvidence:
    order_id: str
    client_order_id: str
    status: str
    fills: tuple[DemoFill, ...]
    protected: bool
    protection_status: str
    protection_order_ids: tuple[str, ...] = ()
    diagnostics: tuple[DemoReconciliationDiagnostic, ...] = ()
    native_tpsl_id: str | None = None
    protection_configured: bool = False
    native_account_uid: str | None = None
    # A fired BloFin trigger only: when BloFin created the market order (the trade's
    # start; the plan itself started when the trigger was armed, maybe hours earlier).
    created_at: datetime | None = None


REUSED_SNAPSHOT_MAX_AGE_SECONDS = 3


def _reusable_snapshot(
    snapshot: DemoVenueSnapshot | None,
    *,
    plan: TradePlanRevision,
    now: datetime,
    required_leverage: Decimal | None,
    margin_mode: str,
) -> bool:
    """A caller's snapshot of this plan's coin and side, read under 3 s ago."""

    if snapshot is None:
        return False
    for observed in (snapshot.observed_at, snapshot.account_observed_at):
        if not 0 <= (now - observed).total_seconds() < REUSED_SNAPSHOT_MAX_AGE_SECONDS:
            return False
    if snapshot.instrument != plan.execution_instrument or snapshot.book.side is not plan.side:
        return False
    if required_leverage is not None and snapshot.account_leverage != required_leverage:
        return False
    return snapshot.margin_mode == margin_mode


def _rows(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, dict):
        return [data]
    return [row for row in data if isinstance(row, dict)] if isinstance(data, list) else []


def _account_rows(data: Any) -> list[dict[str, Any]]:
    """A malformed or possibly truncated account read cannot prove absence."""
    if (
        not isinstance(data, list)
        or len(data) >= 100
        or any(not isinstance(row, dict) for row in data)
    ):
        raise ValueError("Demo account state incomplete or unreadable.")
    return data


def tier_notional_floor(min_size: Decimal) -> Decimal:
    """Use a position-tier ``minSize`` as quote notional. Do not scale it.

    https://docs.blofin.com/index.html (GET /api/v1/market/position-tiers)
    calls ``minSize`` "Minimum position size" and does not say contracts.
    GET Instruments on that page does say order ``minSize`` is in contracts.
    The public BTC-USDT isolated ladder is 0, 2500, 5000, … USDT while
    ``contractValue`` is 0.001. Scaling by contract value and price would
    inflate those brackets and leave the lowest maintenance rate in force.
    The conservative reading uses the published number unchanged.
    """

    return min_size


def _tier_sizes(data: Any) -> tuple[tuple[Decimal, Decimal], ...]:
    """Public position tiers as (quote-notional floor, maintenance rate). No write."""

    message = "Demo maintenance tiers unavailable; no leverage mutation."
    if not isinstance(data, list) or not data:
        raise ValueError(message)
    tiers: list[tuple[Decimal, Decimal]] = []
    for row in data:
        if not isinstance(row, dict):
            raise ValueError(message)
        try:
            rate = Decimal(str(row.get("maintenanceMarginRate")))
            min_size = Decimal(str(row.get("minSize") or "0"))
        except Exception as exc:
            raise ValueError(message) from exc
        if (
            not rate.is_finite()
            or rate < 0
            or rate >= 1
            or not min_size.is_finite()
            or min_size < 0
        ):
            raise ValueError(message)
        tiers.append((min_size, rate))
    return tuple(tiers)


def demo_instrument_terms(
    data: Any, *, symbol: str
) -> tuple[Decimal, Decimal, Decimal, Decimal, Decimal]:
    """(tick, lot, minimum, multiplier, maximum) of a live base-valued linear USDT perpetual."""

    instrument = to_blofin_inst_id(symbol)
    matches = [r for r in _rows(data) if r.get("instId") == instrument]
    if len(matches) != 1 or matches[0].get("state") != "live":
        raise ValueError("Demo instrument unavailable.")
    row = matches[0]
    if (
        row.get("quoteCurrency") != "USDT"
        or row.get("baseCurrency") != symbol.removesuffix("USDT")
        or row.get("contractType") != "linear"
    ):
        raise ValueError("Only base-valued linear USDT contracts are supported.")
    if row.get("instType") not in {"SWAP", "PERPETUAL"}:
        raise ValueError("Demo perpetual instrument required.")
    return (
        venue_decimal(row.get("tickSize")),
        venue_decimal(row.get("lotSize")),
        venue_decimal(row.get("minSize")),
        venue_decimal(row.get("contractValue")),
        venue_decimal(row.get("maxMarketSize")),
    )


def demo_account_margin_mode(account_mode: Any, required: str | None) -> str:
    """The account's margin mode as read; refuses an omitted or different mode (no mutation)."""

    if not account_mode.supplied or account_mode.margin_mode not in {"cross", "isolated"}:
        raise ValueError("Demo margin-mode omitted; no margin-mode mutation.")
    observed = str(account_mode.margin_mode)
    check_demo_margin_mode(observed, required)
    return observed


def check_demo_margin_mode(observed: str, required: str | None) -> None:
    if required == "isolated" and observed != "isolated":
        raise ValueError("Demo account margin mode is not isolated; no margin-mode mutation.")
    if required == "cross" and observed != "cross":
        raise ValueError("Demo account margin mode is not cross; no margin-mode mutation.")


def check_demo_leverage(
    leverage: Any, *, observed_mode: str, required_leverage: Decimal | None
) -> None:
    """Leverage-info must repeat the account's mode and, when required, the leverage."""

    if not leverage.margin_mode_supplied:
        raise ValueError("Demo leverage-info omitted margin mode; no margin-mode mutation.")
    if leverage.margin_mode != observed_mode:
        raise ValueError(
            "Demo leverage-info margin mode does not match the account; no margin-mode mutation."
        )
    check_demo_required_leverage(leverage.leverage, required_leverage)


def check_demo_required_leverage(observed: Decimal, required: Decimal | None) -> None:
    if required is not None and observed != required:
        if required == Decimal("1"):
            raise ValueError("Demo account must already use leverage 1; no leverage mutation.")
        raise ValueError(
            "Demo account leverage does not match required leverage; no leverage mutation."
        )


def _other_market(row: object, instrument: str | None) -> bool:
    return (
        instrument is not None
        and isinstance(row, dict)
        and isinstance(row.get("instId"), str)
        and row["instId"] != instrument
    )


def check_demo_flat_positions(positions: list[dict[str, Any]], instrument: str | None) -> None:
    for position in positions:
        if _other_market(position, instrument):
            continue
        quantity = Decimal(str(position.get("positions")))
        if not quantity.is_finite() or quantity != 0:
            raise ValueError("Demo position already open or unreadable; new entry refused.")


def check_demo_no_pending(pending: list[dict[str, Any]], instrument: str | None) -> None:
    if not all(_other_market(row, instrument) for row in pending):
        raise ValueError("Demo pending orders or protection; new entry refused.")


def demo_account_rows(data: Any) -> list[dict[str, Any]]:
    """A complete account read (positions, pending orders); raises when it cannot prove absence."""

    return _account_rows(data)


def _check_basis(plan: TradePlanRevision, snapshot: DemoVenueSnapshot) -> None:
    evidence = plan.basis_policy.evidence_price.value
    if abs(snapshot.price - evidence) / evidence * Decimal("10000") > (
        plan.basis_policy.tolerance_bps
    ):
        raise ValueError("Demo cross-venue basis moved beyond the authorized bound.")


def _positive(value: Any) -> Decimal:
    parsed = Decimal(str(value))
    if not parsed.is_finite() or parsed <= 0:
        raise ValueError("Positive finite venue value required.")
    return parsed


def _time(value: Any) -> datetime:
    # Venue occurrence timestamps are mandatory. Observation time cannot replace them.
    return datetime.fromtimestamp(int(str(value)) / 1000, tz=UTC)


class GovernedBloFinDemoProvider:
    """Uses an allowlisted demo client and verifies current permissions before send."""

    def __init__(
        self,
        client: BloFinClient,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        partial_exits: bool = False,
    ) -> None:
        self._client = client
        # Set by the governed loop from the per-venue flag (default off). Only
        # then is a ladder submitted, without attached TP/SL, for bot-managed
        # reduce-only closes.
        self.partial_exits_enabled = partial_exits is True
        # Set by the governed loop in demo data mode (services/demo_data_mode.py):
        # flatness is proven for the entry's instrument only. Default account-wide.
        self.flat_per_instrument = False
        self._account = BloFinAccountProvider(client)
        self._clock = clock
        self._expected_native_uid: str | None = None
        # Venue triggers (Telegram level instructions): the algoId BloFin returned, or
        # the code it refused with, per client order id. The dispatcher keeps neither.
        self.trigger_acks: dict[str, str] = {}
        self.trigger_refusals: dict[str, str] = {}

    def require_account_identity(self, native_uid: str) -> None:
        """Pin explicit server experiment ownership before any execution IO."""
        if not native_uid or self._expected_native_uid not in {None, native_uid}:
            raise ValueError("Demo provider cannot change its expected native account.")
        self._expected_native_uid = native_uid

    def _read_usdt_balance(self) -> ExchangeBalance:
        with preflight_stage("balance", "GET /api/v1/account/balance"):
            balances = self._account.get_balances()
            balance = next((b for b in balances if b.asset == "USDT"), None)
            if (
                balance is None
                or len([b for b in balances if b.asset == "USDT"]) != 1
                or not balance.available.is_finite()
                or not balance.total.is_finite()
                or balance.available <= 0
                or balance.total <= 0
            ):
                raise ValueError("Demo USDT equity unavailable.")
        return balance

    def read_demo_equity(self) -> Decimal | None:
        """Read explicit venue equity, including unrealized P&L, even while open."""
        self.verify_permissions()
        return self._read_usdt_balance().equity

    def snapshot(
        self,
        *,
        symbol: str,
        now: datetime,
        side: EntrySide,
        quantity: Decimal | None = None,
        required_leverage: Decimal | None = None,
        margin_mode: str | None = None,
    ) -> DemoVenueSnapshot:
        self.verify_permissions()
        with preflight_stage("position_mode", "GET /api/v1/account/position-mode"):
            if self._account.get_position_mode().position_mode != "net_mode":
                raise ValueError("Governed demo requires the existing NET account mode.")
        with preflight_stage("instrument", "GET /api/v1/market/instruments"):
            instrument = to_blofin_inst_id(symbol)
            tick, lot, minimum, multiplier, maximum = demo_instrument_terms(
                self._client.request(
                    "GET", "/api/v1/market/instruments", params={"instId": instrument}
                ),
                symbol=symbol,
            )
        with preflight_stage("margin_mode", "GET /api/v1/account/margin-mode"):
            # Read only. The only write is apply_configured_leverage, called separately.
            observed_mode = demo_account_margin_mode(
                self._account.get_account_margin_mode(), margin_mode
            )
        with preflight_stage("leverage", "GET /api/v1/account/batch-leverage-info"):
            # Ask with the mode the account endpoint reported. The payload must
            # repeat that mode. A missing field is not replaced by the request.
            leverage = self._account.get_leverage_info(
                inst_id=instrument, margin_mode=observed_mode
            )
            check_demo_leverage(
                leverage, observed_mode=observed_mode, required_leverage=required_leverage
            )
        with preflight_stage("position_tiers", "GET /api/v1/market/position-tiers"):
            tier_rows = self._client.request(
                "GET",
                "/api/v1/market/position-tiers",
                params={"instId": instrument, "marginMode": observed_mode},
            )
            tier_sizes = _tier_sizes(tier_rows)
        account_observed_at = self._clock()
        self.verify_flat_account(instrument if self.flat_per_instrument else None)
        balance = self._read_usdt_balance()
        with preflight_stage("quote", "GET /api/v1/market/books"):
            started = monotonic()
            data = self._client.request(
                "GET", "/api/v1/market/books", params={"instId": instrument, "size": "100"}
            )
            # Preflight IO can outlast the caller's timestamp. Check freshness at receipt.
            now = self._clock()
            book = parse_demo_book(
                data,
                instrument=instrument,
                side=side,
                tick=tick,
                lot=lot,
                received_at=now,
                request_duration_ms=round((monotonic() - started) * 1000, 3),
            )
            book.worst_price(
                minimum if quantity is None else quantity, lot=lot, minimum=minimum, maximum=maximum
            )
        maintenance_tiers = tuple(
            (tier_notional_floor(min_size), rate) for min_size, rate in tier_sizes
        )
        return DemoVenueSnapshot(
            instrument=instrument,
            price=book.price,
            observed_at=book.observed_at,
            tick=tick,
            lot=lot,
            minimum=minimum,
            multiplier=multiplier,
            equity=balance.total,
            available=balance.available,
            venue_equity=balance.equity,
            maximum=maximum,
            book=book,
            account_observed_at=account_observed_at,
            native_account_uid=self._account.native_account_uid,
            account_leverage=leverage.leverage,
            margin_mode=observed_mode,
            maintenance_tiers=maintenance_tiers,
        )

    def verify_flat_account(self, instrument: str | None = None) -> None:
        """Account-wide proof, including orders on other watchlist markets.

        With an ``instrument`` (demo data mode) only that market must be flat and
        idle; every row is still read, and a row without an instId cannot prove
        the market flat.
        """

        with preflight_stage("positions", "GET /api/v1/account/positions"):
            positions = _account_rows(
                self._client.request("GET", "/api/v1/account/positions", signed=True)
            )
            check_demo_flat_positions(positions, instrument)
        for stage, endpoint in (
            ("pending_orders", "orders-pending"),
            ("pending_protection", "orders-tpsl-pending"),
        ):
            with preflight_stage(stage, f"GET /api/v1/trade/{endpoint}"):
                pending = _account_rows(
                    self._client.request(
                        "GET", f"/api/v1/trade/{endpoint}", params={"limit": "100"}, signed=True
                    )
                )
                check_demo_no_pending(pending, instrument)

    def apply_configured_leverage(
        self, *, symbol: str, leverage: Decimal, margin_mode: str
    ) -> dict[str, str]:
        """Set the owner-configured margin mode and leverage, then read both back.

        The only leverage or margin-mode write in this adapter. It refuses a
        client that is not on the allowlisted BloFin demo host, refuses a
        non-flat account (a margin-mode change cannot apply to an open
        position), sends no retry, and raises unless the venue reads back the
        exact requested values. Every refusal is a ValueError with fixed copy.
        Returns the previous and new values for the audit journal.

        BloFin docs:
        - set-margin-mode: https://docs.blofin.com/index.html#set-margin-mode
        - set-leverage: https://docs.blofin.com/index.html#set-leverage
        - batch-leverage-info (list; exactly one row for the instId):
          https://docs.blofin.com/index.html#get-multiple-leverage
          (replaces the deprecated single endpoint,
          https://docs.blofin.com/index.html#get-leverage-deprecated)
        - margin-mode: https://docs.blofin.com/index.html#get-margin-mode
        """

        with preflight_stage("leverage_write_host", "POST /api/v1/account/set-leverage"):
            base_url = getattr(self._client, "base_url", None)
            if (
                not isinstance(base_url, str)
                or not is_allowlisted_demo_host(base_url)
                or (urlsplit(base_url).hostname or "").lower() in BLOFIN_PRODUCTION_HOSTS
            ):
                raise ValueError("Demo leverage write refused: client is not the BloFin demo host.")
        with preflight_stage("leverage_request", "POST /api/v1/account/set-leverage"):
            if (
                margin_mode not in {"isolated", "cross"}
                or not isinstance(leverage, Decimal)
                or not leverage.is_finite()
                or leverage != leverage.to_integral_value()
                or not Decimal("1") <= leverage <= _DEMO_LEVERAGE_CEILING
            ):
                raise ValueError("Demo leverage request invalid; no leverage mutation.")
        self.verify_permissions()
        with preflight_stage("position_mode", "GET /api/v1/account/position-mode"):
            if self._account.get_position_mode().position_mode != "net_mode":
                raise ValueError("Governed demo requires the existing NET account mode.")
        instrument = to_blofin_inst_id(symbol)
        # Leverage is per instrument; the margin mode below is account-wide.
        self.verify_flat_account(instrument if self.flat_per_instrument else None)
        with preflight_stage("margin_mode", "GET /api/v1/account/margin-mode"):
            current = self._account.get_account_margin_mode()
            if not current.supplied:
                raise ValueError("Demo margin-mode omitted; no margin-mode mutation.")
        try:
            previous_leverage = str(
                self._account.get_leverage_info(
                    inst_id=instrument, margin_mode=current.margin_mode
                ).leverage
            )
        except Exception:
            previous_leverage = "unknown"
        if current.margin_mode != margin_mode:
            if self.flat_per_instrument:
                self.verify_flat_account()
            with preflight_stage("margin_mode_write", "POST /api/v1/account/set-margin-mode"):
                try:
                    data = self._client.request(
                        "POST",
                        "/api/v1/account/set-margin-mode",
                        body={"marginMode": margin_mode},
                        signed=True,
                    )
                except Exception as exc:
                    raise ValueError("Demo set-margin-mode failed.") from exc
                rows = _rows(data)
                if len(rows) != 1 or str(rows[0].get("marginMode", "")).lower() != margin_mode:
                    raise ValueError("Demo set-margin-mode was not confirmed.")
        with preflight_stage("leverage_write", "POST /api/v1/account/set-leverage"):
            try:
                data = self._client.request(
                    "POST",
                    "/api/v1/account/set-leverage",
                    body={
                        "instId": instrument,
                        "leverage": format(leverage.to_integral_value(), "f"),
                        "marginMode": margin_mode,
                        "positionSide": "net",
                    },
                    signed=True,
                )
            except Exception as exc:
                raise ValueError("Demo set-leverage failed.") from exc
            rows = _rows(data)
            try:
                confirmed = len(rows) == 1 and (
                    rows[0].get("instId") == instrument
                    and str(rows[0].get("marginMode", "")).lower() == margin_mode
                    and Decimal(str(rows[0].get("leverage"))) == leverage
                )
            except Exception:
                confirmed = False
            if not confirmed:
                raise ValueError("Demo set-leverage was not confirmed.")
        with preflight_stage("leverage_readback", "GET /api/v1/account/batch-leverage-info"):
            account_mode = self._account.get_account_margin_mode()
            if not account_mode.supplied or account_mode.margin_mode != margin_mode:
                raise ValueError("Demo margin mode read-back does not match the configured mode.")
            info = self._account.get_leverage_info(inst_id=instrument, margin_mode=margin_mode)
            if not info.margin_mode_supplied or info.margin_mode != margin_mode:
                raise ValueError("Demo margin mode read-back does not match the configured mode.")
            if info.leverage != leverage:
                raise ValueError("Demo leverage read-back does not match the configured leverage.")
        return {
            "inst_id": instrument,
            "previous_margin_mode": current.margin_mode,
            "previous_leverage": previous_leverage,
            "margin_mode": margin_mode,
            "leverage": format(leverage.to_integral_value(), "f"),
            "margin_mode_changed": str(current.margin_mode != margin_mode).lower(),
        }

    def verify_permissions(self) -> None:
        with preflight_stage("permissions", "GET /api/v1/user/query-apikey"):
            permissions = self._account.get_account_permissions()
            if (
                not permissions.can_read
                or not permissions.can_trade
                or permissions.can_withdraw
                or permissions.can_transfer
            ):
                raise ValueError("Verified read/trade-only demo permissions required.")
            if (
                self._expected_native_uid is not None
                and self._account.native_account_uid != self._expected_native_uid
            ):
                raise ValueError("Demo execution connection differs from the owned native account.")

    def read_funding_rate(self, *, symbol: str) -> Decimal | None:
        """Finite public funding print, or None when the GET fails.

        A failure is not replaced with the mock 0.0001 fallback. Callers use
        the documented floor instead. This does not place an order.
        """

        try:
            data = self._client.request(
                "GET",
                "/api/v1/market/funding-rate",
                params={"instId": to_blofin_inst_id(symbol)},
            )
        except Exception:
            return None
        row = data[0] if isinstance(data, list) and data else data
        if not isinstance(row, dict):
            return None
        raw = row.get("fundingRate")
        if raw is None or raw == "":
            return None
        try:
            rate = Decimal(str(raw))
        except Exception:
            return None
        if not rate.is_finite():
            return None
        return rate

    def read_open_liquidation(self, *, inst_id: str) -> Decimal | None:
        """Liquidation price of one open position. None when that market is flat.

        A missing price on an open position is not treated as safe. Callers
        distinguish None (flat) from a read that raises.
        """

        for position in self._account.get_positions():
            if position.inst_id == inst_id:
                if position.liquidation_price is None or position.liquidation_price <= 0:
                    raise ValueError("Demo liquidation price unavailable.")
                return position.liquidation_price
        return None

    def reconcile_exit(
        self, *, plan: TradePlanRevision, entry: DemoOrderEvidence
    ) -> VerifiedDemoExit | None:
        from app.providers.exchange.governed_blofin_exit import reconcile_demo_exit

        self.verify_permissions()
        uid = self._account.native_account_uid
        if uid != entry.native_account_uid:
            raise ValueError("Demo account identity changed before exit reconciliation.")
        result = reconcile_demo_exit(
            self._client,
            plan=plan,
            entry=entry,
            clock=self._clock,
            per_instrument=self.flat_per_instrument,
        )
        self.verify_permissions()
        if self._account.native_account_uid != uid:
            raise ValueError("Demo account identity changed during exit reconciliation.")
        return result

    def submit(
        self,
        *,
        plan: TradePlanRevision,
        client_order_id: str,
        before_post: Callable[[], None],
        snapshot: DemoVenueSnapshot | None = None,
        send_deadline: datetime | None = None,
    ) -> str:
        """One POST, with stop and target attached to the entry order.

        ``send_deadline`` (BloFin trigger plans): the POST must start before it
        (dispatch authorization + 10 s, ``trigger_send_deadline``).

        ``snapshot``: a governed snapshot the caller read for this plan at most
        ``REUSED_SNAPSHOT_MAX_AGE_SECONDS`` ago (Telegram "now" trades, latency
        route R5). Every check below runs against it unchanged, and the POST
        still requires it to be under 10 s old, the same staleness rule a fresh
        read gets. Anything else (older, other coin or side, other leverage or
        margin mode) reads a fresh snapshot as before.
        """
        exits = plan.risk_and_exits
        ladder = (
            len(exits.targets) != 1
            or exits.targets[0].quantity_fraction != 1
            or exits.runner.enabled
        )
        if ladder and (
            not self.partial_exits_enabled or plan.schema_version == "ManualDemoTradePlanV1"
        ):
            # The attached TP closes the whole position at targets[0]. A ladder
            # must never be coerced into that; without the demo partial-exit
            # flag it is not dispatched at all.
            raise ValueError("Demo entry supports one full-size target; ladder refused.")
        if ladder:
            refusal = demo_ladder_refusal(plan)
            if refusal is not None:
                raise ValueError(f"Demo ladder refused before entry: {refusal}.")
        # Read only: no leverage or margin-mode write here. A configured leverage
        # was set and read back just before the claim, so any drift refuses; other
        # plans trade at the account's existing leverage.
        required_leverage, required_mode = demo_plan_leverage(plan)
        if not _reusable_snapshot(
            snapshot,
            plan=plan,
            now=self._clock(),
            required_leverage=required_leverage,
            margin_mode=required_mode,
        ):
            snapshot = self.snapshot(
                symbol=plan.execution_instrument.replace("-", ""),
                now=self._clock(),
                side=plan.side,
                quantity=plan.quantity.value,
                required_leverage=required_leverage,
                margin_mode=required_mode,
            )
        assert snapshot is not None
        rules = plan.instrument_rules
        if (snapshot.tick, snapshot.lot, snapshot.minimum, snapshot.multiplier) != (
            rules.tick_size,
            rules.lot_size,
            rules.minimum_quantity,
            rules.contract_multiplier,
        ) or plan.quantity.value > snapshot.maximum:
            raise ValueError("Demo instrument constraints changed before dispatch.")
        from app.providers.exchange.governed_blofin_trigger import venue_trigger

        trigger = venue_trigger(plan)
        if trigger is not None:
            return self._submit_trigger(
                plan,
                trigger,
                snapshot=snapshot,
                client_order_id=client_order_id,
                before_post=before_post,
                ladder=ladder,
                send_deadline=send_deadline,
            )
        from app.providers.exchange.governed_blofin_limit import venue_limit

        limit = venue_limit(plan)
        if limit is not None:
            return self._submit_limit(
                plan,
                limit,
                snapshot=snapshot,
                client_order_id=client_order_id,
                before_post=before_post,
                ladder=ladder,
            )
        worst_price = snapshot.book.worst_price(
            plan.quantity.value,
            lot=snapshot.lot,
            minimum=snapshot.minimum,
            maximum=snapshot.maximum,
        )
        if any(
            not plan.entry_zone.lower <= price <= plan.entry_zone.upper
            for price in (snapshot.price, worst_price)
        ):
            raise ValueError("Executable demo depth is outside the authorized entry range.")
        if (
            max(
                abs(price - plan.basis_policy.execution_price.value)
                for price in (snapshot.price, worst_price)
            )
            / plan.basis_policy.execution_price.value
            * Decimal("10000")
            > plan.slippage_policy.maximum_bps
        ):
            raise ValueError("Demo execution quote moved beyond the authorized slippage bound.")
        _check_basis(plan, snapshot)
        if exits.margin_assumption_version == "2":
            from app.services.demo_risk_v2 import demo_v2_venue_refusal

            refusal = demo_v2_venue_refusal(plan, snapshot, worst_price)
            if refusal is not None:
                raise ValueError(refusal)
        if plan.schema_version == "ManualDemoTradePlanV1":
            from app.services.manual_demo_policy import validate_manual_demo

            validate_manual_demo(plan, snapshot, now=self._clock())
        body = {
            "instId": plan.execution_instrument,
            "marginMode": demo_order_margin_mode(
                plan.risk_and_exits.margin_assumption_id, str(plan.margin_mode.value)
            ),
            "positionSide": "net",
            "side": "buy" if plan.side is EntrySide.BUY else "sell",
            "orderType": "market",
            "size": str(plan.quantity.value),
            "clientOrderId": client_order_id,
        }
        if not ladder:
            body.update(
                {
                    "slTriggerPrice": str(plan.risk_and_exits.stop.value),
                    "slOrderPrice": "-1",
                    "tpTriggerPrice": str(plan.risk_and_exits.targets[0].price.value),
                    "tpOrderPrice": "-1",
                }
            )
        # A ladder carries no attached TP/SL: BloFin does not document how an
        # attached TP/SL is sized once the position is partly reduced, so every
        # ladder exit is a bot-managed market reduceOnly close.

        def verify_deadline() -> None:
            now = self._clock()
            if now >= plan.valid_until:
                raise ValueError("Demo plan expired during dispatch preflight.")
            if not 0 <= (now - snapshot.observed_at).total_seconds() < 10:
                raise ValueError("Demo quote stale or future dated.")
            if plan.schema_version == "ManualDemoTradePlanV1":
                validate_manual_demo(plan, snapshot, now=now)

        return self._post_entry(body, client_order_id, verify_deadline, before_post)

    def _post_entry(
        self,
        body: dict[str, str],
        client_order_id: str,
        verify_deadline: Callable[[], None],
        before_post: Callable[[], None],
    ) -> str:
        """The one ``/trade/order`` POST of an entry; returns BloFin's orderId."""
        verify_deadline()
        before_post()
        # Check after the safety callback and transport throttle, immediately before native send.
        rows = _rows(
            self._client.request(
                "POST", "/api/v1/trade/order", body=body, signed=True, before_send=verify_deadline
            )
        )
        if len(rows) != 1:
            raise ValueError("Ambiguous demo submit response.")
        row = rows[0]
        if str(row.get("code", "0")) != "0":
            raise ExchangeRequestError("Demo entry/protection rejected.")
        order_id = str(row.get("orderId", ""))
        if not order_id or row.get("clientOrderId", client_order_id) != client_order_id:
            raise ValueError("Ambiguous demo submit identity.")
        return order_id

    def _submit_limit(
        self,
        plan: TradePlanRevision,
        limit: VenueLimit,
        *,
        snapshot: DemoVenueSnapshot,
        client_order_id: str,
        before_post: Callable[[], None],
        ladder: bool,
    ) -> str:
        """One plain ``limit`` POST at the plan's signal price, resting on BloFin until the
        signal expires (the bot cancels it then), with the plan's stop attached (and its
        single target when the bot runs no ladder), so a fill is never unprotected, even
        while the worker is down. A ladder's targets stay bot-managed; the attached stop
        protects the fill until the bot's backup stop rests (as for a fired trigger).

        Plain, not post-only: the lab fills a limit the market already trades through at
        the open (``research/lab/replay.py`` ``signal_limit_fill``); post-only would refuse
        exactly those orders. Such a fill pays the taker fee, which the journal records.
        """
        exits = plan.risk_and_exits
        is_long = plan.side is EntrySide.BUY
        stop = exits.stop.value
        if (
            limit.price != plan.basis_policy.execution_price.value
            or not plan.entry_zone.lower <= limit.price <= plan.entry_zone.upper
        ):
            raise ValueError("Demo limit price differs from the plan.")
        if (is_long and not snapshot.price > stop) or (not is_long and not snapshot.price < stop):
            raise ValueError("Demo price already reached the stop; limit entry refused.")
        if self._clock() >= limit.rest_until:
            raise ValueError("Demo limit entry window already ended.")
        _check_basis(plan, snapshot)
        if exits.margin_assumption_version == "2":
            from app.services.demo_risk_v2 import demo_v2_venue_refusal

            adverse = plan.entry_zone.upper if is_long else plan.entry_zone.lower
            refusal = demo_v2_venue_refusal(plan, replace(snapshot, price=limit.price), adverse)
            if refusal is not None:
                raise ValueError(refusal)
        body = {
            "instId": plan.execution_instrument,
            "marginMode": demo_order_margin_mode(
                exits.margin_assumption_id, str(plan.margin_mode.value)
            ),
            "positionSide": "net",
            "side": "buy" if is_long else "sell",
            "orderType": "limit",
            "price": str(limit.price),
            "size": str(plan.quantity.value),
            "clientOrderId": client_order_id,
            "slTriggerPrice": str(stop),
            "slOrderPrice": "-1",
        }
        if not ladder:
            body.update({"tpTriggerPrice": str(exits.targets[0].price.value), "tpOrderPrice": "-1"})

        def verify_deadline() -> None:
            now = self._clock()
            if now >= plan.valid_until:
                raise ValueError("Demo plan expired during dispatch preflight.")
            if not 0 <= (now - snapshot.observed_at).total_seconds() < 10:
                raise ValueError("Demo quote stale or future dated.")

        return self._post_entry(body, client_order_id, verify_deadline, before_post)

    def _submit_trigger(
        self,
        plan: TradePlanRevision,
        trigger: VenueTrigger,
        *,
        snapshot: DemoVenueSnapshot,
        client_order_id: str,
        before_post: Callable[[], None],
        ladder: bool,
        send_deadline: datetime | None = None,
    ) -> str:
        """One ``order-algo`` POST: a market order BloFin sends when the last price
        touches the level, with the plan's stop attached (and its single target when
        the bot runs no ladder). A ladder's targets stay bot-managed, as for a bot
        entry; the attached stop protects the fill until the bot's backup stop rests.
        """
        from app.providers.exchange.errors import ExchangeOrderRefusedError
        from app.providers.exchange.governed_blofin_trigger import (
            TRIGGER_SEND_SECONDS,
            TriggerRefusedError,
            place_trigger,
            trigger_client_order_id,
        )

        is_long = plan.side is EntrySide.BUY
        price = snapshot.price
        if (trigger.direction == "rises_to" and not price < trigger.price) or (
            trigger.direction == "falls_to" and not price > trigger.price
        ):
            # BloFin would fire it at once (or on the way back): never what was armed.
            raise ValueError("Demo price already reached the trigger level.")
        exits = plan.risk_and_exits
        if exits.margin_assumption_version == "2":
            from app.services.demo_risk_v2 import demo_v2_venue_refusal

            adverse = plan.entry_zone.upper if is_long else plan.entry_zone.lower
            refusal = demo_v2_venue_refusal(plan, replace(snapshot, price=trigger.price), adverse)
            if refusal is not None:
                raise ValueError(refusal)
        attached: dict[str, str] = {
            "slTriggerPrice": str(exits.stop.value),
            "slOrderPrice": "-1",
        }
        if not ladder:
            attached.update(
                {"tpTriggerPrice": str(exits.targets[0].price.value), "tpOrderPrice": "-1"}
            )
        body: dict[str, object] = {
            "instId": plan.execution_instrument,
            "marginMode": demo_order_margin_mode(
                exits.margin_assumption_id, str(plan.margin_mode.value)
            ),
            "positionSide": "net",
            "side": "buy" if is_long else "sell",
            "size": str(plan.quantity.value),
            "orderType": "trigger",
            "triggerPrice": str(trigger.price),
            "triggerPriceType": "last",
            "orderPrice": "-1",
            # One venue id per plan, whichever command sends or adopts it.
            "clientOrderId": trigger_client_order_id(plan),
            "attachAlgoOrders": [attached],
        }

        def verify_deadline() -> None:
            now = self._clock()
            if now >= plan.valid_until:
                raise ValueError("Demo plan expired during dispatch preflight.")
            if not 0 <= (now - snapshot.observed_at).total_seconds() < TRIGGER_SEND_SECONDS:
                raise ValueError("Demo quote stale or future dated.")
            if send_deadline is not None and now >= send_deadline:
                # Slow reads after dispatch was authorized: the send window is over.
                raise ValueError("Demo trigger send window passed.")

        verify_deadline()
        before_post()
        try:
            algo_id = place_trigger(self._client, body, before_send=verify_deadline)
        except TriggerRefusedError as exc:
            self.trigger_refusals[client_order_id] = exc.code
            raise ExchangeOrderRefusedError(str(exc)) from exc
        except ExchangeRequestError as exc:
            code = None if exc.details is None else exc.details.venue_error_code
            status = None if exc.details is None else exc.details.http_status
            if code and status is not None and status < 500:
                # BloFin's envelope refused the one algo order: nothing rests.
                self.trigger_refusals[client_order_id] = code
                raise ExchangeOrderRefusedError(str(exc), details=exc.details) from exc
            raise
        self.trigger_acks[client_order_id] = algo_id
        return algo_id

    def trigger_status(self, *, plan: TradePlanRevision) -> TriggerStatus:
        """Where the plan's resting trigger is (read only, every page since arming)."""
        from app.providers.exchange.governed_blofin_trigger import (
            read_trigger,
            trigger_client_order_id,
        )

        self.verify_permissions()
        return read_trigger(
            self._client,
            inst_id=plan.execution_instrument,
            client_order_id=trigger_client_order_id(plan),
            since=plan.valid_from,
        )

    def trigger_position(self, *, plan: TradePlanRevision) -> Decimal:
        """The open net position on the plan's coin (0 when flat), read fresh."""

        self.verify_permissions()
        rows = _account_rows(self._client.request("GET", "/api/v1/account/positions", signed=True))
        total = Decimal("0")
        for row in rows:
            if row.get("instId") != plan.execution_instrument:
                continue
            quantity = Decimal(str(row.get("positions")))
            if not quantity.is_finite():
                raise ValueError("Unreadable demo position.")
            total += abs(quantity)
        return total

    def cancel_trigger(self, *, plan: TradePlanRevision) -> TriggerStatus:
        """Cancel our resting trigger (if it still rests) and read it back once.

        Returns the status read after the request: ``canceled`` (done), ``effective``
        (it fired first: adopt the fill), ``live`` (not yet; ask again) or ``absent``.
        """
        from app.providers.exchange.governed_blofin_trigger import (
            cancel_trigger,
            read_trigger,
            trigger_client_order_id,
            venue_trigger,
        )

        if venue_trigger(plan) is None or not is_allowlisted_demo_host(self._client.base_url):
            raise ValueError("Only a BloFin demo trigger plan can be cancelled here.")
        self.verify_permissions()
        inst_id = plan.execution_instrument

        def read() -> TriggerStatus:
            return read_trigger(
                self._client,
                inst_id=inst_id,
                client_order_id=trigger_client_order_id(plan),
                since=plan.valid_from,
            )

        status = read()
        if status.state != "live" or status.algo_id is None:
            return status
        # Already fired or cancelled between the read and the cancel: the read decides.
        with suppress(ExchangeRequestError):
            cancel_trigger(self._client, inst_id=inst_id, algo_id=status.algo_id)
        return read()

    def cancel_trigger_attached_stop(self, *, plan: TradePlanRevision, entry_order_id: str) -> bool:
        """Remove the trigger's attached stop once the bot's backup stop rests."""
        from app.providers.exchange.governed_blofin_trigger import cancel_attached_stop

        if not is_allowlisted_demo_host(self._client.base_url):
            raise ValueError("Attached stops are cancelled on the BloFin demo host only.")
        self.verify_permissions()
        return cancel_attached_stop(
            self._client,
            inst_id=plan.execution_instrument,
            entry_order_id=entry_order_id,
            close_side="sell" if plan.side is EntrySide.BUY else "buy",
        )

    def close_trigger_fill(self, *, plan: TradePlanRevision, entry: DemoOrderEvidence) -> None:
        """A fired trigger filled beyond its stop (fast market): close it now with one
        reduce-only market order for the filled size (it can only reduce the position).
        Client id ``sx`` + 24 hex of the entry's, so a repeat is refused by BloFin and the
        exit proof reads it as an ordinary reduce-only close."""
        import hashlib

        from app.providers.exchange.governed_blofin_trigger import venue_trigger

        if venue_trigger(plan) is None or not is_allowlisted_demo_host(self._client.base_url):
            raise ValueError("Only a fired BloFin demo trigger can be closed here.")
        size = sum((fill.quantity for fill in entry.fills), Decimal("0"))
        if size <= 0:
            raise ValueError("Nothing filled to close.")
        self._require_close_identity()
        body = {
            "instId": plan.execution_instrument,
            "marginMode": demo_order_margin_mode(
                plan.risk_and_exits.margin_assumption_id, str(plan.margin_mode.value)
            ),
            "positionSide": "net",
            "side": "sell" if plan.side is EntrySide.BUY else "buy",
            "orderType": "market",
            "size": str(size),
            "reduceOnly": "true",
            "clientOrderId": "sx" + hashlib.sha256(entry.client_order_id.encode()).hexdigest()[:24],
        }
        rows = _rows(self._client.request("POST", "/api/v1/trade/order", body=body, signed=True))
        if len(rows) != 1 or str(rows[0].get("code", "0")) != "0":
            raise ExchangeRequestError("Demo slippage close refused.")

    def partial_exit_venue(
        self, plan: TradePlanRevision, *, entry_client_order_id: str | None = None
    ) -> BloFinDemoReduceOnlyVenue:
        from app.providers.exchange.governed_blofin_partial_exits import (
            BloFinDemoReduceOnlyVenue,
        )

        if not self.partial_exits_enabled:
            raise ValueError("Demo partial exits are disabled.")
        return BloFinDemoReduceOnlyVenue(
            self._client,
            plan=plan,
            require_identity=self._require_close_identity,
            per_instrument=self.flat_per_instrument,
            entry_client_order_id=entry_client_order_id,
        )

    def _require_close_identity(self) -> None:
        self.verify_permissions()
        expected = self._expected_native_uid
        if expected is not None and self._account.native_account_uid != expected:
            raise ValueError("Demo account identity changed before a partial-exit close.")

    def cancel_limit_entry(self, *, plan: TradePlanRevision, evidence: DemoOrderEvidence) -> None:
        """Cancel our resting Nested limit entry, or its unfilled rest after a partial fill.

        The answer proves nothing: the next reconcile reads the order back by our client id
        (``canceled``, or ``filled`` when it filled first) and only that read decides."""
        from app.providers.exchange.governed_blofin_limit import venue_limit

        if venue_limit(plan) is None or not is_allowlisted_demo_host(self._client.base_url):
            raise ValueError("Only a BloFin demo limit entry can be cancelled here.")
        if evidence.status not in {"live", "partially_filled"} or not evidence.order_id:
            raise ValueError("Verified resting limit entry required for cancellation.")
        self.verify_permissions()
        with suppress(ExchangeRequestError):
            self._client.request(
                "POST",
                "/api/v1/trade/cancel-order",
                signed=True,
                body={"instId": plan.execution_instrument, "orderId": evidence.order_id},
            )

    def cancel_entry(self, *, plan: TradePlanRevision, evidence: DemoOrderEvidence) -> None:
        """Cancel only an identity-verified live entry, never its protective TPSL."""
        self.verify_permissions()
        if (
            plan.schema_version != "ManualDemoTradePlanV1"
            or evidence.status not in {"live", "partially_filled"}
            or not evidence.order_id
            or not evidence.client_order_id
        ):
            raise ValueError("Verified pending manual demo entry required for cancellation.")
        self._client.request(
            "POST",
            "/api/v1/trade/cancel-order",
            signed=True,
            body={"instId": plan.execution_instrument, "orderId": evidence.order_id},
        )
        # An acknowledgment is not proof of cancellation. Caller must read again.

    def reconcile(
        self, *, plan: TradePlanRevision, client_order_id: str
    ) -> DemoOrderEvidence | None:
        """Read by durable client id. Absence never authorizes another POST."""
        from app.providers.exchange.demo_reconciliation import (
            reconcile_native,
            reconcile_trigger_native,
        )
        from app.providers.exchange.governed_blofin_trigger import (
            trigger_client_order_id,
            venue_trigger,
        )

        # Read UID using this execution connection, never the activity key or an owner pin.
        self.verify_permissions()
        if venue_trigger(plan) is not None:
            # A resting BloFin trigger has no order by client id until it fires, and its
            # venue id belongs to the plan (a late fill can be adopted by a new command).
            evidence = reconcile_trigger_native(
                self._client,
                plan=plan,
                client_order_id=trigger_client_order_id(plan),
                clock=self._clock,
            )
            if evidence is not None:
                # The record keeps the command's own client id (backup stop id, exit
                # resolution); the venue id is the plan's (``trigger_client_order_id``).
                evidence = replace(evidence, client_order_id=client_order_id)
        else:
            evidence = reconcile_native(
                self._client, plan=plan, client_order_id=client_order_id, clock=self._clock
            )
        return (
            replace(evidence, native_account_uid=self._account.native_account_uid)
            if evidence is not None
            else None
        )
