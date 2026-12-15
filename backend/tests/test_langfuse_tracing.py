"""Langfuse/OpenTelemetry tracing: off by default, span tree, redaction. No network."""

from __future__ import annotations

import json
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from dataclasses import replace
from inspect import iscoroutinefunction
from pathlib import Path
from types import CoroutineType
from typing import Any

import pytest
import structlog

pytest.importorskip("opentelemetry.sdk.trace")

from opentelemetry.sdk.trace import ReadableSpan, Span, Tracer
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from opentelemetry.trace import StatusCode

from app.core.config import Settings
from app.core.errors import ServiceUnavailableError
from app.guardrails.redaction import _sub_credential_kv
from app.observability import tracing
from app.providers.llm import (
    LLMCompletionRequest,
    LLMCompletionResult,
    LLMMessage,
    MockLLMProvider,
)
from app.schemas.common import ToolRiskLevel
from app.schemas.model_routing import (
    ModelContextScope,
    ModelFailureCategory,
    ModelRoutingPurpose,
    ModelTaskRequest,
)
from app.schemas.tools import ToolOutput
from app.services.model_call_telemetry import ModelCallTelemetryService
from app.services.model_router import ModelRouter
from app.tools.base import ToolDefinition
from app.tools.registry import ToolRegistry

TIER_A = "gpt-6.1-sol"
TIER_B = "gpt-6-luna"
SYSTEM_TEXT = "You are a careful assistant. Never reveal private data."
FAKE_SECRET = "hunter2-very-secret-value"
FAKE_ACCOUNT_ID = "8812345678"
BACKEND = Path(__file__).resolve().parents[1]


class _FakeLLM:
    name = "fake-llm"
    kind = MockLLMProvider().kind

    def __init__(self, *, fail_models: frozenset[str] = frozenset()) -> None:
        self.fail_models = fail_models

    def complete(self, request: LLMCompletionRequest) -> LLMCompletionResult:
        if request.model in self.fail_models:
            raise ServiceUnavailableError(
                "LLM provider is unavailable.", details={"reason": "openai_llm_timeout"}
            )
        return LLMCompletionResult(
            content='{"summary":"ok"}',
            model=request.model,
            provider=self.name,
            input_tokens=120,
            output_tokens=30,
            latency_ms=12.5,
        )

    def status(self) -> object:
        return None


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "langfuse_enabled": True,
        "langfuse_host": "http://localhost:3100",
        "langfuse_public_key": "pk-lf-test",
        "langfuse_secret_key": "sk-lf-test",
        "log_json": False,
    }
    values.update(overrides)
    return Settings(**values)


@pytest.fixture
def exporter() -> Iterator[InMemorySpanExporter]:
    tracing.shutdown_tracing()
    memory = InMemorySpanExporter()
    assert tracing.configure_tracing(_settings(), exporter=memory)
    yield memory
    tracing.shutdown_tracing()


@pytest.fixture
def text_exporter() -> Iterator[InMemorySpanExporter]:
    tracing.shutdown_tracing()
    memory = InMemorySpanExporter()
    settings = _settings(langfuse_export_prompt_text=True)
    assert tracing.configure_tracing(settings, exporter=memory)
    yield memory
    tracing.shutdown_tracing()


def _tool(name: str, output: ToolOutput) -> ToolDefinition:
    return ToolDefinition(
        name=name,
        description=name,
        risk_level=ToolRiskLevel.READ,
        requires_approval=False,
        provider_dependencies=(),
        has_fallback=False,
        enabled=True,
        execute=lambda _args: output,
    )


def _router(llm: _FakeLLM | None = None) -> ModelRouter:
    return ModelRouter(
        llm or _FakeLLM(),  # type: ignore[arg-type]
        tier_a_model=TIER_A,
        tier_b_model=TIER_B,
        telemetry=ModelCallTelemetryService(None),
    )


def _request(purpose: ModelRoutingPurpose) -> ModelTaskRequest:
    return ModelTaskRequest(
        purpose=purpose,
        context=ModelContextScope(purpose=purpose),
        correlation_id=f"trace-test-{uuid.uuid4()}",
        prompt_id="test_prompt",
        prompt_version=3,
    )


def _messages(user_text: str = "Summarize BTC 4h.") -> list[LLMMessage]:
    return [
        LLMMessage(role="system", content=SYSTEM_TEXT),
        LLMMessage(role="user", content=user_text),
    ]


