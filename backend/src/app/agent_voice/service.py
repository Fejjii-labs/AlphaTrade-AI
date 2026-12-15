"""Responsive realtime protocol with canonical Agent delegation and server admission."""

from __future__ import annotations

import asyncio
import json
from collections import deque
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import ValidationError

from app.agent_voice.accounting import VoiceLedger
from app.agent_voice.config import VoiceUnavailableError
from app.agent_voice.contracts import (
    VoiceAudio,
    VoiceCommit,
    VoiceEnd,
    VoiceInterrupt,
    VoiceStart,
    VoiceToolInput,
    VoiceTruncate,
)
from app.agent_voice.grounding import read_grounding
from app.agent_voice.live_config import LiveLimits
from app.agent_voice.protocol import (
    INSTRUCTIONS,
    TOOL_NAME,
    auto_responses_off,
    checked_audio,
    create_response,
    session_update,
)
from app.agent_voice.retrieval import (
    VoiceEmbeddingsProvider,
    VoiceEmbeddingUsage,
    embedding_limitation,
)
from app.core.config import Settings
from app.interactive_agent.contracts import (
    AgentTurnRequest,
    AgentTurnResult,
    speech_limitations,
)
from app.interactive_agent.turn_runtime import run_interactive
from app.observability.tracing import (
    end_span,
    generation_usage,
    mark_error,
    start_voice_generation,
    traced_async,
    tracing_enabled,
)
from app.providers.base import ProviderHealth, ProviderStatus
from app.providers.factory import resolve_providers
from app.providers.llm import (
    LLMCompletionRequest,
    LLMCompletionResult,
    LLMProvider,
    MockLLMProvider,
    OpenAILLMProvider,
)
from app.services.turn_coordinator import TurnCoordinator

VOICE_SERVICE_TIER = "default"


def voice_llm(provider: LLMProvider, settings: Settings) -> LLMProvider:
    """The voice reasoning route, rebuilt fail-closed: no mock fallback, ever."""
    if isinstance(provider, MockLLMProvider):
        raise VoiceUnavailableError("voice_reasoning_mock_refused")
    if isinstance(provider, OpenAILLMProvider):
        # Outside staging the shared provider carries a mock fallback; voice must not.
        return OpenAILLMProvider(
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url,
            model=settings.agent_voice_reasoning_model,
            fail_closed=True,
            # Standard processing only: the receipt prices standard tier, so a Fast or
            # priority project default must never apply to a voice reasoning call.
            service_tier=VOICE_SERVICE_TIER,
        )
    raise VoiceUnavailableError("voice_reasoning_provider_unknown")


class VoiceReasoningProvider:
    """Preserves existing ModelRouter/capture and limits actual secondary attempts."""

    def __init__(self, provider: LLMProvider, ledger: VoiceLedger):
        if isinstance(provider, MockLLMProvider):
            raise VoiceUnavailableError("voice_reasoning_mock_refused")
        self.provider, self.ledger = provider, ledger
        self.name, self.kind = provider.name, provider.kind

    def status(self) -> Any:
        return ProviderStatus(
            name=self.name,
            kind=self.kind,
            health=ProviderHealth.DEGRADED,
            is_mock=False,
            using_fallback=False,
            detail="Bounded configured route; live availability has not been probed.",
        )

    def complete(self, request: LLMCompletionRequest) -> LLMCompletionResult:
        index = self.ledger.reasoning_attempt(request)
        result = self.provider.complete(request)
        price = self.ledger.limits.reasoning
        if (
            result.model != price.model
            or result.fallback_used
            or result.provider.strip().lower().startswith("mock")
            or result.input_tokens > price.maximum_input_tokens
            or result.output_tokens > self.ledger.settings.agent_max_output_tokens
        ):
            raise VoiceUnavailableError("voice_reasoning_response_outside_receipt")
        self.ledger.reasoning_done(index, result)
        return result


