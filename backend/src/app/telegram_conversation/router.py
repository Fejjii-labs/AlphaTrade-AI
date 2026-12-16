"""Every owner message: exact fast path first, then the brain.

1. The exact-command fast path (no model call) claims only unambiguous exact commands:
   an alert command, ``list``, ``cancel all`` / ``cancel alerts`` / ``cancel <coin>`` and a
   fully specified order such as ``long ETH now sl 1467``. Those run at once through the
   instruction pipeline. (Watchlist/status and strategy commands are routed by the
   controller to their own hooks before a message reaches this router.)
2. Anything else, and any fast-path parse error, goes to the brain with a compact
   snapshot, the last turns and the pending clarification. The brain's decision
   is a proposal: ``intents`` validates it against the owner's words and builds
   typed objects; nothing the model writes is ever run as text.

Several intents in one message ("close half and move the stop to break-even"): the brain
returns an ordered ``steps`` list. Every step is first CHECKED against the owner's words with
the same guards as a single intent (nothing runs while any step is unclear, refused by
``wording.order_refusal`` or missing a coin), then run in order. The run stops at the first
step the trade-control service refuses or fails; one reply says what was done and what was not.
There is no confirmation step: the message is the confirmation.

Every update is claimed in the durable replay ledger before anything else (a replay
gets no reply, no model call and no action). Both turns of the exchange are stored with
the typed trade ids they are about, from server code only (``trade_refs``). A pending
question that a message answers by acting is consumed atomically first, so two
messages can never both act on it.

Stage timings (fast path, snapshot, brain, handler, reply) are logged per message.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import structlog
from pydantic import ValidationError

from app.observability.tracing import mark_error, trace_span, traced
from app.telegram_activation.order_gate import OrderCheck
from app.telegram_conversation.aliases import canonicalize, coins_named
from app.telegram_conversation.brain import (
    ConversationBrain,
    ungrounded_numbers,
    user_payload,
)
from app.telegram_conversation.registry import IntentContext, IntentOutcome, IntentRegistry
from app.telegram_conversation.services import ConversationServices
from app.telegram_conversation.snapshot import Snapshot, SnapshotBuilder
from app.telegram_conversation.state import PENDING_TTL, ConversationStore, Pending
from app.telegram_conversation.trade_refs import TradeRef
from app.telegram_conversation.wording import ABANDON, is_affirmative, order_refusal
from app.telegram_trade_instructions.contracts import (
    CancelCommand,
    ListCommand,
    TradeInstruction,
)
from app.telegram_trade_instructions.inbound import StageClock, TradeInstructionInbound
from app.telegram_trade_instructions.parser import message_coins, message_sides, parse
from app.telegram_trade_instructions.replay import ReplayClaim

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


ONE_AT_A_TIME = (
    "I can chain closing, closing at a price and moving a stop in one message. "
    "Send anything else as its own message."
)
NOT_DONE_MULTI = "I haven't changed anything. If you want those, tell me as a request."
# Intents that open, change or cancel a trade: refused when the message is stale,
# forwarded, edited or older than the latest kill switch release (audit TG4-01/04).
ORDER_INTENTS = frozenset({"trade", "cancel", "close_trade", "close_trade_at_level", "move_stop"})

RESTATE = (
    "That question was already answered, or something changed meanwhile. "
    "Nothing was changed: tell me again what you want."
)


def _lower_first(text: str) -> str:
    return text[:1].lower() + text[1:]


def _without_private(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _without_private(v) for k, v in value.items() if not str(k).startswith("_")}
    if isinstance(value, list):
        return [_without_private(v) for v in value]
    return value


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
        order_check: OrderCheck | None = None,
    ) -> bool:
        stages = StageClock(received_monotonic)
        check = order_check or OrderCheck()
        now = self._clock()
        if sent_at_epoch is not None:
            lag = now.timestamp() - sent_at_epoch
            stages.stages["telegram_to_received"] = max(0, round(lag * 1000))
        claim = self._inbound.claim_update(update_id)
        if claim is None:
            logger.info("telegram_conversation_replayed", update_id=update_id)
            return True
        text = text.strip()[:MAX_OWNER_CHARS]
        state = self._store.load(now)

        route = "fast"
        reply: str | None = None
        refs: list[TradeRef] = []
        outcome = self._fast_path(text)
        stages.mark("fast_path")
        if check.refusal is not None and isinstance(outcome, TradeInstruction | CancelCommand):
            reply = self._refuse_order(check, update_id)
            state.pending = None
        elif outcome is not None:
            reply = self._services.run(
                outcome,
                update_id=update_id,
                message_id=message_id,
                text=text,
                stages=stages,
                prompt=None,
                claim=claim,
                refs=refs,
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
                claim=claim,
                refs=refs,
                check=check,
            )
        state.remember("owner", text, now, refs)
        if reply:
            state.remember("bot", reply, now, refs)
        self._store.save(state, now)
        stages.mark("done")
        logger.info("telegram_conversation_latency", route=route, **stages.stages)
        return True

    # ------------------------------------------------------------ fast path

    def _fast_path(self, text: str) -> Any:
        """Only unambiguous exact commands, each feature's own grammar and only when that
        feature is on: an alert command (the alert hook's own reader, flag-gated by its
        presence), then ``list``, ``cancel`` (incl. ``cancel alerts`` / ``cancel trades``)
        and a fully specified order. Watchlist/status and strategy commands never get here:
        the controller routes them to their own hooks first. A parse error is not an answer:
        the brain reads the message instead (it may be natural wording the grammar misread)."""

        alerts = self._inbound.alerts
        if alerts is not None:
            alert = alerts.read(text)
            if alert is not None:
                return alert
        outcome = parse(text, self._inbound.coins, price_of=self._inbound.price_hint)
        if isinstance(outcome, ListCommand | CancelCommand):
            return outcome
        if isinstance(outcome, TradeInstruction):
            # Trade instructions off (alerts only): of the trade grammar, just list / cancel.
            trades_on = self._inbound.settings.telegram_trade_instructions_enabled
            return outcome if trades_on else None
        return None

    # ------------------------------------------------------------ brain

    @traced("agent.telegram.turn", "agent")
    def _brain_turn(
        self,
        *,
        state: Any,
        text: str,
        update_id: int,
        message_id: str | None,
        stages: StageClock,
        now: datetime,
        claim: ReplayClaim,
        refs: list[TradeRef],
        check: OrderCheck,
    ) -> str | None:
        coins = self._inbound.coins
        pending: Pending | None = state.pending
        # A pending question counts only while it is the bot's last message; any other
        # turn (an answer, chit-chat, a fast-path command) has ended it.
        if pending is not None and not self._is_last_bot_turn(state, pending):
            pending = None
        if pending is not None and _asked_before(pending, check.released_at):
            # Asked before the kill switch was last released: never confirmed after it.
            logger.info("telegram_conversation_pending_dropped", reason="kill_switch_released")
            pending = None
        state.pending = None  # re-created below only when this turn asks again
        current = canonicalize(text, coins)
        grounding = self._grounding(text, pending)
        if self._brain is None:
            return self._say(_NO_BRAIN)
        mentioned = coins_named(canonicalize(text, coins), coins)
        if pending is not None:
            mentioned |= message_coins(pending.source_text, coins)
        snapshot = self._snapshots.build(mentioned)
        stages.mark("snapshot")
        # Whatever the model sees may shape the answer: tag the turn with the trades in the
        # snapshot and in the remembered turns it was given (conservative; never model text).
        refs.extend(snapshot.refs)
        refs.extend(ref for turn in state.turns for ref in turn.trade_ids or ())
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
            names = {step.intent for step in decision.steps or []} | {decision.intent}
            if check.refusal is not None and names & ORDER_INTENTS:
                return self._refuse_order(check, update_id)
            if pending is not None:
                # This message answers the question by acting: take it once, atomically.
                revision = self._store.consume_pending(state.revision)
                if revision is None:
                    logger.info("telegram_conversation_pending_already_taken")
                    return self._say(RESTATE)
                state.revision = revision
            steps = [(step.intent, step.args_json) for step in decision.steps or []]
            abandon = self._registry.get("abandon")
            if len(steps) > 1 and not (abandon is not None and ABANDON.search(current)):
                return self._multi_step(
                    state,
                    steps,
                    IntentContext(
                        text=text,
                        grounding=grounding,
                        update_id=update_id,
                        message_id=message_id,
                        stages=stages,
                        services=self._services,
                        pending=pending,
                        prompt=read.prompt,
                        current=current,
                        refusal=order_refusal(current),
                        approved=False,
                        plan_only=True,
                        claim=claim,
                        refs=refs,
                    ),
                    now=now,
                )
            if len(steps) == 1:  # one step is just a single intent
                decision = decision.model_copy(
                    update={"intent": steps[0][0], "args_json": steps[0][1]}
                )
            spec = self._registry.get(decision.intent)
            args_json = decision.args_json
            if abandon is not None and ABANDON.search(current):
                spec, args_json = abandon, None  # "forget it" only ever drops the question
            args = self._parse_args(spec, args_json)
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
                current=current,
                refusal=order_refusal(current),
                approved=pending is not None and is_affirmative(current),
                claim=claim,
                refs=refs,
            )
            try:
                with trace_span("telegram.intent", observation_type="tool") as span:
                    result = spec.handler(ctx, args)
                    if result.failed:
                        mark_error(span, code="telegram_intent_failed")
            except Exception:
                logger.error("telegram_conversation_handler_failed", exc_info=True)
                return self._say("Something went wrong on my side. Nothing was changed.")
            stages.mark("handler")
            refs.extend(result.refs)
            return self._after_handler(state, result, intent=spec.name, now=now)

        reply = (decision.reply or "").strip()
        if not reply:
            return self._say(UNCLEAR)
        reply = self._grounded(reply, snapshot, text=text, pending=pending, turns=state.turns)
        if decision.action == "ask":
            args_dict = self._args_dict(decision.args_json)
            spec = self._registry.get(decision.intent)
            # A question or a musing never opens a trade that a later bare number could finish.
            held_back = spec is not None and (
                (spec.name == "trade" and bool(order_refusal(current)))
                or (spec.name in ORDER_INTENTS and check.refusal is not None)
            )
            if spec is not None and args_dict is not None and not held_back:
                state.pending = Pending(
                    intent=spec.name,
                    args=args_dict,
                    source_text=grounding,
                    question=reply,
                    expires_at=now + PENDING_TTL,
                )
        return self._say(reply)

    def _multi_step(
        self,
        state: Any,
        steps: list[tuple[str, str | None]],
        ctx: IntentContext,
        *,
        now: datetime,
    ) -> str | None:
        """Two or more intents from one message: check all, then run in order, stop at the
        first that fails or is refused, and answer once."""

        specs: list[tuple[Any, Any]] = []
        for name, args_json in steps:
            spec = self._registry.get(name)
            args = self._parse_args(spec, args_json)
            if spec is None or args is None:
                logger.info("telegram_conversation_bad_decision", intent=name)
                return self._say(UNCLEAR)
            if not spec.plannable:
                return self._say(ONE_AT_A_TIME)
            specs.append((spec, args))
        if ctx.refusal in ("question", "musing"):
            # A question or a thought is not an order: nothing runs, nothing is stored.
            return self._say(NOT_DONE_MULTI)

        plans: list[IntentOutcome] = []
        for spec, args in specs:  # phase 1: check every step against the owner's words
            try:
                with trace_span("telegram.intent.validate", observation_type="tool") as span:
                    checked = spec.handler(ctx, args)
                    if checked.failed:
                        mark_error(span, code="telegram_intent_failed")
            except Exception:
                logger.error("telegram_conversation_handler_failed", exc_info=True)
                return self._say("Something went wrong on my side. Nothing was changed.")
            ctx.refs.extend(checked.refs)
            if checked.kind == "plan" and checked.run is not None:
                plans.append(checked)
                continue
            # A question, a refusal or a missing detail: nothing has run yet.
            if checked.kind == "ask":
                state.pending = None
                return self._after_handler(
                    state, replace(checked, multi=True), intent=spec.name, now=now
                )
            return self._after_handler(state, checked, intent=spec.name, now=now)

        state.pending = None
        ctx.stages.mark("handler")
        done: list[str] = []
        for index, plan in enumerate(plans):  # phase 2: run in order
            try:
                assert plan.run is not None
                with trace_span("telegram.intent", observation_type="tool") as span:
                    result = plan.run()
                    if result.failed:
                        mark_error(span, code="telegram_intent_failed")
            except Exception:
                logger.error("telegram_conversation_handler_failed", exc_info=True)
                result = IntentOutcome(
                    kind="done", reply="Something went wrong on my side.", failed=True
                )
            ctx.refs.extend(result.refs)
            if result.reply:
                done.append(result.reply)
            if result.failed or result.kind != "done":
                left = [_lower_first(p.summary) for p in plans[index + 1 :] if p.summary]
                if left:
                    done.append("I stopped there, so I haven't done: " + "; ".join(left) + ".")
                break
        return self._say("\n\n".join(done)) if done else None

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
                offered=result.offered,
                confirm=result.confirm,
                multi=result.multi,
            )
            return self._say(result.reply)
        state.pending = None
        if result.sent:
            return result.reply  # the pipeline already sent it
        return self._say(result.reply) if result.reply else None

    # ------------------------------------------------------------ helpers

    def _refuse_order(self, check: OrderCheck, update_id: int) -> str:
        assert check.refusal is not None
        logger.warning(
            "telegram_order_refused",
            reason=check.refusal.reason,
            update_id=update_id,
            age_seconds=check.refusal.age_seconds,
            route="conversation",
        )
        return self._say(check.refusal.text)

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
    def _is_last_bot_turn(state: Any, pending: Pending) -> bool:
        last = state.turns[-1] if state.turns else None
        return bool(last is not None and last.role == "bot" and last.text == pending.question[:400])

    @staticmethod
    def _args_dict(raw: str | None) -> dict[str, Any] | None:
        """The model's args as a dict, with every private (underscore) key removed: only
        code writes those (offered values), never the model."""

        if raw is None or not raw.strip():
            return {}
        try:
            value = json.loads(raw)
        except ValueError:
            return None
        return _without_private(value) if isinstance(value, dict) else None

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

        armed = len(snapshot.data.get("armed") or [])
        counts = f"{armed} {len(snapshot.data.get('open_trades') or [])}"
        sources = [json.dumps(snapshot.data, default=str), counts, text]
        if pending is not None:
            sources.append(pending.question)
        sources.extend(turn.text for turn in turns)
        if ungrounded_numbers(reply, *sources):
            logger.info("telegram_conversation_ungrounded_reply")
            return snapshot.summary()
        return reply


def _asked_before(pending: Pending, released_at: datetime | None) -> bool:
    return released_at is not None and pending.expires_at - PENDING_TTL < released_at
