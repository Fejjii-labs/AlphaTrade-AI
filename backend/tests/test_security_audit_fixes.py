"""Security audit 2026-12-01 fixes: M-3 (embedding budget), M-4 and L-1 (body caps)."""

from __future__ import annotations

import io
import uuid
from collections.abc import Iterator

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from starlette.datastructures import UploadFile
from starlette.types import Message, Receive, Scope, Send

from app.api.routes.journal import _read_capped_upload
from app.core.body_limit import BodySizeLimitMiddleware
from app.core.config import Settings
from app.core.errors import ValidationAppError
from app.security.rate_limit import reset_rate_limiter
from tests.test_rate_limit import _client_for, _register

PASSWORD = "secure-password-1"


def _settings(**update: object) -> Settings:
    base = Settings(
        environment="local",
        log_json=False,
        database_url="sqlite+pysqlite:///:memory:",
        jwt_secret="test-audit-fixes-secret-key-32bytes-min",
        rate_limit_use_redis=False,
        rate_limit_allow_in_memory_fallback=True,
        access_token_denylist_use_redis=False,
    )
    return base.model_copy(update=update)


def _token(client: TestClient, email: str) -> dict[str, str]:
    _register(client, email)
    response = client.post("/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['tokens']['access_token']}"}


@pytest.fixture(autouse=True)
def _fresh_limiter() -> Iterator[None]:
    reset_rate_limiter()
    yield
    reset_rate_limiter()


# --- M-3: embedding budget ---------------------------------------------------


def test_knowledge_search_is_rate_limited_per_user() -> None:
    settings = _settings(embedding_route_user_limit_per_hour=2)
    with _client_for(settings) as client:
        headers = _token(client, "searcher@example.com")
        codes = [
            client.post(
                "/knowledge/search", json={"query": "risk rules"}, headers=headers
            ).status_code
            for _ in range(3)
        ]
    assert 429 not in codes[:2]
    assert codes[2] == 429


def test_knowledge_search_daily_quota_is_per_organization() -> None:
    settings = _settings(embedding_daily_quota_per_org=2)
    with _client_for(settings) as client:
        first = _token(client, "quota-a@example.com")
        second = _token(client, "quota-b@example.com")
        codes = [
            client.post("/knowledge/search", json={"query": "q"}, headers=first).status_code
            for _ in range(3)
        ]
        third_body = client.post("/knowledge/search", json={"query": "q"}, headers=first).json()
        other_org = client.post("/knowledge/search", json={"query": "q"}, headers=second)
    assert codes[:2] != [429, 429] and 429 not in codes[:2]
    assert codes[2] == 429
    assert "Daily embedding quota" in third_body["error"]["message"]
    # Another organization keeps its own budget.
    assert other_org.status_code != 429


def test_every_route_that_embeds_carries_the_embedding_budget() -> None:
    from app.main import create_app

    app = create_app(settings=_settings())
    expected = {
        ("POST", "/knowledge/search"),
        ("POST", "/strategies"),
        ("PATCH", "/strategies/{strategy_id}"),
        ("POST", "/strategies/{strategy_id}/versions"),
        ("PATCH", "/lessons/candidates/{lesson_id}/accept"),
        ("POST", "/journal/entries"),
        ("PATCH", "/journal/entries/{journal_entry_id}"),
    }
    found: set[tuple[str, str]] = set()
    for route in app.routes:
        dependant = getattr(route, "dependant", None)
        if dependant is None:
            continue
        calls = {getattr(d.call, "__qualname__", "") for d in dependant.dependencies}
        if any("embedding_budget_dependency" in name for name in calls):
            found.update((m, route.path) for m in route.methods)  # type: ignore[attr-defined]
    assert expected <= found


# --- M-4: capped upload read -------------------------------------------------


class _CountingStream(io.BytesIO):
    def __init__(self, data: bytes) -> None:
        super().__init__(data)
        self.bytes_read = 0

    def read(self, size: int | None = -1) -> bytes:
        chunk = super().read(size)
        self.bytes_read += len(chunk)
        return chunk


