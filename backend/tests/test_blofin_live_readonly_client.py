"""Live read-only client: allowlist, host pin, and unchanged trading-path refusals.

No network. ``httpx.MockTransport`` records every request that would be sent.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import httpx
import pytest

from app.core.blofin_readonly_access import BloFinReadOnlyClient, get_readonly_client
from app.core.config import Settings
from app.core.exchange_safety import assert_demo_host, validate_exchange_mode_settings
from app.providers.exchange import blofin_live_readonly as live
from app.providers.exchange.blofin_client import BloFinClient
from app.providers.exchange.blofin_live_readonly import (
    LIVE_ALLOWED_PATHS,
    LIVE_BASE_URL,
    BloFinLiveReadOnlyClient,
    LiveReadOnlyRefusedError,
)

KEY, SECRET, PASS = "live-key-xyz", "live-secret-abc", "live-pass-123"
SRC = Path(live.__file__).parents[3]
SETTINGS_ENV = {
    "environment": "local",
    "execution_mode": "paper",
    "enable_real_trading": False,
    "exchange_mode": "paper_internal",
    "provider_mode": "mock",
}


def _client(
    seen: list[httpx.Request], payload: object = None, status: int = 200
) -> BloFinLiveReadOnlyClient:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json={"code": "0", "msg": "", "data": payload or []})

    return BloFinLiveReadOnlyClient(
        api_key=KEY,
        api_secret=SECRET,
        api_passphrase=PASS,
        transport=httpx.MockTransport(handler),
        sleeper=lambda _s: None,
        rate_limit_requests_per_second=1000,
    )


def _history() -> dict[str, str]:
    return {"begin": "1", "end": "2", "limit": "100"}


def test_host_is_pinned_and_not_configurable() -> None:
    assert LIVE_BASE_URL == "https://openapi.blofin.com"
    params = set(inspect.signature(BloFinLiveReadOnlyClient.__init__).parameters)
    assert not params & {"base_url", "host", "url"}
    seen: list[httpx.Request] = []
    client = _client(seen)
    assert client.request("GET", "/api/v1/account/positions", signed=True) == []
    assert str(seen[0].url) == "https://openapi.blofin.com/api/v1/account/positions"
    assert seen[0].method == "GET"
    assert seen[0].headers["ACCESS-KEY"] == KEY


@pytest.mark.parametrize("path", sorted(LIVE_ALLOWED_PATHS))
def test_every_allowlisted_path_is_a_get_only_read(path: str) -> None:
    seen: list[httpx.Request] = []
    client = _client(seen, payload={} if path == "/api/v1/user/query-apikey" else [])
    history = path in {
        "/api/v1/account/positions-history",
        "/api/v1/account/funding-fees",
        "/api/v1/trade/fills-history",
        "/api/v1/trade/orders-history",
    }
    client.request(
        "GET",
        path,
        params=_history() if history else None,
        signed=path != "/api/v1/market/instruments",
    )
    assert [r.method for r in seen] == ["GET"]
    with pytest.raises(LiveReadOnlyRefusedError):
        client.request("POST", path, signed=True)
    assert len(seen) == 1


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH", "get", "HEAD", ""])
def test_non_get_methods_are_refused_before_any_request(method: str) -> None:
    seen: list[httpx.Request] = []
    with pytest.raises(LiveReadOnlyRefusedError):
        _client(seen).request(method, "/api/v1/account/positions", signed=True)
    assert seen == []


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/trade/order",
        "/api/v1/trade/order-batch",
        "/api/v1/trade/cancel-order",
        "/api/v1/trade/cancel-batch",
        "/api/v1/trade/close-position",
        "/api/v1/trade/order-tpsl",
        "/api/v1/trade/cancel-tpsl",
        "/api/v1/account/set-leverage",
        "/api/v1/account/set-position-mode",
        "/api/v1/account/set-margin-mode",
        "/api/v1/asset/transfer",
        "/api/v1/asset/withdraw",
        "/api/v1/asset/balances",
        "/api/v1/trade/orders-pending",
        "https://openapi.blofin.com/api/v1/account/positions",
        "//evil.example/api/v1/account/positions",
        "/api/v1/account/positions/../trade/order",
        "/api/v1/account/positions?x=1",
        "",
    ],
)
@pytest.mark.parametrize("method", ["GET", "POST"])
def test_trade_transfer_and_unknown_paths_are_refused_before_any_request(
    path: str, method: str
) -> None:
    seen: list[httpx.Request] = []
    with pytest.raises(LiveReadOnlyRefusedError):
        _client(seen).request(method, path, signed=True, params=None)
    assert seen == []


def test_body_params_and_signing_rules_are_enforced() -> None:
    seen: list[httpx.Request] = []
    client = _client(seen)
    bad = [
        ("/api/v1/account/positions", {"body": {"a": 1}, "signed": True}),
        ("/api/v1/account/positions", {"params": {"instId": "BTC-USDT"}, "signed": True}),
        ("/api/v1/account/positions", {"signed": False}),
        ("/api/v1/market/instruments", {"signed": True}),
        ("/api/v1/market/instruments", {"params": {"a": "1"}}),
        ("/api/v1/account/positions-history", {"signed": True}),
        ("/api/v1/account/positions-history", {"signed": True, "params": {"limit": "100"}}),
        ("/api/v1/account/positions-history", {"signed": False, "params": _history()}),
        ("/api/v1/account/positions-history", {"signed": True, "params": {**_history(), "x": "1"}}),
        (
            "/api/v1/account/positions-history",
            {"signed": True, "params": {**_history(), "limit": "101"}},
        ),
        (
            "/api/v1/account/positions-history",
            {"signed": True, "params": {**_history(), "after": "a b"}},
        ),
        ("/api/v1/trade/orders-history", {"signed": True, "params": {"limit": "0"}}),
    ]
    for path, kwargs in bad:
        with pytest.raises(LiveReadOnlyRefusedError):
            client.request("GET", path, **kwargs)
    assert seen == []


@pytest.mark.parametrize(
    ("path", "kwargs"),
    [
        ("/api/v1/account/balance", {"params": {"accountType": "futures"}, "signed": True}),
        ("/api/v1/account/balance", {"params": {"currency": "USDT"}, "signed": True}),
        ("/api/v1/account/balance", {"signed": False}),
        ("/api/v1/account/balance", {"params": {"accountType": "futures"}, "signed": False}),
        ("/api/v1/account/balance", {"body": {"a": 1}, "signed": True}),
        ("/api/v1/account/balance?accountType=futures", {"signed": True}),
    ],
)
def test_balance_read_with_params_body_or_unsigned_is_refused(
    path: str, kwargs: dict[str, object]
) -> None:
    seen: list[httpx.Request] = []
    with pytest.raises(LiveReadOnlyRefusedError):
        _client(seen).request("GET", path, **kwargs)  # type: ignore[arg-type]
    assert seen == []
    # The bare signed GET is the only balance request that is sent.
    _client(seen, payload={"details": []}).request("GET", "/api/v1/account/balance", signed=True)
    assert [(r.method, r.url.path, r.url.query) for r in seen] == [
        ("GET", "/api/v1/account/balance", b"")
    ]
    assert seen[0].headers["ACCESS-KEY"] == KEY


def test_credentials_must_be_complete() -> None:
    with pytest.raises(LiveReadOnlyRefusedError):
        BloFinLiveReadOnlyClient(api_key=KEY, api_secret="", api_passphrase=PASS)


def test_redirects_are_not_followed_and_errors_do_not_leak_secrets() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(302, headers={"location": "https://evil.example/x"})

    client = BloFinLiveReadOnlyClient(
        api_key=KEY,
        api_secret=SECRET,
        api_passphrase=PASS,
        transport=httpx.MockTransport(handler),
        sleeper=lambda _s: None,
    )
    with pytest.raises(Exception) as caught:
        client.request("GET", "/api/v1/account/positions", signed=True)
    assert len(seen) == 1
    assert not any(s in str(caught.value) for s in (KEY, SECRET, PASS))


def test_module_does_not_share_a_code_path_with_the_trading_clients() -> None:
    tree = ast.parse((SRC / "app/providers/exchange/blofin_live_readonly.py").read_text())
    imported = {
        node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    } | {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    for forbidden in ("blofin_client", "blofin_execution", "governed_blofin", "exchange_safety"):
        assert not any(forbidden in name for name in imported)
    assert not issubclass(BloFinLiveReadOnlyClient, BloFinClient)


def test_no_trading_module_imports_the_live_client() -> None:
    importers = {
        path.name
        for path in (SRC / "app").rglob("*.py")
        if "exchange.blofin_live_readonly" in path.read_text()
    }
    # Only the live client itself, the live worker/service, and the paper_worker wiring name it.
    assert importers <= {
        "blofin_live_readonly.py",
        "blofin_live_journal.py",
        "blofin_live_key_check.py",
    }


# --- The trading, order and demo paths still refuse the live host (unchanged). -----------


@pytest.mark.parametrize(
    "url",
    [
        "https://openapi.blofin.com",
        "https://openapi.blofin.com/",
        "https://api.blofin.com",
        "https://www.blofin.com",
        "https://blofin.com",
    ],
)
def test_trading_and_demo_paths_still_refuse_live_hosts(url: str) -> None:
    with pytest.raises(ValueError):
        assert_demo_host(url)
    for cls in (BloFinClient, BloFinReadOnlyClient):
        with pytest.raises(ValueError):
            cls(base_url=url, api_key="k", api_secret="s", api_passphrase="p")


def test_settings_validation_and_readonly_factory_still_refuse_the_live_host() -> None:
    for mode in ("paper_internal", "paper_exchange_demo"):
        settings = Settings(
            _env_file=None,
            **{**SETTINGS_ENV, "exchange_mode": "paper_internal"},
        ).model_copy(update={"blofin_demo_rest_base_url": "https://openapi.blofin.com"})
        del mode
        with pytest.raises(ValueError):
            validate_exchange_mode_settings(settings)
    settings = Settings(_env_file=None, **SETTINGS_ENV).model_copy(
        update={
            "blofin_demo_rest_base_url": "https://openapi.blofin.com",
            "blofin_readonly_api_key": "k",
            "blofin_readonly_api_secret": "s",
            "blofin_readonly_api_passphrase": "p",
            "blofin_readonly_sync_enabled": True,
        }
    )
    with pytest.raises(ValueError):
        get_readonly_client(settings)


def test_live_credentials_never_reach_the_demo_readonly_factory() -> None:
    settings = Settings(
        _env_file=None,
        **SETTINGS_ENV,
        blofin_live_readonly_api_key="k",
        blofin_live_readonly_api_secret="s",
        blofin_live_readonly_api_passphrase="p",
    )
    assert settings.blofin_live_readonly_configured is True
    assert settings.blofin_readonly_configured is False
    assert settings.blofin_demo_configured is False
    assert settings.blofin_live_journal_enabled is False
