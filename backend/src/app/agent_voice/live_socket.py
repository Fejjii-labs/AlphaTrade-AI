"""Authenticated Live proxy with one provider reader and bounded finalization."""

from __future__ import annotations

import asyncio
import contextlib
import json
from typing import Any, cast

import anyio
import structlog
from fastapi import WebSocket, WebSocketDisconnect
from openai import AsyncOpenAI
from openai.types.websocket_connection_options import WebSocketConnectionOptions
from pydantic import ValidationError

from app.agent_voice.config import VoiceUnavailableError
from app.agent_voice.contracts import VoiceStart
from app.agent_voice.live_accounting import LiveLedger
from app.agent_voice.live_config import CLOSE_SECONDS, load_live_limits
from app.agent_voice.live_service import LiveSession, safe_code
from app.core.config import get_settings
from app.core.errors import AppError
from app.db.session import get_session_factory
from app.observability.tracing import traced_async

logger = structlog.get_logger(__name__)

# Upper bound on the shielded cleanup (Griller N6 on #320).
SHIELDED_CLOSE_SECONDS = 30
STARTUP_SECONDS = 10
PROVIDER_CONNECT_SECONDS = 10


def _http_status(exc: BaseException) -> int | None:
    """HTTP status of a refused upgrade or API call, following the cause chain."""
    current: BaseException | None = exc
    for _ in range(4):
        if current is None:
            return None
        if isinstance(current, AppError):
            return None  # our own response status, not a provider/upstream one
        response = getattr(current, "response", None)
        status = getattr(response, "status_code", None)
        if status is None:
            status = getattr(current, "status_code", None)
        if isinstance(status, int) and not isinstance(status, bool) and 100 <= status <= 599:
            return status
        current = current.__cause__ or current.__context__
    return None


def failure_diagnostics(
    exc: BaseException, stage: str, session: LiveSession | None
) -> dict[str, Any]:
    """Sanitized failure record: stage, class name, HTTP status and safe codes.

    Never includes exception messages, provider text, credentials, tokens,
    audio or transcripts.
    """
    diagnostics: dict[str, Any] = {"stage": stage, "error_class": type(exc).__name__}
    if isinstance(exc, VoiceUnavailableError):
        diagnostics["reason"] = safe_code(str(exc))
    elif isinstance(exc, AppError):
        diagnostics["reason"] = safe_code(exc.code)
    status = _http_status(exc)
    if status is not None:
        diagnostics["http_status"] = status
    received = getattr(exc, "rcvd", None)
    code = getattr(received, "code", None)
    if isinstance(code, int) and not isinstance(code, bool):
        diagnostics["close_code"] = code
    if session is not None:
        diagnostics.update(session.diagnostics)
    return {key: value for key, value in diagnostics.items() if value is not None}


