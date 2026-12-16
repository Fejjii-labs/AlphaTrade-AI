"""Webhook and polling intake. Group chats and unknown update types are rejected."""

from __future__ import annotations

import json
import re
from typing import Literal, Protocol

import httpx
import structlog
from pydantic import BaseModel, ConfigDict, Field

from app.telegram_activation.contracts import InboundSourceKind
from app.telegram_activation.errors import TelegramActivationError
from app.telegram_activation.transport import HttpPoster
from app.telegram_security.actions import MAX_INBOUND_UPDATE_BYTES
from app.telegram_security.contracts import ChatType
from app.telegram_security.hashing import hash_secret, secrets_equal

_ALLOWED_CHAT = "private"

logger = structlog.get_logger("telegram_activation.intake")

# Bot tokens look like ``123456:ABC...``; scrub anything of that shape from text we keep.
_TOKEN_SHAPE = re.compile(r"\d{5,}:[A-Za-z0-9_-]{10,}")
_DESCRIPTION_MAX = 80

ParserRejectionReason = Literal[
    "update_too_large",
    "invalid_update",
    "update_type_rejected",
    "chat_not_private",
    "message_too_large",
    "telegram_user_id_missing",
    "message_id_missing",
    "edited_message",
]

# Any of these on a message means it was forwarded, not typed by the sender (audit TG4-04).
_FORWARD_KEYS = (
    "forward_origin",
    "forward_date",
    "forward_from",
    "forward_from_chat",
    "forward_sender_name",
)


