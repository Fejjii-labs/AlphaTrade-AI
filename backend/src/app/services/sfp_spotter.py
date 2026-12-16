"""SFP spotter: the owner rates each confirmed SFP setup the bot trades on demo.

Approved by Sofien on 28 Nov 2026. Three research rounds found no edge in the
coded SFP rules; the edge is likely in which setups a human takes. Since the SFP
forward test (same day) the bot trades every confirmed SFP setup it can on the
BloFin DEMO account at a reduced risk (``GOVERNED_DEMO_SFP_RISK_PERCENT``), and
each setup gets one row in ``sfp_spotter_decisions`` and one plain Telegram
message saying what the bot did, with **Take** / **Skip** buttons: a one-tap
rating ("Would you have taken it?"). The rating never changes the bot's trade.
The outcome of every alerted setup is also simulated from public candles
(``sfp_spotter_outcome.py``). Skip reasons and note replies are no longer
collected; rows that have them still show them.

Nothing here places, changes or cancels an order; the trade itself goes through
the governed demo loop, which pages its own opened/closed messages. The message
is queued like the demo trade pages (``safety_alerts.queue_safety_alert``, sent
after commit on the background thread) and uses the existing bot token and chat
id; the user's set-up alert policy (set-up alerts muted) is not applied or changed.
Only the "SFP setup messages" switch in Settings -> Alerts
(``notifications.message_switches``) can turn the message off.
Button presses arrive through the existing paper Telegram inbound path, which
already accepts only the bound owner chat; the row's organization must match
that binding. Callbacks are idempotent: a press sets the rating, so a replay
leaves the row unchanged.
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
from app.market_contracts.identity import interval_timedelta
from app.providers.alert_delivery.telegram import telegram_http_send_timeout_seconds
from app.schemas.common import Timeframe
from app.services.demo_trade_telegram import _coin
from app.services.notifications.message_switches import telegram_message_switched_on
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
# Skip reasons stored on rows from before the SFP forward test (shown, no longer asked).
_REASON_LABELS = {
    "against_trend": "Against trend",
    "no_volume": "No volume",
    "level_weak": "Level too old/weak",
    "bad_rr": "Bad R:R",
    "other": "Other",
}
BOT_TAKING = "taking"
BOT_NOT_TAKING = "not_taking"
# Refusal codes in plain words; anything else reads as a generic safety check.
_BOT_REASON_WORDS = {
    "sfp_forward_test_stopped": "the SFP forward test has stopped",
    "sfp_forward_test_start_missing": "the SFP forward test has no start date set",
    "sfp_execution_plan_not_authorized": "SFP trading is off",
    "kill_switch_active": "the kill switch is on",
    "daily_loss_limit": "the daily loss limit is reached",
    "insufficient_daily_loss_allocation": "the daily loss limit is reached",
    "insufficient_daily_trade_allocation": "the account's daily trade limit is reached",
    "demo_risk_grade_blocked": "the setup's risk grade is blocked",
    "autonomous_strategy_mismatch": "this SFP strategy is not in the bot's trading list",
    "autonomous_strategy_disabled": "this SFP strategy is disabled",
    "autonomous_strategy_not_approved": "this SFP strategy is not approved",
    "autonomous_max_trades_per_day": "the daily trade limit is reached",
    "autonomous_mode_off": "autonomous trading is off",
    "autonomous_mode_unverified": "autonomous trading is off",
    "demo_prior_entry_requires_reconciliation": "a trade on this coin is still open",
    "market_projection_observation_only": "this market is watched only, not traded",
    "not_run": "no demo order was tried for this setup",
    "internal_paper": "it trades on internal paper only, not on the demo",
}
_TAKEN_STAGES = frozenset({"filled", "dispatched"})
_REFUSED_STAGES = frozenset({"blocked", "skipped"})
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


def _percent(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return text


def bot_line(row: SfpSpotterDecisionRow) -> str | None:
    """What the bot did, in plain words; ``None`` on rows from before the forward test."""

    if row.bot_action == BOT_TAKING:
        risk = f" ({_percent(row.bot_risk_percent)}% risk)" if row.bot_risk_percent else ""
        return f"Bot is taking it{risk}."
    if row.bot_action == BOT_NOT_TAKING:
        words = _BOT_REASON_WORDS.get(
            str(row.bot_reason or ""), "a risk or safety check refused it"
        )
        return f"Bot is not taking it: {words}."
    return None


def format_spotter_text(row: SfpSpotterDecisionRow) -> str:
    """The setup and what the bot did. No ids, hashes, codes or strategy names."""

    plan = (
        f"Plan: entry {format_price(row.entry_price)} · stop {format_price(row.stop_price)}"
        f" · TP {format_price(row.target_price)}"
    )
    if row.planned_r is not None:
        plan += f" ({row.planned_r.quantize(Decimal('0.1'))}R)"
    swept = level_line(row.level or {}, aware(row.confirmed_at))
    bot = bot_line(row)
    lines = [
        f"🔎 SFP setup · {_coin(row.symbol)} {row.direction} · {row.timeframe}",
        *([swept] if swept else []),
        plan,
        *([bot] if bot else []),
    ]
    return "\n".join(lines)


def format_with_choice(row: SfpSpotterDecisionRow) -> str:
    """The message text plus the recorded rating (used when editing the message)."""

    base = format_spotter_text(row)
    if row.decision == "none":
        return base + "\nWould you have taken it?"
    lines = [base, ""]
    lines.append("Your call: ✅ Take" if row.decision == "take" else "Your call: ❌ Skip")
    # Rows from before the forward test may carry skip reasons and a note.
    reasons = [_REASON_LABELS.get(str(r), str(r)) for r in row.reasons or []]
    if reasons:
        lines.append("Why: " + ", ".join(reasons))
    if row.note:
        lines.append("Note: " + row.note)
    if row.bot_action is not None:
        lines.append("Your rating does not change the bot's trade.")
    else:
        lines.append("Paper research only. No order is placed.")
    return "\n".join(lines)


def _button(text: str, row_id: UUID, code: str) -> dict[str, str]:
    return {"text": text, "callback_data": f"{CALLBACK_PREFIX}{row_id.hex}:{code}"}


def spotter_keyboard(row: SfpSpotterDecisionRow) -> dict[str, object]:
    """Take · Skip (a tick marks the recorded rating). No reason buttons."""

    take = ("✓ " if row.decision == "take" else "") + "Take"
    skip = ("✓ " if row.decision == "skip" else "") + "Skip"
    return {"inline_keyboard": [[_button(take, row.id, "t"), _button(skip, row.id, "s")]]}


@dataclass(frozen=True, slots=True)
class BotOutcome:
    """What the governed demo loop did with a confirmed setup in this scan."""

    action: str  # BOT_TAKING or BOT_NOT_TAKING
    reason: str | None = None
    risk_percent: Decimal | None = None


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
    bot_outcome: Callable[[SpotterSetup], BotOutcome | None] | None = None,
) -> int:
    """Record each new confirmed SFP setup and queue its one Telegram message.

    ``bot_outcome`` says what the bot did with a setup (taking it, or why not);
    ``None`` keeps the message without a bot line. The row is written even when
    Telegram is off, so its outcome is still simulated. The send happens after
    the caller commits. Returns rows written.
    """

    setups = confirmed_sfp_setups(
        session,
        organization_id=organization_id,
        strategy_version_id=strategy_version_id,
        symbol=symbol,
        timeframe=timeframe,
        now=now,
    )
    can_send = (
        safety_alert_telegram_allowed(settings, SFP_SPOTTER_CODE)
        and telegram_safety_configured(settings)
        and telegram_message_switched_on(session, organization_id, SFP_SPOTTER_CODE)
    )
    written = 0
    for found in setups:
        bot = None if bot_outcome is None else bot_outcome(found)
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
            bot_action=None if bot is None else bot.action,
            bot_reason=None if bot is None or bot.reason is None else bot.reason[:80],
            bot_risk_percent=None if bot is None else bot.risk_percent,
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


def sfp_message_risk_percent(session: Session, settings: Settings) -> Decimal:
    """The SFP risk per trade the message shows: GOVERNED_DEMO_SFP_RISK_PERCENT,
    or the normal risk per trade when that is smaller (risk model v2)."""

    percent = settings.governed_demo_sfp_risk_percent
    if settings.risk_model_v2_enabled:
        from app.db.models import BotRiskSettings

        config = session.get(BotRiskSettings, 1)
        if config is not None and config.risk_per_trade_pct is not None:
            percent = min(percent, Decimal(config.risk_per_trade_pct))
    return percent


def bot_outcome_from_scan(
    *,
    stage: str,
    reason: str,
    candidate_ids: tuple[UUID, ...],
    demo_sfp_enabled: bool,
    risk_percent: Decimal,
) -> Callable[[SpotterSetup], BotOutcome]:
    """Map this scan's paper-loop result onto each newly confirmed setup.

    Only a setup whose candidate this scan continued gets the scan's result; any
    other setup had no demo order tried for it.
    """

    def outcome(setup: SpotterSetup) -> BotOutcome:
        if setup.candidate_id is None or setup.candidate_id not in candidate_ids:
            return BotOutcome(BOT_NOT_TAKING, "not_run")
        if stage in _TAKEN_STAGES:
            if not demo_sfp_enabled:
                return BotOutcome(BOT_NOT_TAKING, "internal_paper")
            return BotOutcome(BOT_TAKING, risk_percent=risk_percent)
        if stage in _REFUSED_STAGES and reason:
            return BotOutcome(BOT_NOT_TAKING, reason)
        return BotOutcome(BOT_NOT_TAKING, "not_run")

    return outcome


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
    if code not in {"t", "s"}:
        return None  # includes the retired skip-reason buttons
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
    """Record one rating. Idempotent: the same press twice leaves the same row."""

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
    row.telegram_chat_id = chat_id
    if message_id:
        row.telegram_message_id = message_id
    toast = "Recorded: Take" if decision == "take" else "Recorded: Skip"
    return SpotterReply(toast=toast, text=format_with_choice(row), keyboard=spotter_keyboard(row))


HttpPost = Callable[..., httpx.Response]


class SfpSpotterInbound:
    """Handles Take/Skip presses from the bound owner chat.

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