@traced_async("agent.voice.live", "agent")
async def live_voice(websocket: WebSocket) -> None:
    settings = get_settings()
    if websocket.headers.get("origin") not in settings.cors_origins:
        await websocket.close(code=1008)
        return
    if not settings.agent_live_enabled:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    ledger: LiveLedger | None = None
    session: LiveSession | None = None
    tasks: list[asyncio.Task[None]] = []
    stage = "start_message"
    failure_record: dict[str, Any] | None = None

    def current_stage() -> str:
        if stage == "awaiting_session_started" and session is not None and session.ready:
            return "active"
        return stage

    try:
        raw = await asyncio.wait_for(websocket.receive_text(), timeout=5)
        if len(raw.encode()) > 12288:
            raise VoiceUnavailableError("voice_start_too_large")
        start = VoiceStart.model_validate(json.loads(raw))
        limits = load_live_limits(settings)
        if settings.openai_base_url.rstrip("/") != "https://api.openai.com/v1":
            raise VoiceUnavailableError("approved_openai_origin_unavailable")
        ledger = LiveLedger(
            get_session_factory(), settings, limits, start.access_token, start.conversation_id
        )
        stage = "admission"
        await asyncio.wait_for(asyncio.to_thread(ledger.reserve), timeout=10)
        # Durable, conservative accounting is committed before any provider
        # contact; only a failure before this commit can release at $0.
        stage = "contact_boundary"
        await asyncio.wait_for(asyncio.to_thread(ledger.provider_contact_may_start), timeout=5)
        stage = "provider_connect"
        async with contextlib.AsyncExitStack() as stack:
            client = await stack.enter_async_context(
                AsyncOpenAI(
                    api_key=settings.openai_api_key,
                    base_url=settings.openai_base_url,
                    max_retries=0,
                    timeout=10,
                )
            )
            upstream = await asyncio.wait_for(
                stack.enter_async_context(
                    client.live.connect(
                        # SDK forwards options to websockets.connect. Its TypedDict
                        # omits the underlying, supported close_timeout option.
                        websocket_connection_options=cast(
                            WebSocketConnectionOptions, {"max_size": 131072, "close_timeout": 1}
                        ),
                        max_retries=0,
                    )
                ),
                timeout=PROVIDER_CONNECT_SECONDS,
            )

            async def to_browser(event: dict[str, Any]) -> None:
                # Provider receipt collection continues after browser loss/logout.
                with contextlib.suppress(RuntimeError, WebSocketDisconnect):
                    await asyncio.wait_for(websocket.send_json(event), timeout=1)

            session = LiveSession(ledger, start, upstream, to_browser)
            stage = "session_start"
            await session.start_session()
            stage = "awaiting_session_started"
            deadline = asyncio.get_running_loop().time() + limits.maximum_seconds
            startup_deadline = asyncio.get_running_loop().time() + STARTUP_SECONDS

            async def from_browser() -> None:
                while True:
                    message = await websocket.receive_text()
                    if len(message.encode()) > 35000:
                        raise VoiceUnavailableError("voice_event_too_large")
                    if not await session.client(json.loads(message)):
                        return

            async def from_provider() -> None:
                async for event in upstream:
                    try:
                        await session.provider(event.model_dump(mode="json", exclude_none=True))
                    except (
                        AppError,
                        VoiceUnavailableError,
                        ValidationError,
                        ValueError,
                        KeyError,
                        TypeError,
                        AttributeError,
                    ) as exc:
                        # Keep the specific cause for diagnostics; the browser
                        # contract still receives the generic reason.
                        session.diagnostics.setdefault(
                            "provider_event_reason",
                            safe_code(str(exc))
                            if isinstance(exc, VoiceUnavailableError)
                            else type(exc).__name__,
                        )
                        session.failure = VoiceUnavailableError("live_provider_event_unavailable")
                        await session.request_close()
                    if session.finalized.is_set():
                        return

            async def authorization() -> None:
                while True:
                    await asyncio.sleep(0.5)
                    now = asyncio.get_running_loop().time()
                    if session.closing or now >= deadline:
                        return
                    if not session.ready and now >= startup_deadline:
                        raise VoiceUnavailableError("live_session_start_timeout")
                    await asyncio.wait_for(
                        asyncio.to_thread(ledger.update, lambda _row, _data: None), timeout=2
                    )
                    for task in session.tasks:
                        if task.done():
                            task.result()

            browser = asyncio.create_task(from_browser())
            provider = asyncio.create_task(from_provider())
            guard = asyncio.create_task(authorization())
            tasks = [browser, provider, guard]
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            failure: BaseException | None = session.failure
            for task in done:
                # A cancelled child is not a session failure. Re-raising its
                # CancelledError would escape the handlers below and cancel the
                # ASGI portal future (same fix as the realtime route, #320).
                if task.cancelled():
                    continue
                error = task.exception()
                if error is not None and not isinstance(error, asyncio.CancelledError):
                    failure = error
            browser.cancel()
            guard.cancel()
            await asyncio.gather(browser, guard, return_exceptions=True)
            # Install final-event reader first; do not let a browser disconnect
            # discard final provider usage. No reconnect or automatic retry.
            if not session.finalized.is_set() and not provider.done():
                try:
                    elapsed = (
                        asyncio.get_running_loop().time() - session.close_started
                        if session.close_started is not None
                        else 0
                    )
                    async with asyncio.timeout(max(0, CLOSE_SECONDS - elapsed)):
                        await session.request_close()
                        await asyncio.shield(provider)
                except Exception:
                    pass
            await to_browser({"type": "session.closed", "finalized": session.finalized.is_set()})
            final_failure = failure or session.failure
            if final_failure is not None:
                raise final_failure
    except WebSocketDisconnect as exc:
        failure_record = failure_diagnostics(exc, current_stage(), session)
    except (AppError, VoiceUnavailableError, ValidationError, ValueError, TimeoutError) as exc:
        failure_record = failure_diagnostics(exc, current_stage(), session)
        reason = str(exc) if isinstance(exc, VoiceUnavailableError) else "voice_session_unavailable"
        with contextlib.suppress(RuntimeError, WebSocketDisconnect):
            await websocket.send_json({"type": "session.error", "reason": reason})
    except Exception as exc:
        failure_record = failure_diagnostics(exc, current_stage(), session)
        with contextlib.suppress(RuntimeError, WebSocketDisconnect):
            await websocket.send_json(
                {"type": "session.error", "reason": "voice_provider_unavailable"}
            )
    except asyncio.CancelledError as exc:
        failure_record = failure_diagnostics(exc, current_stage(), session)
        raise
    finally:
        if failure_record is not None:
            # Diagnostics must never prevent the ledger close below.
            with contextlib.suppress(Exception):
                logger.warning(
                    "live_voice_failed",
                    reservation_id=str(getattr(ledger, "id", None)) if ledger is not None else None,
                    **failure_record,
                )
        # Shielded so an outer cancellation cannot skip the ledger close, but
        # bounded so a DB stall cannot hang shutdown. A missed close is charged
        # conservatively by the stale Live hold sweep.
        with anyio.move_on_after(SHIELDED_CLOSE_SECONDS, shield=True) as scope:
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            if session:
                await session.stop(failure_record)
            elif ledger:
                await asyncio.to_thread(ledger.close, failure_record)
            with contextlib.suppress(RuntimeError):
                await websocket.close()
        if scope.cancelled_caught:
            logger.warning("live_voice_shielded_close_timeout", seconds=SHIELDED_CLOSE_SECONDS)
