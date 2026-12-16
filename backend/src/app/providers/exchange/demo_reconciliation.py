"""Strict native reads with bounded diagnostics; no mutations or synthetic fills."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, cast

from app.providers.exchange.blofin_client import BloFinClient
from app.providers.exchange.demo_preflight import failure_diagnostics
from app.providers.exchange.governed_blofin import (
    DemoFill,
    DemoOrderEvidence,
    _time,
    demo_order_margin_mode,
)
from app.schemas.manual_demo import DemoReconciliationDiagnostic
from app.schemas.trade_plan import EntrySide, TradePlanRevision

ORDER = "GET /api/v1/trade/order-detail"
FILLS = "GET /api/v1/trade/fills-history"
PROTECTION = "GET /api/v1/trade/orders-tpsl-pending"
TRIGGER = "GET /api/v1/trade/orders-algo-history"


class NativeEvidenceError(ValueError):
    def __init__(self, reason: str, field: str | None = None) -> None:
        self.reason = reason
        self.field = field
        super().__init__("Native demo evidence refused.")


class DemoReconciliationError(ValueError):
    def __init__(self, diagnostic: DemoReconciliationDiagnostic) -> None:
        self.diagnostic = diagnostic
        super().__init__("Native demo reconciliation requires operator review.")


def diagnostic_for(exc: Exception, *, stage: str, endpoint: str) -> DemoReconciliationDiagnostic:
    if isinstance(exc, DemoReconciliationError):
        return exc.diagnostic
    safe = failure_diagnostics(exc, stage=stage, endpoint=endpoint)
    if isinstance(exc, NativeEvidenceError):
        safe["reason_code"] = exc.reason
        if exc.field:
            safe["field_name"] = exc.field
    return DemoReconciliationDiagnostic.model_validate(safe)


@contextmanager
def stage(name: str, endpoint: str) -> Iterator[None]:
    try:
        yield
    except DemoReconciliationError:
        raise
    except Exception as exc:
        raise DemoReconciliationError(diagnostic_for(exc, stage=name, endpoint=endpoint)) from exc


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise NativeEvidenceError(reason)


def rows(data: Any, *, single: bool = False) -> list[dict[str, Any]]:
    if single and isinstance(data, dict):
        return [data]
    require(isinstance(data, list), "response_shape_invalid")
    require(all(isinstance(row, dict) for row in data), "response_shape_invalid")
    require(len(data) < 100, "response_page_incomplete")
    return cast(list[dict[str, Any]], data)


def history_rows(
    client: BloFinClient,
    *,
    endpoint: str,
    cursor_field: str,
    params: dict[str, str],
    max_pages: int = 10,
) -> list[dict[str, Any]]:
    """Read complete descending native pages, bounded and fail-closed on overlap.

    BloFin's `after` cursor is the last orderId/tpslId/tradeId, not a timestamp.
    A full final page requires another read; a budget limit never proves absence.
    """
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    query = {**params, "limit": "100"}
    for _ in range(max_pages):
        data = client.request("GET", endpoint.removeprefix("GET "), params=query, signed=True)
        require(isinstance(data, list), "response_shape_invalid")
        require(
            len(data) <= 100 and all(isinstance(r, dict) for r in data), "response_shape_invalid"
        )
        page = cast(list[dict[str, Any]], data)
        for row in page:
            key = identity(row.get(cursor_field))
            require(key not in seen, "history_cursor_overlap")
            seen.add(key)
            result.append(row)
        if len(page) < 100:
            return result
        query = {**query, "after": identity(page[-1].get(cursor_field))}
    raise NativeEvidenceError("history_page_budget_exhausted")


def number(value: Any, *, field: str, positive: bool = False) -> Decimal:
    try:
        require(isinstance(value, str) and 0 < len(value) <= 64, "numeric_value_invalid")
        parsed = Decimal(value)
        require(
            parsed.is_finite()
            and len(parsed.as_tuple().digits) <= 24
            and abs(int(parsed.as_tuple().exponent)) <= 18,
            "numeric_value_invalid",
        )
        if positive:
            require(parsed > 0, "numeric_value_invalid")
        return parsed
    except (ValueError, ArithmeticError, TypeError) as exc:
        raise NativeEvidenceError("numeric_value_invalid", field=field) from exc


def identity(value: Any) -> str:
    require(
        isinstance(value, str)
        and 0 < len(value) <= 64
        and value.isascii()
        and all(c.isalnum() or c in "_-" for c in value),
        "native_identity_invalid",
    )
    return cast(str, value)


def occurrence(value: Any, *, earliest: datetime, now: datetime) -> datetime:
    require(
        isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 16,
        "native_timestamp_invalid",
    )
    parsed = _time(value)
    require(earliest <= parsed <= now, "native_timestamp_outside_order_history")
    return parsed


ATTACHED_TPSL_WINDOW = timedelta(seconds=10)


def order_attests_plan_exits(order: dict[str, Any], plan: TradePlanRevision) -> bool:
    """The parent order itself attests the exact plan TP/SL it was sent with."""
    try:
        return all(
            order.get(key) not in (None, "") and number(order[key], field=key) == expected
            for key, expected in (
                ("slTriggerPrice", plan.risk_and_exits.stop.value),
                ("tpTriggerPrice", plan.risk_and_exits.targets[0].price.value),
                ("slOrderPrice", Decimal("-1")),
                ("tpOrderPrice", Decimal("-1")),
            )
        )
    except NativeEvidenceError:
        return False


def _attached_link(p: dict[str, Any], plan: TradePlanRevision, created: datetime) -> bool:
    """Link BloFin's attached TPSL, which carries no parent or client id.

    BloFin creates the attached TP/SL as its own TPSL order with a blank
    clientOrderId, no orderId and no tpslId on the parent. It is linked only when
    the parent order attests the same exact terms, the row has no conflicting
    identity, is reduce-only, matches the plan prices exactly and was created
    within seconds after the parent. More than one such row stays ambiguous.
    """
    try:
        if p.get("clientOrderId") not in (None, "") or p.get("orderId") not in (None, ""):
            return False
        if str(p.get("reduceOnly")).lower() != "true":
            return False
        if (
            number(p.get("slTriggerPrice"), field="slTriggerPrice")
            != plan.risk_and_exits.stop.value
            or number(p.get("tpTriggerPrice"), field="tpTriggerPrice")
            != plan.risk_and_exits.targets[0].price.value
        ):
            return False
        born = _time(p.get("createTime"))
    except (NativeEvidenceError, TypeError, ValueError):
        return False
    return created <= born <= created + ATTACHED_TPSL_WINDOW


def reconcile_native(
    client: BloFinClient,
    *,
    plan: TradePlanRevision,
    client_order_id: str,
    clock: Callable[[], datetime],
) -> DemoOrderEvidence | None:
    with stage("order_lookup", ORDER):
        order_rows = rows(
            client.request(
                "GET",
                ORDER.removeprefix("GET "),
                params={"instId": plan.execution_instrument, "clientOrderId": client_order_id},
                signed=True,
            ),
            single=True,
        )
    if not order_rows:
        return None  # Never permission to submit again.
    with stage("order_parse", ORDER):
        require(len(order_rows) == 1, "order_lookup_ambiguous")
        order = order_rows[0]
        require(
            order.get("clientOrderId") == client_order_id
            and order.get("instId") == plan.execution_instrument,
            "order_identity_mismatch",
        )
    from app.providers.exchange.governed_blofin_limit import venue_limit

    limit = venue_limit(plan)
    return _evidence_from_order(
        client,
        plan=plan,
        client_order_id=client_order_id,
        order=order,
        clock=clock,
        limit_price=None if limit is None else limit.price,
    )


def reconcile_trigger_native(
    client: BloFinClient,
    *,
    plan: TradePlanRevision,
    client_order_id: str,
    clock: Callable[[], datetime],
) -> DemoOrderEvidence | None:
    """A plan resting on BloFin as a trigger: its algo state, or once it fired, the
    market order BloFin made (empty clientOrderId, ``algoClientOrderId`` = ours),
    read exactly like a bot entry. ``None`` only when complete reads show no trace."""
    from app.providers.exchange.governed_blofin_trigger import read_trigger

    with stage("trigger_lookup", TRIGGER):
        status = read_trigger(
            client,
            inst_id=plan.execution_instrument,
            client_order_id=client_order_id,
            since=plan.valid_from,
        )
    if status.state == "absent":
        return None  # Never permission to submit again.
    if status.state != "effective" or status.order is None:
        # Resting (live), cancelled or failed: no order, no fill. The governed loop
        # keeps a live one claimed and releases a cancelled or failed one.
        state = {"live": "live", "canceled": "canceled", "failed": "rejected"}[status.state]
        return DemoOrderEvidence(status.algo_id or "", client_order_id, state, (), False, "missing")
    order = status.order
    with stage("order_parse", TRIGGER):
        require(
            order.get("clientOrderId") in (None, "")
            and order.get("algoClientOrderId") == client_order_id
            and str(order.get("algoId")) == status.algo_id
            and order.get("instId") == plan.execution_instrument,
            "order_identity_mismatch",
        )
    return _evidence_from_order(
        client, plan=plan, client_order_id=client_order_id, order=order, clock=clock, trigger=True
    )


def _sl_only(plan: TradePlanRevision) -> bool:
    """A ladder trigger carries only its stop (targets are bot-managed)."""
    exits = plan.risk_and_exits
    return (
        len(exits.targets) != 1
        or exits.targets[0].quantity_fraction != 1
        or bool(exits.runner.enabled)
    )


def _evidence_from_order(
    client: BloFinClient,
    *,
    plan: TradePlanRevision,
    client_order_id: str,
    order: dict[str, Any],
    clock: Callable[[], datetime],
    trigger: bool = False,
    limit_price: Decimal | None = None,
) -> DemoOrderEvidence:
    expected_margin = demo_order_margin_mode(
        plan.risk_and_exits.margin_assumption_id, str(plan.margin_mode.value)
    )
    # A fired trigger or a Nested limit entry carries its stop on the order; BloFin rests
    # it as its own TP/SL once filled, linked by sourceOrderId (no TP on a ladder entry).
    by_source = trigger or limit_price is not None
    sl_only = by_source and _sl_only(plan)
    with stage("order_parse", ORDER):
        order_id = identity(order.get("orderId"))
        # A fired trigger's attached TP/SL is found by its sourceOrderId only: the id in
        # the order's attachAlgoOrders is NOT the resting TP/SL's tpslId (measured). A
        # resting limit's is unmeasured, so it is linked the same way.
        native_tpsl_id = (
            identity(order["tpslId"]) if order.get("tpslId") and not by_source else None
        )
        require(
            order.get("side") == ("buy" if plan.side is EntrySide.BUY else "sell")
            and number(order.get("size"), field="size", positive=True) == plan.quantity.value
            and order.get("positionSide") == "net"
            and order.get("marginMode") == expected_margin
            and order.get("orderType") == ("market" if limit_price is None else "limit"),
            "order_plan_mismatch",
        )
        if limit_price is not None:
            require(
                number(order.get("price"), field="price", positive=True) == limit_price,
                "order_plan_mismatch",
            )
        created = occurrence(order.get("createTime"), earliest=plan.valid_from, now=clock())
        filled = number(order.get("filledSize"), field="filledSize")
        require(0 <= filled <= plan.quantity.value, "order_filled_quantity_invalid")
        state = order.get("state")
        if state == "partially_canceled":
            state = "canceled"  # BloFin: partly filled, rest cancelled (audit H-5)
        require(
            state
            in {
                "live",
                "partially_filled",
                "filled",
                "canceled",
                "cancelled",
                "expired",
                "rejected",
            },
            "order_state_unknown",
        )
        require(
            (state != "filled" or filled == plan.quantity.value)
            and (state != "rejected" or filled == 0)
            and (state != "live" or filled == 0)
            and (state != "partially_filled" or 0 < filled < plan.quantity.value),
            "order_state_quantity_conflict",
        )
    with stage("fill_lookup", FILLS):
        fill_rows = history_rows(
            client,
            endpoint=FILLS,
            cursor_field="tradeId",
            params={"instId": plan.execution_instrument, "orderId": order_id},
        )
    with stage("fill_parse", FILLS):
        fills: list[DemoFill] = []
        for fill in fill_rows:
            require(
                fill.get("orderId") == order_id
                and fill.get("instId") == plan.execution_instrument
                and fill.get("side") == order.get("side")
                and fill.get("positionSide") == "net",
                "fill_identity_mismatch",
            )
            trade_id = identity(fill.get("tradeId"))
            fee_currency = fill.get("feeCurrency")
            require(
                fee_currency in (None, "")
                or (isinstance(fee_currency, str) and 0 < len(fee_currency) <= 128),
                "fill_fee_currency_invalid",
            )
            # Retain the original signed native value. Fee cost/sign semantics
            # require independent evidence; neither abs() nor settlement metadata
            # can supply it or an omitted historical currency.
            fee = number(fill.get("fee"), field="fee")
            quantity = number(fill.get("fillSize"), field="fillSize", positive=True)
            price = number(fill.get("fillPrice"), field="fillPrice", positive=True)
            # Submission increments constrain orders, not individual matching-engine
            # executions. Real partial fills may be smaller; complete totals and
            # identity-bound positive quantities still constrain the authorization.
            # REST uses ts. Some native variants expose fillTime; contradictory clocks refuse.
            timestamp = fill.get("ts", fill.get("fillTime"))
            if fill.get("ts") is not None and fill.get("fillTime") is not None:
                require(fill["ts"] == fill["fillTime"], "fill_timestamp_conflict")
            fills.append(
                DemoFill(
                    f"{order_id}:{trade_id}",
                    quantity,
                    price,
                    occurrence(timestamp, earliest=created, now=clock()),
                    fee,
                    fee_currency or None,
                )
            )
        fills.sort(key=lambda fill: (fill.occurred_at, fill.identity))
        require(len({fill.identity for fill in fills}) == len(fills), "fill_identity_duplicate")
        require(
            sum((fill.quantity for fill in fills), Decimal("0")) == filled, "fill_totals_incomplete"
        )
    diagnostics: list[DemoReconciliationDiagnostic] = []
    protection_status = "missing"
    verified: list[str] = []
    try:
        with stage("protection_lookup", PROTECTION):
            protection = rows(
                client.request(
                    "GET",
                    PROTECTION.removeprefix("GET "),
                    params={"instId": plan.execution_instrument, "limit": "100"},
                    signed=True,
                )
            )
        linked = 0
        attached_terms = order_attests_plan_exits(order, plan)
        for p in protection:
            # A returned native parent/TPSL id may establish lineage even when the
            # protective client id is blank. Similar terms alone never establish it.
            client_link = p.get("clientOrderId") == client_order_id
            parent_link = p.get("orderId") == order_id
            tpsl_link = bool(native_tpsl_id) and p.get("tpslId") == native_tpsl_id
            # A fired trigger's (or a limit entry's) attached stop names it as its source.
            source_link = by_source and p.get("sourceOrderId") == order_id
            if not (
                client_link
                or parent_link
                or tpsl_link
                or source_link
                or (attached_terms and _attached_link(p, plan, created))
            ):
                continue
            linked += 1
            try:
                with stage("protection_parse", PROTECTION):
                    pid = identity(p.get("tpslId"))
                    require(
                        p.get("orderId") in {None, "", order_id}, "protection_identity_conflict"
                    )
                    require(
                        not native_tpsl_id or pid == native_tpsl_id,
                        "protection_identity_conflict",
                    )
                    require(
                        p.get("instId") == plan.execution_instrument
                        and p.get("state") == "live"
                        and p.get("side") == ("sell" if plan.side is EntrySide.BUY else "buy")
                        and p.get("positionSide") == "net"
                        and p.get("marginMode") == expected_margin,
                        "protection_terms_mismatch",
                    )
                    take_profit_ok = (
                        p.get("tpTriggerPrice") in (None, "")
                        if sl_only
                        else number(p.get("tpOrderPrice"), field="tpOrderPrice") == -1
                        and number(p.get("tpTriggerPrice"), field="tpTriggerPrice")
                        == plan.risk_and_exits.targets[0].price.value
                    )
                    require(
                        number(p.get("slOrderPrice"), field="slOrderPrice") == -1
                        and take_profit_ok
                        and number(p.get("slTriggerPrice"), field="slTriggerPrice")
                        == plan.risk_and_exits.stop.value
                        and number(p.get("size"), field="size", positive=True) >= filled,
                        "protection_terms_mismatch",
                    )
                    occurrence(p.get("createTime"), earliest=created, now=clock())
                    verified.append(pid)
            except DemoReconciliationError as exc:
                diagnostics.append(exc.diagnostic)
        if protection and linked == 0:
            diagnostics.append(
                diagnostic_for(
                    NativeEvidenceError("protection_link_missing"),
                    stage="protection_parse",
                    endpoint=PROTECTION,
                )
            )
        if linked > 1 or len(set(verified)) != len(verified):
            verified = []
            protection_status = "ambiguous"
            diagnostics.append(
                diagnostic_for(
                    NativeEvidenceError("protection_identity_ambiguous"),
                    stage="protection_parse",
                    endpoint=PROTECTION,
                )
            )
        elif any(d.reason_code != "protection_link_missing" for d in diagnostics):
            protection_status = "unavailable"
    except DemoReconciliationError as exc:
        diagnostics.append(exc.diagnostic)
        protection_status = "unavailable"
    configured = False
    try:
        configured = all(
            order.get(key) not in (None, "") and number(order[key], field=key) == expected
            for key, expected in (
                ("slTriggerPrice", plan.risk_and_exits.stop.value),
                ("tpTriggerPrice", plan.risk_and_exits.targets[0].price.value),
                ("slOrderPrice", Decimal("-1")),
                ("tpOrderPrice", Decimal("-1")),
            )
        )
    except NativeEvidenceError as exc:
        diagnostics.append(diagnostic_for(exc, stage="protection_parse", endpoint=ORDER))
    if by_source and native_tpsl_id is None and len(verified) == 1:
        native_tpsl_id = verified[0]  # the attached stop, linked by sourceOrderId
    return DemoOrderEvidence(
        order_id,
        client_order_id,
        str(state),
        tuple(fills),
        bool(verified),
        "verified" if verified else protection_status,
        tuple(verified),
        tuple(diagnostics[:4]),
        native_tpsl_id,
        configured,
        created_at=created if trigger else None,
    )


def venue_order_trace(client: BloFinClient, *, inst_id: str, client_order_id: str) -> str | None:
    """A reason when BloFin shows any trace of this client order id, else None.

    None needs all three reads to succeed and be complete: order detail, pending
    orders (a full page proves nothing) and the complete bounded order history.
    An unreadable history raises, so an error never counts as absence.
    """
    detail = client.request(
        "GET",
        "/api/v1/trade/order-detail",
        params={"instId": inst_id, "clientOrderId": client_order_id},
        signed=True,
    )
    if detail not in (None, [], {}):
        return "order_detail_found"
    pending = client.request(
        "GET",
        "/api/v1/trade/orders-pending",
        params={"instId": inst_id, "limit": "100"},
        signed=True,
    )
    if not isinstance(pending, list) or len(pending) >= 100:
        return "pending_orders_unreadable"  # a full page never proves absence
    if any(isinstance(r, dict) and r.get("clientOrderId") == client_order_id for r in pending):
        return "pending_order_found"
    history = history_rows(
        client,
        endpoint="GET /api/v1/trade/orders-history",
        cursor_field="orderId",
        params={"instId": inst_id},
    )
    if any(r.get("clientOrderId") == client_order_id for r in history):
        return "order_history_found"
    return None