@pytest.mark.anyio
async def test_capped_upload_read_stops_as_soon_as_the_cap_is_passed() -> None:
    stream = _CountingStream(b"x" * 5_000_000)
    upload = UploadFile(file=stream, filename="big.png")
    with pytest.raises(ValidationAppError) as excinfo:
        await _read_capped_upload(upload, 100_000)
    assert excinfo.value.status_code == 413
    # Never the whole 5 MB: at most the cap plus one chunk.
    assert stream.bytes_read <= 100_000 + 64 * 1024


@pytest.mark.anyio
async def test_capped_upload_read_returns_small_files_intact() -> None:
    upload = UploadFile(file=io.BytesIO(b"abc" * 1000), filename="ok.png")
    assert await _read_capped_upload(upload, 100_000) == b"abc" * 1000


def test_journal_attachment_upload_over_the_cap_is_refused_before_the_handler() -> None:
    settings = _settings(journal_attachment_max_bytes=2048)
    with _client_for(settings) as client:
        headers = _token(client, "uploader@example.com")
        response = client.post(
            f"/journal/trades/{uuid.uuid4()}/attachments",
            files={"file": ("big.png", b"x" * 200_000, "image/png")},
            headers=headers,
        )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "payload_too_large"


# --- L-1: body caps on public routes ----------------------------------------


def test_public_webhooks_refuse_large_bodies_before_reading_them() -> None:
    settings = _settings(billing_enabled=True, webhook_max_body_bytes=2048)
    with _client_for(settings) as client:
        big = b"{" + b" " * 100_000 + b"}"
        for path in ("/billing/webhook", "/webhooks/tradingview"):
            response = client.post(path, content=big, headers={"Stripe-Signature": "x"})
            assert response.status_code == 413, path


def test_default_body_cap_applies_to_every_route() -> None:
    settings = _settings(max_request_body_bytes=4096)
    with _client_for(settings) as client:
        response = client.post(
            "/auth/login",
            content=b'{"email":"a@example.com","password":"' + b"p" * 10_000 + b'"}',
            headers={"Content-Type": "application/json"},
        )
    assert response.status_code == 413


def test_billing_webhook_without_signature_is_refused_without_reading_the_body() -> None:
    settings = _settings(billing_enabled=True)
    with _client_for(settings) as client:
        response = client.post("/billing/webhook", content=b'{"id":"evt_1"}')
    assert response.status_code == 422


@pytest.mark.anyio
async def test_middleware_cuts_off_a_chunked_body_at_the_cap() -> None:
    consumed = 0

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        nonlocal consumed
        request = Request(scope, receive)
        async for chunk in request.stream():
            consumed += len(chunk)

    middleware = BodySizeLimitMiddleware(app, default_max_bytes=10_000)
    chunks = [{"type": "http.request", "body": b"x" * 4096, "more_body": True} for _ in range(100)]
    sent: list[Message] = []

    async def receive() -> Message:
        return chunks.pop(0)

    async def send(message: Message) -> None:
        sent.append(message)

    scope: Scope = {"type": "http", "method": "POST", "path": "/x", "headers": []}
    await middleware(scope, receive, send)
    assert sent[0]["status"] == 413
    # Cut off after three 4 KiB chunks, not after all 100.
    assert consumed < 10_000 and len(chunks) >= 96


@pytest.mark.anyio
async def test_middleware_rejects_an_oversized_content_length_without_reading() -> None:
    called = False

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        nonlocal called
        called = True

    async def receive() -> Message:
        raise AssertionError("the body must not be read")

    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    middleware = BodySizeLimitMiddleware(app, default_max_bytes=1000)
    scope: Scope = {
        "type": "http",
        "method": "POST",
        "path": "/x",
        "headers": [(b"content-length", b"5000")],
    }
    await middleware(scope, receive, send)
    assert not called and sent[0]["status"] == 413
