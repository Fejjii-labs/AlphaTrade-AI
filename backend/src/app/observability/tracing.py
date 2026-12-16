"""Optional LLM tracing: OpenTelemetry spans exported to a self-hosted Langfuse.

Off unless ``LANGFUSE_ENABLED=true`` and the ``tracing`` extra is installed
(``uv sync --extra tracing``). While off, each helper returns after one
module-global check and nothing from ``opentelemetry`` is imported.

Span tree: agent turn > graph node > model task > model attempt (generation);
tool calls are children of the node that runs them. Model calls outside the
LangGraph agent (Telegram brain, capture, research drafts) start their own trace
at the model task.

Every span goes through :func:`scrub_attributes` just before export: the
structlog redaction patterns plus private-account keys (account ids, balances,
positions). In the local environment, prompt and completion text is exported only with
``LANGFUSE_EXPORT_PROMPT_TEXT=true``; by default a span carries the prompt id,
version and system prompt SHA-256 instead.
"""

from __future__ import annotations

import atexit
import base64
import binascii
import json
import re
import threading
from collections.abc import Callable, Coroutine, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import Enum
from functools import wraps
from inspect import markcoroutinefunction
from typing import TYPE_CHECKING, Any, Protocol

import structlog

from app.guardrails.redaction import (
    _REDACTED,
    _bracket_end,
    _is_sensitive_key,
    _sub_credential_kv,
    redact_text,
)

if TYPE_CHECKING:
    from app.providers.llm import LLMMessage
    from app.schemas.model_routing import ModelCallAttempt

logger = structlog.get_logger(__name__)

OTLP_TRACES_PATH = "/api/public/otel/v1/traces"
_TRACER_NAME = "alphatrade.llm"
_MAX_TEXT = 4000
_TRUNCATED_TEXT = "[text exceeds export limit]"
_EXPORT_TIMEOUT_SECONDS = 5.0
_METADATA = "langfuse.observation.metadata."
_PROMPT_SHA_ATTRIBUTE = _METADATA + "system_prompt_sha256"
_SHA256 = re.compile(r"[0-9a-f]{64}")

