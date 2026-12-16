"""Read-only mirror of the owner's hand trades on the LIVE BloFin account.

Real money, GET only. Each cycle, in this order:

1. Gates (flag, complete ``BLOFIN_LIVE_READONLY_*`` credentials, pinned
   organization, paper posture). A closed gate returns before any database or
   venue call.
2. ``GET /api/v1/user/query-apikey``. The key must be provably read-only
   (``services/blofin_live_key_check.py``). Otherwise nothing else is read, a
   reason token is logged and Telegram is paged once per reason.
3. The shared journal mirror, parametrised for the live account.

The bot never trades here: this module imports no order, execution or
trading-provider code, and its only client is ``BloFinLiveReadOnlyClient``.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from threading import Event, Lock
from typing import TYPE_CHECKING, Any

import structlog

from app.core.config import ExecutionMode, Settings
from app.guardrails.redaction import redact_text
from app.providers.exchange.errors import (
    ExchangeAuthError,
    ExchangeRateLimitError,
    ExchangeUnavailableError,
)

if TYPE_CHECKING:
    from app.providers.exchange.blofin_live_readonly import BloFinLiveReadOnlyClient
    from app.schemas.live_mirror import LiveBalanceErrorToken
    from app.workers.paper_worker import CycleOutcome

logger = structlog.get_logger("workers.blofin_live_journal")

_BACKOFF_CAP_SECONDS = 900
_EXPIRY_WARNING = timedelta(days=7)
_WINDOW_STEP = timedelta(days=6)  # 7-day mirror window, one day of overlap
_WINDOW_SPAN = timedelta(days=7)
_WINDOW_RETRIES = 3  # per backfill window, then page once and move on


def live_owner_pin(settings: Settings) -> uuid.UUID | None:
    """The pinned organization id, or None. No organization is guessed."""
    raw = settings.blofin_live_journal_organization_id.strip()
    if not raw:
        return None
    try:
        return uuid.UUID(raw)
    except ValueError:
        return None


def live_gate_reason(settings: Settings) -> str | None:
    """Why the live journal must not run, or None. Pure; touches no I/O."""
    if not settings.blofin_live_journal_enabled:
        return "live_journal_disabled"
    if not settings.blofin_live_readonly_configured:
        return "live_credentials_required"
    if live_owner_pin(settings) is None:
        return "live_organization_unpinned"
    if (
        settings.execution_mode is not ExecutionMode.PAPER
        or settings.enable_real_trading
        or settings.real_trading_enabled
    ):
        return "paper_execution_required"
    return None


def build_live_client(settings: Settings) -> BloFinLiveReadOnlyClient:
    from app.providers.exchange.blofin_live_readonly import BloFinLiveReadOnlyClient

    return BloFinLiveReadOnlyClient(
        api_key=settings.blofin_live_readonly_api_key,
        api_secret=settings.blofin_live_readonly_api_secret,
        api_passphrase=settings.blofin_live_readonly_api_passphrase,
        timeout_seconds=settings.blofin_request_timeout_seconds,
        max_retries=settings.blofin_max_retries,
        rate_limit_requests_per_second=settings.blofin_rate_limit_requests_per_second,
    )


class BloFinLiveJournalCycle:
    """One supervised read-only tick. It never places or cancels orders."""

    def __init__(
        self,
        settings: Settings,
        *,
        clock: Callable[[], datetime] | None = None,
        client_factory: Callable[[Settings], Any] | None = None,
        session_factory: Callable[[], Any] | None = None,
        alert: Callable[[Settings, str, datetime], None] | None = None,
        expiry_alert: Callable[[Settings, datetime, datetime], None] | None = None,
    ) -> None:
        self.settings = settings.model_copy(deep=True)
        self._clock: Callable[[], datetime] = clock or (lambda: datetime.now(UTC))
        self._client_factory = client_factory or build_live_client
        self._session_factory = session_factory
        self._alert = alert or _page_key_refusal
        self._expiry_alert = expiry_alert or _page_key_expiring
        self._expiry_paged_on: str | None = None
        self._stop = Event()
        self._lock = Lock()
        self._failures = 0
        self._next_attempt: datetime | None = None
        self._attempted_at: datetime | None = None
        self._paged: set[str] = set()
        self._cursor: dict[str, datetime] | None = None
        self._full_read_at: datetime | None = None
        # End of the last current read that finished ok. None until the first one.
        self._last_ok_end: datetime | None = None
        # Backfill window ends still to read, newest first.
        self._queue: list[datetime] = []
        self._window_failures: dict[datetime, int] = {}

    def request_stop(self) -> None:
        self._stop.set()

    def __call__(self) -> CycleOutcome:
        from app.workers.paper_worker import CycleOutcome

        if self._stop.is_set():
            return CycleOutcome("stopped")
        reason = live_gate_reason(self.settings)
        if reason is not None:
            return CycleOutcome("skipped", error=reason)
        now = self._clock()
        if self._next_attempt is not None and now < self._next_attempt:
            return CycleOutcome("backing_off", error="live_journal_backoff")
        last = self._attempted_at
        interval = self.settings.blofin_live_journal_interval_seconds
        if last is not None and 0 <= (now - last).total_seconds() < interval:
            return CycleOutcome("ok")
        if not self._lock.acquire(blocking=False):
            return CycleOutcome("ok")
        try:
            self._attempted_at = now
            return self._cycle(now)
        finally:
            self._lock.release()

    def _cycle(self, now: datetime) -> CycleOutcome:
        from app.workers.paper_worker import CycleOutcome

        client = self._client_factory(self.settings)
        refusal = self._key_refusal(client)
        if refusal is not None:
            self._arm_backoff(now)
            # No balance was read: the card must not show the last figures as current.
            transient = refusal == "key_check_unavailable"
            self._record_balance_failure(now, "venue_unavailable" if transient else "key_refused")
            return CycleOutcome("degraded", error=refusal)
        session = self._new_session()
        try:
            org = live_owner_pin(self.settings)
            assert org is not None  # live_gate_reason checked the pin
            user_id = _owner_user(session, org)
            if user_id is None:
                logger.warning("blofin_live_journal_owner_unresolved")
                return CycleOutcome("skipped", error="live_owner_unresolved")
            ok = self._mirror(session, client, org, user_id, now)
            self._snapshot_balance(session, client, org, user_id, now)
        except Exception as exc:
            session.rollback()
            logger.warning("blofin_live_journal_cycle_failed", error_type=type(exc).__name__)
            self._arm_backoff(now)
            return CycleOutcome("degraded", error="live_journal_failed")
        finally:
            session.close()
        if not ok:
            return CycleOutcome("degraded", error="live_journal_incomplete")
        self._failures = 0
        self._next_attempt = None
        return CycleOutcome("ok")

    def _key_refusal(self, client: Any) -> str | None:
        """First read of every cycle. None only for a provably read-only key."""
        from app.providers.exchange.blofin_live_readonly import KEY_INFO_PATH
        from app.services.blofin_live_key_check import live_key_refusal

        try:
            data = client.request("GET", KEY_INFO_PATH, signed=True)
        except (ExchangeRateLimitError, ExchangeUnavailableError):
            logger.warning("blofin_live_key_check_unavailable")
            return "key_check_unavailable"  # fail closed, no page: transient
        except ExchangeAuthError:
            reason: str | None = "key_check_rejected"
        except Exception as exc:
            logger.warning("blofin_live_key_check_error", error_type=type(exc).__name__)
            reason = "key_info_unavailable"
        else:
            unbound_ok = self.settings.blofin_live_allow_unbound_key
            reason = live_key_refusal(data, allow_unbound=unbound_ok)
            if reason is None and unbound_ok and live_key_refusal(data) == "key_not_ip_bound":
                # Accepted by the owner's opt-in. Say so on every check.
                logger.warning("blofin_live_key_unbound", expires_after_days=90)
        if reason is None:
            self._warn_if_expiring(data)
            return None
        logger.error("blofin_live_key_refused", reason=reason)
        if reason not in self._paged:
            self._paged.add(reason)
            self._alert(self.settings, reason, self._clock())
        self._record_failed_cycle()
        return reason

    def _warn_if_expiring(self, data: Any) -> None:
        """Telegram once a day in the last 7 days before BloFin expires the key."""
        from app.services.blofin_live_key_check import key_expires_at

        expires = key_expires_at(data)
        now = self._clock()
        if expires is None or expires - now > _EXPIRY_WARNING:
            return
        days_left = max(0, (expires - now).days)
        logger.warning(
            "blofin_live_key_expiring", days_left=days_left, expires_on=expires.date().isoformat()
        )
        today = now.date().isoformat()
        if self._expiry_paged_on == today:
            return
        self._expiry_paged_on = today
        try:
            self._expiry_alert(self.settings, expires, now)
        except Exception as exc:
            logger.warning("blofin_live_key_expiry_alert_failed", error_type=type(exc).__name__)

    def _snapshot_balance(
        self, session: Any, client: Any, org: uuid.UUID, user_id: uuid.UUID, now: datetime
    ) -> None:
        """Store BloFin's own balance figures, or record that the read failed.

        A failure never affects the journal. On failure the last good figures stay and
        the row records the attempt time and a fixed error token (never exception text).
        """
        from app.providers.exchange.blofin_live_readonly import BALANCE_PATH
        from app.services.blofin_live_account import (
            balance_error_token,
            parse_live_balance,
            record_live_balance_failure,
            store_live_balance,
        )

        try:
            total, rows = parse_live_balance(client.request("GET", BALANCE_PATH, signed=True))
            store_live_balance(
                session,
                organization_id=org,
                user_id=user_id,
                captured_at=now,
                total_equity_usd=total,
                balances=rows,
            )
            session.commit()
            return
        except Exception as exc:
            session.rollback()
            error = balance_error_token(exc)
            logger.warning("blofin_live_balance_failed", error_type=type(exc).__name__, error=error)
        try:
            record_live_balance_failure(
                session, organization_id=org, user_id=user_id, attempted_at=now, error=error
            )
            session.commit()
        except Exception as exc:
            session.rollback()
            logger.warning("blofin_live_balance_status_unrecorded", error_type=type(exc).__name__)

    def _record_balance_failure(self, now: datetime, error: LiveBalanceErrorToken) -> None:
        """No balance read this cycle (key refused or unchecked). Best effort."""
        from app.services.blofin_live_account import record_live_balance_failure

        try:
            session = self._new_session()
        except Exception:
            return
        try:
            org = live_owner_pin(self.settings)
            user_id = _owner_user(session, org) if org is not None else None
            if org is None or user_id is None:
                return
            record_live_balance_failure(
                session,
                organization_id=org,
                user_id=user_id,
                attempted_at=now,
                error=error,
            )
            session.commit()
        except Exception as exc:
            session.rollback()
            logger.warning("blofin_live_balance_status_unrecorded", error_type=type(exc).__name__)
        finally:
            session.close()

    def _record_failed_cycle(self) -> None:
        """A refused key must not leave an older 'ok' marker looking current."""
        try:
            session = self._new_session()
        except Exception:
            return
        try:
            from app.services.blofin_demo_manual_mirror import LIVE_ACCOUNT, record_mirror_cycle

            org = live_owner_pin(self.settings)
            user_id = _owner_user(session, org) if org is not None else None
            if org is None or user_id is None:
                return
            record_mirror_cycle(
                session,
                organization_id=org,
                user_id=user_id,
                outcome="failed",
                account=LIVE_ACCOUNT,
            )
            session.commit()
        except Exception as exc:
            session.rollback()
            logger.warning("blofin_live_journal_status_unrecorded", error_type=type(exc).__name__)
        finally:
            session.close()

    def _new_session(self) -> Any:
        if self._session_factory is not None:
            return self._session_factory()
        from app.db.session import get_session_factory

        return get_session_factory()()

    def _arm_backoff(self, now: datetime) -> None:
        self._failures += 1
        delay = min(
            _BACKOFF_CAP_SECONDS,
            self.settings.blofin_live_journal_interval_seconds * 2 ** min(self._failures, 4),
        )
        self._next_attempt = now + timedelta(seconds=delay)

    def _run(
        self,
        session: Any,
        client: Any,
        org: uuid.UUID,
        user_id: uuid.UUID,
        at: datetime,
        cursor: dict[str, datetime] | None,
        *,
        record_cycle: bool = True,
    ) -> Any:
        from app.services.blofin_demo_manual_mirror import LIVE_ACCOUNT, BloFinDemoManualMirror

        report = BloFinDemoManualMirror(
            client,
            now=at,
            cursor=cursor,
            page_pause_seconds=self.settings.blofin_demo_manual_mirror_page_pause_seconds,
            wait=self._stop.wait,
            account=LIVE_ACCOUNT,
            record_cycle=record_cycle,
        ).apply(session, organization_id=org, user_id=user_id, settings=self.settings)
        session.commit()
        return report

    def _backfill_ends(self, now: datetime, horizon: datetime) -> list[datetime]:
        """Window ends, newest first, that extend the current window back to ``horizon``.

        The current read covers ``[now - 7d, now]``. Window k ends ``6 * k`` days
        before ``now`` (one day of overlap) and the list stops once the windows reach
        ``horizon``.
        """
        ends: list[datetime] = []
        k = 1
        while now - _WINDOW_STEP * (k - 1) - _WINDOW_SPAN > horizon:
            ends.append(now - _WINDOW_STEP * k)
            k += 1
        return ends

    def _mirror(
        self, session: Any, client: Any, org: uuid.UUID, user_id: uuid.UUID, now: datetime
    ) -> bool:
        """Current window first, then backfill. True when the current read finished ok."""
        if self._last_ok_end is None:
            horizon = now - timedelta(days=self.settings.blofin_live_journal_backfill_days)
            self._queue = self._backfill_ends(now, horizon)
        elif now - self._last_ok_end > _WINDOW_STEP:
            # A long outage: the normal read only reaches seven days back, so queue the
            # windows between the last good read and that reach. Nothing is left unread.
            queued = set(self._queue)
            horizon = self._last_ok_end - timedelta(days=1)
            self._queue += [e for e in self._backfill_ends(now, horizon) if e not in queued]
        held = self._cursor
        full_at = self._full_read_at
        full_due = (
            held is None
            or full_at is None
            or not 0
            <= (now - full_at).total_seconds()
            < self.settings.blofin_demo_manual_mirror_full_reread_seconds
        )
        try:
            report = self._run(
                session, client, org, user_id, now, None if full_due else dict(held or {})
            )
        except Exception as exc:
            session.rollback()
            logger.warning(
                "blofin_live_journal_current_read_failed",
                error_type=type(exc).__name__,
                **_safe_read_reason(exc),
            )
            self._record_failed_cycle()
            self._arm_backoff(now)
            return False
        next_cursor = getattr(report, "next_cursor", None)
        if next_cursor is None:
            self._alert_cap(report)
            ok = False
        else:
            ok = True
            self._cursor = next_cursor
            self._last_ok_end = now
            if full_due:
                self._full_read_at = now
        self._drain_backfill(session, client, org, user_id)
        return ok

    def _drain_backfill(
        self, session: Any, client: Any, org: uuid.UUID, user_id: uuid.UUID
    ) -> None:
        """Oldest data last. An incomplete window is done (its verified rows are written);
        only a raised error or a page cap is retried, a bounded number of times."""
        while self._queue and not self._stop.is_set():
            end = self._queue[0]
            try:
                report = self._run(session, client, org, user_id, end, None, record_cycle=False)
                retry = getattr(report, "next_cursor", None) is None and bool(
                    getattr(report, "capped_endpoints", ())
                )
            except Exception as exc:
                session.rollback()
                logger.warning("blofin_live_backfill_window_failed", error_type=type(exc).__name__)
                retry = True
            if not retry:
                self._queue.pop(0)
                self._window_failures.pop(end, None)
                continue
            failures = self._window_failures.get(end, 0) + 1
            self._window_failures[end] = failures
            if failures < _WINDOW_RETRIES:
                return  # try this window again next interval
            logger.error("blofin_live_backfill_window_skipped", window_end=end.isoformat())
            self._alert_window_skipped(end)
            self._queue.pop(0)
            self._window_failures.pop(end, None)

    def _alert_window_skipped(self, end: datetime) -> None:
        from app.services.paper_exit_monitor import ExitMonitorAlert
        from app.services.safety_alerts import deliver_safety_alert

        alert = ExitMonitorAlert(
            code="blofin_live_window_skipped",
            severity="warning",
            message=(
                "The live BloFin journal gave up on one history window after repeated "
                "failures. Older real-money trades in it may be missing."
            ),
            fields={
                "component": "blofin_live_journal",
                "reason": end.date().isoformat(),
                "dedup_key": "blofin_live_window_skipped",
            },
        )
        try:
            deliver_safety_alert(self.settings, alert, now=self._clock())
        except Exception as exc:
            logger.warning("blofin_live_window_alert_failed", error_type=type(exc).__name__)

    def _alert_cap(self, report: Any) -> None:
        capped = getattr(report, "capped_endpoints", ())
        if not capped:
            return
        logger.error(
            "blofin_live_mirror_page_cap",
            endpoints=",".join(p.rsplit("/", 1)[-1] for p in capped),
            max_pages=self.settings.blofin_demo_manual_mirror_max_pages,
        )


def _safe_read_reason(exc: Exception) -> dict[str, str]:
    """The reason text of a ``MirrorReadError``, so the log says why the read stopped.

    Mirror read errors carry only fixed phrases (for example "history cursor did not
    advance") or an exception class name. Any other exception type may carry ids, keys
    or response text, so it yields nothing. The text is redacted and capped regardless.
    """

    from app.services.blofin_demo_manual_mirror import MirrorReadError

    if not isinstance(exc, MirrorReadError):
        return {}
    return {"reason": redact_text(str(exc))[:200]}


def _owner_user(session: Any, organization_id: uuid.UUID) -> uuid.UUID | None:
    """The single OWNER of the pinned organization, else None (never guessed)."""
    from sqlalchemy import select

    from app.db.models import Membership
    from app.schemas.common import MembershipRole

    ids = list(
        session.scalars(
            select(Membership.user_id).where(
                Membership.organization_id == organization_id,
                Membership.role == MembershipRole.OWNER,
            )
        ).all()
    )
    return ids[0] if len(ids) == 1 else None


def _page_key_expiring(settings: Settings, expires: datetime, now: datetime) -> None:
    from app.services.paper_exit_monitor import ExitMonitorAlert
    from app.services.safety_alerts import deliver_safety_alert

    days = max(0, (expires - now).days)
    alert = ExitMonitorAlert(
        code="blofin_live_key_expiring",
        severity="warning",
        message=(
            f"Your read-only BloFin key for the real-money journal expires on "
            f"{expires.date().isoformat()} ({days} days). Create a new Read-only key and update "
            "BLOFIN_LIVE_READONLY_API_KEY, _SECRET and _PASSPHRASE on the worker."
        ),
        fields={
            "component": "blofin_live_journal",
            "reason": f"{days}_days_left",
            "dedup_key": f"blofin_live_key_expiring:{now.date().isoformat()}",
        },
    )
    deliver_safety_alert(settings, alert, now=now)


def _page_key_refusal(settings: Settings, reason: str, now: datetime) -> None:
    from app.services.paper_exit_monitor import ExitMonitorAlert
    from app.services.safety_alerts import deliver_safety_alert

    alert = ExitMonitorAlert(
        code="blofin_live_key_refused",
        severity="critical",
        message=(
            "The live BloFin journal key was refused and nothing was read. "
            "Create a key with Read permission only."
        ),
        fields={
            "component": "blofin_live_journal",
            "reason": reason,
            "dedup_key": f"blofin_live_key_refused:{reason}",
        },
    )
    try:
        deliver_safety_alert(settings, alert, now=now)
    except Exception as exc:
        logger.warning("blofin_live_key_alert_failed", error_type=type(exc).__name__)