def shared_turn(ledger: VoiceLedger, key: str, body: dict[str, Any]) -> dict[str, Any]:
    """Independent SQL phases; never execute provider work on the ASGI loop."""
    request = AgentTurnRequest.model_validate(body)
    with ledger.sessions() as session:
        tenant = ledger.principal(session)
        facts = read_grounding(
            session, ledger.settings, tenant.organization_id, tenant.user_id, request.message
        )
        if isinstance(ledger.limits, LiveLimits):
            facts += (
                "\nThis request comes from observed GPT Live transcript fragments at a delegation "
                "boundary. No provider event proves utterance completeness. Preserve uncertainty "
                "and corrections; ask for clarification before inferring missing intent. "
                "Speech is not an explicit confirmation or execution authorization."
            )
    # Voice delegation uses its own model and effort. The text agent keeps
    # agent_reasoning_model / agent_reasoning_effort on the original settings.
    reasoning_settings = ledger.settings.model_copy(
        update={
            "agent_reasoning_model": ledger.settings.agent_voice_reasoning_model,
            "agent_reasoning_effort": ledger.settings.agent_voice_reasoning_effort,
        }
    )
    coordinator = TurnCoordinator(ledger.sessions)
    providers = resolve_providers(ledger.settings)
    provider = VoiceReasoningProvider(voice_llm(providers.llm, ledger.settings), ledger)
    limitation = embedding_limitation(ledger)
    embeddings = (
        VoiceEmbeddingsProvider(providers.embeddings, ledger, key) if limitation is None else None
    )
    result = coordinator.run(
        channel="interactive",
        key=UUID(key),
        body=body,
        organization_id=tenant.organization_id,
        user_id=tenant.user_id,
        conversation_id=request.conversation_id,
        strategy_id=request.strategy_id,
        work=lambda reservation: run_interactive(
            coordinator,
            reasoning_settings,
            reservation,
            request,
            llm_provider=provider,
            supplemental_facts=facts,
            external_retrieval=embeddings is not None,
            embeddings_provider=embeddings,
            embedding_usage=VoiceEmbeddingUsage(ledger, key) if embeddings else None,
            retrieval_unavailable_note=limitation or "Vector embedding unavailable.",
        ),
    )
    return AgentTurnResult.model_validate(result).model_dump(mode="json")