# Private account data never leaves the process: exchange/account ids, balances,
# equity, margin, PnL and position sizes. Matched on the last dotted key segment.
_ACCOUNT_WORDS = (
    r"user[ _-]?ids?|org(?:anization)?[ _-]?ids?|account(?:[ _-]?(?:ids?|data|number))?"
    r"|acct[ _-]?ids?|sub[ _-]?accounts?|(?:wallet|session|conversation)[ _-]?ids?|uid"
    r"|(?:(?:available|total|free|locked|wallet|account)[ _-]?)?balances?|equity"
    r"|positions?|holdings?|available|margin|unrealized[ _-]?pnl|realized[ _-]?pnl|pnl"
    r"|position[ _-]?size|notional"
)
_ACCOUNT_PREFIX = r"(?:[A-Za-z0-9_\-]{0,47}[_-]|blofin|exchange)?"
_ACCOUNT_KEY = re.compile(rf"{_ACCOUNT_PREFIX}(?:{_ACCOUNT_WORDS})", re.IGNORECASE)
_ACCOUNT_KV = re.compile(
    rf"(?<![A-Za-z0-9_\-])(?P<q>[\"']?)(?P<key>{_ACCOUNT_PREFIX}(?:{_ACCOUNT_WORDS}))"
    r"(?P=q)(?P<sep>\s*[:=]\s*)"
    r"""(?P<value>"(?:[^"\\\n]|\\.)*+"?|'(?:[^'\\\n]|\\.)*+'?|[{\[]|[^\s,;}\])]+)""",
    re.IGNORECASE,
)
# Standalone 9-20 digit integers (exchange UIDs, account numbers). Prices keep their
# decimals; digits inside hashes and UUIDs are not standalone.
_UUID = re.compile(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", re.IGNORECASE)
_LONG_ID = re.compile(r"(?<![\w.])\d{9,20}(?![\w.])")

# Unlabeled credentials can resemble hashes and identifiers. These patterns
# apply only when producing an export copy of a span.
_TRACE_CREDENTIAL_PATTERNS = (
    re.compile(r"sk-(?:proj|ant)-[A-Za-z0-9_-]+", re.IGNORECASE),
    re.compile(r"\b(?:ghp_|gho_|github_pat_)[A-Za-z0-9_]{16,}"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{16,}"),
    re.compile(r"(?<![\w+/])[A-Za-z0-9+/]{40}(?![\w+/])"),
    re.compile(r"(?<!\w)[A-Fa-f0-9]{32,}(?!\w)"),
)
_JWT = re.compile(
    r"(?<![\w.-])([A-Za-z0-9_-]++)\.[A-Za-z0-9_-]++\.[A-Za-z0-9_-]++"
    r"(?![\w-]|\.[A-Za-z0-9_-])"
)


@dataclass(frozen=True)
class _TracingState:
    tracer: Any
    export_text: bool
    shutdown_requested: threading.Event
    shutdown_worker: threading.Thread
    shutdown_timeout_seconds: float


class _TracingSettings(Protocol):
    langfuse_enabled: bool
    langfuse_host: str
    langfuse_public_key: str
    langfuse_secret_key: str
    langfuse_export_prompt_text: bool
    langfuse_shutdown_timeout_seconds: float

    @property
    def environment(self) -> str: ...


_state: _TracingState | None = None
_lock = threading.Lock()


def _warn_tracing_failure(operation: str, exc: Exception) -> None:
    # Exception messages and tracebacks can contain span data or headers.
    with suppress(Exception):
        logger.warning(
            "langfuse_tracing_failed", operation=operation, error_type=type(exc).__name__
        )


def _best_effort[**P, T](function: Callable[P, T]) -> Callable[P, T | None]:
    @wraps(function)
    def run(*args: P.args, **kwargs: P.kwargs) -> T | None:
        try:
            return function(*args, **kwargs)
        except Exception as exc:
            _warn_tracing_failure(function.__name__, exc)
            return None

    return run


def tracing_enabled() -> bool:
    return _state is not None


def configure_tracing(settings: _TracingSettings, *, exporter: Any | None = None) -> bool:
    """Install the process tracer when ``settings.langfuse_enabled``; idempotent.

    ``exporter`` replaces the OTLP exporter (tests pass an in-memory one, which is
    exported synchronously). Returns whether tracing is active.
    """
    global _state
    if not settings.langfuse_enabled:
        return False
    with _lock:
        if _state is not None:
            return True
        try:
            from opentelemetry.sdk.resources import Resource
            from opentelemetry.sdk.trace import TracerProvider
            from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor

            provider = TracerProvider(
                resource=Resource(
                    {
                        "service.name": "alphatrade-backend",
                        "deployment.environment": str(settings.environment),
                    }
                ),
                shutdown_on_exit=False,
            )
            processor = (
                BatchSpanProcessor(_scrubbing_exporter(_otlp_exporter(settings)))
                if exporter is None
                else SimpleSpanProcessor(_scrubbing_exporter(exporter))
            )
            provider.add_span_processor(processor)
            tracer = provider.get_tracer(_TRACER_NAME)
            export_text = settings.langfuse_export_prompt_text and settings.environment == "local"
            shutdown_requested = threading.Event()

            def flush_and_shutdown() -> None:
                shutdown_requested.wait()
                try:
                    # SDK shutdown drains the batch. Its force_flush timeout is not a hard bound.
                    provider.shutdown()
                except Exception as exc:
                    _warn_tracing_failure("shutdown_tracing", exc)

            # Start before atexit, when Python still allows new threads.
            shutdown_worker = threading.Thread(
                target=flush_and_shutdown, name="langfuse-shutdown", daemon=True
            )
            shutdown_worker.start()
            _state = _TracingState(
                tracer,
                export_text,
                shutdown_requested,
                shutdown_worker,
                settings.langfuse_shutdown_timeout_seconds,
            )
            atexit.register(shutdown_tracing)
        except ImportError:
            logger.warning("langfuse_tracing_unavailable", reason="tracing_extra_not_installed")
            return False
        except Exception as exc:
            _warn_tracing_failure("configure_tracing", exc)
            return False

    logger.info("langfuse_tracing_enabled", export_prompt_text=export_text)
    return True


def shutdown_tracing() -> None:
    """Flush pending spans and uninstall the tracer (process exit, tests)."""
    global _state
    with _lock:
        state, _state = _state, None
        if state is None:
            return
        atexit.unregister(shutdown_tracing)
    state.shutdown_requested.set()
    state.shutdown_worker.join(state.shutdown_timeout_seconds)
    if state.shutdown_worker.is_alive():
        logger.warning("langfuse_shutdown_timeout", timeout_seconds=state.shutdown_timeout_seconds)


def _otlp_exporter(settings: _TracingSettings) -> Any:
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from requests import PreparedRequest, Response, Session

    class LocalSession(Session):
        def send(self, request: PreparedRequest, **kwargs: Any) -> Response:
            kwargs["allow_redirects"] = False
            response = super().send(request, **kwargs)
            if not response.ok or response.is_redirect:
                # The exporter can log error bodies. They may echo request data.
                response._content = b""
                response.reason = "OTLP request rejected"
            return response

    session = LocalSession()
    session.trust_env = False

    pair = f"{settings.langfuse_public_key.strip()}:{settings.langfuse_secret_key.strip()}"
    token = base64.b64encode(pair.encode()).decode()
    return OTLPSpanExporter(
        endpoint=settings.langfuse_host.strip().rstrip("/") + OTLP_TRACES_PATH,
        headers={"Authorization": f"Basic {token}", "x-langfuse-ingestion-version": "4"},
        session=session,
        timeout=_EXPORT_TIMEOUT_SECONDS,
    )


def traced[**P, T](
    name: str, observation_type: str = "span"
) -> Callable[[Callable[P, T]], Callable[P, T]]:
    def decorate(function: Callable[P, T]) -> Callable[P, T]:
        @wraps(function)
        def run(*args: P.args, **kwargs: P.kwargs) -> T:
            if _state is None:
                return function(*args, **kwargs)
            with trace_span(name, observation_type=observation_type):
                return function(*args, **kwargs)

        return run

    return decorate


def traced_async[**P, T](
    name: str, observation_type: str
) -> Callable[[Callable[P, Coroutine[Any, Any, T]]], Callable[P, Coroutine[Any, Any, T]]]:
    def decorate(
        function: Callable[P, Coroutine[Any, Any, T]],
    ) -> Callable[P, Coroutine[Any, Any, T]]:
        async def run_traced(*args: P.args, **kwargs: P.kwargs) -> T:
            with trace_span(name, observation_type=observation_type):
                return await function(*args, **kwargs)

        @markcoroutinefunction
        @wraps(function)
        def run(*args: P.args, **kwargs: P.kwargs) -> Coroutine[Any, Any, T]:
            if _state is None:
                return function(*args, **kwargs)
            return run_traced(*args, **kwargs)

        return run

    return decorate


@contextmanager
def trace_span(
    name: str,
    *,
    observation_type: str = "span",
    attributes: Mapping[str, Any] | None = None,
) -> Iterator[Any | None]:
    """Child span of the current one; yields ``None`` when tracing is off."""
    state = _state
    if state is None:
        yield None
        return
    try:
        attrs = _otel_attributes(
            {"langfuse.observation.type": observation_type, **(attributes or {})}
        )
        scope = state.tracer.start_as_current_span(
            name, attributes=attrs, record_exception=False, set_status_on_exception=False
        )
        span = scope.__enter__()
    except Exception as exc:
        _warn_tracing_failure("start_span", exc)
        yield None
        return
    try:
        yield span
    except BaseException as exc:
        mark_error(span, exc)
        raise
    finally:
        try:
            scope.__exit__(None, None, None)
        except Exception as exc:
            _warn_tracing_failure("end_span", exc)


@_best_effort
def set_span_attributes(span: Any | None, attributes: Mapping[str, Any]) -> None:
    if span is not None:
        span.set_attributes(_otel_attributes(attributes))


def set_span_io(span: Any | None, *, input_value: Any = None, output_value: Any = None) -> None:
    """Input/output text, only when prompt text export is enabled."""
    state = _state
    if span is None or state is None or not state.export_text:
        return
    io = {"langfuse.observation.input": input_value, "langfuse.observation.output": output_value}
    set_span_attributes(span, io)


@_best_effort
def mark_error(
    span: Any | None, exc: BaseException | None = None, *, code: str = "operation_failed"
) -> None:
    """Error status, Langfuse level and exception type (no traceback is exported)."""
    if span is None:
        return
    from opentelemetry.trace import Status, StatusCode

    error_type = type(exc).__name__ if exc is not None else code
    span.set_attributes(
        {
            "error.type": error_type,
            "langfuse.observation.level": "ERROR",
            "langfuse.observation.status_message": code,
        }
    )
    span.set_status(Status(StatusCode.ERROR, code))
    if exc is not None:
        span.add_event("exception", {"exception.type": error_type})


@_best_effort
def record_model_attempt(
    attempt: ModelCallAttempt,
    *,
    messages: Sequence[LLMMessage] = (),
    output_text: str | None = None,
    error: BaseException | None = None,
) -> None:
    """One generation span per provider attempt, timed from the attempt record."""
    state = _state
    if state is None:
        return
    usage = {
        "input": max(0, attempt.input_tokens - attempt.cached_input_tokens),
        "output": max(0, attempt.output_tokens - attempt.reasoning_tokens),
        "total": attempt.input_tokens + attempt.output_tokens,
        "input_cached_tokens": attempt.cached_input_tokens,
        "output_reasoning_tokens": attempt.reasoning_tokens,
    }
    attributes: dict[str, Any] = {
        "langfuse.observation.type": "generation",
        "gen_ai.operation.name": "chat",
        "gen_ai.system": attempt.provider,
        "gen_ai.request.model": attempt.requested_model,
        "gen_ai.response.model": attempt.resolved_model,
        "gen_ai.usage.input_tokens": attempt.input_tokens,
        "gen_ai.usage.output_tokens": attempt.output_tokens,
        "langfuse.observation.model.name": attempt.resolved_model,
        "langfuse.observation.usage_details": usage,
        _METADATA + "cost_source": attempt.cost_source,
        _METADATA + "latency_ms": attempt.latency_ms,
        _METADATA + "purpose": attempt.purpose,
        _METADATA + "tier": attempt.tier,
        _METADATA + "success": attempt.success,
        _METADATA + "failure_category": attempt.failure_category,
        _METADATA + "fallback_used": attempt.fallback_used,
        _METADATA + "fallback_policy": attempt.fallback_policy,
        _METADATA + "policy_version": attempt.policy_version,
        _METADATA + "prompt_id": attempt.prompt_id,
        _METADATA + "prompt_version": attempt.prompt_version,
        _PROMPT_SHA_ATTRIBUTE: attempt.system_prompt_sha256,
    }
    if attempt.cost_source.value != "unavailable":
        attributes["langfuse.observation.cost_details"] = {"total": float(attempt.estimated_cost)}
    if state.export_text:
        attributes["langfuse.observation.input"] = [
            {"role": message.role, "content": message.content} for message in messages
        ]
        attributes["langfuse.observation.output"] = output_text
    else:
        attributes["langfuse.observation.input"] = {
            "content": "withheld (LANGFUSE_EXPORT_PROMPT_TEXT=false)",
            "prompt_id": attempt.prompt_id,
            "prompt_version": attempt.prompt_version,
            "system_prompt_sha256": attempt.system_prompt_sha256,
            "message_count": len(messages),
        }
    start_time = _epoch_ns(attempt.started_at)
    end_time = max(_epoch_ns(attempt.completed_at), start_time)
    span = state.tracer.start_span(
        f"llm {attempt.purpose.value}",
        attributes=_otel_attributes(attributes),
        start_time=start_time,
    )
    if not attempt.success or attempt.failure_category.value != "none":
        mark_error(span, error, code=attempt.failure_category.value)
    end_span(span, end_time=end_time)


@_best_effort
def end_span(span: Any | None, *, end_time: int | None = None) -> None:
    if span is not None:
        span.end(end_time=end_time)


@_best_effort
def generation_usage(
    span: Any,
    *,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cost: Decimal | None = None,
    latency_ms: float | None = None,
    resolved_model: str | None = None,
    fallback_used: bool = False,
) -> None:
    if span is None:
        return
    set_span_attributes(
        span,
        {
            "gen_ai.response.model": resolved_model,
            "gen_ai.usage.input_tokens": input_tokens,
            "gen_ai.usage.output_tokens": output_tokens,
            "langfuse.observation.model.name": resolved_model,
            "langfuse.observation.usage_details": {
                "input": input_tokens,
                "output": output_tokens,
                "total": input_tokens + output_tokens,
            },
            "langfuse.observation.cost_details": {"total": float(cost)}
            if cost is not None
            else None,
            _METADATA + "cost_source": "static_estimated" if cost is not None else "unavailable",
            _METADATA + "fallback_used": fallback_used,
            _METADATA + "latency_ms": latency_ms,
        },
    )


@_best_effort
def start_voice_generation(
    name: str, model: str, *, instructions: str, prompt_id: str
) -> Any | None:
    state = _state
    if state is None:
        return None
    from app.core.prompt_registry import load_prompt_record, prompt_sha256

    prompt = load_prompt_record(prompt_id)
    span = state.tracer.start_span(
        name,
        attributes={
            "langfuse.observation.type": "generation",
            "gen_ai.operation.name": "chat",
            "gen_ai.system": "openai",
            "gen_ai.request.model": model,
            _METADATA + "prompt_id": prompt.id,
            _METADATA + "prompt_version": prompt.version,
            _PROMPT_SHA_ATTRIBUTE: prompt_sha256(instructions),
        },
    )
    set_span_io(span, input_value=instructions)
    return span


def _epoch_ns(moment: datetime) -> int:
    return int(moment.timestamp() * 1_000_000_000)


def _json_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _otel_value(value: Any) -> Any:
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, Enum):
        return str(value.value)
    if isinstance(value, Mapping | list | tuple):
        return json.dumps(value, default=_json_value, ensure_ascii=False)
    return _json_value(value)


def _otel_attributes(attributes: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: value for key, raw in attributes.items() if (value := _otel_value(raw)) is not None
    }


# --- Export-time redaction --------------------------------------------------------


def _redact_jwt(match: re.Match[str]) -> str:
    # A JWT header decodes to a JSON object. Preserve ordinary dotted names and versions.
    header = match[1]
    try:
        decoded = base64.urlsafe_b64decode(header + "=" * (-len(header) % 4))
    except binascii.Error:
        return match[0]
    return _REDACTED if decoded.lstrip().startswith(b"{") else match[0]


def scrub_text(value: str) -> str:
    """Redact credentials and private account data from exported span text."""
    if len(value) > _MAX_TEXT:
        # A partial credential or private value at the cut could evade redaction.
        return _TRUNCATED_TEXT
    text = _JWT.sub(_redact_jwt, _sub_credential_kv(value))
    for pattern in _TRACE_CREDENTIAL_PATTERNS:
        text = pattern.sub(_REDACTED, text)
    text = redact_text(text)
    parts: list[str] = []
    last = 0
    for match in _ACCOUNT_KV.finditer(text):
        if match.start() < last:
            continue
        start = match.start("value")
        parts.extend((text[last:start], _REDACTED))
        last = _bracket_end(text, start) if text[start] in "{[" else match.end()
    if parts:
        text = "".join([*parts, text[last:]])
    text = _UUID.sub(_REDACTED, _LONG_ID.sub(_REDACTED, text))
    return _TRUNCATED_TEXT if len(text) > _MAX_TEXT else text


def _private_key(key: str, value: Any) -> bool:
    tail = key.rsplit(".", 2)[-2:]
    return (
        _is_sensitive_key(tail[-1], value)
        or _ACCOUNT_KEY.fullmatch(tail[-1]) is not None
        or _ACCOUNT_KEY.fullmatch("_".join(tail)) is not None
    )


def _prompt_sha(attributes: Mapping[str, Any]) -> str | None:
    """Keep the router's explicit provenance digest despite generic hex redaction."""
    digest = attributes.get(_PROMPT_SHA_ATTRIBUTE)
    return digest if isinstance(digest, str) and _SHA256.fullmatch(digest) else None


def _scrub_structure(value: Any, *, depth: int = 0, prompt_sha: str | None = None) -> Any:
    if depth > 20:
        return "[truncated]"
    if isinstance(value, Mapping):
        return {
            scrub_text(str(key)): (
                _REDACTED
                if _private_key(str(key), item)
                else _scrub_structure(item, depth=depth + 1, prompt_sha=prompt_sha)
            )
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return [_scrub_structure(item, depth=depth + 1, prompt_sha=prompt_sha) for item in value]
    if isinstance(value, str | bytes) and len(value) > _MAX_TEXT:
        return _TRUNCATED_TEXT
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    if isinstance(value, str):
        if value == prompt_sha:
            return value
        if value.lstrip().startswith(("{", "[")):
            try:
                parsed = json.loads(value)
            except (ValueError, RecursionError):
                pass
            else:
                cleaned = _scrub_structure(parsed, depth=depth + 1, prompt_sha=prompt_sha)
                return json.dumps(cleaned, ensure_ascii=False)
        return scrub_text(value)
    if value is None or isinstance(value, bool | int | float):
        return value
    return scrub_text(str(value))


def scrub_attributes(attributes: Mapping[str, Any]) -> dict[str, Any]:
    cleaned = {}
    prompt_sha = _prompt_sha(attributes)
    for key, value in attributes.items():
        safe = (
            _REDACTED
            if _private_key(key, value)
            else _scrub_structure(value, prompt_sha=prompt_sha)
        )
        if isinstance(safe, str) and len(safe) > _MAX_TEXT:
            safe = _TRUNCATED_TEXT
        cleaned[scrub_text(key)] = tuple(safe) if isinstance(safe, list) else safe
    return cleaned


def _scrubbing_exporter(inner: Any) -> Any:
    """Wrap ``inner`` so every span is scrubbed immediately before export."""
    from opentelemetry.sdk.trace import Event, ReadableSpan
    from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
    from opentelemetry.trace import Status

    def scrubbed(span: ReadableSpan) -> ReadableSpan:
        status = span.status
        if status.description:
            status = Status(status.status_code, scrub_text(status.description))
        return ReadableSpan(
            name=scrub_text(span.name),
            context=span.context,
            parent=span.parent,
            resource=span.resource,
            attributes=scrub_attributes(span.attributes or {}),
            events=[
                Event(
                    scrub_text(event.name),
                    scrub_attributes(event.attributes or {}),
                    event.timestamp,
                )
                for event in span.events
            ],
            links=(),
            kind=span.kind,
            status=status,
            start_time=span.start_time,
            end_time=span.end_time,
            instrumentation_scope=span.instrumentation_scope,
        )

    class ScrubbingSpanExporter(SpanExporter):
        def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
            try:
                result: SpanExportResult = inner.export([scrubbed(span) for span in spans])
            except Exception as exc:
                _warn_tracing_failure("export", exc)
                return SpanExportResult.FAILURE
            if result is SpanExportResult.FAILURE:
                logger.warning("langfuse_export_failed")
            return result

        @_best_effort
        def shutdown(self) -> None:
            inner.shutdown()

        def force_flush(self, timeout_millis: int = 30_000) -> bool:
            try:
                return bool(inner.force_flush(timeout_millis))
            except Exception as exc:
                _warn_tracing_failure("force_flush", exc)
                return False

    return ScrubbingSpanExporter()
