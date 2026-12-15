"""Explicit demo account sync capability, independent of execution credentials."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx

from app.core.config import ExchangeMode, ExecutionMode, Settings
from app.core.errors import ExchangeDemoInactiveError
from app.core.exchange_safety import assert_demo_host
from app.providers.exchange.blofin_account import BloFinAccountProvider
from app.providers.exchange.blofin_client import BloFinClient

_ACCOUNT_PATHS = frozenset(
    {
        "/api/v1/account/balance",
        "/api/v1/account/positions",
        "/api/v1/account/positions-history",
        "/api/v1/account/funding-fees",
        "/api/v1/user/query-apikey",
        "/api/v1/market/instruments",
        "/api/v1/trade/orders-history",
        "/api/v1/trade/fills-history",
        # Resting orders, for the fresh-start purge's venue check (GET only, like the rest).
        "/api/v1/trade/orders-pending",
        "/api/v1/trade/orders-algo-pending",
        "/api/v1/trade/orders-tpsl-pending",
    }
)
_PENDING_PATHS = frozenset(
    {
        "/api/v1/trade/orders-pending",
        "/api/v1/trade/orders-algo-pending",
        "/api/v1/trade/orders-tpsl-pending",
    }
)
_HISTORY_PATHS = frozenset(
    {
        "/api/v1/trade/orders-history",
        "/api/v1/trade/fills-history",
        "/api/v1/account/positions-history",
        "/api/v1/account/funding-fees",
    }
)
_LIST_PATHS = frozenset(
    {
        "/api/v1/account/positions",
        "/api/v1/account/positions-history",
        "/api/v1/account/funding-fees",
        "/api/v1/trade/orders-history",
        "/api/v1/trade/fills-history",
        *_PENDING_PATHS,
    }
)


_ALGO_PENDING_PATH = "/api/v1/trade/orders-algo-pending"
# Every algo kind BloFin lists on that path (docs.blofin.com, GET Active Algo Orders:
# ``orderType`` is required, ``trigger`` or ``trailing_stop``). TP/SL has its own path.
_ALGO_ORDER_TYPES = frozenset({"trigger", "trailing_stop"})


def _valid_cursor(value: Any) -> bool:
    """A BloFin ``after`` cursor: the last orderId/algoId/tpslId of the previous page."""
    return (
        isinstance(value, str)
        and 0 < len(value) <= 128
        and value.isascii()
        and all(c.isalnum() or c in "-_." for c in value)
    )


class BloFinReadOnlyClient(BloFinClient):
    """Transport with no order, withdrawal or transfer capability."""

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        signed: bool = False,
        before_send: Callable[[], None] | None = None,
    ) -> Any:
        if method.upper() != "GET" or path not in _ACCOUNT_PATHS or body is not None:
            raise ExchangeDemoInactiveError("BloFin sync permits account GET requests only.")
        if path == "/api/v1/market/instruments" and (signed or params):
            raise ExchangeDemoInactiveError("BloFin sync permits only public bulk metadata reads.")
        if path in _PENDING_PATHS and (
            not signed
            or not params
            or set(params) - {"limit", "after", "orderType"}
            or params.get("limit") not in {str(n) for n in range(1, 101)}
            or ("after" in params and not _valid_cursor(params["after"]))
            or (
                params.get("orderType") not in _ALGO_ORDER_TYPES
                if path == _ALGO_PENDING_PATH
                else "orderType" in params
            )
        ):
            raise ExchangeDemoInactiveError("BloFin pending-order reads are bounded signed GET.")
        if path in _HISTORY_PATHS:
            allowed = {"begin", "end", "after", "limit"}
            if not signed or not params or set(params) - allowed:
                raise ExchangeDemoInactiveError("BloFin history permits bounded signed GET only.")
            required = {"limit"} if path.endswith("orders-history") else {"begin", "end", "limit"}
            if not required <= set(params) or (("begin" in params) != ("end" in params)):
                raise ExchangeDemoInactiveError("BloFin history requires bounded pagination.")
            if any(
                not isinstance(params[k], str)
                or not params[k].isascii()
                or not params[k].isdecimal()
                or len(params[k]) > 15
                for k in params
                if k != "after"
            ) or not (
                1 <= int(params["limit"]) <= 100
                and (
                    "begin" not in params
                    or 0 <= int(params["begin"]) <= int(params["end"]) <= 253402300799999
                )
            ):
                raise ExchangeDemoInactiveError("BloFin history parameters are invalid.")
            if "after" in params and not _valid_cursor(params["after"]):
                raise ExchangeDemoInactiveError("BloFin history cursor is invalid.")
        data = super().request(method, path, params=params, signed=signed, before_send=before_send)
        if not isinstance(data, list | dict) or (
            path in _LIST_PATHS and not isinstance(data, list)
        ):
            raise ExchangeDemoInactiveError("BloFin account response has an invalid shape.")
        return data


def get_readonly_account_provider(
    settings: Settings, *, transport: httpx.BaseTransport | None = None
) -> BloFinAccountProvider:
    return BloFinAccountProvider(get_readonly_client(settings, transport=transport))


def get_readonly_client(
    settings: Settings,
    *,
    transport: httpx.BaseTransport | None = None,
    activity_history: bool = False,
    paper_internal_snapshot: bool = False,
) -> BloFinReadOnlyClient:
    """Build a GET-only demo client.

    The dedicated read-only key is used when that set is complete. When the
    set is absent, paper demo mode may use the main demo key for reads only.
    ``paper_internal`` may use that key only for the snapshot cycle, and only
    when the internal snapshot gates are open. Activity history does not
    receive it unless the snapshot cycle itself asks. A partial read-only set
    does not fall back. ``assert_demo_host`` still runs before any socket is
    opened. This client cannot place orders.
    """
    if (
        settings.execution_mode is not ExecutionMode.PAPER
        or settings.enable_real_trading
        or settings.real_trading_enabled
        or settings.exchange_mode
        not in {ExchangeMode.PAPER_INTERNAL, ExchangeMode.PAPER_EXCHANGE_DEMO}
    ):
        raise ExchangeDemoInactiveError("BloFin read-only access is not active in this paper mode.")
    dedicated = (
        settings.blofin_readonly_api_key.strip(),
        settings.blofin_readonly_api_secret.strip(),
        settings.blofin_readonly_api_passphrase.strip(),
    )
    if any(dedicated) and not all(dedicated):
        raise ExchangeDemoInactiveError("Dedicated BloFin read-only sync credentials are missing.")
    if all(dedicated):
        if not activity_history and not settings.blofin_readonly_sync_enabled:
            raise ExchangeDemoInactiveError(
                "BloFin read-only access is not active in this paper mode."
            )
        credentials = dedicated
    elif settings.blofin_demo_read_fallback_ready or (
        settings.blofin_paper_internal_main_key_selected
        and (not activity_history or paper_internal_snapshot)
    ):
        credentials = (
            settings.blofin_api_key.strip(),
            settings.blofin_api_secret.strip(),
            settings.blofin_api_passphrase.strip(),
        )
    else:
        raise ExchangeDemoInactiveError("Dedicated BloFin read-only sync credentials are missing.")
    assert_demo_host(settings.blofin_demo_rest_base_url)
    url = httpx.URL(settings.blofin_demo_rest_base_url)
    if (
        url.scheme != "https"
        or url.userinfo
        or url.query
        or url.fragment
        or url.path not in {"", "/"}
    ):
        raise ExchangeDemoInactiveError("BloFin sync requires a plain HTTPS demo origin.")
    return BloFinReadOnlyClient(
        base_url=settings.blofin_demo_rest_base_url,
        api_key=credentials[0],
        api_secret=credentials[1],
        api_passphrase=credentials[2],
        timeout_seconds=settings.blofin_request_timeout_seconds,
        max_retries=settings.blofin_max_retries,
        rate_limit_requests_per_second=settings.blofin_rate_limit_requests_per_second,
        transport=transport,
    )