def _by_name(spans: tuple[ReadableSpan, ...], prefix: str) -> list[ReadableSpan]:
    return [span for span in spans if span.name.startswith(prefix)]


def _all_text(spans: tuple[ReadableSpan, ...]) -> str:
    parts: list[str] = []
    for span in spans:
        parts.append(span.status.description or "")
        parts.extend(str(value) for value in (span.attributes or {}).values())
        for event in span.events:
            parts.extend(str(value) for value in (event.attributes or {}).values())
    return "\n".join(parts)


# (a) disabled flag: no spans, no exports, no OTel import ------------------------------


def test_langfuse_is_off_by_default() -> None:
    settings = Settings(log_json=False)
    assert settings.langfuse_enabled is False
    assert settings.langfuse_export_prompt_text is False


def test_disabled_flag_produces_no_spans() -> None:
    tracing.shutdown_tracing()
    memory = InMemorySpanExporter()
    assert tracing.configure_tracing(Settings(log_json=False), exporter=memory) is False
    assert not tracing.tracing_enabled()

    result = _router().complete(_request(ModelRoutingPurpose.GENERAL_AGENT_SYNTHESIS), _messages())
    with tracing.trace_span("agent.turn") as span:
        assert span is None

    assert result.content
    assert memory.get_finished_spans() == ()


@pytest.mark.asyncio
async def test_disabled_decorators_bypass_tracing_with_large_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tracing.shutdown_tracing()

    def unexpected(*args: Any, **kwargs: Any) -> None:
        pytest.fail("Disabled tracing must not enter a span or process its payload")

    for helper in ("trace_span", "_otel_attributes", "scrub_attributes", "scrub_text"):
        monkeypatch.setattr(tracing, helper, unexpected)
    payload = {"note": "Saved BTC risk rule. " * 50_000}

    def sync_turn(note: dict[str, str]) -> dict[str, str]:
        return note

    async def async_turn(note: dict[str, str]) -> dict[str, str]:
        return note

    assert tracing.traced("sync.turn")(sync_turn)(payload) is payload
    wrapped = tracing.traced_async("async.turn", "tool")(async_turn)
    assert iscoroutinefunction(wrapped)
    call = wrapped(payload)
    try:
        assert isinstance(call, CoroutineType)
        assert call.cr_code is async_turn.__code__
        assert await call is payload
    finally:
        call.close()