class TelegramUpdateMetadata(BaseModel):
    """Bounded diagnostics. No text, secrets, or actor identifiers."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["message", "callback_query", "unknown"] = "unknown"
    chat_type: ChatType | None = None
    has_text: bool = False
    has_telegram_user_id: bool = False
    has_message_id: bool = False


class ParsedTelegramUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    update_id: int = Field(ge=0)
    body_size: int = Field(ge=0)
    kind: Literal["message", "callback_query", "rejected"]
    chat_type: ChatType = ChatType.PRIVATE
    chat_id: str = ""
    telegram_user_id: str = ""
    message_id: str | None = None
    text: str = ""
    callback_query_id: str | None = None
    callback_data: str | None = None
    # The message a reply answers, or that holds the pressed button (SFP spotter).
    reply_to_message_id: str | None = None
    # Telegram's ``message.date`` (unix seconds): send-to-receive latency for instructions.
    sent_at_epoch: int | None = None
    # Forwarded or edited (``edit_date``): an order in it is refused (audit TG4-04).
    forwarded: bool = False
    edited: bool = False
    rejection: ParserRejectionReason | None = None
    metadata: TelegramUpdateMetadata | None = None


class TelegramUpdateSource(Protocol):
    @property
    def kind(self) -> InboundSourceKind: ...

    def fetch(self, *, offset: int | None, limit: int) -> tuple[ParsedTelegramUpdate, ...]: ...


class RefusingTelegramUpdateSource:
    """Polling default. It does not call getUpdates."""

    @property
    def kind(self) -> InboundSourceKind:
        return InboundSourceKind.REFUSING

    def fetch(self, *, offset: int | None, limit: int) -> tuple[ParsedTelegramUpdate, ...]:
        del offset, limit
        raise TelegramActivationError(
            "Telegram network polling is disabled.",
            reason="network_disabled",
        )


class RecordedUpdateSource:
    """Explicit in-process update fixture. This is not a live Telegram poll."""

    def __init__(
        self, updates: tuple[ParsedTelegramUpdate, ...] | list[ParsedTelegramUpdate]
    ) -> None:
        self._updates = tuple(updates)

    @property
    def kind(self) -> InboundSourceKind:
        return InboundSourceKind.RECORDED

    def fetch(self, *, offset: int | None, limit: int) -> tuple[ParsedTelegramUpdate, ...]:
        rows = [row for row in self._updates if offset is None or row.update_id >= offset]
        return tuple(rows[:limit])


class HttpTelegramUpdateSource:
    """getUpdates client. Refuses unless network_permitted is true."""

    def __init__(
        self,
        *,
        token: str,
        timeout_seconds: float,
        network_permitted: bool,
        http_post: HttpPoster | None = None,
        long_poll_seconds: int = 0,
    ) -> None:
        self._token = token.strip()
        self._timeout = timeout_seconds
        self._permitted = network_permitted and bool(self._token)
        # A held long poll returns as soon as Telegram has an update; 0 keeps the
        # old one-shot poll. A long poll reuses one keep-alive connection.
        self._long_poll = max(0, int(long_poll_seconds))
        self._http_post: HttpPoster
        if http_post is not None:
            self._http_post = http_post
        elif self._long_poll:
            self._http_post = httpx.Client().post
        else:
            self._http_post = httpx.post

    @property
    def long_poll_seconds(self) -> int:
        return self._long_poll

    @property
    def kind(self) -> InboundSourceKind:
        if self._permitted:
            return InboundSourceKind.HTTP
        return InboundSourceKind.REFUSING

    def fetch(self, *, offset: int | None, limit: int) -> tuple[ParsedTelegramUpdate, ...]:
        if not self._permitted:
            raise TelegramActivationError(
                "Telegram network polling is disabled.",
                reason="network_disabled",
            )
        body: dict[str, object] = {
            "limit": limit,
            "timeout": self._long_poll,
            "allowed_updates": ["message", "callback_query"],
        }
        if offset is not None:
            body["offset"] = offset
        try:
            response = self._http_post(
                f"https://api.telegram.org/bot{self._token}/getUpdates",
                json=body,
                timeout=self._timeout + self._long_poll,
            )
        except Exception as exc:
            # Class name only: str(exc) and the URL can carry the bot token.
            error_class = type(exc).__name__
            logger.warning(
                "telegram_getupdates_transport_failure",
                reason="transport_failure",
                error_class=error_class,
            )
            raise TelegramActivationError(
                f"Telegram getUpdates failed ({error_class}).",
                reason="transport_failure",
            ) from None
        payload = _json_body(response)
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            http_status = getattr(response, "status_code", None)
            error_code = payload.get("error_code") if isinstance(payload, dict) else None
            description = self._safe_description(
                payload.get("description") if isinstance(payload, dict) else None
            )
            logger.warning(
                "telegram_getupdates_rejected",
                reason="transport_rejected",
                http_status=http_status if isinstance(http_status, int) else None,
                telegram_error_code=error_code if isinstance(error_code, int) else None,
                description=description,
            )
            raise TelegramActivationError(
                "Telegram getUpdates was rejected "
                f"(http {http_status if isinstance(http_status, int) else '?'}, "
                f"error_code {error_code if isinstance(error_code, int) else '?'}"
                f"{': ' + description if description else ''}).",
                reason="transport_rejected",
            )
        result = payload.get("result")
        if not isinstance(result, list):
            raise TelegramActivationError(
                "Telegram getUpdates result was not a list.",
                reason="invalid_update",
            )
        parsed: list[ParsedTelegramUpdate] = []
        for item in result:
            raw = json.dumps(item, separators=(",", ":")).encode("utf-8")
            parsed.append(parse_telegram_update(item, body_size=len(raw)))
        return tuple(parsed)

    def _safe_description(self, value: object) -> str:
        """Short, printable Telegram description with the token scrubbed out."""
        if not isinstance(value, str):
            return ""
        text = value.replace(self._token, "[token]") if self._token else value
        text = _TOKEN_SHAPE.sub("[token]", text)
        text = "".join(ch if ch.isprintable() else " " for ch in text).strip()
        return text[:_DESCRIPTION_MAX]


def secret_matches(*, configured: str, presented: str | None) -> bool:
    """Constant-time compare of secret hashes. Empty configured secrets never match."""
    if not configured or presented is None or not presented:
        return False
    return secrets_equal(hash_secret(configured), hash_secret(presented))


def parse_telegram_update(payload: object, *, body_size: int) -> ParsedTelegramUpdate:
    """Parse one Telegram update. Rejected rows are permanent and carry no authority."""
    parsed = _parse_telegram_update(payload, body_size=body_size)
    return parsed.model_copy(update={"metadata": _update_metadata(payload)})


def _parse_telegram_update(payload: object, *, body_size: int) -> ParsedTelegramUpdate:
    if body_size > MAX_INBOUND_UPDATE_BYTES:
        return _rejected(update_id=0, body_size=body_size, reason="update_too_large")
    if not isinstance(payload, dict):
        return _rejected(update_id=0, body_size=body_size, reason="invalid_update")
    update_id = payload.get("update_id")
    if not isinstance(update_id, int) or isinstance(update_id, bool) or update_id < 0:
        return _rejected(update_id=0, body_size=body_size, reason="invalid_update")
    if "edited_message" in payload:
        # Never subscribed to (allowed_updates); an edit is never read as a new order.
        return _rejected(update_id=update_id, body_size=body_size, reason="edited_message")
    has_message = "message" in payload
    has_callback = "callback_query" in payload
    if has_message == has_callback:
        return _rejected(update_id=update_id, body_size=body_size, reason="update_type_rejected")
    if has_message:
        return _parse_message(payload["message"], update_id=update_id, body_size=body_size)
    return _parse_callback(payload["callback_query"], update_id=update_id, body_size=body_size)


def parse_webhook_body(raw: bytes) -> ParsedTelegramUpdate:
    if len(raw) > MAX_INBOUND_UPDATE_BYTES:
        return _rejected(update_id=0, body_size=len(raw), reason="update_too_large")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return _rejected(update_id=0, body_size=len(raw), reason="invalid_update")
    return parse_telegram_update(payload, body_size=len(raw))


def _parse_message(message: object, *, update_id: int, body_size: int) -> ParsedTelegramUpdate:
    if not isinstance(message, dict):
        return _rejected(update_id=update_id, body_size=body_size, reason="invalid_update")
    chat_id, chat_type, chat_reason = _chat(message.get("chat"))
    user_id = _telegram_user_id(message.get("from"))
    message_id = _actor_id(message.get("message_id"))
    text = message.get("text", "")
    if chat_reason is not None:
        return _rejected(update_id=update_id, body_size=body_size, reason=chat_reason)
    if chat_id is None or not isinstance(text, str):
        return _rejected(update_id=update_id, body_size=body_size, reason="invalid_update")
    if user_id is None:
        return _rejected(
            update_id=update_id, body_size=body_size, reason="telegram_user_id_missing"
        )
    if message_id is None:
        return _rejected(update_id=update_id, body_size=body_size, reason="message_id_missing")
    if len(text.encode("utf-8")) > 4096:
        return _rejected(update_id=update_id, body_size=body_size, reason="message_too_large")
    return ParsedTelegramUpdate(
        update_id=update_id,
        body_size=body_size,
        kind="message",
        chat_type=chat_type or ChatType.PRIVATE,
        chat_id=chat_id,
        telegram_user_id=user_id,
        message_id=message_id,
        text=text,
        reply_to_message_id=_reply_to_id(message.get("reply_to_message")),
        sent_at_epoch=_epoch(message.get("date")),
        forwarded=any(message.get(key) is not None for key in _FORWARD_KEYS),
        edited=message.get("edit_date") is not None,
    )


def _parse_callback(callback: object, *, update_id: int, body_size: int) -> ParsedTelegramUpdate:
    if not isinstance(callback, dict):
        return _rejected(update_id=update_id, body_size=body_size, reason="invalid_update")
    message = callback.get("message")
    chat_source = message if isinstance(message, dict) else callback
    chat_id, chat_type, chat_reason = _chat(
        chat_source.get("chat") if isinstance(chat_source, dict) else None
    )
    user_id = _telegram_user_id(callback.get("from"))
    callback_id = callback.get("id")
    data = callback.get("data")
    if chat_reason is not None:
        return _rejected(update_id=update_id, body_size=body_size, reason=chat_reason)
    if (
        chat_id is None
        or user_id is None
        or not isinstance(callback_id, str)
        or not callback_id
        or len(callback_id) > 128
        or not isinstance(data, str)
        or not data
        or len(data) > 64
    ):
        return _rejected(update_id=update_id, body_size=body_size, reason="invalid_update")
    return ParsedTelegramUpdate(
        update_id=update_id,
        body_size=body_size,
        kind="callback_query",
        chat_type=chat_type or ChatType.PRIVATE,
        chat_id=chat_id,
        telegram_user_id=user_id,
        callback_query_id=callback_id,
        callback_data=data,
        reply_to_message_id=_reply_to_id(message),
    )


def _epoch(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def _reply_to_id(message: object) -> str | None:
    return _actor_id(message.get("message_id")) if isinstance(message, dict) else None


def _chat(value: object) -> tuple[str | None, ChatType | None, ParserRejectionReason | None]:
    if not isinstance(value, dict):
        return None, None, "invalid_update"
    chat_id = _actor_id(value.get("id"))
    raw_type = value.get("type")
    if chat_id is None or not isinstance(raw_type, str):
        return None, None, "invalid_update"
    if raw_type != _ALLOWED_CHAT:
        return chat_id, None, "chat_not_private"
    return chat_id, ChatType.PRIVATE, None


def _actor_id(value: object) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        text = str(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        return None
    if not text or len(text) > 64:
        return None
    return text


def _telegram_user_id(value: object) -> str | None:
    """Telegram's ``from`` is a User object, not a scalar identifier."""
    return _actor_id(value.get("id")) if isinstance(value, dict) else None


