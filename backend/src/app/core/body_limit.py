"""Hard request-body size caps, enforced before a handler reads anything (L-1, M-4).

A pure ASGI middleware. It refuses a request whose ``Content-Length`` is over the cap
without reading a byte, and it counts the bytes of a chunked or lying request as they
arrive, so an oversized body is cut off the moment the cap is passed instead of being
buffered whole. The longest matching rule wins; ``default_max_bytes`` covers the rest.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import Settings

# Multipart framing (boundaries, field headers) on top of the file bytes.
MULTIPART_OVERHEAD_BYTES = 64 * 1024


@dataclass(frozen=True)
class BodyLimitRule:
    method: str
    path: re.Pattern[str]
    max_bytes: int


def build_body_limit_rules(settings: Settings) -> tuple[BodyLimitRule, ...]:
    """Per-route caps: public webhooks stay tiny; journal uploads follow their own setting."""

    webhook = settings.webhook_max_body_bytes
    return (
        BodyLimitRule("POST", re.compile(r"/billing/webhook"), webhook),
        BodyLimitRule("POST", re.compile(r"/webhooks/tradingview"), webhook),
        BodyLimitRule("POST", re.compile(r"/webhooks/telegram/paper"), webhook),
        BodyLimitRule(
            "POST",
            re.compile(r"/journal/trades/[^/]+/attachments"),
            settings.journal_attachment_max_bytes + MULTIPART_OVERHEAD_BYTES,
        ),
    )


class _BodyTooLargeError(Exception):
    pass


class BodySizeLimitMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        *,
        default_max_bytes: int,
        rules: tuple[BodyLimitRule, ...] = (),
    ) -> None:
        self.app = app
        self._default = default_max_bytes
        self._rules = rules

    def _limit_for(self, scope: Scope) -> int:
        method = scope.get("method", "")
        path = scope.get("path", "")
        for rule in self._rules:
            if rule.method == method and rule.path.fullmatch(path):
                return rule.max_bytes
        return self._default

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") in {"GET", "HEAD", "OPTIONS"}:
            await self.app(scope, receive, send)
            return

        limit = self._limit_for(scope)
        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared is not None:
            try:
                if int(declared) > limit:
                    await self._reject(send, limit)
                    return
            except ValueError:
                await self._reject(send, limit, status=400, message="Invalid Content-Length.")
                return

        received = 0
        response_started = False

        async def _receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise _BodyTooLargeError
            return message

        async def _send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, _receive, _send)
        except _BodyTooLargeError:
            if response_started:
                raise
            await self._reject(send, limit)

    @staticmethod
    async def _reject(
        send: Send,
        limit: int,
        *,
        status: int = 413,
        message: str | None = None,
    ) -> None:
        text = message or f"Request body exceeds the {limit} byte limit for this route."
        body = json.dumps(
            {
                "error": {
                    "code": "payload_too_large" if status == 413 else "bad_request",
                    "message": text,
                }
            }
        ).encode()
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"connection", b"close"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
