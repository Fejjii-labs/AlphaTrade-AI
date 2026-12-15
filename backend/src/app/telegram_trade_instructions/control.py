"""Owner control commands in the bound Telegram chat: watchlist changes and status.

Two features, each behind its own flag (both off by default):

- ``TELEGRAM_WATCHLIST_COMMANDS_ENABLED``: change the watcher's coins in plain
  English, applied at once (the owner chose no confirmation step), with an Undo
  button (``control_watchlist``).
- ``TELEGRAM_STATUS_COMMANDS_ENABLED``: read-only replies about open positions,
  today's P&L, the daily budget, the kill switch and the watched coins
  (``control_status``). ``TELEGRAM_STATUS_LLM_FALLBACK_ENABLED`` lets the tier B
  model pick one of these replies for wordings the exact grammar does not read.

Every operation is a typed function (``CONTROL_TOOLS``: name, argument model,
description, handler), so an LLM brain can call the same operations as tools.
The exact grammar (``control_grammar``) maps command forms onto them. Messages that
are none of these go on to the trade grammar and then to the agent chat.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, Protocol
from uuid import UUID

import structlog
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.errors import ConflictError
from app.core.prompt_registry import PromptRecord, load_prompt_record
from app.telegram_trade_instructions import control_status as status_view
from app.telegram_trade_instructions.control_grammar import (
    BadCommand,
    ControlIntent,
    StatusKind,
    StatusQuery,
    coin_token,
    parse_control,
)
from app.telegram_trade_instructions.control_watchlist import (
    UNDO_PREFIX,
    CoinChecker,
    UndoOutcome,
    WatchlistControlStore,
    WatchlistRefusal,
    config_slots,
    parse_undo_callback,
    plan_change,
    undo_keyboard,
    watched,
)
from app.workers.watcher_watchlist import WatchlistValidationError

logger = structlog.get_logger(__name__)

PROMPT_NAME = "telegram_control_intent"
_NOT_CHANGED = "Watchlist not changed: "
_NOT_READ = "I didn't catch that. Try: what's open? · P&L today? · status · watchlist"


# --------------------------------------------------------------------------- #
# Tools: typed operations (shared with an LLM brain)
# --------------------------------------------------------------------------- #

_Coins = list[str]


class WatchlistReplaceArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    coins_out: _Coins = Field(min_length=1, max_length=5, description="Coins to stop watching.")
    coins_in: _Coins = Field(min_length=1, max_length=5, description="Coins to watch instead.")


class WatchlistAddArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    coins: _Coins = Field(min_length=1, max_length=5, description="Coins to start watching.")


class WatchlistRemoveArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    coins: _Coins = Field(min_length=1, max_length=5, description="Coins to stop watching.")


class StatusArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: StatusKind = Field(
        description="open: open positions; pnl: today's P&L, budget and kill switch; "
        "status: everything; watching: the watched coins."
    )


@dataclass(frozen=True, slots=True)
class ControlReply:
    text: str
    keyboard: dict[str, object] | None = None


@dataclass(frozen=True, slots=True)
class ControlTool:
    name: str
    description: str
    args: type[BaseModel]
    run: Callable[[TelegramControlCommands, BaseModel], ControlReply]
    mutates: bool = False


CONTROL_TOOLS: tuple[ControlTool, ...] = (
    ControlTool(
        "watchlist_replace",
        "Watch other coins instead of some watched ones, at once (Undo button in the reply).",
        WatchlistReplaceArgs,
        lambda c, a: c.watchlist_replace(a.coins_out, a.coins_in),  # type: ignore[attr-defined]
        mutates=True,
    ),
    ControlTool(
        "watchlist_add",
        "Start watching coins, when a watchlist slot is free.",
        WatchlistAddArgs,
        lambda c, a: c.watchlist_add(a.coins),  # type: ignore[attr-defined]
        mutates=True,
    ),
    ControlTool(
        "watchlist_remove",
        "Stop watching coins (open trades on them keep being managed).",
        WatchlistRemoveArgs,
        lambda c, a: c.watchlist_remove(a.coins),  # type: ignore[attr-defined]
        mutates=True,
    ),
    ControlTool(
        "status",
        "Read-only status: open positions, today's P&L and budget, or the watched coins.",
        StatusArgs,
        lambda c, a: c.status(a.kind),  # type: ignore[attr-defined]
    ),
)


# --------------------------------------------------------------------------- #
# LLM fallback for status wordings (read-only)
# --------------------------------------------------------------------------- #


class LlmControlIntent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intent: Literal["open", "pnl", "status", "watching", "other"]


Completer = Callable[[str, PromptRecord, str], str | None]

# Words that make a message worth asking the model about; anything else goes to chat.
_STATUS_WORDS = re.compile(
    r"(?<!\w)(?:open|positions?|trades?|p&l|pnl|p/l|profit|loss|losing|winning|budget|"
    r"kill ?switch|status|watching|watchlist|doing today|made today|up today|down today)(?!\w)",
    re.IGNORECASE,
)
# A message that gives, closes or moves a trade (or names a side or a stop/target) is never a
# status question, whatever else it says: it goes to the trade path or to chat.
_TRADE_WORDS = re.compile(
    r"(?<!\w)(?:long|short|buy|sell|close|closing|exit|enter|flip|reduce|cancel|move|moving|"
    r"trail|trailing|raise|lower|tighten|breakeven|stop[- ]?loss|take[- ]?profit|"
    r"sl|tp\d?|market order|limit order)(?!\w)",
    re.IGNORECASE,
)


def status_shaped(text: str) -> bool:
    return (
        0 < len(text) <= 160
        and _STATUS_WORDS.search(text) is not None
        and _TRADE_WORDS.search(text) is None
    )


class StatusIntentReader:
    def __init__(self, *, complete: Completer) -> None:
        self._complete = complete
        self.last_prompt: PromptRecord | None = None

    def read(self, text: str) -> StatusQuery | None:
        prompt = load_prompt_record(PROMPT_NAME)
        self.last_prompt = prompt
        correlation = f"telegram-control:{uuid.uuid4().hex[:16]}"
        try:
            raw = self._complete(text, prompt, correlation)
        except Exception as exc:
            logger.warning("telegram_control_llm_failed", error_type=type(exc).__name__)
            return None
        if not raw:
            return None
        try:
            answer = LlmControlIntent.model_validate_json(raw)
        except ValidationError:
            return None
        return None if answer.intent == "other" else StatusQuery(answer.intent)


# --------------------------------------------------------------------------- #
# Handler
# --------------------------------------------------------------------------- #


class Replier(Protocol):
    def send(self, *, text: str, keyboard: dict[str, object] | None = None) -> bool: ...

    def answer_callback(self, *, callback_query_id: str, text: str) -> None: ...

    def edit(self, *, message_id: str, text: str) -> None: ...


class TelegramControlCommands:
    """Claims exact control commands (and, with the LLM fallback, status questions)."""

    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: sessionmaker[Session] | Callable[[], Session],
        replier: Replier,
        organization_id: UUID,
        user_id: UUID,
        checker: CoinChecker,
        llm: StatusIntentReader | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._settings = settings
        self._sessions = session_factory
        self._replier = replier
        self._organization_id = organization_id
        self._user_id = user_id
        self._checker = checker
        self._llm = llm
        self._clock = clock

    @property
    def watchlist_enabled(self) -> bool:
        return self._settings.telegram_watchlist_commands_enabled

    @property
    def status_enabled(self) -> bool:
        return self._settings.telegram_status_commands_enabled

    # Routing ---------------------------------------------------------------- #

    def claims_message(self, text: str) -> bool:
        """Is this message ours? Decided without the model: it runs before the controller's
        sender, rate-limit and replay checks. A status wording only the model can read is
        claimed when it looks like one (``status_shaped``); the model runs in
        ``handle_message``, after those checks."""

        return self._grammar_intent(text) is not None or self._llm_candidate(text)

    def is_instruction_callback(self, data: str | None) -> bool:
        return self.watchlist_enabled and bool(data) and str(data).startswith(UNDO_PREFIX)

    def _grammar_intent(self, text: str) -> ControlIntent | None:
        if not (self.watchlist_enabled or self.status_enabled):
            return None
        intent = parse_control(text, self._known_coin)
        if isinstance(intent, StatusQuery):
            allowed = self.status_enabled or (intent.kind == "watching" and self.watchlist_enabled)
            return intent if allowed else None
        if intent is not None:
            return intent if self.watchlist_enabled else None
        return None

    def _llm_candidate(self, text: str) -> bool:
        # With the conversation brain on, a question this reader might not place ("what was my
        # last trade?", "how does the kill switch work?") goes to the brain, which also has the
        # status intent; only the exact grammar commands stay here.
        return (
            self._llm is not None
            and self.status_enabled
            and self._settings.telegram_status_llm_fallback_enabled
            and not self._settings.telegram_conversation_enabled
            and status_shaped(text)
        )

    def _known_coin(self, coin: str) -> bool:
        """A coin-shaped word counts when a venue catalog lists it or it is watched now."""

        if self._checker.is_known(coin):
            return True
        try:
            with self._sessions() as session:
                return coin in watched(config_slots(self._store(session).load()))
        except Exception:
            logger.warning("telegram_control_watchlist_read_failed", exc_info=True)
            return False

    def handle_message(
        self,
        *,
        update_id: int,
        message_id: str | None,
        text: str,
        sent_at_epoch: int | None = None,
        received_monotonic: float | None = None,
    ) -> bool:
        intent = self._grammar_intent(text)
        if intent is None:
            if not self._llm_candidate(text) or self._llm is None:
                return False
            intent = self._llm.read(text)  # the controller's checks have passed by now
            if intent is None:
                self._replier.send(text=_NOT_READ)
                return True
        reply = self.run(intent)
        self._replier.send(text=reply.text, keyboard=reply.keyboard)
        logger.info("telegram_control_command", kind=type(intent).__name__)
        return True

    def run(self, intent: ControlIntent) -> ControlReply:
        if isinstance(intent, BadCommand):
            return ControlReply(_NOT_CHANGED + intent.reason)
        if isinstance(intent, StatusQuery):
            return self.status(intent.kind)
        if intent.coins_out and intent.coins_in:
            return self.watchlist_replace(intent.coins_out, intent.coins_in)
        if intent.coins_in:
            return self.watchlist_add(intent.coins_in)
        return self.watchlist_remove(intent.coins_out)

    def call_tool(self, name: str, arguments: dict[str, object]) -> ControlReply:
        """Run one tool by name with JSON arguments (for an LLM brain)."""

        tool = next((t for t in CONTROL_TOOLS if t.name == name), None)
        if tool is None:
            return ControlReply("I can't do that from Telegram.")
        try:
            args = tool.args.model_validate(arguments)
        except ValidationError:
            return ControlReply("I couldn't read which coins you meant.")
        return tool.run(self, args)

    # Watchlist -------------------------------------------------------------- #

    def watchlist_replace(self, coins_out: Sequence[str], coins_in: Sequence[str]) -> ControlReply:
        return self._change(coins_out, coins_in)

    def watchlist_add(self, coins: Sequence[str]) -> ControlReply:
        return self._change((), coins)

    def watchlist_remove(self, coins: Sequence[str]) -> ControlReply:
        return self._change(coins, ())

    def _change(self, raw_out: Sequence[str], raw_in: Sequence[str]) -> ControlReply:
        if not self.watchlist_enabled:
            return ControlReply("Changing the watchlist from Telegram isn't switched on.")
        if self._settings.real_trading_enabled or self._settings.enable_real_trading:
            return ControlReply(_NOT_CHANGED + "watchlist changes stay paper-only.")
        coins_out, coins_in = _canonical(raw_out), _canonical(raw_in)
        if coins_out is None or coins_in is None:
            return ControlReply(_NOT_CHANGED + "I couldn't read the coin names.")
        checked = _repeats(coins_out, coins_in)
        if checked is not None:
            return ControlReply(_NOT_CHANGED + checked)
        with self._sessions() as session:
            store = self._store(session)
            current = store.load()
        plan = plan_change(
            config_slots(current),
            coins_out=coins_out,
            coins_in=coins_in,
            max_watched=self._settings.watcher_watchlist_max_symbols,
        )
        if isinstance(plan, WatchlistRefusal):
            return ControlReply(_NOT_CHANGED + plan.reason)
        for coin in coins_in:
            verdict = self._checker.check(coin)
            if not verdict.ok:
                return ControlReply(_NOT_CHANGED + (verdict.reason or f"{coin} is unavailable."))
        with self._sessions() as session:
            store = self._store(session)
            try:
                applied = store.apply(plan, expected_revision=current.revision)
            except ConflictError:
                session.rollback()
                return ControlReply(
                    _NOT_CHANGED + "the watchlist changed at the same moment. Send it again."
                )
            except WatchlistValidationError as exc:
                session.rollback()
                return ControlReply(_NOT_CHANGED + str(exc))
            venues = self._open_venues(session, coins_out)
        keyboard = undo_keyboard(self._settings, self._organization_id, applied.change_id)
        return ControlReply(
            format_changed(
                watched(plan.before), watched(applied.after), coins_out, tuple(venues), venues
            ),
            keyboard,
        )

    def handle_callback(self, *, message_id: str | None, callback_query_id: str, data: str) -> None:
        change_id = parse_undo_callback(self._settings, self._organization_id, data)
        if change_id is None or not self.watchlist_enabled:
            self._replier.answer_callback(callback_query_id=callback_query_id, text="Not found.")
            return
        refusal = self._undo_refusal(change_id)
        if refusal is not None:
            self._replier.answer_callback(callback_query_id=callback_query_id, text="Can't undo.")
            self._replier.send(text=f"Can't undo: {refusal}")
            return
        with self._sessions() as session:
            store = self._store(session)
            outcome = store.undo(change_id)
            now = watched(config_slots(store.load()))
        if outcome.state == "undone":
            self._replier.answer_callback(callback_query_id=callback_query_id, text="Undone.")
            text = f"↩️ Undone. Watching: {', '.join(watched(outcome.after)) or 'nothing'}"
            if message_id:
                self._replier.edit(message_id=message_id, text=text)
            else:
                self._replier.send(text=text)
            return
        if outcome.state == "changed_since":
            self._replier.answer_callback(
                callback_query_id=callback_query_id, text="Can't undo: it changed since."
            )
            self._replier.send(
                text="Can't undo: the watchlist changed after that message. "
                f"Watching now: {', '.join(now) or 'nothing'}"
            )
            return
        self._replier.answer_callback(callback_query_id=callback_query_id, text="Not found.")

    def _undo_refusal(self, change_id: UUID) -> str | None:
        """Why an Undo may not run, by the rules of a forward change: paper only, and every
        coin it would watch again must still pass the venue check."""

        if self._settings.real_trading_enabled or self._settings.enable_real_trading:
            return "watchlist changes stay paper-only."
        with self._sessions() as session:
            readds = self._store(session).undo_readds(change_id)
        if isinstance(readds, UndoOutcome):
            return None  # not found / changed since: `undo` answers those itself
        for coin in readds:
            verdict = self._checker.check(coin)
            if not verdict.ok:
                return verdict.reason or f"{coin} is unavailable."
        return None

    def _store(self, session: Session) -> WatchlistControlStore:
        return WatchlistControlStore(
            session,
            organization_id=self._organization_id,
            user_id=self._user_id,
            clock=self._clock,
        )

    def _open_venues(self, session: Session, coins: Sequence[str]) -> dict[str, str | None]:
        """Removed coins that still have an open trade, with the venue it runs on."""

        if not coins:
            return {}
        try:
            positions = status_view.read_open_positions(
                session,
                self._settings,
                organization_id=self._organization_id,
                user_id=self._user_id,
            )
            venue_by_trade = status_view.read_trade_venues(
                session, [item.trade_id for item in positions.items if item.kind == "bot"]
            )
        except Exception:
            logger.warning("telegram_control_open_positions_failed", exc_info=True)
            return {}
        found: dict[str, str | None] = {}
        for item in positions.items:
            coin = status_view._coin(item.symbol)
            if coin not in coins:
                continue
            venue = "BloFin" if item.kind == "manual" else venue_by_trade.get(item.trade_id)
            if found.get(coin) in (None, venue):
                found[coin] = venue
            else:
                found[coin] = None  # two open trades on different venues
        return {coin: found[coin] for coin in coins if coin in found}

    # Status ----------------------------------------------------------------- #

    def status(self, kind: StatusKind) -> ControlReply:
        if not self.status_enabled and not (kind == "watching" and self.watchlist_enabled):
            return ControlReply("Status replies from Telegram aren't switched on.")
        settings, organization_id = self._settings, self._organization_id
        with self._sessions() as session:
            coins = watched(config_slots(self._store(session).load()))
            if kind == "watching":
                sources = status_view.price_sources(session, settings, coins)
                return ControlReply(status_view.format_watching(coins, sources))
            positions = status_view.read_open_positions(
                session, settings, organization_id=organization_id, user_id=self._user_id
            )
            if kind == "open":
                return ControlReply(status_view.format_open(positions))
            day = status_view.read_day_pnl(
                session,
                settings,
                organization_id=organization_id,
                positions=positions,
                now=self._clock(),
            )
            if kind == "pnl":
                return ControlReply(status_view.format_pnl(day))
            sources = status_view.price_sources(session, settings, coins)
            return ControlReply(status_view.format_status(positions, day, coins, sources))


def _canonical(coins: Sequence[str]) -> tuple[str, ...] | None:
    found: list[str] = []
    for raw in coins:
        coin = coin_token(str(raw), str(raw).upper())
        if coin is None:
            return None
        found.append(coin)
    return tuple(found)


def _repeats(coins_out: Sequence[str], coins_in: Sequence[str]) -> str | None:
    for coins in (coins_out, coins_in):
        repeated = sorted({coin for coin in coins if list(coins).count(coin) > 1})
        if repeated:
            return f"{', '.join(repeated)} is named twice."
    both = sorted(set(coins_out) & set(coins_in))
    if both:
        return f"{', '.join(both)} is both added and removed."
    return None


def format_changed(
    before: Sequence[str],
    after: Sequence[str],
    removed: Sequence[str],
    still_open: Sequence[str],
    venues: Mapping[str, str | None] | None = None,
) -> str:
    """The reply to a change. ``venues`` names where each still-open trade runs ("BloFin",
    "paper"); a venue that is unknown gets wording that claims no venue."""

    lines = [
        "✅ Watchlist updated",
        f"Was: {', '.join(before) or 'nothing'}",
        f"Now: {', '.join(after) or 'nothing'}",
    ]
    if removed:
        if still_open:
            names = ", ".join(still_open)
            trades = "trade keeps" if len(still_open) == 1 else "trades keep"
            where = _where_exits_stay({(venues or {}).get(coin) for coin in still_open})
            lines.append(
                f"Your open {names} {trades} being managed: stop and targets stay {where}. "
                "The watchlist only decides where the bot looks for new entries."
            )
        else:
            lines.append(
                "Removing a coin only stops new entries on it; an open trade would keep "
                "being managed."
            )
    lines.append("Tap Undo to put it back.")
    return "\n".join(lines)


def _where_exits_stay(venues: set[str | None]) -> str:
    if venues == {"BloFin"}:
        return "on BloFin"
    if venues == {"paper"}:
        return "in the paper simulator"
    return "where they are"


# --------------------------------------------------------------------------- #
# Composition
# --------------------------------------------------------------------------- #


def build_control_commands(
    settings: Settings,
    session_factory: sessionmaker[Session],
    *,
    organization_id: UUID,
    user_id: UUID,
    chat_id: str,
) -> TelegramControlCommands | None:
    """The handler for the bound owner chat, or None when both flags are off."""

    if not (
        settings.telegram_watchlist_commands_enabled or settings.telegram_status_commands_enabled
    ):
        return None
    if not settings.telegram_bot_token.strip():
        return None
    from app.telegram_trade_instructions.control_watchlist import VenueCoinChecker
    from app.telegram_trade_instructions.inbound import BotApiReplier

    llm = None
    if settings.telegram_status_commands_enabled and settings.telegram_status_llm_fallback_enabled:
        from app.telegram_trade_instructions.llm_fallback import router_completer

        llm = StatusIntentReader(
            complete=router_completer(
                settings,
                session_factory,
                organization_id=organization_id,
                user_id=user_id,
                response_name=PROMPT_NAME,
                response_model=LlmControlIntent,
            )
        )
    return TelegramControlCommands(
        settings=settings,
        session_factory=session_factory,
        replier=BotApiReplier(settings, chat_id=chat_id),
        organization_id=organization_id,
        user_id=user_id,
        checker=VenueCoinChecker(settings),
        llm=llm,
    )


# --------------------------------------------------------------------------- #
# Guest demo sample (Bot page Telegram card; simulation, made-up numbers)
# --------------------------------------------------------------------------- #


def sample_exchange() -> list[tuple[Literal["owner", "bot"], str, str | None]]:
    """(speaker, text, button) lines showing the control commands with sample data,
    built with the same formatters as the real replies. No account data."""

    from decimal import Decimal

    from app.schemas.dashboard_open_positions import (
        DashboardOpenPositions,
        OpenPosition,
        OpenPositionPrice,
        OpenPositionTarget,
    )

    position = OpenPosition(
        trade_id=UUID(int=1),
        symbol="ETHUSDT",
        direction="long",
        strategy="D-line",
        kind="bot",
        entry_price=Decimal("3180"),
        quantity=Decimal("0.5"),
        price=OpenPositionPrice(value=Decimal("3214"), source="sample", stale=False),
        unrealized_pnl=Decimal("17.00"),
        unrealized_pnl_percent=Decimal("1.07"),
        unrealized_r=Decimal("0.57"),
        stop_price=Decimal("3120"),
        targets=[
            OpenPositionTarget(
                label="TP1", price=Decimal("3260"), status="open", pnl_if_hit=Decimal("20.00")
            )
        ],
    )
    positions = DashboardOpenPositions(
        sample=True, generated_at=datetime(2026, 12, 7, tzinfo=UTC), items=[position]
    )
    day = status_view.DayPnl(
        realised=Decimal("42.50"),
        unrealised=Decimal("17.00"),
        start_equity=Decimal("5000"),
        budget_used_percent=Decimal("0"),
        daily_stop_percent=Decimal("5"),
        kill_switch_on=False,
    )
    before = ("BTC", "ZEC", "ETH", "TAO", "HYPE")
    after = ("BTC", "ZEC", "ETH", "SOL", "LINK")
    return [
        ("owner", "Watch SOL and LINK instead of TAO and HYPE", None),
        (
            "bot",
            format_changed(before, after, ("TAO", "HYPE"), ("TAO",), {"TAO": "BloFin"}),
            "Undo",
        ),
        ("owner", "what's open?", None),
        ("bot", status_view.format_open(positions), None),
        ("owner", "P&L today?", None),
        ("bot", status_view.format_pnl(day), None),
    ]
