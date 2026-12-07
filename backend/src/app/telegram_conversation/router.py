"""Every owner message: exact fast path first, then the brain.

1. ``parse`` (no model call) claims only unambiguous exact commands: ``list``,
   ``cancel all``, ``cancel <coin>`` and a fully specified order such as
   ``long ETH now sl 1467``. Those run at once through the instruction pipeline.
2. Anything else, and any fast-path parse error, goes to the brain with a compact
   snapshot, the last turns and the pending clarification. The brain's decision
   is a proposal: ``intents`` validates it against the owner's words and builds
   typed objects; nothing the model writes is ever run as text.

Stage timings (fast path, snapshot, brain, handler, reply) are logged per message.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import structlog
from pydantic import ValidationError

from app.telegram_conversation.aliases import canonicalize, coins_named
from app.telegram_conversation.brain import ConversationBrain, ungrounded_numbers, user_payload
from app.telegram_conversation.registry import IntentContext, IntentOutcome, IntentRegistry
from app.telegram_conversation.services import ConversationServices
from app.telegram_conversation.snapshot import Snapshot, SnapshotBuilder
from app.telegram_conversation.state import PENDING_TTL, ConversationStore, Pending
from app.telegram_trade_instructions.contracts import (
    CancelCommand,
    ListCommand,
    NotAnInstruction,
    TradeInstruction,
)
from app.telegram_trade_instructions.inbound import StageClock, TradeInstructionInbound
from app.telegram_trade_instructions.parser import message_coins, message_sides, parse

logger = structlog.get_logger(__name__)

MAX_OWNER_CHARS = 1000
UNCLEAR = (
    "I couldn't work that out just now. Say it again, or use a short command "
    "like 'long ETH now sl 1467'."
)
_NO_BRAIN = (
    "I can't think that through right now. Short commands still work: "
    "'long ETH now sl 1467', 'list', 'cancel ETH'."
)


class ConversationRouter:
    def __init__(
        self,
        *,
        inbound: TradeInstructionInbound,
        brain: ConversationBrain | None,
        registry: IntentRegistry,
        store: ConversationStore,
        snapshots: SnapshotBuilder,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._inbound = inbound
        self._brain = brain
        self._registry = registry
        self._store = store
        self._snapshots = snapshots
        self._clock = clock
        self._services = ConversationServices(inbound)

    # ------------------------------------------------------------ entry point

    def handle_message(
        self,
        *,
        update_id: int,
        message_id: str | None,
        text: str,
        received_monotonic: float | None = None,
        sent_at_epoch: int | None = None,
    ) -> bool:
        stages = StageClock(received_monotonic)
        now = self._clock()
        if sent_at_epoch is not None:
            lag = now.timestamp() - sent_at_epoch
            stages.stages["telegram_to_received"] = max(0, round(lag * 1000))
        if not self._store.claim(update_id):
            logger.info("telegram_conversation_replayed", update_id=update_id)
            return True
        text = text.strip()[:MAX_OWNER_CHARS]
        state = self._store.load(now)

        route = "fast"
        reply: str | None = None
        outcome = self._fast_path(text)
        stages.mark("fast_path")
        if outcome is not None:
            reply = self._services.run(
                outcome,
                update_id=update_id,
                message_id=message_id,
                text=text,
                stages=stages,
                prompt=None,
            )
            state.pending = None
        else:
            route = "brain"
            reply = self._brain_turn(
                state=state,
                text=text,
                update_id=update_id,
                message_id=message_id,
                stages=stages,
                now=now,
            )
        state.remember("owner", text, now)
        if reply:
            state.remember("bot", reply, now)
        self._store.save(state, now)
        stages.mark("done")
        logger.info("telegram_conversation_latency", route=route, **stages.stages)
        return True

    # ------------------------------------------------------------ fast path

    def _fast_path(self, text: str) -> ListCommand | CancelCommand | TradeInstruction | None:
        """Only unambiguous exact commands. A parse error is not an answer: the brain
        reads the message instead (it may be natural wording the grammar misread)."""

        outcome = parse(text, self._inbound.coins, price_of=self._inbound.price_hint)
        if isinstance(outcome, NotAnInstruction):
            return None
        if isinstance(outcome, ListCommand | CancelCommand | TradeInstruction):
            return outcome
        return None

    # ------------------------------------------------------------ brain

    def _brain_turn(
        self,
        *,
        state: Any,
        text: str,
        update_id: int,
        message_id: str | None,
        stages: StageClock,
        now: datetime,
    ) -> str | None:
        coins = self._inbound.coins
        pending: Pending | None = state.pending
        grounding = self._grounding(text, pending)
        if self._brain is None:
            return self._say(_NO_BRAIN)
        mentioned = coins_named(canonicalize(text, coins), coins)
        if pending is not None:
            mentioned |= message_coins(pending.source_text, coins)
        snapshot = self._snapshots.build(mentioned)
        stages.mark("snapshot")
        payload = user_payload(
            message=text,
            turns=state.turns,
            pending=pending,
            snapshot=snapshot.data,
            coins=coins,
        )
        read = self._brain.decide(payload)
        stages.mark("brain")
        decision = read.decision
        if decision is None:
            return self._say(_NO_BRAIN)

        if decision.action == "execute":
            spec = self._registry.get(decision.intent)
            args = self._parse_args(spec, decision.args_json)
            if spec is None or args is None:
                logger.info("telegram_conversation_bad_decision", intent=decision.intent)
                return self._say(UNCLEAR)
            ctx = IntentContext(
                text=text,
                grounding=grounding,
                update_id=update_id,
                message_id=message_id,
                stages=stages,
                services=self._services,
                pending=pending,
                prompt=read.prompt,
            )
            try:
                result = spec.handler(ctx, args)
            except Exception:
                logger.error("telegram_conversation_handler_failed", exc_info=True)
                return self._say("Something went wrong on my side. Nothing was changed.")
            stages.mark("handler")
            return self._after_handler(state, result, intent=spec.name, now=now)

        reply = (decision.reply or "").strip()
        if not reply:
            return self._say(UNCLEAR)
        reply = self._grounded(reply, snapshot, text=text, pending=pending, turns=state.turns)
        if decision.action == "ask":
            args_dict = self._args_dict(decision.args_json)
            spec = self._registry.get(decision.intent)
            if spec is not None and args_dict is not None:
                state.pending = Pending(
                    intent=spec.name,
                    args=args_dict,
                    source_text=grounding,
                    question=reply,
                    expires_at=now + PENDING_TTL,
                )
        return self._say(reply)

    def _after_handler(
        self, state: Any, result: IntentOutcome, *, intent: str, now: datetime
    ) -> str | None:
        if result.kind == "ask":
            assert result.reply is not None
            state.pending = Pending(
                intent=intent,
                args=result.pending_args or {},
                source_text=result.source_text or "",
                question=result.reply,
                expires_at=now + PENDING_TTL,
            )
            return self._say(result.reply)
        state.pending = None
        if result.sent:
            return result.reply  # the pipeline already sent it
        return self._say(result.reply) if result.reply else None

    # ------------------------------------------------------------ helpers

    def _say(self, text: str) -> str:
        self._inbound.send_text(text)
        return text

    def _grounding(self, text: str, pending: Pending | None) -> str:
        """The owner's words in play: this message, plus the pending question's words when
        this message continues it (a new side or coin starts something new)."""

        coins = self._inbound.coins
        current = canonicalize(text, coins)
        if pending is None:
            return current
        previous = pending.source_text
        sides_now, sides_before = message_sides(current), message_sides(previous)
        coins_now, coins_before = message_coins(current, coins), message_coins(previous, coins)
        new_request = bool(
            (sides_now and sides_before and sides_now != sides_before)
            or (coins_now and coins_before and coins_now != coins_before)
        )
        return current if new_request else f"{previous} {current}".strip()

    @staticmethod
    def _args_dict(raw: str | None) -> dict[str, Any] | None:
        if raw is None or not raw.strip():
            return {}
        try:
            value = json.loads(raw)
        except ValueError:
            return None
        return value if isinstance(value, dict) else None

    def _parse_args(self, spec: Any, raw: str | None) -> Any:
        if spec is None:
            return None
        data = self._args_dict(raw)
        if data is None:
            return None
        try:
            return spec.args_model.model_validate(data)
        except ValidationError:
            return None

    @staticmethod
    def _grounded(
        reply: str, snapshot: Snapshot, *, text: str, pending: Pending | None, turns: Any
    ) -> str:
        """A reply may only quote numbers the owner or the snapshot gave; otherwise the
        plain facts are sent instead."""

        sources = [json.dumps(snapshot.data, default=str), text]
        if pending is not None:
            sources.append(pending.question)
        sources.extend(turn.text for turn in turns)
        if ungrounded_numbers(reply, *sources):
            logger.info("telegram_conversation_ungrounded_reply")
            return snapshot.summary()
        return reply
