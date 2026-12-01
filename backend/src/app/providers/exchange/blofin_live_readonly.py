"""Read-only BloFin LIVE account client for the manual-trade journal mirror.

Real money is on this host, so this module is deliberately a separate path:

* It does NOT import or subclass ``BloFinClient``, ``BloFinReadOnlyClient`` or
  ``core.exchange_safety``. The trading provider, the order paths and the demo
  read-only client keep refusing ``openapi.blofin.com`` exactly as before; no
  flag, argument or subclass here can widen them.
* The host is a module constant. The constructor takes no URL.
* Only ``GET`` and only the paths in ``LIVE_ALLOWED_PATHS`` are accepted. Any
  other method, path, body or parameter is refused before a request is built,
  signed or sent. Redirects are never followed.
* Nothing in this module can place, amend or cancel an order, transfer funds
  or change an account setting.

Credentials are the ``BLOFIN_LIVE_READONLY_*`` set. They are never logged;
error text is redacted.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

import httpx
import structlog

from app.guardrails.redaction import redact_text
from app.providers.exchange.errors import (
    ExchangeAuthError,
    ExchangeRateLimitError,
    ExchangeRequestError,
    ExchangeUnavailableError,
    VenueErrorDetails,
)

logger = structlog.get_logger(__name__)

LIVE_BASE_URL = "https://openapi.blofin.com"

KEY_INFO_PATH = "/api/v1/user/query-apikey"
INSTRUMENTS_PATH = "/api/v1/market/instruments"
POSITIONS_PATH = "/api/v1/account/positions"
POSITIONS_HISTORY_PATH = "/api/v1/account/positions-history"
FUNDING_PATH = "/api/v1/account/funding-fees"
FILLS_PATH = "/api/v1/trade/fills-history"
ORDERS_PATH = "/api/v1/trade/orders-history"
BALANCE_PATH = "/api/v1/account/balance"

# Every account/history read the mirror needs, plus the balance read, and nothing
# else. No order, no transfer, no withdrawal, no account-setting route.
LIVE_ALLOWED_PATHS = frozenset(
    {
        KEY_INFO_PATH,
        INSTRUMENTS_PATH,
        POSITIONS_PATH,
        POSITIONS_HISTORY_PATH,
        FUNDING_PATH,
        FILLS_PATH,
        ORDERS_PATH,
        BALANCE_PATH,
    }
)
_HISTORY_PATHS = frozenset({POSITIONS_HISTORY_PATH, FUNDING_PATH, FILLS_PATH, ORDERS_PATH})
_LIST_PATHS = frozenset({POSITIONS_PATH, *_HISTORY_PATHS})
_UNSIGNED_PATHS = frozenset({INSTRUMENTS_PATH})
_RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


class LiveReadOnlyRefusedError(ExchangeRequestError):
    """A request outside the live read-only allowlist. Raised before any I/O."""


def _now_ms() -> str:
    return str(int(datetime.now(UTC).timestamp() * 1000))


def _validate_history_params(path: str, params: dict[str, Any] | None) -> None:
    allowed = {"begin", "end", "after", "limit"}
    if not params or set(params) - allowed:
        raise LiveReadOnlyRefusedError("Live history permits bounded GET parameters only.")
    required = {"limit"} if path == ORDERS_PATH else {"begin", "end", "limit"}
    if not required <= set(params) or (("begin" in params) != ("end" in params)):
        raise LiveReadOnlyRefusedError("Live history requires bounded pagination.")
    for key, value in params.items():
        if key == "after":
            continue
        if not isinstance(value, str) or not value.isascii() or not value.isdecimal():
            raise LiveReadOnlyRefusedError("Live history parameters are invalid.")
        if len(value) > 15:
            raise LiveReadOnlyRefusedError("Live history parameters are invalid.")
    if not 1 <= int(params["limit"]) <= 100:
        raise LiveReadOnlyRefusedError("Live history limit is invalid.")
    if "begin" in params and not 0 <= int(params["begin"]) <= int(params["end"]) <= 253402300799999:
        raise LiveReadOnlyRefusedError("Live history window is invalid.")
    after = params.get("after")
    if "after" in params and (
        not isinstance(after, str)
        or not after
        or len(after) > 128
        or not after.isascii()
        or any(not (c.isalnum() or c in "-_.") for c in after)
    ):
        raise LiveReadOnlyRefusedError("Live history cursor is invalid.")


def refuse_unless_allowed(
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None,
    body: object | None,
    signed: bool,
) -> None:
    """Raise ``LiveReadOnlyRefusedError`` unless this is an allowlisted live GET."""
    if not isinstance(method, str) or method != "GET":
        raise LiveReadOnlyRefusedError("BloFin live journal permits GET only.")
    if not isinstance(path, str) or path not in LIVE_ALLOWED_PATHS:
        raise LiveReadOnlyRefusedError("BloFin live journal path is not allowlisted.")
    if body is not None:
        raise LiveReadOnlyRefusedError("BloFin live journal permits no request body.")
    if path in _UNSIGNED_PATHS:
        if signed or params:
            raise LiveReadOnlyRefusedError("Instrument metadata is a public unparameterised read.")
        return
    if not signed:
        raise LiveReadOnlyRefusedError("Live account reads must be signed.")
    if path in _HISTORY_PATHS:
        _validate_history_params(path, params)
    elif params:
        raise LiveReadOnlyRefusedError("This live read takes no parameters.")


class BloFinLiveReadOnlyClient:
    """GET-only signed client pinned to the BloFin live host."""

    def __init__(
        self,
        *,
        api_key: str,
        api_secret: str,
        api_passphrase: str,
        timeout_seconds: float = 10.0,
        max_retries: int = 2,
        rate_limit_requests_per_second: int = 5,
        transport: httpx.BaseTransport | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        clock: Callable[[], str] = _now_ms,
        nonce_factory: Callable[[], str] = lambda: uuid.uuid4().hex,
    ) -> None:
        if not (api_key.strip() and api_secret.strip() and api_passphrase.strip()):
            raise LiveReadOnlyRefusedError("BloFin live read-only credentials are incomplete.")
        self._api_key = api_key.strip()
        self._api_secret = api_secret.strip().encode("utf-8")
        self._api_passphrase = api_passphrase.strip()
        self._timeout = timeout_seconds
        self._max_retries = max(0, max_retries)
        self._min_interval = 1.0 / max(rate_limit_requests_per_second, 1)
        self._transport = transport
        self._sleeper = sleeper
        self._clock = clock
        self._nonce_factory = nonce_factory
        self._last_request_at = 0.0

    @property
    def base_url(self) -> str:
        return LIVE_BASE_URL

    def _redact(self, message: str) -> str:
        for secret in (self._api_key, self._api_secret.decode("utf-8"), self._api_passphrase):
            if secret:
                message = message.replace(secret, "[REDACTED]")
        return redact_text(message)

    def _headers(self, sign_path: str) -> dict[str, str]:
        timestamp = self._clock()
        nonce = self._nonce_factory()
        prehash = f"{sign_path}GET{timestamp}{nonce}"
        digest = hmac.new(self._api_secret, prehash.encode("utf-8"), hashlib.sha256).hexdigest()
        return {
            "ACCESS-KEY": self._api_key,
            "ACCESS-SIGN": base64.b64encode(digest.encode("utf-8")).decode("utf-8"),
            "ACCESS-TIMESTAMP": timestamp,
            "ACCESS-NONCE": nonce,
            "ACCESS-PASSPHRASE": self._api_passphrase,
            "Content-Type": "application/json",
        }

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
        """Return the venue ``data`` payload of one allowlisted GET."""
        refuse_unless_allowed(method, path, params=params, body=body, signed=signed)
        sign_path = path
        if params:
            sign_path = f"{path}?{urlencode(sorted((str(k), str(v)) for k, v in params.items()))}"
        attempt = 0
        last: Exception | None = None
        while attempt <= self._max_retries:
            elapsed = time.monotonic() - self._last_request_at
            if elapsed < self._min_interval:
                self._sleeper(self._min_interval - elapsed)
            self._last_request_at = time.monotonic()
            try:
                headers = self._headers(sign_path) if signed else {}
                kwargs: dict[str, Any] = {"base_url": LIVE_BASE_URL, "timeout": self._timeout}
                if self._transport is not None:
                    kwargs["transport"] = self._transport
                with httpx.Client(follow_redirects=False, **kwargs) as client:
                    if before_send is not None:
                        before_send()
                    response = client.get(sign_path, headers=headers)
                return self._handle(response, path=path)
            except (ExchangeRateLimitError, ExchangeUnavailableError) as exc:
                last = exc
            except httpx.HTTPError as exc:
                last = ExchangeUnavailableError(self._redact(str(exc)))
            attempt += 1
            if attempt <= self._max_retries:
                self._sleeper((2 ** (attempt - 1)) * self._min_interval)
        logger.warning("blofin_live_request_failed", path=path, error_type=type(last).__name__)
        if isinstance(last, ExchangeRateLimitError | ExchangeUnavailableError):
            raise type(last)(str(last), details=last.details) from last
        raise ExchangeUnavailableError("BloFin live request failed after retries.")

    def _handle(self, response: httpx.Response, *, path: str) -> Any:
        status = response.status_code
        details = VenueErrorDetails(http_status=status, endpoint_name=path)
        if 300 <= status < 400:
            raise ExchangeRequestError("BloFin live redirect refused.", details=details)
        if status == 429:
            raise ExchangeRateLimitError("BloFin rate limit exceeded.", details=details)
        if status in _RETRYABLE_STATUS:
            raise ExchangeUnavailableError(f"BloFin server error: HTTP {status}.", details=details)
        if status in (401, 403):
            raise ExchangeAuthError("BloFin authentication/permission failure.", details=details)
        if status >= 400:
            raise ExchangeRequestError(f"BloFin rejected request: HTTP {status}.", details=details)
        try:
            payload = response.json()
        except Exception as exc:
            raise ExchangeUnavailableError("BloFin returned a non-JSON body.") from exc
        if not isinstance(payload, dict):
            raise ExchangeUnavailableError("BloFin returned an unexpected body.")
        code = str(payload.get("code", "0"))
        if code != "0":
            message = self._redact(str(payload.get("msg", "")))[:200]
            if code in ("401", "403"):
                raise ExchangeAuthError(f"BloFin auth error {code}: {message}", details=details)
            raise ExchangeRequestError(f"BloFin error {code}: {message}", details=details)
        data = payload.get("data")
        listy = path in _LIST_PATHS
        if not isinstance(data, list | dict) or (listy and not isinstance(data, list)):
            raise ExchangeRequestError("BloFin live response has an invalid shape.")
        return data
