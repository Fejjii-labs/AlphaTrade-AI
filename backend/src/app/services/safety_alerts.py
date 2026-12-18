"""Send safety alerts through the existing Telegram delivery path.

Kill-switch arming, backfill and stale-loss alerts, repeated degraded or
refused cycles, clock skew, an arming refusal, and a missing worker or
exit-monitor heartbeat all use ``telegram_bot_token`` and
``telegram_chat_id``. No new secret is added. The message never includes a
secret or a P&L amount. A repeated dedup key inside the cooldown does not
send again.

Delivery is queued on the caller's session and flushed after commit, so a
rolled-back close does not notify and a Telegram call does not hold the
transaction open. A rollback logs the dropped alert at error. An observed
monitor alert (not a kill-switch activation) can still be sent after that
rollback, because the condition already happened. Global-setting and
fail-closed pages from ``KillSwitchService.evaluate`` are not sent while a
transaction is open. They are sent after that transaction ends, including
after rollback, because the condition already happened. A committed
activation whose Telegram send fails is logged at error and left marked
unsent. The next health check or worker boot retries that version once
it can be sent, and does not send the same version again. The HTTP send
timeout is at most 5 seconds.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Literal

import structlog
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.guardrails.redaction import redact_text
from app.providers.alert_delivery.base import AlertDeliveryPayload
from app.providers.alert_delivery.telegram import TelegramAlertDeliveryProvider
from app.services.paper_exit_monitor import ExitMonitorAlert

logger = structlog.get_logger(__name__)

_QUEUE_KEY = "alphatrade_safety_alerts"
_HOOKS_KEY = "alphatrade_safety_alert_hooks"
_SAFE_FIELDS = frozenset(
    {
        "account_id",
        "code",
        "command_id",
        "component",
        "consecutive_trips",
        "cycles",
        "dedup_key",
        "elapsed_seconds",
        "error",
        "exit_origin",
        "grace_seconds",
        "health_state",
        "heartbeat_age_seconds",
        "net_loss",
        "organization_id",
        "reason",
        "refusal",
        "refused",
        "severity",
        "skew_seconds",
        "source",
        "status",
        "threshold_seconds",
        "trusted_source",
        "until",
    }
)
_KILL_SWITCH_SOURCES = frozenset(
    {
        "manual",
        "global_setting",
        "drawdown",
        "account_equity_stop",
        "account_equity_stop_missed_snapshot",
        "account_equity_stop_carried_baseline",
        "breaker",
        "fail_closed",
        "exit_monitor",
        "demo_protection",
        "system",
    }
)
_COOLDOWN_SECONDS = {
    "daily_loss_limit_reached": 86400,
    "backfill_loss": 86400,
    "stale_live_loss": 86400,
    "degraded_repeat": 900,
    "clock_skew": 900,
    "clock_untrusted": 900,
    "worker_heartbeat_missing": 900,
    "worker_heartbeat_stale": 900,
    "arming_refused": 900,
    "kill_switch_activated": 900,
    "demo_trade_protection_failed": 900,  # re-sent every 15 min while it keeps failing
    "demo_reconcile_window_full": 3600,  # at most one page an hour while it stays full
    "demo_equity_unreadable": 3600,  # per account; also kept durably in demo_risk_v2
    "exit_monitor_heartbeat_missing": 900,
    "exit_monitor_heartbeat_stale": 900,
    "worker_config_degraded": 6 * 3600,
    "market_data_banned": 900,
    "market_data_starved": 1800,
    "market_source_failover_active": 1,  # its cooldown lives in market_ban_visibility
    "market_source_failover_ended": 1,  # sent only as the answer to a delivered switch page
    "worker_memory_watchdog_repeat": 900,
    "worker_unclean_exit": 900,
    "blofin_demo_mirror_page_cap": 6 * 3600,
    "blofin_live_window_skipped": 6 * 3600,
    "blofin_live_key_expiring": 20 * 3600,  # at most one reminder a day
    "blofin_live_key_refused": 6 * 3600,  # paged once per refusal reason, then every 6 h
    "database_storage_high": 6 * 3600,
    "worker_component_failing": 1800,
    "worker_component_recovered": 1,  # sent only after a delivered failing page
    "account_equity_stop_sweep_stale": 900,
    "account_equity_stop_sweep_missing": 900,
    "account_equity_stop_sweep_failed": 900,
    "account_equity_stop_orphan_breaker_rows": 6 * 3600,
}
_DEFAULT_COOLDOWN_SECONDS = 900
TELEGRAM_SAFETY_MANDATORY_CODES: frozenset[str] = frozenset(
    {
        "kill_switch_activated",
        "demo_trade_protection_failed",
        "demo_reconcile_window_full",
        "demo_equity_unreadable",
        "blofin_live_key_refused",
        "backfill_loss",
        "stale_live_loss",
        "account_equity_stop_sweep_stale",
        "account_equity_stop_sweep_missing",
        "account_equity_stop_sweep_failed",
        "account_equity_stop_orphan_breaker_rows",
    }
)
TELEGRAM_SAFETY_DEFAULT_CODES: frozenset[str] = frozenset(
    {
        "worker_heartbeat_missing",
        "worker_heartbeat_stale",
        "worker_heartbeat_incident",
        "worker_heartbeat_recovered",
        "worker_database_unreachable",
        "worker_database_recovered",
        "worker_blofin_demo_unreachable",
        "worker_blofin_demo_recovered",
        "exit_monitor_heartbeat_missing",
        "exit_monitor_heartbeat_stale",
        "exit_monitor_heartbeat_incident",
        "exit_monitor_heartbeat_recovered",
        "worker_config_degraded",
        "market_data_banned",
        "market_data_starved",
        "market_source_failover_active",
        "market_source_failover_ended",
        "worker_memory_watchdog_repeat",
        "worker_unclean_exit",
        "daily_loss_limit_reached",
        "blofin_demo_mirror_page_cap",
        "blofin_live_window_skipped",
        "blofin_live_key_expiring",
        "database_storage_high",
        "worker_component_failing",
        "worker_component_recovered",
        # The owner's Take/Skip rating on a confirmed SFP setup (the bot trades it on demo).
        "sfp_spotter_setup",
        # Stepped-exit take-profit fill or stop move on a bot demo trade
        # (services/demo_ladder_telegram.py); switchable in Settings -> Alerts.
        "demo_trade_update",
        # SFP forward test stopped (services/sfp_forward_test.py); once per start date.
        "sfp_forward_test_stopped",
        "stop_hit",
        "tp_hit",
        "kill_switch_deactivated",
    }
)
TELEGRAM_SAFETY_LOGS_ONLY_CODES: frozenset[str] = frozenset(
    {
        "degraded_repeat",
        "clock_skew",
        "clock_untrusted",
        "arming_refused",
    }
)
TELEGRAM_SAFETY_OPTIONAL_CODES: frozenset[str] = frozenset(
    {
        "paper_trade_opened",
        "paper_trade_closed",
        "demo_trade_opened",
        "demo_trade_closed",
        "demo_daily_summary",
        "loss_review_weekly",
        "loss_review_daily",
    }
)
TELEGRAM_SAFETY_KNOWN_CODES: frozenset[str] = (
    TELEGRAM_SAFETY_MANDATORY_CODES
    | TELEGRAM_SAFETY_DEFAULT_CODES
    | TELEGRAM_SAFETY_LOGS_ONLY_CODES
    | TELEGRAM_SAFETY_OPTIONAL_CODES
)
_AMOUNT = re.compile(
    r"(?i)\b(?:net[_\s-]?pnl|pnl|p&l|profit|loss amount)\b\s*[:=]?\s*-?\d+(?:\.\d+)?"
)

_LOCK = threading.Lock()
# Last send per dedup key, shared by every worker thread. Keys include trade
# and command ids, so entries past the longest cooldown are dropped (they can
# no longer suppress anything) and the map is capped; dropping a live entry
# early can only repeat an alert, never hide one.
_SENT: dict[str, datetime] = {}
_SENT_MAX = 2048
_SENT_PRUNE_AT = 256
# One thread keeps background pages in order; each HTTP attempt times out within 5 s.
_BACKGROUND: ThreadPoolExecutor | None = None
# Dedup keys queued on the background thread and not yet finished.
_PENDING: set[str] = set()


def reset_safety_alert_dedup() -> None:
    """Forget in-process dedup state. Tests call this between cases."""

    with _LOCK:
        _SENT.clear()
        _PENDING.clear()
    from app.services.risk.kill_switch import reset_kill_switch_retry_window

    reset_kill_switch_retry_window()


_HEADLINES: dict[str, str] = {
    "kill_switch_activated": "⛔ Kill switch on: trading paused",
    "kill_switch_deactivated": "✅ Kill switch off: trading resumed",
    "backfill_loss": "⚠️ A late trade close recorded a loss",
    "stale_live_loss": "⚠️ A stale trade recorded a loss",
    "account_equity_stop_sweep_stale": "⚠️ Equity stop check is late",
    "account_equity_stop_sweep_missing": "⚠️ Equity stop check is not running",
    "account_equity_stop_sweep_failed": "⚠️ Equity stop check failed",
    "account_equity_stop_orphan_breaker_rows": "⚠️ Equity stop records need a look",
    "demo_equity_unreadable": "⚠️ Demo equity cannot be read",
    "worker_heartbeat_missing": "⚠️ The bot is not responding",
    "worker_heartbeat_stale": "⚠️ The bot is responding slowly",
    "exit_monitor_heartbeat_missing": "⚠️ The exit monitor is not responding",
    "exit_monitor_heartbeat_stale": "⚠️ The exit monitor is responding slowly",
    "worker_config_degraded": "⚠️ Bot settings problem",
    "market_data_banned": "⚠️ Market data is blocked",
    "market_data_starved": "⚠️ Market data reads are being refused",
    "market_source_failover_active": "⚠️ Market data switched to Bybit",
    "market_source_failover_ended": "✅ Market data is back on Binance",
    "worker_memory_watchdog_repeat": "⚠️ The bot restarted to free memory",
    "worker_unclean_exit": "⚠️ The bot restarted unexpectedly",
    "blofin_demo_mirror_page_cap": "⚠️ BloFin history read limit reached",
    "blofin_live_key_refused": "⚠️ Live BloFin journal key refused",
    "blofin_live_window_skipped": "⚠️ Live BloFin journal skipped a window",
    "blofin_live_key_expiring": "🔑 Real-money journal key expires soon",
    "stop_hit": "🛑 Stop hit",
    "tp_hit": "🎯 Take-profit hit",
}
# Why a kill switch went on, in plain words. ``source`` is a fixed token.
_KILL_SWITCH_WHY: dict[str, str] = {
    "manual": "It was switched on by hand.",
    "drawdown": "The drawdown limit was reached.",
    "account_equity_stop": "The account equity stop was reached.",
    "account_equity_stop_missed_snapshot": (
        "The start-of-day equity snapshot was missed and there was no recent reading to "
        "use instead. This is a missed snapshot, not a measured loss. Check that the "
        "worker is running before you turn it off."
    ),
    "account_equity_stop_carried_baseline": (
        "The account equity stop was reached. The day's first check came late, so the loss "
        "was measured from the last equity reading before 00:00 UTC."
    ),
    "breaker": "A safety breaker tripped.",
    "exit_monitor": "The exit monitor found a problem with an open trade.",
    "demo_protection": (
        "The bot could not confirm the stop-loss and take-profit on an open demo trade."
    ),
    "system": "A safety check switched it on.",
}
# Plain labels for the few fields worth showing. Identifiers, dedup keys,
# component names and internal codes are never shown.
_FIELD_LABELS: dict[str, str] = {
    "consecutive_trips": "Times in a row",
    "cycles": "Cycles",
    "elapsed_seconds": "Seconds since last sign of life",
    "heartbeat_age_seconds": "Seconds since last sign of life",
    "threshold_seconds": "Limit (seconds)",
    "grace_seconds": "Grace period (seconds)",
    "skew_seconds": "Clock difference (seconds)",
    "until": "Until",
    "health_state": "Status",
    "status": "Status",
    "reason": "Reason",
    "error": "Error",
    "exit_origin": "Exit",
}


# Reasons and states that arrive as a fixed token, in the owner's words.
_REASON_WORDS: dict[str, str] = {
    "http_418": "Binance blocked this server",
    "http_429": "Binance asked this server to slow down",
}
_STATUS_WORDS: dict[str, str] = {
    "on_backup": "using the Bybit backup",
    "on_primary": "back on Binance",
    "banned": "blocked",
    "starved": "read limit reached",
}


def _plain(value: str) -> str:
    return redact_text(value).replace("_", " ").strip()[:160]


def _local_until(value: str, *, now: datetime | None = None) -> str:
    """``2026-12-07T08:41:00+00:00`` -> ``09:41 CET`` (``Tue 09:41 CET`` on another day).

    Same zone as the other Telegram messages. A value that is not a timestamp is shown
    as plain text, never raw.
    """

    from app.candidate_alerts.content import ALERT_TIMEZONE

    try:
        moment = datetime.fromisoformat(value.strip())
    except ValueError:
        return _plain(value)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    local = moment.astimezone(ALERT_TIMEZONE)
    today = (now or datetime.now(UTC)).astimezone(ALERT_TIMEZONE).date()
    layout = "%H:%M %Z" if local.date() == today else "%a %H:%M %Z"
    return local.strftime(layout)


def _field_text(key: str, value: str) -> str:
    if key == "until":
        return _local_until(value)
    if key == "reason":
        return _REASON_WORDS.get(value.strip(), _plain(value))
    if key == "status":
        return _STATUS_WORDS.get(value.strip(), _plain(value))
    return _plain(value)


def safety_alert_message(
    *,
    code: str,
    message: str,
    fields: Mapping[str, str],
) -> str:
    """Short plain text for Telegram: a headline, what happened, what it means.

    No ids, dedup keys, component names or codes. Unknown fields and amounts
    are dropped, and secrets are redacted.
    """

    headline = _HEADLINES.get(code) or "⚠️ " + code.replace("_", " ").capitalize()
    lines = [headline]
    if code == "kill_switch_activated":
        why = _KILL_SWITCH_WHY.get(str(fields.get("source", "")))
        if why:
            lines.append(why)
    body = redact_text(message).strip()[:500]
    if body:
        lines.append(body)
    if fields.get("net_loss") == "true" and code not in {"backfill_loss", "stale_live_loss"}:
        lines.append("Result: loss")
    for key, label in _FIELD_LABELS.items():
        value = fields.get(key)
        if isinstance(value, str) and value.strip():
            lines.append(f"{label}: {_field_text(key, value)}")
    return _AMOUNT.sub("[redacted]", "\n".join(lines))


def telegram_safety_configured(settings: Settings) -> bool:
    """True when the existing bot token and chat id are both set."""

    return bool(settings.telegram_bot_token.strip() and settings.telegram_chat_id.strip())


def effective_telegram_safety_allowlist(settings: Settings) -> frozenset[str]:
    """Mandatory and default codes plus case-normalized env extras."""

    extras = {item.lower() for item in settings.telegram_safety_alert_allowlist}
    return TELEGRAM_SAFETY_MANDATORY_CODES | TELEGRAM_SAFETY_DEFAULT_CODES | extras


def validate_telegram_safety_extra_allowlist(codes: list[str]) -> None:
    """Reject unknown or logs-only codes in ``TELEGRAM_SAFETY_ALERT_ALLOWLIST``."""

    for code in codes:
        normalized = code.lower()
        if normalized not in TELEGRAM_SAFETY_KNOWN_CODES:
            raise ValueError(f"Unknown telegram safety alert code: {code}")
        if normalized in TELEGRAM_SAFETY_LOGS_ONLY_CODES:
            raise ValueError(
                f"Telegram safety alert code {code} is logs-only and cannot be allowlisted"
            )


def safety_alert_telegram_allowed(settings: Settings, code: str) -> bool:
    """True when this safety-alert code may be sent to Telegram."""

    normalized = code.lower()
    if normalized in TELEGRAM_SAFETY_LOGS_ONLY_CODES:
        return False
    return normalized in effective_telegram_safety_allowlist(settings)


def deliver_safety_alert(
    settings: Settings,
    alert: ExitMonitorAlert,
    *,
    now: datetime | None = None,
    failure_log: Literal["warning", "error"] = "warning",
) -> bool:
    """Send one alert. False when it is deduped, unconfigured, or refused.

    The provider reuses ``telegram_bot_token`` and ``telegram_chat_id``.
    The enable flags are bypassed so a safety alert is not dropped only
    because the general Telegram product flag is off. A missing token or
    chat id still skips the send.
    """

    moment = now or datetime.now(UTC)
    key = alert.fields.get("dedup_key") or alert.code
    if _recently_sent(key, moment, _cooldown(alert.code)):
        return False
    if not safety_alert_telegram_allowed(settings, alert.code):
        logger.info("safety_alert_telegram_suppressed", code=alert.code)
        return False
    if not telegram_safety_configured(settings):
        logger.warning("safety_alert_telegram_unconfigured", code=alert.code)
        return False
    if alert.telegram_verbatim:
        text = alert.message
    else:
        text = safety_alert_message(code=alert.code, message=alert.message, fields=alert.fields)
    payload = AlertDeliveryPayload(
        alert_id=key[:120],
        organization_id=alert.fields.get("organization_id") or "system",
        alert_type=alert.code[:80],
        severity=alert.severity,
        message=text,
        dedup_key=key[:200],
        # The text above is already the whole message.
        use_message_verbatim=True,
        reply_markup=alert.telegram_reply_markup,
    )
    result = TelegramAlertDeliveryProvider(settings).deliver(payload, bypass_enable_check=True)
    if not result.success:
        log = logger.error if failure_log == "error" else logger.warning
        log(
            "safety_alert_telegram_failed",
            code=alert.code,
            skipped=result.skipped,
        )
        return False
    _remember(key, moment)
    return True


def kill_switch_source(source: str) -> str:
    """A source token safe to put in a Telegram message."""

    token = source.strip().lower()
    if token in _KILL_SWITCH_SOURCES:
        return token
    return "system"


def build_kill_switch_alert(
    *,
    source: str,
    organization_id: str,
    dedup_key: str,
) -> ExitMonitorAlert:
    """One kill-switch page. The text has no secret and no P&L amount.

    ``source`` is a fixed token (manual, global setting, drawdown, the other
    breaker and demo paths, or fail-closed). The caller's free-text reason is
    not copied. It can contain an amount or a secret.
    """

    token = kill_switch_source(source)
    if token == "global_setting":
        message = "Global kill switch is active. New entries are refused."
    elif token == "fail_closed":
        message = "Kill switch state could not be read. New entries are refused."
    else:
        message = "New trades are blocked until you turn it off."
    org = organization_id.strip()
    if not org:
        org = "system"
    return ExitMonitorAlert(
        code="kill_switch_activated",
        severity="critical",
        message=message,
        fields={
            "source": token,
            "organization_id": org[:64],
            "component": "kill_switch",
            "refusal": "kill_switch",
            "dedup_key": dedup_key[:200],
        },
    )


def notify_kill_switch_activation(
    settings: Settings,
    *,
    source: str,
    organization_id: str,
    version: int | None = None,
    now: datetime | None = None,
) -> bool:
    """Send one kill-switch page outside a database transaction.

    Global-setting and fail-closed observations use this. A successful
    ``activate`` queues instead, and sends only after commit.
    """

    token = kill_switch_source(source)
    org = organization_id.strip() or "system"
    if token == "global_setting":
        key = "kill_switch_activated:global_setting"
    elif version is None:
        key = f"kill_switch_activated:{token}:{org}"
    else:
        key = f"kill_switch_activated:{token}:{org}:{version}"
    alert = build_kill_switch_alert(source=token, organization_id=org, dedup_key=key)
    moment = now or datetime.now(UTC)
    if not telegram_safety_configured(settings):
        if not _recently_sent(key, moment, _cooldown(alert.code)):
            logger.warning("safety_alert_telegram_unconfigured", code=alert.code)
            _remember(key, moment)
        return False
    return deliver_safety_alert(settings, alert, now=moment)


def queue_kill_switch_deactivation(
    session: Session,
    settings: Settings,
    *,
    organization_id: str,
    version: int,
) -> None:
    """Queue the "trading resumed" page for one committed deactivation."""

    org = organization_id.strip() or "system"
    queue_safety_alert(
        session,
        settings,
        ExitMonitorAlert(
            code="kill_switch_deactivated",
            severity="info",
            message="New trades are allowed again.",
            fields={"dedup_key": f"kill_switch_deactivated:{org}:{version}"[:200]},
        ),
    )


def queue_kill_switch_activation(
    session: Session,
    settings: Settings,
    *,
    source: str,
    organization_id: str,
    version: int,
) -> None:
    """Queue a page for one committed activation. A rollback must not send it."""

    token = kill_switch_source(source)
    org = organization_id.strip() or "system"
    key = f"kill_switch_activated:{token}:{org}:{version}"
    queue_safety_alert(
        session,
        settings,
        build_kill_switch_alert(source=token, organization_id=org, dedup_key=key),
    )


def queue_safety_alert(session: Session, settings: Settings, alert: ExitMonitorAlert) -> None:
    """Hold one alert until the caller commits. A rollback must not send it."""

    pending = session.info.setdefault(_QUEUE_KEY, [])
    if isinstance(pending, list):
        pending.append((settings, alert))
    _bind_safety_alert_hooks(session)


def deliver_queued_safety_alerts(session: Session) -> None:
    """Send alerts queued on this session. Call this only after commit."""

    pending = session.info.pop(_QUEUE_KEY, [])
    if not isinstance(pending, list):
        return
    for item in pending:
        if not isinstance(item, tuple) or len(item) != 2:
            continue
        settings, alert = item
        if not isinstance(settings, Settings) or not isinstance(alert, ExitMonitorAlert):
            continue
        if alert.background:
            _submit_background(settings, alert)
            continue
        sent = False
        try:
            sent = deliver_safety_alert(settings, alert, failure_log="error")
        except Exception as exc:
            logger.error(
                "safety_alert_telegram_failed",
                code=alert.code,
                error=redact_text(str(exc))[:200],
            )
        _note_committed_kill_switch_delivery(session, alert, delivered=sent)


def discard_queued_safety_alerts(session: Session) -> None:
    """Drop queued alerts after a rollback and log each one at error.

    The log is the record that a database failure did not send the page.
    This function does not send. A rolled-back kill-switch activation did
    not happen. Observed monitor alerts are sent by
    :func:`deliver_observed_alert_outside_transaction`.
    """

    pending = session.info.pop(_QUEUE_KEY, [])
    if not isinstance(pending, list):
        return
    for item in pending:
        if not isinstance(item, tuple) or len(item) != 2:
            continue
        _settings, alert = item
        if not isinstance(alert, ExitMonitorAlert):
            continue
        logger.error("safety_alert_discarded_with_rollback", code=alert.code)


def deliver_safety_alert_in_background(
    settings: Settings, alert: ExitMonitorAlert, *, now: datetime | None = None
) -> bool:
    """Queue one alert on the background thread, outside any transaction.

    False when it is refused, unconfigured, recently sent, or already queued for
    its dedup key, so a burst of identical events queues one send.
    """

    key = str(alert.fields.get("dedup_key") or alert.code)
    if not safety_alert_telegram_allowed(settings, alert.code):
        return False
    if not telegram_safety_configured(settings):
        return False
    if _recently_sent(key, now or datetime.now(UTC), _cooldown(alert.code)):
        return False
    with _LOCK:
        if key in _PENDING:
            return False
        _PENDING.add(key)
    _submit_background(settings, alert, pending_key=key, now=now)
    return True


def _submit_background(
    settings: Settings,
    alert: ExitMonitorAlert,
    *,
    pending_key: str | None = None,
    now: datetime | None = None,
) -> None:
    global _BACKGROUND
    with _LOCK:
        if _BACKGROUND is None:
            _BACKGROUND = ThreadPoolExecutor(max_workers=1, thread_name_prefix="telegram-alert")
        executor = _BACKGROUND
    try:
        executor.submit(_deliver_background, settings, alert, pending_key, now)
    except RuntimeError:  # interpreter shutdown
        _forget_pending(pending_key)
        logger.warning("safety_alert_background_unavailable", code=alert.code)


def _deliver_background(
    settings: Settings,
    alert: ExitMonitorAlert,
    pending_key: str | None = None,
    now: datetime | None = None,
) -> None:
    key = str(alert.fields.get("dedup_key") or alert.code)
    sent = _recently_sent(key, now or datetime.now(UTC), _cooldown(alert.code))
    try:
        sent = deliver_safety_alert(settings, alert, now=now) or sent
    except Exception as exc:
        logger.warning(
            "safety_alert_telegram_failed",
            code=alert.code,
            error=redact_text(str(exc))[:200],
        )
    finally:
        _forget_pending(pending_key)
    if sent and alert.on_delivered is not None:
        try:
            alert.on_delivered()
        except Exception as exc:
            logger.warning(
                "safety_alert_delivered_hook_failed",
                code=alert.code,
                error_type=type(exc).__name__,
            )


def _forget_pending(key: str | None) -> None:
    if key is None:
        return
    with _LOCK:
        _PENDING.discard(key)


def deliver_observed_alert_outside_transaction(
    settings: Settings,
    alert: ExitMonitorAlert,
) -> bool:
    """Send an alert whose database write rolled back.

    Use this for a condition that already happened, such as a repeated
    degraded exit-monitor cycle. Do not use it for a kill-switch activation
    that rolled back with the transaction.
    """

    logger.error("safety_alert_unpersisted", code=alert.code)
    try:
        return deliver_safety_alert(settings, alert)
    except Exception as exc:
        logger.error(
            "safety_alert_telegram_failed",
            code=alert.code,
            error=redact_text(str(exc))[:200],
        )
        return False


def _bind_safety_alert_hooks(session: Session) -> None:
    """Send after commit. Log at error after rollback. Bind once per session."""

    if not isinstance(session, Session):
        return
    if session.info.get(_HOOKS_KEY):
        return
    session.info[_HOOKS_KEY] = True

    def _after_commit(sess: Session) -> None:
        try:
            deliver_queued_safety_alerts(sess)
        except Exception as exc:
            logger.error(
                "safety_alert_telegram_failed",
                error=redact_text(str(exc))[:200],
            )

    def _after_rollback(sess: Session) -> None:
        discard_queued_safety_alerts(sess)

    event.listen(session, "after_commit", _after_commit)
    event.listen(session, "after_rollback", _after_rollback)


def _cooldown(code: str) -> timedelta:
    return timedelta(seconds=_COOLDOWN_SECONDS.get(code, _DEFAULT_COOLDOWN_SECONDS))


def kill_switch_page_recently_sent(key: str, now: datetime) -> bool:
    """True when this process already sent this kill-switch version."""

    return _recently_sent(key, now, _cooldown("kill_switch_activated"))


def _kill_switch_dedup_parts(alert: ExitMonitorAlert) -> tuple[str, int] | None:
    key = str(alert.fields.get("dedup_key") or "")
    prefix = "kill_switch_activated:"
    if not key.startswith(prefix):
        return None
    try:
        _source, organization_id, version_text = key[len(prefix) :].split(":", 2)
    except ValueError:
        return None
    if not organization_id or not version_text.isdigit():
        return None
    return organization_id, int(version_text)


def _note_committed_kill_switch_delivery(
    session: Session,
    alert: ExitMonitorAlert,
    *,
    delivered: bool,
) -> None:
    """Mark a committed activation sent after Telegram accepts it.

    A failed send stays ``unsent`` so the next check can retry that version.
    A send this process already recorded is marked sent too, so a restart
    after the cooldown does not page the same version again.
    """

    if alert.code != "kill_switch_activated":
        return
    moment = datetime.now(UTC)
    key = str(alert.fields.get("dedup_key") or "")
    if not delivered and not _recently_sent(key, moment, _cooldown(alert.code)):
        return
    parsed = _kill_switch_dedup_parts(alert)
    if parsed is None:
        return
    organization_id, version = parsed
    from app.services.risk.kill_switch import mark_kill_switch_alert_sent

    mark_kill_switch_alert_sent(
        session,
        organization_id=organization_id,
        version=version,
        now=moment,
    )


def _recently_sent(key: str, now: datetime, cooldown: timedelta) -> bool:
    moment = _aware(now)
    with _LOCK:
        previous = _SENT.get(key)
    if previous is None:
        return False
    return moment - previous < cooldown


def _remember(key: str, now: datetime) -> None:
    moment = _aware(now)
    with _LOCK:
        _SENT[key] = moment
        if len(_SENT) > _SENT_PRUNE_AT:
            _prune_sent(moment)


def _prune_sent(moment: datetime) -> None:
    """Drop expired keys, then the oldest beyond ``_SENT_MAX``. Caller holds ``_LOCK``."""
    longest = timedelta(seconds=max(_DEFAULT_COOLDOWN_SECONDS, *_COOLDOWN_SECONDS.values()))
    for key in [key for key, sent in _SENT.items() if moment - sent >= longest]:
        del _SENT[key]
    excess = len(_SENT) - _SENT_MAX
    if excess > 0:
        for key in sorted(_SENT, key=_SENT.__getitem__)[:excess]:
            del _SENT[key]


def _aware(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)
