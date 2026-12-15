"""What intent handlers may call: the instruction pipeline, prices and the chart.

A thin facade over ``TradeInstructionInbound`` and its executor. Every call is
optional and failure-tolerant: a missing executor or a price that cannot be read
turns into a question or a plain refusal, never a guess.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

import structlog

from app.core.prompt_registry import PromptRecord
from app.telegram_trade_instructions.messages import InstructionView

if TYPE_CHECKING:
    from app.core.config import Settings
    from app.telegram_conversation.trade_refs import TradeRef
    from app.telegram_trade_instructions.alert_hook import AlertHook
    from app.telegram_trade_instructions.inbound import StageClock, TradeInstructionInbound
    from app.telegram_trade_instructions.replay import ReplayClaim

logger = structlog.get_logger(__name__)


class ConversationServices:
    def __init__(self, inbound: TradeInstructionInbound) -> None:
        self._inbound = inbound

    @property
    def inbound(self) -> TradeInstructionInbound:
        return self._inbound

    @property
    def settings(self) -> Settings:
        return self._inbound.settings

    @property
    def alerts(self) -> AlertHook | None:
        return self._inbound.alerts

    @property
    def control(self) -> Any:
        """The watchlist/status handler (``TelegramControlCommands``), or None."""

        return self._inbound.control

    @property
    def strategy(self) -> Any:
        """The strategy-control hook (``StrategyControlInbound``), or None."""

        return self._inbound.strategy

    @property
    def trade_control(self) -> Any:
        """The trade-control service (``TradeControlService``: close / move stop), or None."""

        return self._inbound.trade_control

    def send(self, text: str, keyboard: dict[str, object] | None = None) -> None:
        """A reply with an optional inline keyboard (an Undo or Cancel button)."""

        self._inbound.send_text(text, keyboard)

    @property
    def coins(self) -> frozenset[str]:
        return self._inbound.coins

    def reference_price(self, coin: str) -> Decimal | None:
        """The current demo price, or None when it cannot be read."""

        executor = self._inbound.executor
        if executor is None:
            return None
        try:
            return executor.reference(f"{coin}-USDT").price
        except Exception:
            logger.warning("telegram_conversation_price_unavailable", coin=coin)
            return None

    def tick_size(self, coin: str) -> Decimal | None:
        """The coin's price tick on the demo venue, or None when unknown."""

        method = getattr(self._inbound.executor, "tick_size", None)
        if not callable(method):
            return None
        try:
            value = method(f"{coin}-USDT")
        except Exception:
            return None
        return value if isinstance(value, Decimal) and value > 0 else None

    def structure_stop(self, coin: str, *, is_long: bool, price: Decimal) -> Decimal | None:
        """The last swing low (long) or high (short) beyond ``price``, or None."""

        method = getattr(self._inbound.executor, "structure_stop", None)
        if not callable(method):
            return None
        try:
            value = method(f"{coin}-USDT", is_long=is_long, price=price)
        except Exception:
            return None
        return value if isinstance(value, Decimal) else None

    def open_views(self, coin: str | None = None) -> list[InstructionView]:
        inbound = self._inbound
        return inbound.store.open_views(inbound.recipient.organization_id, coin=coin)

    def run(
        self,
        outcome: Any,  # a ParseOutcome, or an alert's AlertArgs / AlertNeedsInput
        *,
        update_id: int,
        message_id: str | None,
        text: str,
        stages: StageClock,
        prompt: PromptRecord | None,
        note: str | None = None,
        claim: ReplayClaim | None,
        refs: list[TradeRef] | None = None,
    ) -> str | None:
        """The typed outcome through the same validators and executor as a typed command.
        ``claim`` is this update's replay-ledger claim; the trades the reply is about are
        appended to ``refs`` (server ids only)."""

        if claim is None:
            raise ValueError("an owner update must be claimed before it can run")
        return self._inbound.run_outcome(
            outcome,
            update_id=update_id,
            message_id=message_id,
            text=text,
            stages=stages,
            parser="grammar" if prompt is None else "llm",
            prompt=prompt,
            note=note,
            claim=claim,
            refs=refs,
        )