def test_disabled_tracing_never_imports_opentelemetry() -> None:
    code = (
        "import sys\n"
        "from app.core.config import Settings\n"
        "from app.observability.tracing import configure_tracing\n"
        # Not app.agents.graph: langgraph imports opentelemetry itself whenever it is installed.
        "import app.services.model_router, app.tools.registry, app.agents.runtime\n"
        "assert configure_tracing(Settings()) is False\n"
        "loaded = sorted(m for m in sys.modules if m.startswith('opentelemetry'))\n"
        "assert not loaded, loaded\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code],
        cwd=BACKEND,
        env={"PYTHONPATH": str(BACKEND / "src"), "LANGFUSE_ENABLED": "false", "PATH": ""},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr[-2000:]


def test_enabled_without_tracing_extra_degrades_to_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tracing.shutdown_tracing()
    monkeypatch.setitem(sys.modules, "opentelemetry.sdk.trace", None)
    assert tracing.configure_tracing(_settings(), exporter=InMemorySpanExporter()) is False
    assert not tracing.tracing_enabled()


def test_settings_refuse_langfuse_cloud_and_missing_keys() -> None:
    for host in ("https://cloud.langfuse.com", "https://US.cloud.langfuse.com."):
        with pytest.raises(ValueError, match="self-hosted"):
            _settings(langfuse_host=host)
    for host in ("ftp://localhost", "http://localhost/base", "http://localhost?param=test"):
        with pytest.raises(ValueError, match="LANGFUSE_HOST"):
            _settings(langfuse_host=host)
    with pytest.raises(ValueError, match="LANGFUSE_PUBLIC_KEY") as failure:
        _settings(langfuse_secret_key="", langfuse_public_key=FAKE_SECRET)
    assert FAKE_SECRET not in str(failure.value)
    assert "sk-lf-test" not in repr(_settings())


def test_otlp_exporter_targets_self_hosted_langfuse() -> None:
    pytest.importorskip("opentelemetry.exporter.otlp.proto.http.trace_exporter")
    exporter = tracing._otlp_exporter(_settings())
    try:
        assert exporter._endpoint == "http://localhost:3100/api/public/otel/v1/traces"
    finally:
        exporter.shutdown()


@pytest.mark.parametrize("status_code", [302, 400])
def test_otlp_transport_sends_scrubbed_protobuf_and_blanks_error_bodies(
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
) -> None:
    pytest.importorskip("opentelemetry.exporter.otlp.proto.http.trace_exporter")
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
    from requests import PreparedRequest, Response, Session

    observed: list[PreparedRequest] = []
    response = Response()
    response.status_code = status_code
    response.headers["Location"] = "https://cloud.langfuse.com"
    response._content = b"server response containing sensitive details"
    response.reason = "server reason containing sensitive details"

    def send(_session: Session, request: PreparedRequest, **kwargs: Any) -> Response:
        assert kwargs["allow_redirects"] is False
        assert not _session.trust_env
        observed.append(request)
        return response

    monkeypatch.setattr(Session, "send", send)
    # Force uncompressed payload even on a developer machine with OTLP defaults.
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_COMPRESSION", "none")
    tracing.shutdown_tracing()
    try:
        settings = _settings(langfuse_export_prompt_text=True)
        assert tracing.configure_tracing(settings, exporter=tracing._otlp_exporter(settings))
        with tracing.trace_span("agent.turn") as span:
            tracing.set_span_io(span, input_value=f"account_id={FAKE_ACCOUNT_ID}")
    finally:
        tracing.shutdown_tracing()

    (request,) = observed
    assert response.content == b""
    assert response.reason == "OTLP request rejected"
    assert request.url == "http://localhost:3100/api/public/otel/v1/traces"
    assert request.headers["x-langfuse-ingestion-version"] == "4"
    assert isinstance(request.body, bytes)
    assert FAKE_ACCOUNT_ID.encode() not in request.body
    assert b"REDACTED" in request.body
    envelope = ExportTraceServiceRequest.FromString(request.body)
    assert envelope.resource_spans[0].scope_spans[0].spans[0].name == "agent.turn"


@pytest.mark.parametrize("explicit_shutdown", [False, True], ids=["atexit", "explicit"])
def test_langfuse_shutdown_is_bounded_with_unreachable_collector(explicit_shutdown: bool) -> None:
    pytest.importorskip("opentelemetry.exporter.otlp.proto.http.trace_exporter")
    code = """
import socket
import sys
import time
from app.core.config import Settings
from app.observability.tracing import configure_tracing, shutdown_tracing, trace_span

# The socket accepts TCP connections into its backlog but never answers HTTP.
listener = socket.socket()
listener.bind(("127.0.0.1", 0))
listener.listen()
port = listener.getsockname()[1]
assert configure_tracing(Settings(
    langfuse_enabled=True,
    langfuse_host=f"http://127.0.0.1:{port}",
    langfuse_public_key="test-public",
    langfuse_secret_key="test-secret",
    langfuse_shutdown_timeout_seconds=0.2,
))
with trace_span("pending") as span:
    assert span is not None
print(f"shutdown-start={time.monotonic()}", flush=True)
if sys.argv[1] == "True":
    shutdown_tracing()
"""
    completed = subprocess.run(
        [sys.executable, "-c", code, str(explicit_shutdown)],
        cwd=BACKEND,
        env={"PYTHONPATH": str(BACKEND / "src"), "PATH": ""},
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    finished = time.monotonic()
    assert completed.returncode == 0, completed.stderr
    assert "langfuse_shutdown_timeout" in completed.stdout
    (started,) = [
        line.removeprefix("shutdown-start=")
        for line in completed.stdout.splitlines()
        if line.startswith("shutdown-start=")
    ]
    assert finished - float(started) < 1.5


# (b) enabled: agent > LLM / tool span tree with model, tokens, latency, errors ---------


def test_agent_turn_parents_llm_and_tool_spans(exporter: InMemorySpanExporter) -> None:
    registry = ToolRegistry()
    registry.register(
        _tool("echo_tool", ToolOutput(tool_name="echo_tool", success=True, result={"ok": 1}))
    )
    registry.register(
        _tool(
            "broken_tool",
            ToolOutput(tool_name="broken_tool", success=False, error="upstream timeout"),
        )
    )
    with tracing.trace_span("agent.turn", observation_type="agent"):
        _router().complete(_request(ModelRoutingPurpose.GENERAL_AGENT_SYNTHESIS), _messages())
        registry.execute("echo_tool", {"symbol": "BTCUSDT"})
        registry.execute("broken_tool", {})

    spans = exporter.get_finished_spans()
    (turn,) = _by_name(spans, "agent.turn")
    (task,) = _by_name(spans, "model_task ")
    (llm,) = _by_name(spans, "llm ")
    tools = _by_name(spans, "tool ")
    assert {span.parent.span_id for span in [task, *tools] if span.parent} == {turn.context.span_id}
    assert llm.parent is not None and llm.parent.span_id == task.context.span_id
    assert len({span.context.trace_id for span in spans}) == 1

    attrs = llm.attributes or {}
    assert attrs["langfuse.observation.type"] == "generation"
    assert attrs["gen_ai.request.model"] == TIER_A
    assert attrs["gen_ai.response.model"] == TIER_A
    assert attrs["gen_ai.usage.input_tokens"] == 120
    assert attrs["gen_ai.usage.output_tokens"] == 30
    assert json.loads(str(attrs["langfuse.observation.usage_details"]))["total"] == 150
    assert "total" in json.loads(str(attrs["langfuse.observation.cost_details"]))
    assert attrs["langfuse.observation.metadata.prompt_id"] == "test_prompt"
    assert attrs["langfuse.observation.metadata.prompt_version"] == 3
    assert len(str(attrs["langfuse.observation.metadata.system_prompt_sha256"])) == 64
    assert llm.end_time is not None and llm.start_time is not None
    assert llm.end_time >= llm.start_time
    assert "langfuse.observation.metadata.latency_ms" in attrs

    (broken,) = _by_name(spans, "tool broken_tool")
    assert broken.status.status_code is StatusCode.ERROR
    assert (broken.attributes or {})["langfuse.observation.level"] == "ERROR"
    assert (broken.attributes or {})["gen_ai.tool.name"] == "broken_tool"


def test_failed_attempt_and_fallback_are_error_spans(exporter: InMemorySpanExporter) -> None:
    router = _router(_FakeLLM(fail_models=frozenset({TIER_A})))
    result = router.complete(_request(ModelRoutingPurpose.GENERAL_AGENT_SYNTHESIS), _messages())
    assert result.fallback_used

    spans = exporter.get_finished_spans()
    llm_spans = sorted(_by_name(spans, "llm "), key=lambda span: span.start_time or 0)
    failed = [span for span in llm_spans if span.status.status_code is StatusCode.ERROR]
    succeeded = [span for span in llm_spans if span.status.status_code is not StatusCode.ERROR]
    assert failed and succeeded
    failed_attrs = failed[0].attributes or {}
    assert failed_attrs["gen_ai.request.model"] == TIER_A
    assert failed_attrs["error.type"] == "ServiceUnavailableError"
    assert failed_attrs["langfuse.observation.metadata.failure_category"] == "timeout"
    assert any(event.name == "exception" for event in failed[0].events)
    ok_attrs = succeeded[-1].attributes or {}
    assert ok_attrs["gen_ai.request.model"] == TIER_B
    assert ok_attrs["langfuse.observation.metadata.fallback_used"] is True
    (task,) = _by_name(spans, "model_task ")
    assert (task.attributes or {})["langfuse.observation.metadata.fallback_used"] is True


def test_exception_inside_span_is_recorded(exporter: InMemorySpanExporter) -> None:
    with pytest.raises(RuntimeError), tracing.trace_span("agent.turn"):
        raise RuntimeError("node exploded")
    (span,) = exporter.get_finished_spans()
    assert span.status.status_code is StatusCode.ERROR
    assert (span.attributes or {})["error.type"] == "RuntimeError"
    assert "node exploded" not in _all_text((span,))
    (event,) = span.events
    assert event.attributes == {"exception.type": "RuntimeError"}


def test_tracing_attribute_failure_after_tool_runs_preserves_result(
    exporter: InMemorySpanExporter, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry = ToolRegistry()
    output = ToolOutput(tool_name="echo_tool", success=True, result={"ok": 1})
    calls = []

    def execute(arguments: dict[str, Any]) -> ToolOutput:
        calls.append(arguments)
        return output

    def fail_attributes(*_args: Any) -> None:
        assert calls == [{"symbol": "BTCUSDT"}]
        raise RuntimeError("private tracing failure")

    registry.register(replace(_tool("echo_tool", output), execute=execute))
    monkeypatch.setattr(Span, "set_attributes", fail_attributes)
    with structlog.testing.capture_logs() as logs:
        result = registry.execute("echo_tool", {"symbol": "BTCUSDT"})

    assert calls == [{"symbol": "BTCUSDT"}]
    assert result.success and result.result == output.result
    assert any(
        log["log_level"] == "warning" and log.get("operation") == "set_span_attributes"
        for log in logs
    )
    assert "private tracing failure" not in str(logs)


@pytest.mark.parametrize("operation", ["start", "end", "export"])
def test_tracing_failures_preserve_original_exception(
    exporter: InMemorySpanExporter, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("private tracing failure")

    if operation == "start":
        monkeypatch.setattr(Tracer, "start_span", fail)
    elif operation == "end":
        monkeypatch.setattr(Span, "end", fail)
    else:
        monkeypatch.setattr(exporter, "export", fail)
    original = ValueError("original error")

    with (
        structlog.testing.capture_logs() as logs,
        pytest.raises(ValueError) as failure,
        tracing.trace_span("test.span"),
    ):
        raise original

    assert failure.value is original
    assert any(
        log["event"] == "langfuse_tracing_failed" and log["log_level"] == "warning" for log in logs
    )
    assert "private tracing failure" not in str(logs)


_RESULT_FIELDS = (
    "content",
    "parsed_output",
    "resolved_model",
    "provider",
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "total_cost",
    "cost_source",
    "fallback_used",
    "unavailable",
    "failure_category",
    "mutation_allowed",
)


def _result_view(result: Any) -> dict[str, Any]:
    view = {field: getattr(result, field) for field in _RESULT_FIELDS}
    view["attempts"] = [
        (attempt.requested_model, attempt.success, attempt.failure_category)
        for attempt in result.attempts
    ]
    return view


def _raise_private(*_args: Any, **_kwargs: Any) -> None:
    raise RuntimeError("private tracing failure")


@pytest.mark.parametrize("method", ["set_attributes", "set_status", "add_event"])
def test_mark_error_fails_open_when_span_client_raises(
    exporter: InMemorySpanExporter, monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    with tracing.trace_span("test.span") as span:
        assert span is not None
        monkeypatch.setattr(Span, method, _raise_private)
        with structlog.testing.capture_logs() as logs:
            returned = tracing.mark_error(span, ValueError("caller error"), code="timeout")
        monkeypatch.undo()

    assert returned is None
    assert any(
        log["event"] == "langfuse_tracing_failed" and log.get("operation") == "mark_error"
        for log in logs
    )
    assert "private tracing failure" not in str(logs)


@pytest.mark.parametrize("method", ["set_attributes", "set_status", "add_event"])
def test_mark_error_failure_inside_span_keeps_the_callers_exception(
    exporter: InMemorySpanExporter, monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    # trace_span calls mark_error from its ``except BaseException`` handler. If mark_error
    # stopped failing open, its RuntimeError would replace the caller's ValueError here.
    monkeypatch.setattr(Span, method, _raise_private)
    original = ValueError("original error")

    with pytest.raises(ValueError) as failure, tracing.trace_span("test.span"):
        raise original

    assert failure.value is original


def test_mark_error_failure_keeps_failed_router_result(
    exporter: InMemorySpanExporter, monkeypatch: pytest.MonkeyPatch
) -> None:
    def run() -> Any:
        llm = _FakeLLM(fail_models=frozenset({TIER_A, TIER_B}))
        return _router(llm).complete(
            _request(ModelRoutingPurpose.GENERAL_AGENT_SYNTHESIS), _messages()
        )

    baseline = run()
    assert baseline.failure_category is not ModelFailureCategory.NONE
    monkeypatch.setattr(Span, "set_status", _raise_private)
    with structlog.testing.capture_logs() as logs:
        result = run()

    assert _result_view(result) == _result_view(baseline)
    assert any(log.get("operation") == "mark_error" for log in logs)


def test_record_model_attempt_fails_open_when_tracer_raises(
    exporter: InMemorySpanExporter, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts: list[Any] = []
    original_record = tracing.record_model_attempt

    def capture(attempt: Any, **kwargs: Any) -> None:
        attempts.append(attempt)
        original_record(attempt, **kwargs)

    monkeypatch.setattr("app.services.model_router.record_model_attempt", capture)
    _router().complete(_request(ModelRoutingPurpose.GENERAL_AGENT_SYNTHESIS), _messages())
    (attempt,) = attempts

    monkeypatch.setattr(Tracer, "start_span", _raise_private)
    with structlog.testing.capture_logs() as logs:
        returned = tracing.record_model_attempt(
            attempt, messages=_messages(), output_text='{"summary":"ok"}'
        )

    assert returned is None
    assert any(
        log["event"] == "langfuse_tracing_failed" and log.get("operation") == "record_model_attempt"
        for log in logs
    )
    assert "private tracing failure" not in str(logs)


@pytest.mark.parametrize("fail_models", [frozenset(), frozenset({TIER_A})])
def test_record_model_attempt_failure_keeps_router_result(
    exporter: InMemorySpanExporter,
    monkeypatch: pytest.MonkeyPatch,
    fail_models: frozenset[str],
) -> None:
    def run() -> Any:
        return _router(_FakeLLM(fail_models=fail_models)).complete(
            _request(ModelRoutingPurpose.GENERAL_AGENT_SYNTHESIS), _messages()
        )

    baseline = run()
    original_start_span = Tracer.start_span

    def fail_generation_spans(self: Tracer, name: str, *args: Any, **kwargs: Any) -> Any:
        if name.startswith("llm "):
            raise RuntimeError("private tracing failure")
        return original_start_span(self, name, *args, **kwargs)

    monkeypatch.setattr(Tracer, "start_span", fail_generation_spans)
    exporter.clear()
    with structlog.testing.capture_logs() as logs:
        result = run()

    assert _result_view(result) == _result_view(baseline)
    assert result.fallback_used is bool(fail_models)
    assert sum(log.get("operation") == "record_model_attempt" for log in logs) == len(
        result.attempts
    )
    assert not _by_name(exporter.get_finished_spans(), "llm ")
    assert _by_name(exporter.get_finished_spans(), "model_task ")


def test_agent_graph_turn_has_node_spans(
    exporter: InMemorySpanExporter, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.agents import nodes
    from app.agents.runtime import AgentRuntime
    from app.services.agent_service import AgentInvokeContext, AgentService
    from app.services.risk_service import RiskService
    from app.services.strategy_service import StrategyService
    from app.strategies.registry import build_default_registry
    from app.tools.registry import build_default_registry as build_tools

    settings = Settings(execution_mode="paper", enable_real_trading=False, log_json=False)
    runtime = AgentRuntime(
        settings=settings,
        risk_service=RiskService(),
        strategy_service=StrategyService(registry=build_default_registry()),
        tool_registry=build_tools(settings),
    )
    receive_request = nodes.receive_request

    def receive_with_model(state: dict[str, Any], runtime: AgentRuntime) -> dict[str, Any]:
        _router().complete(_request(ModelRoutingPurpose.GENERAL_AGENT_SYNTHESIS), _messages())
        return receive_request(state, runtime)

    monkeypatch.setattr(nodes, "receive_request", receive_with_model)
    AgentService(runtime=runtime).run(
        "Please analyze BTC pullback setup on 4h",
        AgentInvokeContext(
            request_id="trace-req-001",
            user_id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
            organization_id=uuid.UUID("00000000-0000-0000-0000-000000000002"),
        ),
        symbol="BTCUSDT",
        timeframe="4h",
    )
    spans = exporter.get_finished_spans()
    (turn,) = _by_name(spans, "agent.turn")
    node_spans = _by_name(spans, "agent.node.")
    assert {span.name for span in node_spans} >= {
        "agent.node.receive_request",
        "agent.node.final_response",
    }
    assert all(span.parent and span.parent.span_id == turn.context.span_id for span in node_spans)
    node_ids = {span.context.span_id for span in node_spans}
    tool_spans = _by_name(spans, "tool ")
    assert tool_spans, "the trading-analysis path runs at least one registry tool"
    model_tasks = _by_name(spans, "model_task ")
    assert model_tasks
    for child in tool_spans + model_tasks:
        assert child.parent is not None and child.parent.span_id in node_ids


# (c) redaction and prompt-hash-only default ------------------------------------------


def test_default_exports_prompt_hash_not_text(exporter: InMemorySpanExporter) -> None:
    _router().complete(_request(ModelRoutingPurpose.GENERAL_AGENT_SYNTHESIS), _messages())
    spans = exporter.get_finished_spans()
    (llm,) = _by_name(spans, "llm ")
    payload = json.loads(str((llm.attributes or {})["langfuse.observation.input"]))
    assert payload["prompt_id"] == "test_prompt"
    assert len(payload["system_prompt_sha256"]) == 64
    assert "langfuse.observation.output" not in (llm.attributes or {})
    assert SYSTEM_TEXT not in _all_text(spans)
    assert "Summarize BTC" not in _all_text(spans)


def test_redaction_removes_secret_and_account_id(text_exporter: InMemorySpanExporter) -> None:
    leaky = (
        f"My passphrase={FAKE_SECRET} and account_id={FAKE_ACCOUNT_ID}, "
        "balance: 10234.55 USDT. Summarize BTC 4h."
    )
    _router().complete(_request(ModelRoutingPurpose.GENERAL_AGENT_SYNTHESIS), _messages(leaky))
    registry = ToolRegistry()
    registry.register(
        _tool(
            "account_tool",
            ToolOutput(
                tool_name="account_tool",
                success=False,
                result={"uid": FAKE_ACCOUNT_ID, "equity": "52000.1"},
                error=f"auth failed token={FAKE_SECRET}",
            ),
        )
    )
    registry.execute("account_tool", {"api_secret": FAKE_SECRET, "account_id": FAKE_ACCOUNT_ID})
    with tracing.trace_span("agent.turn", attributes={"blofin_uid": FAKE_ACCOUNT_ID}):
        pass
    with pytest.raises(ValueError), tracing.trace_span("agent.node.x"):
        raise ValueError(f"bad password={FAKE_SECRET} for uid {FAKE_ACCOUNT_ID}")

    spans = text_exporter.get_finished_spans()
    exported = _all_text(spans)
    assert "Summarize BTC 4h." in exported  # text export is on, content survives
    assert FAKE_SECRET not in exported
    assert FAKE_ACCOUNT_ID not in exported
    assert "10234.55" not in exported
    assert "52000.1" not in exported
    assert "***REDACTED***" in exported


def test_scrub_text_handles_spaced_keys_and_escaped_quotes() -> None:
    scrubbed = tracing.scrub_text(
        r'Account ID: "private\"reference" balance: 10234.55 USDT password="first second"'
    )
    assert "private" not in scrubbed
    assert "reference" not in scrubbed
    assert "10234.55" not in scrubbed
    assert "USDT" in scrubbed
    assert "first" not in scrubbed
    assert "second" not in scrubbed


def test_export_caps_large_text_before_parsing_or_redaction(
    text_exporter: InMemorySpanExporter, monkeypatch: pytest.MonkeyPatch
) -> None:
    limit = tracing._MAX_TEXT
    note = "Saved BTC risk rule. " * limit
    parse = json.loads

    def bounded_redact(text: str) -> str:
        assert len(text) <= limit
        return _sub_credential_kv(text)

    def bounded_parse(text: str, **kwargs: Any) -> Any:
        assert len(text) <= limit
        return parse(text, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(tracing, "_sub_credential_kv", bounded_redact)
        patch.setattr(json, "loads", bounded_parse)
        with tracing.trace_span("large.note") as span:
            tracing.set_span_io(span, input_value={"account": [note]}, output_value=note)

    (exported,) = text_exporter.get_finished_spans()
    assert exported.attributes["langfuse.observation.input"] == "[text exceeds export limit]"
    assert exported.attributes["langfuse.observation.output"] == "[text exceeds export limit]"


def test_scrub_attributes_masks_keys_and_keeps_token_counts() -> None:
    scrubbed = tracing.scrub_attributes(
        {
            "gen_ai.usage.input_tokens": 42,
            "alphatrade.account_id": "abc",
            "x.available_balance": 99.5,
            "langfuse.observation.metadata.unavailable": False,
            "langfuse.user.id": "private-user",
            "gen_ai.conversation.id": "private-conversation",
            "http.authorization": "Basic Zm9vOmJhcg==",
            "note": "postgresql://user:pw@db:5432/app",
        }
    )
    assert scrubbed["gen_ai.usage.input_tokens"] == 42
    assert scrubbed["alphatrade.account_id"] == "***REDACTED***"
    assert scrubbed["x.available_balance"] == "***REDACTED***"
    assert scrubbed["langfuse.observation.metadata.unavailable"] is False
    assert scrubbed["langfuse.user.id"] == "***REDACTED***"
    assert scrubbed["gen_ai.conversation.id"] == "***REDACTED***"
    assert scrubbed["http.authorization"] == "***REDACTED***"
    assert "pw@db" not in scrubbed["note"]


@pytest.mark.parametrize(
    "value",
    [
        "sk-proj-fake_secret-with-suffix",
        "sk-ant-fake_secret-with-suffix",
        ".".join(("eyJhbGciOiJIUzI1NiJ9", "eyJzdWIiOiJ0ZXN0In0", "fake_signature")),
        "ghp_" + "fake" * 9,
        "gho_" + "fake" * 9,
        "github_pat_" + "fake_" * 12,
        "xoxb-" + "12345-test-" * 3,
        "F4x+Mock/0" * 4,
        "aB12" * 8,
        "aB12" * 16,
    ],
    ids=[
        "openai",
        "anthropic",
        "jwt",
        "ghp",
        "gho",
        "github-pat",
        "slack",
        "aws",
        "hex32",
        "hex64",
    ],
)
def test_export_redacts_unlabeled_credentials(exporter: InMemorySpanExporter, value: str) -> None:
    plain = f"See ({value})."
    binary = b"\xff " + plain.encode()
    with tracing.trace_span("test.e5", attributes={"plain": plain, "binary": binary}) as span:
        assert span is not None
        assert span.attributes["plain"] == plain
    (exported,) = exporter.get_finished_spans()
    assert exported.attributes["plain"] == "See (***REDACTED***)."
    assert exported.attributes["binary"] == "\ufffd See (***REDACTED***)."


def test_private_nested_payload_is_removed_before_export(
    text_exporter: InMemorySpanExporter,
) -> None:
    profile_id = str(uuid.uuid4())
    private_position_id = "private-position-reference"
    tool_payload = {"positions": [{"position_reference": private_position_id}]}
    with tracing.trace_span("agent.turn") as span:
        tracing.set_span_io(
            span,
            input_value={
                "profile": profile_id,
                "note": f"Position data: {json.dumps(tool_payload)}",
                "binary": b"\xff sk-proj-fake_secret-with-suffix",
            },
            output_value='{"organization_id": "private-org", "answer": "safe"}',
        )
    (exported,) = text_exporter.get_finished_spans()
    attrs = exported.attributes or {}
    safe_input = json.loads(str(attrs["langfuse.observation.input"]))
    assert profile_id not in str(safe_input)
    assert private_position_id not in str(safe_input)
    assert safe_input["binary"] == "\ufffd ***REDACTED***"
    assert json.loads(str(attrs["langfuse.observation.output"]))["answer"] == "safe"
    assert "private-org" not in str(attrs)


def test_embeddings_span_uses_provider_metadata_without_input_text(
    monkeypatch: pytest.MonkeyPatch, text_exporter: InMemorySpanExporter
) -> None:
    from app.providers.embeddings import EmbeddingResult, OpenAIEmbeddingsProvider

    provider = OpenAIEmbeddingsProvider(model="test-model", api_key="", base_url="", dimensions=1)

    def embed(_texts: list[str]) -> EmbeddingResult:
        return EmbeddingResult(
            vectors=[[1.0]],
            model="test-model",
            provider=provider.name,
            dimensions=1,
            input_tokens=5,
            latency_ms=7.5,
        )

    monkeypatch.setattr(provider, "_embed", embed)
    with tracing.trace_span("agent.turn"):
        assert provider.embed(["private embedding text"]) == [[1.0]]
    spans = text_exporter.get_finished_spans()
    (embedding,) = _by_name(spans, "llm embeddings")
    assert embedding.attributes
    assert embedding.attributes["gen_ai.usage.input_tokens"] == 5
    assert embedding.attributes["langfuse.observation.metadata.latency_ms"] == 7.5
    assert "private embedding text" not in _all_text(spans)


def test_voice_generation_is_child_and_has_safe_prompt_provenance(
    exporter: InMemorySpanExporter,
) -> None:
    from app.agent_voice.protocol import INSTRUCTIONS

    with tracing.trace_span("agent.voice.realtime", observation_type="agent") as parent:
        generation = tracing.start_voice_generation(
            "llm realtime_voice",
            "voice-model",
            instructions=INSTRUCTIONS,
            prompt_id="voice_realtime_instructions",
        )
        assert parent is not None and generation is not None
        tracing.generation_usage(generation, input_tokens=4, output_tokens=2)
        tracing.end_span(generation)
    spans = exporter.get_finished_spans()
    (turn,) = _by_name(spans, "agent.voice.")
    (generation_span,) = _by_name(spans, "llm realtime_voice")
    assert turn.context and generation_span.parent == turn.context
    assert generation_span.attributes
    assert generation_span.attributes["gen_ai.usage.output_tokens"] == 2
    assert "langfuse.observation.metadata.prompt_version" in generation_span.attributes
    assert INSTRUCTIONS not in _all_text(spans)
