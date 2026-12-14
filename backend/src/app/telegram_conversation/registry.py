"""The intent registry: what the conversational brain may ask the bot to do.

Each intent is a name, a strict argument schema (pydantic, ``extra="forbid"``), a
handler and a one-line description. The description and a compact argument list
are rendered into the brain's prompt, so registering an intent is the only step
to make it available. The brain returns ``intent`` + ``args_json``; the router
validates ``args_json`` against the schema and calls the handler. A handler
builds typed objects and runs them through the same validators and executors as a
typed command; it never turns model text into a command.

Other branches (control gate, watchlist, alerts, strategy, market conditions)
register their intents the same way; see ``docs/telegram_conversation.md``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

if TYPE_CHECKING:
    from app.core.config import Settings
    from app.telegram_conversation.services import ConversationServices
    from app.telegram_conversation.state import Pending
    from app.telegram_conversation.trade_refs import TradeRef
    from app.telegram_trade_instructions.inbound import StageClock
    from app.telegram_trade_instructions.replay import ReplayClaim


@dataclass(frozen=True, slots=True)
class ConversationFeatures:
    """Which sibling features' intents the brain may call: one flag each, read from the
    same settings the feature's own exact-command hook uses. An intent is registered only
    when its flag is on (``intents.default_registry``)."""

    alerts: bool = False  # TELEGRAM_MARKET_ALERTS_ENABLED: create_alert
    watchlist: bool = False  # TELEGRAM_WATCHLIST_COMMANDS_ENABLED: watchlist_*
    status: bool = False  # TELEGRAM_STATUS_COMMANDS_ENABLED: status
    strategy: bool = False  # TELEGRAM_STRATEGY_CONTROL_ENABLED: strategy_control / _status
    market_conditions: bool = False  # TELEGRAM_MARKET_CONDITIONS_ENABLED: data conditions
    trade_control: bool = False  # TELEGRAM_TRADE_CONTROL_ENABLED: close_trade / move_stop

    @classmethod
    def from_settings(cls, settings: Settings) -> ConversationFeatures:
        return cls(
            alerts=settings.telegram_market_alerts_enabled,
            watchlist=settings.telegram_watchlist_commands_enabled,
            status=settings.telegram_status_commands_enabled,
            strategy=settings.telegram_strategy_control_enabled,
            market_conditions=settings.telegram_market_conditions_enabled,
            trade_control=settings.telegram_trade_control_enabled,
        )

    @classmethod
    def all_on(cls) -> ConversationFeatures:
        return cls(True, True, True, True, True, True)


@dataclass(slots=True)
class IntentContext:
    """What a handler may use. ``grounding`` is the owner's own words in play (the
    current message, plus the pending clarification's words when it continues one),
    with spoken coin names written as tickers: every coin, side and price a handler
    acts on must be found in it."""

    text: str
    grounding: str
    update_id: int
    message_id: str | None
    stages: StageClock
    services: ConversationServices
    pending: Pending | None = None
    prompt: Any = None  # PromptRecord of the system text sent (provenance)
    current: str = ""  # this message alone (spoken coin names written as tickers)
    # Plain-code reading of the CURRENT message (``wording``): why it is not an order
    # ("question", "musing", "negated") and whether it is a plain yes to the pending question.
    refusal: str | None = None
    approved: bool = False
    # Several intents came from one message: a plannable handler only checks the owner's
    # words and returns ``kind="plan"`` with ``run`` (nothing executes until every step has
    # been checked), see ``features.gate``.
    plan_only: bool = False
    # This update's replay-ledger claim (an instruction row uses its reserved id) and the
    # trades the handlers touched (server ids, appended by the pipeline; never model text).
    claim: ReplayClaim | None = None
    refs: list[TradeRef] = field(default_factory=list)


@dataclass(slots=True)
class IntentOutcome:
    """``done``: the handler ran and ``reply`` (when set and not ``sent``) goes out.
    ``ask``: ``reply`` is a question and ``pending`` keeps the partly built intent."""

    kind: str  # "done" | "ask"
    reply: str | None = None
    sent: bool = False
    pending_args: dict[str, Any] | None = None
    source_text: str | None = None
    offered: tuple[str, ...] = ()  # numbers the bot put in its question (code-written)
    confirm: bool = False  # the question is "Do you want me to place it?"
    multi: bool = False  # the question stopped a multi-step message
    # ``done`` that did not do what was asked (refused, failed, not understood): a multi-step
    # message stops at the first one.
    failed: bool = False
    # ``plan``: checked against the owner's words, not run yet. ``run`` runs it; ``summary``
    # says what it does in plain words.
    run: Callable[[], IntentOutcome] | None = None
    summary: str = ""
    # The trades this result is about (journal trades from trade control), server ids.
    refs: tuple[TradeRef, ...] = ()


Handler = Callable[[IntentContext, Any], IntentOutcome]


@dataclass(frozen=True, slots=True)
class IntentSpec:
    name: str
    description: str  # one line, fed to the prompt
    args_model: type[BaseModel]
    handler: Handler

    args_hint: str = "{}"  # the args_json shape in words, fed to the prompt
    # May be one step of a multi-step message (the handler supports ``IntentContext.plan_only``).
    plannable: bool = False

    def prompt_line(self) -> str:
        return f"- {self.name}: {self.description} args_json = {self.args_hint}"


@dataclass(slots=True)
class IntentRegistry:
    _intents: dict[str, IntentSpec] = field(default_factory=dict)

    def register(self, spec: IntentSpec) -> None:
        if spec.name in self._intents:
            raise ValueError(f"intent {spec.name!r} is already registered")
        self._intents[spec.name] = spec

    def get(self, name: str | None) -> IntentSpec | None:
        return None if name is None else self._intents.get(name)

    def names(self) -> tuple[str, ...]:
        return tuple(self._intents)

    def render(self) -> str:
        """The intent list the prompt carries (stable order: registration order)."""

        return "\n".join(spec.prompt_line() for spec in self._intents.values())