class RealtimeSession:
    def __init__(
        self,
        ledger: VoiceLedger,
        start: VoiceStart,
        upstream: Any,
        send: Callable[[dict[str, Any]], Awaitable[None]],
        *,
        turn: Callable[[VoiceLedger, str, dict[str, Any]], dict[str, Any]] = shared_turn,
    ):
        self.ledger, self.start, self.upstream, self.send, self.turn = (
            ledger,
            start,
            upstream,
            send,
            turn,
        )
        self.ready = False
        self.response_active = False
        self.response_spans: dict[str, Any] = {}
        self.response_grounded = False
        self.audio_item: str | None = None
        self.audio_bytes = 0
        self.context_bytes = len(json.dumps(session_update(ledger.limits)).encode())
        self.tool_task: asyncio.Task[None] | None = None
        self.accepts: dict[str, asyncio.Event] = {}
        self.response_finished = asyncio.Event()
        self.response_finished.set()
        self.queued_speech = False
        self.closed = False
        self.interruption = 0
        self.send_lock = asyncio.Lock()
        self.response_statuses: dict[str, str] = {}
        # Grounding flags of backend response.create events not yet seen as
        # response.created. Any other response.created is a server-VAD response.
        self.backend_responses: deque[bool] = deque()
        # Every admitted response, backend or provider-created, interrupted or not.
        self.responses_used = 0
        # Server VAD creates responses until at most one admission is left; that one is
        # kept for a running delegate's spoken reply.
        self.auto_responses = True

    async def start_session(self) -> None:
        await self._provider_send(session_update(self.ledger.limits))

    async def _provider_send(self, event: dict[str, Any]) -> None:
        async with self.send_lock:
            if self.closed:
                raise VoiceUnavailableError("voice_session_closed")
            await asyncio.wait_for(self.upstream.send(event), timeout=10)

    async def _respond(self, *, grounded: bool = False) -> None:
        if self.response_active:
            raise VoiceUnavailableError("overlapping_provider_response")
        # Reserve the whole model output as future context, including tool arguments.
        # Audio output tokenization is not inferred from PCM duration.
        self.context_bytes += self.ledger.limits.maximum_output_tokens
        self._context_limit()
        await asyncio.to_thread(self.ledger.response)
        self.responses_used += 1
        await self._limit_auto_responses()
        self.backend_responses.append(grounded)
        self.response_active = True
        self.response_finished.clear()
        await self._provider_send(create_response(self.ledger.limits, grounded=grounded))

    def _responses_left(self) -> int:
        return self.ledger.limits.maximum_responses - self.responses_used

    async def _limit_auto_responses(self) -> None:
        # Whatever the tool state: once a VAD turn could take the last admission, stop
        # the provider from creating responses. One already in flight is recorded and
        # covered by the reservation slack (RESPONSE_SLACK).
        if self.auto_responses and self._responses_left() <= 1:
            self.auto_responses = False
            await self._provider_send(auto_responses_off())

    def _tool_running(self) -> bool:
        return self.tool_task is not None and not self.tool_task.done()

    async def client(self, event: dict[str, Any]) -> bool:
        kind = event.get("type")
        if kind == "session.end":
            VoiceEnd.model_validate(event)
            return False
        if kind == "turn.accept":
            if set(event) != {"type", "request_key"}:
                raise VoiceUnavailableError("invalid_turn_receipt")
            accepted = self.accepts.get(str(event.get("request_key")))
            if accepted is None:
                raise VoiceUnavailableError("unexpected_turn_receipt")
            accepted.set()
            return True
        if not self.ready:
            raise VoiceUnavailableError("voice_session_not_ready")
        if kind == "audio.append":
            body = VoiceAudio.model_validate(event)
            audio = checked_audio(body.audio, 16384)
            await asyncio.to_thread(self.ledger.audio, len(audio))
            # Verified audio-token rate, not user supplied usage.
            self.context_bytes += (
                int(
                    Decimal(len(audio))
                    / Decimal(48000)
                    * self.ledger.limits.realtime.maximum_audio_input_tokens_per_second
                )
                + 1
            )
            self._context_limit()
            await self._provider_send({"type": "input_audio_buffer.append", "audio": body.audio})
        elif kind == "audio.commit":
            VoiceCommit.model_validate(event)
            await self._provider_send({"type": "input_audio_buffer.commit"})
            # A manual commit never creates a provider response; server VAD does.
            if self._tool_running():
                self.queued_speech = True
            elif not self.response_active:
                await self._respond()
        elif kind == "response.interrupt":
            interruption = VoiceInterrupt.model_validate(event)
            await self.interrupt(interruption.item_id, interruption.audio_end_ms)
        elif kind == "playback.truncate":
            truncation = VoiceTruncate.model_validate(event)
            await self.truncate(truncation.item_id, truncation.audio_end_ms)
        else:
            raise VoiceUnavailableError("unsupported_client_event")
        return True

    def _context_limit(self) -> None:
        if self.context_bytes > self.ledger.limits.realtime.maximum_input_tokens:
            raise VoiceUnavailableError("voice_realtime_context_cap")

    async def interrupt(self, item_id: str | None = None, audio_end_ms: int = 0) -> None:
        self.interruption += 1
        if self.response_active:
            await self._provider_send({"type": "response.cancel"})
        await self.truncate(item_id, audio_end_ms)
        await self.send({"type": "playback.clear"})

    async def truncate(self, item_id: str | None, audio_end_ms: int) -> None:
        if item_id is not None:
            if item_id != self.audio_item or audio_end_ms > self.audio_bytes // 48:
                raise VoiceUnavailableError("invalid_playback_position")
            await self._provider_send(
                {
                    "type": "conversation.item.truncate",
                    "item_id": item_id,
                    "content_index": 0,
                    "audio_end_ms": audio_end_ms,
                }
            )

    async def provider(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        if kind == "session.updated":
            effective = event.get("session", {})
            if effective.get("model") != self.ledger.limits.realtime.model:
                raise VoiceUnavailableError("provider_session_route_mismatch")
            if effective.get("max_output_tokens") != self.ledger.limits.maximum_output_tokens:
                raise VoiceUnavailableError("provider_output_limit_not_confirmed")
            audio = effective.get("audio", {})
            incoming, outgoing = audio.get("input", {}), audio.get("output", {})
            detection = incoming.get("turn_detection", {})
            if (
                detection.get("type") != "server_vad"
                or detection.get("create_response") is not self.auto_responses
                or detection.get("interrupt_response") is not True
                or effective.get("tool_choice") != "auto"
                or [tool.get("name") for tool in effective.get("tools", [])] != [TOOL_NAME]
                or incoming.get("transcription") is not None
                or incoming.get("format") != {"type": "audio/pcm", "rate": 24000}
                or outgoing.get("format") != {"type": "audio/pcm", "rate": 24000}
                or effective.get("truncation") != "disabled"
            ):
                raise VoiceUnavailableError("provider_audio_limits_not_confirmed")
            if self.ready:
                return  # Confirms auto_responses_off(); the session is already active.
            await asyncio.to_thread(self.ledger.activate)
            self.ready = True
            await self.send({"type": "session.ready", "session_id": str(self.ledger.id)})
        elif kind == "response.created":
            response_id = str(event["response"]["id"])
            if tracing_enabled() and response_id not in self.response_spans:
                self.response_spans[response_id] = start_voice_generation(
                    "llm realtime_voice",
                    self.ledger.limits.voice_model,
                    instructions=INSTRUCTIONS,
                    prompt_id="voice_realtime_instructions",
                )
            self.response_active = True
            self.response_finished.clear()
            if self.backend_responses:
                self.response_grounded = self.backend_responses.popleft()
                await asyncio.to_thread(self.ledger.response_started, response_id)
            else:
                # Server VAD created this response. Admit it against the same response
                # cap and context reservation; an over-cap one is recorded, then refused.
                self.response_grounded = False
                self.responses_used += 1
                self.context_bytes += self.ledger.limits.maximum_output_tokens
                await asyncio.to_thread(self.ledger.provider_response, response_id)
                self._context_limit()
                await self._limit_auto_responses()
        elif kind == "response.done":
            response = event["response"]
            receipt = await asyncio.to_thread(self.ledger.response_done, response)
            self.response_active = False
            status = str(response.get("status", "unknown"))
            response_id = str(response["id"])
            self.response_statuses[response_id] = status
            span = self.response_spans.pop(response_id, None)
            if span is not None:
                if receipt is not None:
                    incoming, outgoing, cost = receipt
                    generation_usage(
                        span,
                        input_tokens=incoming,
                        output_tokens=outgoing,
                        cost=cost,
                        resolved_model=self.ledger.limits.voice_model,
                    )
                if status != "completed":
                    mark_error(span, code="realtime_response_incomplete")
                end_span(span)
            self.response_finished.set()
            if status == "cancelled":
                await self.send({"type": "response.interrupted"})
            await self.send({"type": "response.done"})
        elif kind == "response.cancelled":
            await self.send({"type": "response.interrupted"})
        elif kind == "input_audio_buffer.speech_started":
            # interrupt_response: the provider cancels its own response (barge-in).
            # The browser flushes playback and reports the heard position to truncate.
            self.interruption += 1
            left = self._responses_left()
            if left < 1 or (left < 2 and not self._tool_running()):
                # A new turn may need a tool call and a spoken reply; a running delegate
                # needs the last admission for its reply. End before the provider can
                # create a response this session can no longer admit.
                raise VoiceUnavailableError("voice_response_cap_exhausted")
            await self.send({"type": "playback.clear"})
            await self.send({"type": "speech.started"})
        elif kind == "input_audio_buffer.speech_stopped":
            # Server VAD creates the response; it arrives as response.created.
            await self.send({"type": "speech.stopped"})
        elif kind == "response.function_call_arguments.done":
            if event.get("name") != TOOL_NAME or self.response_grounded:
                raise VoiceUnavailableError("unsupported_provider_tool")
            call_id = str(event["call_id"])
            if self._tool_running():
                # The user spoke again while a request runs. Never queue or run a
                # second Agent turn; tell the model so it can ask the user to wait.
                await self._busy(call_id)
                return
            try:
                body = VoiceToolInput.model_validate(json.loads(event.get("arguments", "")))
            except (ValueError, ValidationError) as exc:
                raise VoiceUnavailableError("invalid_provider_tool_arguments") from exc
            self.tool_task = asyncio.create_task(
                self._delegate(call_id, body, str(event.get("response_id", "")))
            )
        elif kind in {"response.output_audio.delta", "response.output_audio_transcript.delta"}:
            # Direct conversational answers are allowed; facts come from the delegate.
            if kind == "response.output_audio.delta":
                delta = str(event.get("delta", ""))
                decoded = checked_audio(delta, 65536, maximum_bytes=65536)
                item_id = str(event["item_id"])
                if self.audio_item != item_id:
                    self.audio_item, self.audio_bytes = item_id, 0
                self.audio_bytes += len(decoded)
                await self.send({"type": "audio.delta", "audio": delta, "item_id": item_id})
            else:
                text = str(event.get("delta", ""))
                await self.send({"type": "reply.delta", "text": text})
            self._context_limit()
        elif kind == "error":
            # Never export raw provider errors or treat an error as non-billable.
            raise VoiceUnavailableError("realtime_provider_error")

    async def _busy(self, call_id: str) -> None:
        output = json.dumps(
            {
                "status": "busy",
                "note": "The previous request is still running. Ask the user to wait; "
                "nothing was sent.",
            }
        )
        self.context_bytes += len(output.encode())
        self._context_limit()
        await self._provider_send(
            {
                "type": "conversation.item.create",
                "item": {"type": "function_call_output", "call_id": call_id, "output": output},
            }
        )

    @traced_async("tool voice_delegate", "tool")
    async def _delegate(self, call_id: str, request: VoiceToolInput, response_id: str) -> None:
        # SDK documents arguments.done on cancellation/incompletion too. Such a
        # partial utterance must never become an automatically saved Agent record.
        await asyncio.wait_for(self.response_finished.wait(), timeout=10)
        if self.response_statuses.get(response_id) != "completed":
            await self.send({"type": "input.interrupted"})
            return
        body = AgentTurnRequest(
            message=request.message,
            conversation_id=self.start.conversation_id,
            symbol=self.start.context.symbol,
            strategy_id=self.start.context.strategy_id,
        ).model_dump(mode="json")
        generation = self.interruption
        key, fresh = await asyncio.to_thread(self.ledger.tool, call_id, body)
        if not fresh:
            raise VoiceUnavailableError("voice_tool_already_pending_no_automatic_retry")
        accepted = asyncio.Event()
        self.accepts[key] = accepted
        await self.send({"type": "turn.pending", "request_key": key, "body": body})
        try:
            await asyncio.wait_for(accepted.wait(), timeout=10)
            result = await asyncio.to_thread(self.turn, self.ledger, key, body)
            # The original shared record survives disconnect/cancellation even when
            # this coroutine stopped waiting for the thread's final acknowledgement.
            await asyncio.to_thread(self.ledger.tool_done, call_id, result)
            await self.send({"type": "turn.result", "request_key": key, "result": result})
            serialized = json.dumps(
                {
                    "canonical_reply": result["reply"],
                    "limitations": speech_limitations(result.get("limitations", [])),
                }
            )
            self.context_bytes += len(request.message.encode()) + len(serialized.encode())
            self._context_limit()
            await asyncio.wait_for(self.response_finished.wait(), timeout=10)
            await self._provider_send(
                {
                    "type": "conversation.item.create",
                    "item": {
                        "type": "function_call_output",
                        "call_id": call_id,
                        "output": serialized,
                    },
                }
            )
            if self.queued_speech:
                self.queued_speech = False
                await self._respond()
            elif generation == self.interruption or not self.auto_responses:
                # With auto responses off, a barge-in created no reply; speak the result.
                await self._respond(grounded=True)
        except Exception:
            await self.send({"type": "turn.uncertain", "request_key": key})
            raise
        finally:
            self.accepts.pop(key, None)

    async def stop(self) -> None:
        self.closed = True
        for span in self.response_spans.values():
            mark_error(span, code="realtime_response_unfinished")
            end_span(span)
        self.response_spans.clear()
        if self.tool_task and not self.tool_task.done():
            self.tool_task.cancel()
            await asyncio.gather(self.tool_task, return_exceptions=True)
        await asyncio.to_thread(self.ledger.close)
