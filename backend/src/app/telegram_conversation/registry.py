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
    from app.telegram_conversation.services import ConversationServices
    from app.telegram_conversation.state import Pending
    from app.telegram_trade_instructions.inbound import StageClock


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


Handler = Callable[[IntentContext, Any], IntentOutcome]


@dataclass(frozen=True, slots=True)
class IntentSpec:
    name: str
    description: str  # one line, fed to the prompt
    args_model: type[BaseModel]
    handler: Handler

    args_hint: str = "{}"  # the args_json shape in words, fed to the prompt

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
