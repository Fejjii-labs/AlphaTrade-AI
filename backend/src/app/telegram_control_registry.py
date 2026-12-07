"""Telegram command handlers offered each bound-chat update before trade instructions.

Plan: docs/plans/2026-12-07-telegram-control-gate.md, section 5. Each feature adds its
handler here (one entry), behind its own flag. A handler implements
``claims_message(text) -> bool``, ``handle_message(update_id=, message_id=, text=,
sent_at_epoch=) -> bool``, ``is_callback(data) -> bool`` and
``handle_callback(message_id=, callback_query_id=, data=)``. The controller runs the
agent's sender checks (binding, rate limit, replay receipt) before any of them, and a
handler that does not claim an update leaves it to the next one and then the agent.
"""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings


class TelegramCommandHandler(Protocol):
    def claims_message(self, text: str) -> bool: ...

    def is_callback(self, data: str | None) -> bool: ...

    def handle_message(
        self,
        *,
        update_id: int,
        message_id: str | None,
        text: str,
        sent_at_epoch: int | None = None,
    ) -> bool: ...

    def handle_callback(
        self, *, message_id: str | None, callback_query_id: str, data: str
    ) -> None: ...


def build_command_handlers(
    settings: Settings,
    session_factory: sessionmaker[Session],
    *,
    organization_id: UUID,
    user_id: UUID,
    bot_id: str,
    chat_id: str,
) -> list[TelegramCommandHandler]:
    handlers: list[TelegramCommandHandler] = []
    if settings.telegram_trade_control_enabled and settings.telegram_bot_token.strip():
        from app.telegram_trade_control.handler import TradeControlHandler
        from app.telegram_trade_control.service import ControlRecipient, TradeControlService
        from app.telegram_trade_instructions.inbound import BotApiReplier

        replier = BotApiReplier(settings, chat_id=chat_id)
        handlers.append(
            TradeControlHandler(
                service=TradeControlService(
                    settings=settings,
                    session_factory=session_factory,
                    recipient=ControlRecipient(organization_id=organization_id, user_id=user_id),
                ),
                send=lambda text: replier.send(text=text),
                bot_id=bot_id,
            )
        )
    return handlers