def _update_metadata(payload: object) -> TelegramUpdateMetadata:
    if not isinstance(payload, dict):
        return TelegramUpdateMetadata()
    callback = payload.get("callback_query")
    kind: Literal["message", "callback_query", "unknown"] = "unknown"
    actor: object = None
    message = payload.get("message")
    if "message" in payload and "callback_query" not in payload:
        kind = "message"
        actor = message.get("from") if isinstance(message, dict) else None
    elif "callback_query" in payload and "message" not in payload:
        kind = "callback_query"
        if isinstance(callback, dict):
            actor = callback.get("from")
            message = callback.get("message")
    chat_source = message if isinstance(message, dict) else callback
    if not isinstance(message, dict):
        message = {}
    chat = chat_source.get("chat") if isinstance(chat_source, dict) else None
    raw_type = chat.get("type") if isinstance(chat, dict) else None
    text = message.get("text")
    return TelegramUpdateMetadata(
        kind=kind,
        chat_type=ChatType(raw_type) if raw_type in tuple(ChatType) else None,
        has_text=isinstance(text, str) and bool(text),
        has_telegram_user_id=_telegram_user_id(actor) is not None,
        has_message_id=_actor_id(message.get("message_id")) is not None,
    )


def _rejected(
    *, update_id: int, body_size: int, reason: ParserRejectionReason
) -> ParsedTelegramUpdate:
    return ParsedTelegramUpdate(
        update_id=update_id,
        body_size=body_size,
        kind="rejected",
        rejection=reason,
    )


def _json_body(response: object) -> object:
    reader = getattr(response, "json", None)
    if not callable(reader):
        return None
    try:
        return reader()
    except Exception:
        return None
