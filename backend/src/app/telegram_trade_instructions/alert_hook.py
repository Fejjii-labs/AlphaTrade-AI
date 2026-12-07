"""The Telegram alert hook: arm, list, cancel, expire, resume and send alerts.

Plugged into ``TradeInstructionInbound`` (``alerts=``). Alerts arm at once (no
confirmation), reply with what is watched and a Cancel button, and send one plain
Telegram message per trigger. They only read public BloFin DEMO market data; no
method here, or anything it calls, can place, change or cancel an order.

``create`` is the ``create_alert`` intent handler (typed tool arguments, see
``alerts.ALERT_INTENT``) for an LLM intent registry; the deterministic grammar
reaches the same ``arm``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal, Protocol
from uuid import UUID

import structlog
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.telegram_trade_instructions import (
    STATE_ARMED,
    STATE_CANCELLED,
    STATE_CLOSED,
    STATE_EXPIRED,
    STATE_FAILED,
    STATE_REFUSED,
)
from app.telegram_trade_instructions.alert_eval import AlertParameters, in_zone, nearest_level
from app.telegram_trade_instructions.alert_store import AlertRow, AlertStore
from app.telegram_trade_instructions.alert_watch import (
    PHASE_REARM,
    PHASE_WAITING,
    AlertEvent,
    AlertFeed,
    AlertWatcher,
    ArmedAlert,
    BloFinDemoPublicMarket,
    LevelBook,
    NotifyRetryError,
    PublicMarket,
)
from app.telegram_trade_instructions.alerts import (
    HELP,
    KIND_ALERT,
    AlertArgs,
    AlertKind,
    AlertNeedsInput,
    _base_coin,
    args_from_payload,
    args_from_tool,
    cancel_keyboard,
    clock,
    parse_alert_command,
    parse_cancel_callback,
    usd,
    watch_words,
)
from app.telegram_trade_instructions.contracts import CancelCommand
from app.telegram_trade_instructions.store import InstructionStore

logger = structlog.get_logger(__name__)

MAX_OPEN_ALERTS = 20
MAX_SEND_FAILURES = 3
# A price this far from the current one is almost surely a typo ("98" for "98k").
MAX_PRICE_DISTANCE_PERCENT = Decimal("50")


class Replier(Protocol):
    def send(self, *, text: str, keyboard: dict[str, object] | None = None) -> bool: ...

    def answer_callback(self, *, callback_query_id: str, text: str) -> None: ...

    def edit(self, *, message_id: str, text: str) -> None: ...


class AlertHook:
    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: sessionmaker[Session],
        replier: Replier,
        organization_id: UUID,
        feed: AlertFeed | None = None,
        market: PublicMarket | None = None,
        levels: LevelBook | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._settings = settings
        self._store = InstructionStore(session_factory)
        self._rows = AlertStore(session_factory)
        self._replier = replier
        self._org = organization_id
        self._clock = clock
        self._params = AlertParameters.from_settings(settings)
        self._market = market if market is not None else BloFinDemoPublicMarket()
        if feed is None:
            from app.telegram_trade_instructions.feed import BloFinCandleFeed

            # Its own demo public socket: alerts work without the trade executor.
            feed = BloFinCandleFeed(
                on_close=lambda *closed: self._watcher.on_close(*closed),
                on_update=lambda *pushed: self._watcher.on_update(*pushed),
                clock=clock,
            )
        self._watcher = AlertWatcher(
            feed,
            notify=self._notify,
            levels=levels or LevelBook(),
            params=self._params,
            clock=clock,
        )
        self._active = False

    @property
    def watcher(self) -> AlertWatcher:
        return self._watcher

    # ------------------------------------------------------------ inbound hook

    def claims(self, text: str) -> bool:
        return parse_alert_command(text) is not None or self._cancel_coin(text) is not None

    def read(self, text: str) -> AlertArgs | AlertNeedsInput | CancelCommand | None:
        parsed = parse_alert_command(text)
        if parsed is not None:
            return parsed
        found = self._cancel_coin(text)
        return None if found is None else CancelCommand(coin=found[0], scope=found[1])

    @staticmethod
    def handles(outcome: object) -> bool:
        return isinstance(outcome, AlertArgs | AlertNeedsInput)

    def answer(
        self, instruction_id: UUID, outcome: AlertArgs | AlertNeedsInput
    ) -> tuple[str, dict[str, object] | None]:
        if isinstance(outcome, AlertNeedsInput):
            self._store.record(
                instruction_id,
                outcome="needs_input",
                state=STATE_REFUSED,
                reason=f"needs_alert_{outcome.missing}"[:80],
                kind=KIND_ALERT,
            )
            return f"Not set: {outcome.detail or 'I could not read that alert.'}\n{HELP}", None
        return self.arm(instruction_id, outcome)

    def create(
        self, instruction_id: UUID, arguments: Mapping[str, Any]
    ) -> tuple[str, dict[str, object] | None]:
        """The ``create_alert`` intent handler (tool arguments from an LLM)."""

        return self.answer(instruction_id, args_from_tool(arguments))

    def _cancel_coin(self, text: str) -> tuple[str, Literal["all", "alerts", "trades"]] | None:
        """``cancel PEPE`` / ``cancel PEPE alert`` for a coin with an open alert that the
        trade grammar does not know (listed coins are read by it already)."""

        words = text.strip().lower().split()
        if not 2 <= len(words) <= 3 or words[0].lstrip("/") != "cancel" or words[1] == "all":
            return None
        scope: Literal["all", "alerts", "trades"] = "all"
        if len(words) == 3:
            if words[2] in {"alert", "alerts"}:
                scope = "alerts"
            elif words[2] in {"trade", "trades"}:
                scope = "trades"
            else:
                return None
        coin = _base_coin(words[1])
        listed = {c.upper() for c in self._settings.telegram_trade_coins}
        if coin is None or coin in listed:
            return None
        return (coin, scope) if self._rows.open_rows(self._org, coin=coin) else None

    # ------------------------------------------------------------ arming

    def arm(self, instruction_id: UUID, args: AlertArgs) -> tuple[str, dict[str, object] | None]:
        base: dict[str, object] = {
            "outcome": "instruction",
            "parsed": args.to_payload(),
            "coin": args.coin,
            "kind": KIND_ALERT,
        }
        if not self._settings.telegram_market_alerts_enabled:
            return self._refuse(instruction_id, base, "alerts_disabled", "alerts are off.")
        if len(self._rows.open_rows(self._org)) >= MAX_OPEN_ALERTS:
            return self._refuse(
                instruction_id,
                base,
                "too_many_alerts",
                f"at most {MAX_OPEN_ALERTS} open alerts. Cancel some first ('list').",
            )
        instrument = args.instrument
        listed_coins = {c.upper() for c in self._settings.telegram_trade_coins}
        if args.coin not in listed_coins:
            listed = self._market.instrument_listed(instrument)
            if listed is None:
                return self._refuse(
                    instruction_id, base, "market_unavailable", "BloFin could not be read now."
                )
            if not listed:
                return self._refuse(
                    instruction_id,
                    base,
                    "not_listed",
                    f"{args.coin} is not a USDT perpetual on BloFin.",
                )
        price = self._price(instrument)
        if price is None:
            return self._refuse(
                instruction_id, base, "price_unavailable", f"no current {args.coin} price."
            )
        now = self._clock()
        expires_at, capped = self._expiry(args.expiry_hours, now)
        phase = PHASE_WAITING
        lines: list[str] = []
        if args.kind is AlertKind.PRICE_CROSS:
            assert args.price is not None
            distance = abs(args.price - price) / price * 100
            if distance > MAX_PRICE_DISTANCE_PERCENT:
                return self._refuse(
                    instruction_id,
                    base,
                    "price_too_far",
                    f"{usd(args.price)} is {distance:.0f}% from {args.coin} now "
                    f"({usd(price)}); check the number.",
                )
            direction = args.direction or ("above" if args.price >= price else "below")
            past = price > args.price if direction == "above" else price < args.price
            if args.direction is not None and past:
                phase = PHASE_REARM
                lines.append(
                    f"{args.coin} is already {direction} it; I'll tell you when it crosses "
                    "back and reaches it again."
                )
            args = replace(args, direction=direction)
        elif args.kind is AlertKind.LEVEL_TOUCH:
            timeframe = self._watcher.level_timeframe(args)
            levels = self._watcher.levels.refresh(instrument, timeframe)
            nearest = (
                None if levels is None else nearest_level(levels, price, args.direction or "either")
            )
            if nearest is None:
                which = {"support": "support", "resistance": "resistance"}.get(
                    args.direction or "", "support or resistance"
                )
                return self._refuse(
                    instruction_id,
                    base,
                    "no_levels",
                    f"no clear {which} level on the {args.coin} {timeframe} chart right now.",
                )
            lines.append(
                f"Nearest {nearest.which} now: {usd(nearest.price)} "
                f"({nearest.distance_percent:.2f}% away)"
            )
            proximity = args.proximity_percent or self._params.proximity_percent
            if in_zone(nearest, proximity):
                phase = PHASE_REARM
                lines.append(
                    f"{args.coin} is there now; I'll tell you the next time it comes back."
                )
        lines.append(self._cadence(args))
        until = f"Until {clock(expires_at)}"
        if capped:
            until += f" (the longest allowed, {self._settings.telegram_trade_max_expiry_hours}h)"
        lines.append(until)
        lines.append("Alerts never trade. Tap Cancel to stop it.")
        self._store.record(
            instruction_id,
            state=STATE_ARMED,
            armed_at=now,
            expires_at=expires_at,
            level=args.price,
            trigger_direction=None
            if args.kind is not AlertKind.PRICE_CROSS
            else ("rises_to" if args.direction == "above" else "falls_to"),
            plan=_progress(phase, None, 0, None),
            **{**base, "parsed": args.to_payload()},
        )
        self._watcher.watch(
            ArmedAlert(
                alert_id=instruction_id,
                args=args,
                armed_at=now,
                expires_at=expires_at,
                phase=phase,
            )
        )
        head = f"🔔 Alert set: {self._words(args)} (now {usd(price)})"
        return "\n".join([head, *lines]), cancel_keyboard(instruction_id)

    def _price(self, instrument: str) -> Decimal | None:
        try:
            reference = self._watcher.feed.reference(instrument)
            if getattr(reference, "is_live", False):
                return Decimal(reference.price)  # type: ignore[attr-defined]
        except LookupError:
            pass
        return self._market.last_price(instrument)

    def _expiry(self, hours: Decimal | None, now: datetime) -> tuple[datetime, bool]:
        longest = timedelta(hours=self._settings.telegram_trade_max_expiry_hours)
        if hours is None:
            day_end = datetime(now.year, now.month, now.day, tzinfo=UTC) + timedelta(days=1)
            return day_end - timedelta(seconds=1), False
        wanted = timedelta(hours=float(hours))
        if wanted > longest:
            return now + longest, True
        return now + wanted, False

    def _cadence(self, args: AlertArgs) -> str:
        if not args.repeat:
            return "Once, then it stops."
        return f"Every time, at most once every {self._cooldown_minutes(args)} min."

    def _cooldown_minutes(self, args: AlertArgs) -> int:
        if args.cooldown_minutes is not None:
            return args.cooldown_minutes
        return int(self._params.cooldown.total_seconds() // 60)

    def _words(self, args: AlertArgs) -> str:
        return watch_words(
            args,
            volume_timeframe=self._params.volume_timeframe,
            level_timeframe=self._params.level_timeframe,
        )

    def _refuse(
        self, instruction_id: UUID, base: dict[str, object], reason: str, why: str
    ) -> tuple[str, dict[str, object] | None]:
        self._store.record(
            instruction_id,
            state=STATE_REFUSED,
            reason=reason,
            finished_at=self._clock(),
            **base,
        )
        return f"Not set: {why}", None

    # ------------------------------------------------------------ sending

    def _notify(self, alert: ArmedAlert, event: AlertEvent) -> bool:
        """One Telegram message per trigger, only while the row is still armed and
        unexpired. The row is marked sent (or the repeat counted) only after the send
        succeeded; a failed send raises ``NotifyRetryError`` (still armed, tried again on the
        next evaluation) up to ``MAX_SEND_FAILURES``, then the row is marked failed.
        False: the row is gone, stop watching it."""

        now = event.at
        once = not alert.args.repeat
        row = self._rows.get(alert.alert_id, organization_id=self._org)
        if (
            row is None
            or row.state != STATE_ARMED
            or row.expires_at is None
            or row.expires_at <= now
        ):
            return False
        text = self._event_text(alert, event)
        try:
            sent = bool(self._replier.send(text=text))
        except Exception:
            logger.warning("telegram_alert_send_error", exc_info=True)
            sent = False
        if not sent:
            alert.send_failures += 1
            if alert.send_failures < MAX_SEND_FAILURES:
                logger.warning("telegram_alert_send_failed", attempt=alert.send_failures)
                raise NotifyRetryError
            logger.error("telegram_alert_send_gave_up", attempts=alert.send_failures)
            self._store.transition(
                alert.alert_id,
                organization_id=self._org,
                from_states=(STATE_ARMED,),
                to_state=STATE_FAILED,
                at=now,
                reason="send_failed",
                finished=True,
            )
            return False
        alert.send_failures = 0
        moved = self._store.transition(
            alert.alert_id,
            organization_id=self._org,
            from_states=(STATE_ARMED,),
            to_state=STATE_CLOSED if once else STATE_ARMED,
            at=now,
            reason="alert_sent",
            finished=once,
            unexpired_at=now,
        )
        if not moved:
            return False
        self._store.record(alert.alert_id, plan=_progress(alert.phase, now, alert.sent, text))
        logger.info("telegram_alert_sent", kind=alert.args.kind.value, repeat=not once)
        return not once

    def _event_text(self, alert: ArmedAlert, event: AlertEvent) -> str:
        args = alert.args
        coin = args.coin
        if args.kind is AlertKind.PRICE_CROSS:
            assert args.price is not None
            verb = "rose to" if args.direction == "above" else "dropped to"
            head = f"🔔 {coin} {verb} {usd(args.price)}"
        elif args.kind in {AlertKind.VOLUME_SPIKE, AlertKind.VOLUME_DRY}:
            reading = event.volume
            what = "volume spike" if args.kind is AlertKind.VOLUME_SPIKE else "volume dried up"
            timeframe = self._watcher.volume_timeframe(args)
            head = f"🔔 {coin} {what}"
            if reading is not None:
                head += (
                    f": {reading.ratio:.1f}x its {self._params.volume_lookback}-candle average "
                    f"on the {timeframe} candle"
                )
        else:
            level = event.level
            timeframe = self._watcher.level_timeframe(args)
            if level is None:
                head = f"🔔 {coin} at a {timeframe} level"
            else:
                swing = "swing low" if level.which == "support" else "swing high"
                head = (
                    f"🔔 {coin} at {level.which} {usd(level.price)} "
                    f"({timeframe} {swing}, {level.distance_percent:.2f}% away)"
                )
        if args.volume_condition == "slows":
            head += " and volume slowed"
        elif args.volume_condition == "spikes":
            head += " and volume spiked"
        lines = [head, f"Price {usd(event.price)} at {clock(event.at)}"]
        if args.repeat:
            lines.append(
                f"Watching again (at most once every {self._cooldown_minutes(args)} min) "
                f"until {clock(alert.expires_at)}."
            )
        else:
            lines.append("Alert done.")
        return "\n".join(lines)

    # ------------------------------------------------------------ list / cancel

    def list_lines(self) -> list[str]:
        lines: list[str] = []
        for row in self._rows.open_rows(self._org):
            words = self._row_words(row)
            if words is not None:
                lines.append(f"- {words}")
        return lines

    def cancel(self, coin: str | None) -> str:
        """Cancel open alerts (one coin, or all). The text names them, or is empty."""

        done: list[str] = []
        for row in self._rows.open_rows(self._org, coin=coin):
            if self._cancel_row(row):
                done.append(self._row_words(row) or row.coin)
        if not done:
            return ""
        if len(done) == 1:
            return f"Cancelled alert: {done[0]}"
        return "Cancelled alerts:\n" + "\n".join(f"- {words}" for words in done)

    @staticmethod
    def is_callback(data: str | None) -> bool:
        return parse_cancel_callback(data) is not None

    def handle_callback(self, *, message_id: str | None, callback_query_id: str, data: str) -> None:
        alert_id = parse_cancel_callback(data)
        row = None if alert_id is None else self._rows.get(alert_id, organization_id=self._org)
        if row is None:
            self._replier.answer_callback(callback_query_id=callback_query_id, text="Not found.")
            return
        if row.state != STATE_ARMED or not self._cancel_row(row):
            done = "sent" if row.state == STATE_CLOSED else row.state
            self._replier.answer_callback(
                callback_query_id=callback_query_id, text=f"Already {done}."
            )
            return
        self._replier.answer_callback(callback_query_id=callback_query_id, text="Cancelled.")
        if message_id:
            self._replier.edit(
                message_id=message_id, text=f"Cancelled alert: {self._row_words(row) or row.coin}"
            )

    def _cancel_row(self, row: AlertRow) -> bool:
        self._watcher.forget(row.alert_id)
        return self._store.transition(
            row.alert_id,
            organization_id=self._org,
            from_states=(STATE_ARMED,),
            to_state=STATE_CANCELLED,
            at=self._clock(),
            reason="owner_cancelled",
            finished=True,
        )

    def _row_words(self, row: AlertRow) -> str | None:
        try:
            args = args_from_payload(row.parsed)
        except ValueError:
            return None
        words = self._words(args)
        if args.repeat:
            words += ", every time"
        if row.expires_at is not None:
            words += f", until {clock(row.expires_at)}"
        return words

    # ------------------------------------------------------------ lifecycle

    def set_active(self, active: bool) -> None:
        """Feed and watches only on the Telegram lease holder (kill switch off)."""

        if active == self._active:
            return
        self._active = active
        if active:
            self._watcher.feed.start()
            return
        self._watcher.forget_all()
        try:
            self._watcher.feed.stop()
        except Exception:
            logger.warning("telegram_alert_feed_stop_failed", exc_info=True)

    def sweep_expired(self) -> int:
        now = self._clock()
        expired = 0
        for row in self._rows.due_expired(self._org, now=now):
            self._watcher.forget(row.alert_id)
            if self._store.transition(
                row.alert_id,
                organization_id=self._org,
                from_states=(STATE_ARMED,),
                to_state=STATE_EXPIRED,
                at=now,
                reason="expired",
                finished=True,
            ):
                expired += 1
                words = self._row_words(row) or row.coin
                sent = int(((row.plan or {}).get("alert") or {}).get("sent") or 0)
                tail = "" if not sent else f" (sent {sent} time{'s' if sent > 1 else ''})"
                self._replier.send(text=f"Alert ended: {words}{tail}")
        return expired

    def ensure_watching(self) -> int:
        """Resume armed, unexpired alerts this process is not watching (restart, lease
        moved), with their phase and cooldown; refresh level charts. One that cannot be
        read back is marked failed and the owner is told."""

        now = self._clock()
        resumed = 0
        for row in self._rows.armed_rows(self._org, now=now):
            if self._watcher.watching(row.alert_id):
                continue
            alert = _resume(row)
            if alert is not None:
                self._watcher.watch(alert)
                resumed += 1
                continue
            if self._store.transition(
                row.alert_id,
                organization_id=self._org,
                from_states=(STATE_ARMED,),
                to_state=STATE_FAILED,
                at=now,
                reason="watch_lost",
                finished=True,
            ):
                self._replier.send(
                    text=f"Stopped watching an alert on {row.coin}: the bot restarted and could "
                    "not read it back. Send it again if you still want it."
                )
        for alert in self._watcher.watched():
            if alert.args.kind is AlertKind.LEVEL_TOUCH:
                self._watcher.levels.refresh(
                    alert.args.instrument, self._watcher.level_timeframe(alert.args)
                )
        return resumed


def _progress(
    phase: str, last_sent_at: datetime | None, sent: int, last_message: str | None
) -> dict[str, object]:
    return {
        "alert": {
            "phase": phase,
            "last_sent_at": None if last_sent_at is None else last_sent_at.isoformat(),
            "sent": sent,
            "last_message": last_message,
        }
    }


def _resume(row: AlertRow) -> ArmedAlert | None:
    if row.expires_at is None:
        return None
    try:
        args = args_from_payload(row.parsed)
    except ValueError:
        return None
    if args.kind is AlertKind.PRICE_CROSS and (
        args.price is None or args.direction not in {"above", "below"}
    ):
        return None
    progress = (row.plan or {}).get("alert") or {}
    last = progress.get("last_sent_at")
    try:
        last_sent_at = None if not last else datetime.fromisoformat(str(last))
    except ValueError:
        return None
    phase = progress.get("phase")
    return ArmedAlert(
        alert_id=row.alert_id,
        args=args,
        armed_at=row.armed_at or row.received_at,
        expires_at=row.expires_at,
        phase=phase if phase in {PHASE_WAITING, PHASE_REARM} else PHASE_WAITING,
        last_sent_at=last_sent_at,
        sent=int(progress.get("sent") or 0),
    )


def build_alert_hook(
    settings: Settings,
    session_factory: sessionmaker[Session],
    *,
    replier: Replier,
    organization_id: UUID,
) -> AlertHook | None:
    if not settings.telegram_market_alerts_enabled:
        return None
    return AlertHook(
        settings=settings,
        session_factory=session_factory,
        replier=replier,
        organization_id=organization_id,
    )
