"""SFP spotter: ask the owner "would you take it?" on each confirmed SFP setup.

Approved by Sofien on 28 Nov 2026. Three research rounds found no edge in the
coded SFP rules, so the bot never trades SFP (``GOVERNED_DEMO_SFP_ENABLED`` stays
false). The edge is likely in which setups a human takes, so each confirmed SFP
setup with a structural plan gets one row in ``sfp_spotter_decisions`` and one
plain Telegram message with **Take** / **Skip** buttons; after Skip the owner can
tick reasons and reply with a note. The outcome of every alerted setup, taken or
skipped, is simulated later from public candles (``sfp_spotter_outcome.py``).

Nothing here places, changes or cancels an order. The message is queued like
the demo trade pages (``safety_alerts.queue_safety_alert``, sent after commit on
the background thread) and uses the existing bot token and chat id; the user's
``telegram_policy`` (set-up alerts muted) is not read or changed. Button presses
arrive through the existing paper Telegram inbound path, which already accepts
only the bound owner chat; the row's organization must match that binding.
Callbacks are idempotent: a press sets state (decision, or adds a reason), so a
replay leaves the row unchanged.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

import httpx
import structlog
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.sfp_spotter import SfpSpotterDecisionRow
from app.db.strategy_brain import BrainSetupEventRow, BrainSetupRow
from app.guardrails.redaction import redact_text
from app.market_contracts.identity import interval_timedelta
from app.providers.alert_delivery.telegram import telegram_http_send_timeout_seconds
from app.schemas.common import Timeframe
from app.services.demo_trade_telegram import _coin
from app.services.paper_exit_monitor import ExitMonitorAlert
from app.services.safety_alerts import (
    queue_safety_alert,
    safety_alert_telegram_allowed,
    telegram_safety_configured,
)
from app.strategy_brain.records import aware

logger = structlog.get_logger(__name__)

SFP_SPOTTER_CODE = "sfp_spotter_setup"
CALLBACK_PREFIX = "sfp1:"
NOTE_LIMIT = 500
REASONS: dict[str, tuple[str, str]] = {
    # callback code: (stored reason, button label)
    "rt": ("against_trend", "Against trend"),
    "rv": ("no_volume", "No volume"),
    "rl": ("level_weak", "Level too old/weak"),
    "rr": ("bad_rr", "Bad R:R"),
    "ro": ("other", "Other"),
}
_REASON_LABELS = dict(REASONS.values())
_LEVEL_WORDS = {
    "swing_high": "swing high",
    "swing_low": "swing low",
    "range_high": "range high",
    "range_low": "range low",
    "equal_highs": "equal highs",
    "equal_lows": "equal lows",
    "htf_resistance": "HTF resistance",
    "htf_support": "HTF support",
}


# --------------------------------------------------------------------------- text


def format_price(value: Decimal) -> str:
    """``61200`` -> ``61,200``; ``0.123456789`` -> ``0.123457``. No exponent."""

    magnitude = abs(value)
    places = 2 if magnitude >= 1000 else 4 if magnitude >= 1 else 6
    text = f"{value:,.{places}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def planned_r(direction: str, entry: Decimal, stop: Decimal, target: Decimal) -> Decimal | None:
    long = direction == "long"
    risk = entry - stop if long else stop - entry
    reward = target - entry if long else entry - target
    if risk <= 0 or reward <= 0:
        return None
    return (reward / risk).quantize(Decimal("0.01"))


def _age(seconds: float) -> str:
    hours = int(seconds // 3600)
    if hours >= 48:
        return f"{hours // 24} days old"
    if hours >= 1:
        return f"{hours} hour{'s' if hours != 1 else ''} old"
    return "under 1 hour old"


def level_line(level: dict[str, Any], confirmed_at: datetime) -> str | None:
    """``Swept: swing low 61,200 (tested 2×, 6 days old)``; only facts the data has."""  # noqa: RUF002

    try:
        price = Decimal(str(level.get("price")))
    except (InvalidOperation, ValueError):
        return None
    words = _LEVEL_WORDS.get(str(level.get("kind") or ""), "level")
    details = []
    touches = level.get("touches")
    if isinstance(touches, int) and touches > 0:
        details.append(f"tested {touches}×")  # noqa: RUF001
    established = level.get("established_at")
    if isinstance(established, str):
        try:
            seconds = (confirmed_at - aware(datetime.fromisoformat(established))).total_seconds()
        except ValueError:
            seconds = -1
        if seconds >= 0:
            details.append(_age(seconds))
    suffix = f" ({', '.join(details)})" if details else ""
    return f"Swept: {words} {format_price(price)}{suffix}"


def format_spotter_text(row: SfpSpotterDecisionRow) -> str:
    """The plain question. No ids, hashes or strategy names."""

    plan = (
        f"Plan: entry {format_price(row.entry_price)} · stop {format_price(row.stop_price)}"
        f" · TP {format_price(row.target_price)}"
    )
    if row.planned_r is not None:
        plan += f" ({row.planned_r.quantize(Decimal('0.1'))}R)"
    swept = level_line(row.level or {}, aware(row.confirmed_at))
    lines = [
        f"🔎 SFP setup · {_coin(row.symbol)} {row.direction} · {row.timeframe}",
        *([swept] if swept else []),
        plan,
    ]
    return "\n".join(lines)


def format_with_choice(row: SfpSpotterDecisionRow) -> str:
    """The question text plus the recorded answer (used when editing the message)."""

    base = format_spotter_text(row)
    if row.decision == "none":
        return base + "\nWould you take it?"
    lines = [base, ""]
    lines.append("Your call: ✅ Take" if row.decision == "take" else "Your call: ❌ Skip")
    reasons = [_REASON_LABELS.get(str(r), str(r)) for r in row.reasons or []]
    if reasons:
        lines.append("Why: " + ", ".join(reasons))
    if row.note:
        lines.append("Note: " + row.note)
    else:
        lines.append("Reply to this message to add a note (optional).")
    lines.append("Paper research only. No order is placed.")
    return "\n".join(lines)


def _button(text: str, row_id: UUID, code: str) -> dict[str, str]:
    return {"text": text, "callback_data": f"{CALLBACK_PREFIX}{row_id.hex}:{code}"}


def spotter_keyboard(row: SfpSpotterDecisionRow) -> dict[str, object]:
    """Take · Skip, and after Skip the reason buttons (a tick marks chosen ones)."""

    take = ("✓ " if row.decision == "take" else "") + "Take"
    skip = ("✓ " if row.decision == "skip" else "") + "Skip"
    rows: list[list[dict[str, str]]] = [[_button(take, row.id, "t"), _button(skip, row.id, "s")]]
    if row.decision == "skip":
        chosen = set(row.reasons or [])
        buttons = [
            _button(("✓ " if stored in chosen else "") + label, row.id, code)
            for code, (stored, label) in REASONS.items()
        ]
        rows += [buttons[:2], buttons[2:4], buttons[4:]]
    return {"inline_keyboard": rows}


# ------------------------------------------------------------------ alert (worker)


@dataclass(frozen=True, slots=True)
class SpotterSetup:
    setup_id: UUID
    candidate_id: UUID | None
    strategy_version_id: UUID
    symbol: str
    direction: str
    timeframe: str
    level: dict[str, Any]
    entry: Decimal
    stop: Decimal
    target: Decimal
    confirmed_at: datetime


def _setup_from_event(event: BrainSetupEventRow, setup: BrainSetupRow) -> SpotterSetup | None:
    payload = event.payload or {}
    plan = payload.get("trade_plan")
    try:
        sweep = payload["sweep"]
        level = sweep["reference_level"]
        entry = Decimal(str(plan["entry"]))  # type: ignore[index]
        stop = Decimal(str(plan["stop"]))  # type: ignore[index]
        target = Decimal(str(plan["take_profit"]))  # type: ignore[index]
        confirmed_at = aware(
            datetime.fromisoformat(payload.get("evidence_close_at") or payload["evidence_at"])
        )
        direction = str(payload["direction"]).lower()
        timeframe = str(payload["timeframe"])
    except (KeyError, TypeError, ValueError, InvalidOperation):
        return None
    if direction not in {"long", "short"} or planned_r(direction, entry, stop, target) is None:
        return None
    significance = level.get("significance") if isinstance(level, dict) else None
    significance = significance if isinstance(significance, dict) else {}
    return SpotterSetup(
        setup_id=setup.id,
        candidate_id=setup.candidate_id,
        strategy_version_id=setup.strategy_version_id,
        symbol=setup.symbol,
        direction=direction,
        timeframe=timeframe,
        level={
            "kind": level.get("kind"),
            "price": str(level.get("price")),
            "touches": significance.get("touches"),
            "higher_timeframe": significance.get("higher_timeframe_reference"),
            "established_at": level.get("established_at"),
        },
        entry=entry,
        stop=stop,
        target=target,
        confirmed_at=confirmed_at,
    )


def confirmed_sfp_setups(
    session: Session,
    *,
    organization_id: UUID,
    strategy_version_id: UUID,
    symbol: str,
    timeframe: str,
    now: datetime,
) -> list[SpotterSetup]:
    """Fresh CONFIRMED SFP setups with a plan that have no spotter row yet."""

    known = select(SfpSpotterDecisionRow.setup_id).where(
        SfpSpotterDecisionRow.organization_id == organization_id
    )
    rows = session.execute(
        select(BrainSetupEventRow, BrainSetupRow)
        .join(BrainSetupRow, BrainSetupRow.id == BrainSetupEventRow.setup_id)
        .where(
            BrainSetupEventRow.organization_id == organization_id,
            BrainSetupRow.organization_id == organization_id,
            BrainSetupRow.strategy_version_id == strategy_version_id,
            BrainSetupRow.symbol == symbol,
            BrainSetupEventRow.kind == "system_observation",
            BrainSetupEventRow.occurred_at <= now,
            BrainSetupRow.id.not_in(known),
        )
        .order_by(BrainSetupEventRow.occurred_at, BrainSetupEventRow.id)
    )
    found: dict[UUID, SpotterSetup] = {}
    for event, setup in rows:
        payload = event.payload or {}
        if payload.get("family") != "sfp" or payload.get("state") != "CONFIRMED":
            continue
        if payload.get("timeframe") != timeframe or setup.id in found:
            continue
        try:
            max_age = interval_timedelta(Timeframe(timeframe)) * int(
                payload["required_evidence_max_age_bars"]
            )
        except (KeyError, TypeError, ValueError):
            continue
        if now >= aware(event.occurred_at) + max_age:
            continue  # stale: a restart must not page an old setup
        parsed = _setup_from_event(event, setup)
        if parsed is not None:
            found[setup.id] = parsed
    return list(found.values())


def queue_spotter_alerts(
    session: Session,
    settings: Settings,
    *,
    organization_id: UUID,
    strategy_version_id: UUID,
    symbol: str,
    timeframe: str,
    now: datetime,
) -> int:
    """Record each new confirmed SFP setup and queue its one Telegram question.

    The row is written even when Telegram is off, so its outcome is still
    simulated. The send happens after the caller commits. Returns rows written.
    """

    setups = confirmed_sfp_setups(
        session,
        organization_id=organization_id,
        strategy_version_id=strategy_version_id,
        symbol=symbol,
        timeframe=timeframe,
        now=now,
    )
    can_send = safety_alert_telegram_allowed(
        settings, SFP_SPOTTER_CODE
    ) and telegram_safety_configured(settings)
    written = 0
    for found in setups:
        row = SfpSpotterDecisionRow(
            organization_id=organization_id,
            strategy_version_id=found.strategy_version_id,
            setup_id=found.setup_id,
            candidate_id=found.candidate_id,
            symbol=found.symbol,
            direction=found.direction,
            timeframe=found.timeframe,
            level=found.level,
            entry_price=found.entry,
            stop_price=found.stop,
            target_price=found.target,
            planned_r=planned_r(found.direction, found.entry, found.stop, found.target),
            confirmed_at=found.confirmed_at,
            alerted_at=now,
            telegram_queued=can_send,
            decision="none",
            reasons=[],
        )
        try:
            with session.begin_nested():
                session.add(row)
                session.flush()
        except IntegrityError:
            continue  # another worker recorded this setup first
        written += 1
        if can_send:
            queue_safety_alert(
                session,
                settings,
                ExitMonitorAlert(
                    code=SFP_SPOTTER_CODE,
                    severity="info",
                    message=format_with_choice(row),
                    fields={"dedup_key": f"{SFP_SPOTTER_CODE}:{row.id}"},
                    telegram_verbatim=True,
                    background=True,
                    telegram_reply_markup=spotter_keyboard(row),
                ),
            )
    if written:
        logger.info("sfp_spotter_setups_recorded", count=written, telegram=can_send)
    return written


# ----------------------------------------------------------------- inbound (owner)


@dataclass(frozen=True, slots=True)
class SpotterReply:
    """What to tell Telegram after a press: a short toast and the edited message."""

    toast: str
    text: str | None = None
    keyboard: dict[str, object] | None = None


def parse_callback(data: str) -> tuple[UUID, str] | None:
    if not data.startswith(CALLBACK_PREFIX):
        return None
    try:
        row_hex, code = data[len(CALLBACK_PREFIX) :].split(":", 1)
        row_id = UUID(hex=row_hex)
    except ValueError:
        return None
    if code not in {"t", "s", *REASONS}:
        return None
    return row_id, code


def apply_callback(
    session: Session,
    *,
    organization_id: UUID,
    chat_id: str,
    message_id: str | None,
    data: str,
    now: datetime,
) -> SpotterReply:
    """Record one press. Idempotent: the same press twice leaves the same row."""

    parsed = parse_callback(data)
    if parsed is None:
        return SpotterReply(toast="This button is no longer valid.")
    row_id, code = parsed
    row = session.scalar(
        select(SfpSpotterDecisionRow)
        .where(
            SfpSpotterDecisionRow.id == row_id,
            SfpSpotterDecisionRow.organization_id == organization_id,
        )
        .with_for_update()
    )
    if row is None:
        return SpotterReply(toast="This setup is no longer available.")
    decision = "take" if code == "t" else "skip"
    if row.decision != decision:
        row.decision = decision
        row.decided_at = now
        if decision == "take":
            row.reasons = []
    if code in REASONS:
        stored = REASONS[code][0]
        if stored not in (row.reasons or []):
            row.reasons = [*(row.reasons or []), stored]
    row.telegram_chat_id = chat_id
    if message_id:
        row.telegram_message_id = message_id
    toast = "Recorded: Take" if decision == "take" else "Recorded: Skip"
    if code in REASONS:
        toast = f"Reason added: {REASONS[code][1]}"
    return SpotterReply(toast=toast, text=format_with_choice(row), keyboard=spotter_keyboard(row))


def apply_note(
    session: Session,
    *,
    organization_id: UUID,
    chat_id: str,
    reply_to_message_id: str,
    text: str,
) -> SfpSpotterDecisionRow | None:
    """Store a reply to a spotter message as its note. None when it is not one."""

    row = session.scalar(
        select(SfpSpotterDecisionRow)
        .where(
            SfpSpotterDecisionRow.organization_id == organization_id,
            SfpSpotterDecisionRow.telegram_chat_id == chat_id,
            SfpSpotterDecisionRow.telegram_message_id == reply_to_message_id,
        )
        .with_for_update()
    )
    if row is None:
        return None
    note = redact_text(" ".join(text.split()))[:NOTE_LIMIT]
    if note:
        row.note = note
    return row


HttpPost = Callable[..., httpx.Response]


class SfpSpotterInbound:
    """Handles spotter presses and note replies from the bound owner chat.

    The caller (``TelegramPaperActivation``) has already checked that the update
    comes from the bound recipient chat; rows must also belong to its organization.
    """

    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        *,
        http_post: HttpPost | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        from datetime import UTC

        self._settings = settings
        self._session_factory = session_factory
        self._http_post = http_post or httpx.post
        self._clock = clock or (lambda: datetime.now(UTC))

    @staticmethod
    def is_spotter_callback(data: str | None) -> bool:
        return bool(data) and str(data).startswith(CALLBACK_PREFIX)

    def handle_callback(
        self,
        *,
        organization_id: UUID,
        chat_id: str,
        message_id: str | None,
        callback_query_id: str,
        data: str,
    ) -> SpotterReply:
        with self._session_factory() as session:
            reply = apply_callback(
                session,
                organization_id=organization_id,
                chat_id=chat_id,
                message_id=message_id,
                data=data,
                now=self._clock(),
            )
            session.commit()
        self._call(
            "answerCallbackQuery", {"callback_query_id": callback_query_id, "text": reply.toast}
        )
        if reply.text is not None and message_id:
            self._edit(chat_id, message_id, reply.text, reply.keyboard)
        return reply

    def handle_note(
        self, *, organization_id: UUID, chat_id: str, reply_to_message_id: str | None, text: str
    ) -> bool:
        """True when the message was a note on a spotter message (and was consumed)."""

        if not reply_to_message_id or not text.strip():
            return False
        with self._session_factory() as session:
            row = apply_note(
                session,
                organization_id=organization_id,
                chat_id=chat_id,
                reply_to_message_id=reply_to_message_id,
                text=text,
            )
            if row is None:
                return False
            body, keyboard = format_with_choice(row), spotter_keyboard(row)
            session.commit()
        self._edit(chat_id, reply_to_message_id, body, keyboard)
        return True

    def _edit(
        self, chat_id: str, message_id: str, text: str, keyboard: dict[str, object] | None
    ) -> None:
        body: dict[str, object] = {"chat_id": chat_id, "message_id": message_id, "text": text}
        if keyboard is not None:
            body["reply_markup"] = keyboard
        self._call("editMessageText", body)

    def _call(self, method: str, body: dict[str, object]) -> bool:
        """One Bot API call; failures are logged without the token or chat id."""

        token = self._settings.telegram_bot_token.strip()
        if not token:
            return False
        try:
            response = self._http_post(
                f"https://api.telegram.org/bot{token}/{method}",
                json=body,
                timeout=telegram_http_send_timeout_seconds(self._settings.telegram_timeout_seconds),
            )
        except Exception:
            logger.warning("sfp_spotter_telegram_failed", method=method)
            return False
        if response.status_code >= 400:
            # "message is not modified" on a replayed press is expected and harmless.
            logger.info("sfp_spotter_telegram_refused", method=method, status=response.status_code)
            return False
        return True
