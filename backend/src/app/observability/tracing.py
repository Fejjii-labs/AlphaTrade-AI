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
positions). Prompt and completion text is exported only with
``LANGFUSE_EXPORT_PROMPT_TEXT=true``; by default a span carries the prompt id,
version and system prompt SHA-256 instead.
"""

from __future__ import annotations

import base64
import json
import re
import threading
from collections.abc import Callable, Coroutine, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import Enum
from functools import wraps
from typing import TYPE_CHECKING, Any, Protocol

import structlog

from app.guardrails.redaction import (
    _REDACTED,
    _bracket_end,
    _sub_credential_kv,
    is_sensitive_key,
    redact_text,
)

if TYPE_CHECKING:
    from app.providers.llm import LLMMessage
    from app.schemas.model_routing import ModelCallAttempt

logger = structlog.get_logger(__name__)

OTLP_TRACES_PATH = "/api/public/otel/v1/traces"
_TRACER_NAME = "alphatrade.llm"
_MAX_TEXT = 4000
_EXPORT_TIMEOUT_SECONDS = 5.0
_METADATA = "langfuse.observation.metadata."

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


@dataclass(frozen=True)
class _TracingState:
    tracer: Any
    provider: Any
    export_text: bool


class _TracingSettings(Protocol):
    langfuse_enabled: bool
    langfuse_host: str
    langfuse_public_key: str
    langfuse_secret_key: str
    langfuse_export_prompt_text: bool

    @property
    def environment(self) -> str: ...


_state: _TracingState | None = None
_lock = threading.Lock()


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

            if exporter is None:
                processor: Any = BatchSpanProcessor(_scrubbing_exporter(_otlp_exporter(settings)))
            else:
                processor = SimpleSpanProcessor(_scrubbing_exporter(exporter))
        except ImportError:
            logger.warning("langfuse_tracing_unavailable", reason="tracing_extra_not_installed")
            return False
        provider = TracerProvider(
            resource=Resource(
                {
                    "service.name": "alphatrade-backend",
                    "deployment.environment": str(settings.environment),
                }
            )
        )
        provider.add_span_processor(processor)
        export_text = settings.langfuse_export_prompt_text
        _state = _TracingState(provider.get_tracer(_TRACER_NAME), provider, export_text)
    logger.info("langfuse_tracing_enabled", export_prompt_text=export_text)
    return True


def shutdown_tracing() -> None:
    """Flush pending spans and uninstall the tracer (process exit, tests)."""
    global _state
    with _lock:
        state, _state = _state, None
    if state is not None:
        state.provider.shutdown()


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
        @wraps(function)
        async def run(*args: P.args, **kwargs: P.kwargs) -> T:
            if _state is None:
                return await function(*args, **kwargs)
            with trace_span(name, observation_type=observation_type):
                return await function(*args, **kwargs)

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
    attrs = _otel_attributes({"langfuse.observation.type": observation_type, **(attributes or {})})
    with state.tracer.start_as_current_span(
        name, attributes=attrs, record_exception=False, set_status_on_exception=False
    ) as span:
        try:
            yield span
        except BaseException as exc:
            mark_error(span, exc)
            raise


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
        _METADATA + "system_prompt_sha256": attempt.system_prompt_sha256,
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
    span = state.tracer.start_span(
        f"llm {attempt.purpose.value}",
        attributes=_otel_attributes(attributes),
        start_time=_epoch_ns(attempt.started_at),
    )
    if not attempt.success or attempt.failure_category.value != "none":
        mark_error(span, error, code=attempt.failure_category.value)
    span.end(end_time=max(_epoch_ns(attempt.completed_at), _epoch_ns(attempt.started_at)))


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
            _METADATA + "system_prompt_sha256": prompt_sha256(instructions),
        },
    )
    set_span_io(span, input_value=instructions)
    return span


def _epoch_ns(moment: datetime) -> int:
    return int(moment.timestamp() * 1_000_000_000)


def _otel_value(value: Any) -> Any:
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, Enum):
        return str(value.value)
    if isinstance(value, Mapping | list | tuple):
        return json.dumps(_scrub_structure(value), ensure_ascii=False)
    return str(value)


def _otel_attributes(attributes: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, raw in attributes.items() if (v := _otel_value(raw)) is not None}


# --- Export-time redaction --------------------------------------------------------


def scrub_text(value: str) -> str:
    """Log redaction patterns plus account key/value pairs and long numeric ids."""
    # Consume full quoted values before log patterns that also handle bare credentials.
    text = redact_text(_sub_credential_kv(value))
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
    if len(text) > _MAX_TEXT:
        return text[:_MAX_TEXT] + "...[truncated]"
    return text


def _private_key(key: str, value: Any) -> bool:
    tail = key.rsplit(".", 2)[-2:]
    return (
        is_sensitive_key(tail[-1], value)
        or _ACCOUNT_KEY.fullmatch(tail[-1]) is not None
        or _ACCOUNT_KEY.fullmatch("_".join(tail)) is not None
    )


def _scrub_structure(value: Any, *, depth: int = 0) -> Any:
    if depth > 20:
        return "[truncated]"
    if isinstance(value, Mapping):
        return {
            scrub_text(str(key)): (
                _REDACTED
                if _private_key(str(key), item)
                else _scrub_structure(item, depth=depth + 1)
            )
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return [_scrub_structure(item, depth=depth + 1) for item in value]
    if isinstance(value, str):
        if value.lstrip().startswith(("{", "[")):
            try:
                parsed = json.loads(value)
            except (ValueError, RecursionError):
                pass
            else:
                return json.dumps(_scrub_structure(parsed, depth=depth + 1), ensure_ascii=False)
        return scrub_text(value)
    if value is None or isinstance(value, bool | int | float):
        return value
    return scrub_text(str(value))


def scrub_attributes(attributes: Mapping[str, Any]) -> dict[str, Any]:
    cleaned = {}
    for key, value in attributes.items():
        safe = _REDACTED if _private_key(key, value) else _scrub_structure(value)
        if isinstance(safe, str) and len(safe) > _MAX_TEXT:
            safe = "[text exceeds export limit]"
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
            result: SpanExportResult = inner.export([scrubbed(span) for span in spans])
            return result

        def shutdown(self) -> None:
            inner.shutdown()

        def force_flush(self, timeout_millis: int = 30_000) -> bool:
            return bool(inner.force_flush(timeout_millis))

    return ScrubbingSpanExporter()
