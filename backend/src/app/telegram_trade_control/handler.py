"""Router hook: exact trade-control commands from the bound owner chat.

Registered in ``app.telegram_control_registry`` and offered each message before the
trade-instruction handler. The controller has already checked the bound chat and run
the agent's sender checks (binding, rate limit, replay receipt); the Telegram update id
is passed on as the request's ``source_key``, so a re-delivered update records nothing
twice. Anything that is not an exact command is left for the next handler / the agent.
"""

from __future__ import annotations

import time
from collections.abc import Callable

import structlog
from pydantic import BaseModel

from app.telegram_trade_control.commands import read_command
from app.telegram_trade_control.intents import INTENTS_BY_NAME
from app.telegram_trade_control.service import ControlReply, TradeControlService

logger = structlog.get_logger(__name__)

Send = Callable[[str], object]


class TradeControlHandler:
    def __init__(self, *, service: TradeControlService, send: Send, bot_id: str) -> None:
        self._service = service
        self._send = send
        self._bot_id = bot_id

    @property
    def service(self) -> TradeControlService:
        return self._service

    def claims_message(self, text: str) -> bool:
        return read_command(text) is not None

    @staticmethod
    def is_callback(data: str | None) -> bool:
        return False  # no buttons: a request is undone by another message

    def handle_callback(self, **_kw: object) -> None:  # pragma: no cover - never claimed
        return None

    def handle_message(self, *, update_id: int, text: str, **_kw: object) -> bool:
        read = read_command(text)
        if read is None:
            return False
        name, args = read
        started = time.monotonic()
        reply = run_intent(
            self._service, name, args, source_key=f"telegram:{self._bot_id}:{update_id}"
        )
        self._send(reply.text)
        logger.info(
            "telegram_trade_control",
            intent=name,
            outcome=reply.outcome,
            ms=round((time.monotonic() - started) * 1000),
        )
        return True


def run_intent(
    service: TradeControlService, name: str, args: BaseModel, *, source_key: str | None
) -> ControlReply:
    """Run one typed intent (also the entry point for the LLM-first brain)."""

    spec = INTENTS_BY_NAME[name]
    if not isinstance(args, spec.args):
        args = spec.args.model_validate(args.model_dump())
    try:
        return spec.handler(service, args, source_key)
    except Exception:
        logger.error("telegram_trade_control_failed", intent=name, exc_info=True)
        return ControlReply("Something went wrong; nothing was changed. Try again.", "error")
