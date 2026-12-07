"""BloFin DEMO trigger (algo) orders for owner Telegram level instructions (Option 2).

A plain level instruction rests on BloFin as one ``trigger`` order, so BloFin fills
it the moment the last price touches the level, whatever our worker is doing.
Venue facts measured on the practice account (SOL-USDT, 7 Dec 2026) are in
``docs/blofin_trigger_orders.md``; everything here is written against them:

- place: ``POST /api/v1/trade/order-algo`` (``orderType=trigger``,
  ``triggerPriceType=last``, ``orderPrice=-1`` = market) answers ``{algoId,
  clientOrderId, code}``. A refusal (e.g. ``102071``, trigger equal to the last
  price) comes back inside ``data`` with ``algoId`` null: nothing rests.
- read: ``GET /orders-algo-pending`` lists it ``live`` with our clientOrderId;
  ``GET /orders-algo-history`` shows ``canceled`` or ``effective``.
- cancel: ``POST /api/v1/trade/cancel-algo`` ``{instId, algoId, orderType}``. An
  acknowledgment proves nothing: the caller reads back until history says
  ``canceled`` (or ``effective``: it fired first and is adopted).
- fire: BloFin creates a MARKET order whose ``clientOrderId`` is EMPTY and whose
  ``algoClientOrderId``/``algoId`` name ours. Its attached stop becomes a
  separate TP/SL order (blank clientOrderId, ``sourceOrderId`` = the market order).

Only rows carrying our exact client id are ever read as ours; the owner's own
algo orders (any other id) are ignored. Demo host only: every call goes through
the governed demo ``BloFinClient``, which refuses any other host.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from app.providers.exchange.blofin_client import BloFinClient
from app.providers.exchange.errors import ExchangeError

ORDER_ALGO = "/api/v1/trade/order-algo"
CANCEL_ALGO = "/api/v1/trade/cancel-algo"
ALGO_PENDING = "/api/v1/trade/orders-algo-pending"
ALGO_HISTORY = "/api/v1/trade/orders-algo-history"
ORDERS_PENDING = "/api/v1/trade/orders-pending"
ORDERS_HISTORY = "/api/v1/trade/orders-history"
TPSL_PENDING = "/api/v1/trade/orders-tpsl-pending"
CANCEL_TPSL = "/api/v1/trade/cancel-tpsl"

# The plan carries its trigger as one calculation input (hash-bound, immutable).
TRIGGER_PRICE_INPUT = "venue_trigger_price"
TRIGGER_FORMULA = "blofin-trigger-last"
DIRECTIONS = ("rises_to", "falls_to")
# BloFin: "The trigger price cannot be equal to the latest transaction price."
TRIGGER_AT_LAST_PRICE = "102071"
# The POST must start within this many seconds of its governed snapshot.
TRIGGER_SEND_SECONDS = 10


class TriggerReadError(ValueError):
    """A read that proves neither presence nor absence (full page, malformed, not yet
    visible). The caller asks again later; it never counts as absence."""


class TriggerRefusedError(ValueError):
    """BloFin answered and placed nothing (no algoId)."""

    def __init__(self, code: str) -> None:
        super().__init__(f"BloFin refused the trigger order ({code}).")
        self.code = code


@dataclass(frozen=True, slots=True)
class VenueTrigger:
    price: Decimal
    direction: str  # "rises_to" | "falls_to"


@dataclass(frozen=True, slots=True)
class TriggerStatus:
    """``live`` (resting), ``effective`` (fired; ``order`` is the market order it made),
    ``canceled``, ``failed`` (BloFin's ``order_failed``) or ``absent``."""

    state: str
    algo_id: str | None = None
    order: dict[str, Any] | None = None


def trigger_input(price: Decimal, direction: str) -> dict[str, object]:
    """The plan's calculation input that marks it as a venue trigger."""

    if direction not in DIRECTIONS:
        raise ValueError("Unknown trigger direction.")
    return {
        "name": TRIGGER_PRICE_INPUT,
        "input_value": price,
        "result_value": price,
        "unit": "USDT",
        "formula_id": f"{TRIGGER_FORMULA}:{direction}",
        "formula_version": "1",
        "precision": 18,
        "rounding_mode": "ROUND_HALF_EVEN",
        "conservative_remainder": "0",
    }


def venue_trigger(plan: object) -> VenueTrigger | None:
    """The trigger of an owner-instruction plan that rests on BloFin, else None."""

    if getattr(plan, "schema_version", None) != "OwnerInstructionTradePlanV1":
        return None
    rows = [
        item
        for item in getattr(plan, "calculation_inputs", ())
        if getattr(item, "name", None) == TRIGGER_PRICE_INPUT
    ]
    if not rows:
        return None
    if len(rows) != 1:
        raise ValueError("Ambiguous venue trigger on the plan.")
    formula, _, direction = str(rows[0].formula_id).partition(":")
    price = Decimal(rows[0].result_value)
    if formula != TRIGGER_FORMULA or direction not in DIRECTIONS or price <= 0:
        raise ValueError("Unreadable venue trigger on the plan.")
    return VenueTrigger(price=price, direction=direction)


def _paged(
    client: BloFinClient, endpoint: str, *, cursor: str, params: dict[str, str]
) -> list[dict[str, Any]]:
    """Every row of a BloFin list read, page by page (``after`` = the last id).

    A full last page asks for the next one; a malformed page, an overlapping cursor
    or the page budget running out raises: none of them proves absence."""
    from app.providers.exchange.demo_reconciliation import history_rows

    try:
        return history_rows(
            client, endpoint=f"GET {endpoint}", cursor_field=cursor, params=params, max_pages=10
        )
    except ValueError as exc:
        raise TriggerReadError("BloFin trigger read incomplete.") from exc


def trigger_client_order_id(plan: object) -> str:
    """The trigger's clientOrderId on BloFin (``AT`` + 30 hex), from the plan's
    evidence id: the owner's instruction (``owner_plan``). Every plan built for that
    instruction (the claim, or a re-claim adopting a late fill) reads the same algo
    order; another instruction never shares it."""

    evidence = tuple(getattr(plan, "evidence_ids", ()))
    if len(evidence) != 1:
        raise ValueError("A trigger plan names exactly one instruction.")
    return "AT" + hashlib.sha256(f"telegram-trigger:{evidence[0]}".encode()).hexdigest()[:30]


def trigger_send_deadline(plan: object, *, anchor: datetime | None) -> datetime:
    """The last moment a trigger plan's one POST could still start.

    ``valid_until`` is the instruction's expiry (hours away), but the POST must start
    within ``TRIGGER_SEND_SECONDS`` of the snapshot read just before dispatch was
    authorized (``_submit_trigger``'s deadline check), so the dispatch authorization
    (or, never authorized, the claim) plus that bound ends the window. Venue absence
    read after this plus the absence margin is proof nothing was placed."""

    valid_until: datetime = plan.valid_until  # type: ignore[attr-defined]
    if anchor is None:
        return valid_until
    return min(valid_until, anchor + timedelta(seconds=TRIGGER_SEND_SECONDS))


# History reads start this long before the plan (clock skew between us and BloFin
# must never hide a trigger placed ~1 s after the plan); rows are filtered by our
# client id anyway.
READ_SKEW = timedelta(minutes=5)


def _since(at: datetime) -> str:
    return str(int((at - READ_SKEW).timestamp() * 1000))


def place_trigger(
    client: BloFinClient,
    body: dict[str, object],
    *,
    before_send: Callable[[], None] | None = None,
) -> str:
    """One POST. Returns the algoId; ``TriggerRefusedError`` when BloFin placed nothing."""

    data = client.request("POST", ORDER_ALGO, body=body, signed=True, before_send=before_send)
    rows = data if isinstance(data, list) else [data]
    if len(rows) != 1 or not isinstance(rows[0], dict):
        raise ValueError("Ambiguous BloFin trigger response.")
    row = rows[0]
    algo_id = row.get("algoId")
    code = str(row.get("code", "0"))
    if code != "0" or not algo_id:
        # Measured: a refused trigger answers inside data with algoId null.
        raise TriggerRefusedError(code if code != "0" else "no_algo_id")
    if row.get("clientOrderId") not in (None, "", body["clientOrderId"]):
        raise ValueError("Ambiguous BloFin trigger identity.")
    return str(algo_id)


def cancel_trigger(client: BloFinClient, *, inst_id: str, algo_id: str) -> None:
    """Ask BloFin to cancel our algo order. The answer proves nothing: read it back."""

    client.request(
        "POST",
        CANCEL_ALGO,
        body={"instId": inst_id, "algoId": algo_id, "orderType": "trigger"},
        signed=True,
    )


def read_trigger(
    client: BloFinClient, *, inst_id: str, client_order_id: str, since: datetime
) -> TriggerStatus:
    """Where our trigger is now, from complete paged reads of the algo orders and
    history created since ``since`` (the plan's start). ``absent`` needs every page;
    anything unreadable or not yet visible raises ``TriggerReadError``."""

    base = {"orderType": "trigger", "instId": inst_id}
    pending = [
        row
        for row in _paged(client, ALGO_PENDING, cursor="algoId", params=base)
        if row.get("clientOrderId") == client_order_id
    ]
    if len(pending) > 1:
        raise TriggerReadError("Two resting triggers carry our client id.")
    if pending:
        row = pending[0]
        if row.get("state", "live") != "live" or not row.get("algoId"):
            raise TriggerReadError("Resting trigger in an unexpected state.")
        return TriggerStatus("live", str(row["algoId"]))
    history = [
        row
        for row in _paged(
            client, ALGO_HISTORY, cursor="algoId", params={**base, "begin": _since(since)}
        )
        if row.get("clientOrderId") == client_order_id
    ]
    if not history:
        return TriggerStatus("absent")
    if len(history) > 1:
        raise TriggerReadError("Two trigger history rows carry our client id.")
    row = history[0]
    algo_id = str(row.get("algoId") or "") or None
    state = row.get("state")
    if state in {"canceled", "cancelled"}:
        return TriggerStatus("canceled", algo_id)
    if state == "order_failed":
        return TriggerStatus("failed", algo_id)
    if state != "effective" or algo_id is None:
        raise TriggerReadError("Trigger history in an unexpected state.")
    order = triggered_order(client, inst_id, client_order_id, since=since)
    return TriggerStatus("effective", algo_id, order)


def triggered_order(
    client: BloFinClient, inst_id: str, client_order_id: str, *, since: datetime
) -> dict[str, Any]:
    """The market order BloFin made when our trigger fired.

    Its own clientOrderId is empty; it names ours in ``algoClientOrderId``. Pending
    first (a market order is normally filled within milliseconds), then the order
    history since the plan's start, every page (a busy coin has many orders).
    """

    reads = (
        (ORDERS_PENDING, {"instId": inst_id}),
        (ORDERS_HISTORY, {"instId": inst_id, "begin": _since(since)}),
    )
    for endpoint, params in reads:
        rows = [
            row
            for row in _paged(client, endpoint, cursor="orderId", params=params)
            if row.get("algoClientOrderId") == client_order_id
        ]
        if len(rows) > 1:
            raise TriggerReadError("Two orders name our trigger.")
        if rows:
            return rows[0]
    raise TriggerReadError("The triggered order is not visible yet.")


def attached_stop(
    client: BloFinClient,
    *,
    inst_id: str,
    entry_order_id: str,
    close_side: str,
) -> dict[str, Any] | None:
    """The resting TP/SL BloFin made from our trigger's attached stop, or None.

    Matched by ``sourceOrderId`` = the triggered market order, the coin, the closing
    side, a blank client id and reduce-only. NOT by tpslId: measured on the practice
    account (7 Dec 2026) the id in the fired order's ``attachAlgoOrders`` differs
    from the tpslId of the TP/SL BloFin actually rests.
    """

    rows = [
        row
        for row in _paged(client, TPSL_PENDING, cursor="tpslId", params={"instId": inst_id})
        if row.get("sourceOrderId") == entry_order_id
        and row.get("instId") == inst_id
        and row.get("side") == close_side
        and row.get("clientOrderId") in (None, "")
        and str(row.get("reduceOnly")).lower() == "true"
        and row.get("tpslId")
    ]
    if len(rows) > 1:
        raise TriggerReadError("Two attached stops name our entry.")
    return rows[0] if rows else None


def cancel_attached_stop(
    client: BloFinClient, *, inst_id: str, entry_order_id: str, close_side: str
) -> bool:
    """Cancel the trigger's attached stop once the bot's backup stop rests. True when
    none is left (cancelled now, or already gone).

    ``cancel-tpsl`` is not yet measured on the demo: its answer is not trusted either
    way (an error is ignored too); only the read-back of the pending TP/SL decides."""

    def find() -> dict[str, Any] | None:
        return attached_stop(
            client, inst_id=inst_id, entry_order_id=entry_order_id, close_side=close_side
        )

    row = find()
    if row is None:
        return True
    body: Any = [{"instId": inst_id, "tpslId": str(row["tpslId"])}]
    with suppress(ExchangeError):
        client.request("POST", CANCEL_TPSL, body=body, signed=True)
    return find() is None
