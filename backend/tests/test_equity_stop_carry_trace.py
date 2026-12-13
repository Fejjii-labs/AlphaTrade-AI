"""Follow-ups to the late-midnight equity stop fix (#637).

The carry cap is one hour by default. A carried baseline is recorded (audit
row, log, stored reason, page source) with the reading's time and age. A demo
equity read that fails at the start of the day neither trades nor arms, and it
pages once the day's baseline is overdue, saying until when a good reading can
still carry the last one from before midnight.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.models import AuditLog, KillSwitchState
from app.db.runtime_status import ControlledRuntimeStatusRow
from app.schemas.common import AuditEventType
from app.services.demo_risk_v2 import DEMO_EQUITY_UNREADABLE_CODE, report_demo_equity_unreadable
from app.services.risk_policy.equity_stop import evaluate_equity_stop
from tests.test_account_equity_stop import _active, _book, _row, _settings, _sweep, _trips
from tests.test_account_equity_stop import world as world
from tests.test_equity_stop_midnight import BEFORE, EQUITY, FIVE, LATE, TODAY, _accounting, _demo

# 00:17:24 - 23:49:00
LATE_AGE = 28 * 60 + 24


def _carries(read_at: datetime, now: datetime, settings: Settings) -> bool:
    verdict = evaluate_equity_stop(
        threshold_percent=FIVE,
        grace=timedelta(seconds=settings.account_equity_stop_baseline_grace_seconds),
        baseline=Decimal("100"),
        baseline_day=TODAY - timedelta(days=1),
        equity=Decimal("100"),
        now=now,
        last_equity=Decimal("100"),
        last_equity_at=read_at,
        carry_window=timedelta(seconds=settings.account_equity_stop_baseline_carry_seconds),
    )
    return verdict.carried


def _carry_rows(session: Session, org: UUID) -> list[AuditLog]:
    return list(
        session.scalars(
            select(AuditLog).where(
                AuditLog.organization_id == org,
                AuditLog.resource_type == "account_equity_stop_baseline",
            )
        ).all()
    )


def _switch_reason(session: Session) -> str:
    return str(session.scalar(select(KillSwitchState)).reason)


def _page_sources(session: Session) -> list[str]:
    rows = session.scalars(
        select(ControlledRuntimeStatusRow).where(
            ControlledRuntimeStatusRow.market_source == "kill_switch"
        )
    )
    return [r.last_scan_reason for r in rows]


def _queued(session: Session) -> list[object]:
    return [alert for _settings_, alert in session.info.get("alphatrade_safety_alerts", [])]


# 1. Carry cap


def test_default_carry_cap_is_one_hour() -> None:
    settings = _settings()
    assert settings.account_equity_stop_baseline_carry_seconds == 3600
    late = datetime(2026, 12, 5, 0, 40, tzinfo=UTC)
    assert _carries(late - timedelta(minutes=59), late, settings) is True
    assert _carries(late - timedelta(minutes=61), late, settings) is False
    # The setting stays: a wider cap is still accepted.
    wide = settings.model_copy(update={"account_equity_stop_baseline_carry_seconds": 7200})
    assert _carries(late - timedelta(minutes=61), late, wide) is True


# 2. Audit trace of a carried baseline


def test_a_carried_baseline_is_audited_with_its_reading_time_and_age(world) -> None:
    session, org, user, account = world
    row = _accounting(session, org, account)
    _demo(session, row, user, EQUITY, BEFORE)
    assert _carry_rows(session, org) == []
    assert _demo(session, row, user, Decimal("125600.00"), LATE) is False

    (audit,) = _carry_rows(session, org)
    meta = audit.redacted_metadata
    assert audit.action is AuditEventType.RISK_WARNING
    assert meta["action"] == "equity_stop_baseline_carried"
    assert meta["baseline_source"] == "carried"
    assert meta["last_reading_at"] == BEFORE.isoformat()
    assert meta["last_reading_age_seconds"] == str(LATE_AGE)
    assert meta["carry_cap_seconds"] == "3600"
    assert (meta["day"], meta["baseline"], meta["tripped"]) == ("2026-12-05", "125574.62", "false")
    # Later checks that day use the stored baseline and do not audit again.
    _demo(session, row, user, EQUITY, LATE + timedelta(hours=3))
    assert len(_carry_rows(session, org)) == 1


def test_a_breach_on_a_carried_baseline_says_so_on_the_page_and_in_the_reason(world) -> None:
    session, org, user, account = world
    row = _accounting(session, org, account)
    _demo(session, row, user, EQUITY, BEFORE)
    assert _demo(session, row, user, EQUITY * Decimal("0.94"), LATE) is True

    (trip,) = _trips(session, org)
    assert trip.redacted_metadata["cause"] == "breach"
    assert trip.redacted_metadata["baseline_source"] == "carried"
    assert trip.redacted_metadata["last_reading_age_seconds"] == str(LATE_AGE)
    assert _page_sources(session) == ["account_equity_stop_carried_baseline"]
    reason = _switch_reason(session)
    assert "baseline was carried" in reason and f"{LATE_AGE} s old, cap 3600 s" in reason
    assert len(reason) <= 500
    assert _carry_rows(session, org)[0].redacted_metadata["tripped"] == "true"


def test_the_carried_baseline_page_source_is_known_to_the_pager() -> None:
    from app.services.safety_alerts import _KILL_SWITCH_WHY, kill_switch_source

    token = "account_equity_stop_carried_baseline"
    assert kill_switch_source(token) == token
    assert "last equity reading before 00:00 UTC" in _KILL_SWITCH_WHY[token]


def test_the_paper_sweep_audits_a_carried_baseline(world) -> None:
    session, org, user, account = world
    _book(session, org, user, account)
    _row(session, org, account, baseline=Decimal("10000"), day=TODAY - timedelta(days=1))
    assert _sweep(session, BEFORE) == 0
    assert _sweep(session, LATE) == 0
    (audit,) = _carry_rows(session, org)
    assert audit.redacted_metadata["last_reading_age_seconds"] == str(LATE_AGE)
    assert audit.user_id == user


@pytest.mark.parametrize(
    "read_at,expected",
    [
        (BEFORE - timedelta(hours=1), f"{LATE_AGE + 3600} s old, cap 3600 s"),
        (None, "no usable reading before 00:00 UTC, cap 3600 s"),
    ],
)
def test_a_missed_snapshot_reason_names_the_last_reading(world, read_at, expected) -> None:
    session, org, user, account = world
    row = _accounting(session, org, account)
    if read_at is not None:
        _demo(session, row, user, EQUITY, read_at)
    assert _demo(session, row, user, EQUITY, LATE) is True
    (trip,) = _trips(session, org)
    assert trip.redacted_metadata["baseline_source"] == "missed"
    reason = _switch_reason(session)
    assert "not a measured loss" in reason and expected in reason
    assert len(reason) <= 500
    assert _page_sources(session) == ["account_equity_stop_missed_snapshot"]
    assert _carry_rows(session, org) == []


# 3. Demo equity unreadable at the start of the day


def _report(session: Session, org: UUID, account: UUID, now: datetime) -> bool:
    return report_demo_equity_unreadable(
        session,
        _settings(),
        organization_id=org,
        account_id=account,
        now=now,
        reason="balance_read_failed",
    )


def test_unreadable_demo_equity_inside_grace_logs_only(world) -> None:
    session, org, _user, account = world
    _accounting(session, org, account)
    assert _report(session, org, account, datetime(2026, 12, 5, 0, 5, tzinfo=UTC)) is False
    assert _queued(session) == []


def test_unreadable_demo_equity_past_grace_pages_without_arming(world) -> None:
    session, org, user, account = world
    row = _accounting(session, org, account)
    _demo(session, row, user, EQUITY, BEFORE)
    assert _report(session, org, account, LATE) is True

    (alert,) = _queued(session)
    assert alert.code == DEMO_EQUITY_UNREADABLE_CODE == "demo_equity_unreadable"
    assert "by 00:49:00 UTC" in alert.message and "missed snapshot" in alert.message
    assert "blocked" in alert.message
    assert alert.fields["reason"] == "balance_read_failed"
    assert alert.fields["dedup_key"] == f"demo_equity_unreadable:{account}"
    # No reading: no arm, no baseline, no stored reading.
    assert _active(session, org) is False and _trips(session, org) == []
    assert row.demo_equity_baseline_date == TODAY - timedelta(days=1)
    assert row.demo_equity_last_at == BEFORE


def test_unreadable_demo_equity_with_no_reading_to_carry_says_so(world) -> None:
    session, org, _user, account = world
    _accounting(session, org, account)
    assert _report(session, org, account, LATE) is True
    (alert,) = _queued(session)
    assert "no reading from before midnight is recent enough" in alert.message


def test_unreadable_demo_equity_on_a_never_snapshotted_account_does_not_page(world) -> None:
    session, org, _user, account = world
    row = _accounting(session, org, account)
    row.demo_equity_baseline, row.demo_equity_baseline_date = None, None
    assert _report(session, org, account, LATE) is False
    assert _queued(session) == []


def test_the_page_code_is_mandatory_and_has_a_headline() -> None:
    from app.services.safety_alerts import (
        _COOLDOWN_SECONDS,
        _HEADLINES,
        TELEGRAM_SAFETY_MANDATORY_CODES,
    )

    assert DEMO_EQUITY_UNREADABLE_CODE in TELEGRAM_SAFETY_MANDATORY_CODES
    assert _COOLDOWN_SECONDS[DEMO_EQUITY_UNREADABLE_CODE] == 3600
    assert _HEADLINES[DEMO_EQUITY_UNREADABLE_CODE] == "⚠️ Demo equity cannot be read"


def test_reads_back_inside_the_cap_carry_and_after_it_arm_with_the_reason(world) -> None:
    session, org, user, account = world
    row = _accounting(session, org, account)
    _demo(session, row, user, EQUITY, BEFORE)
    _report(session, org, account, LATE)  # 00:17: read fails, paged
    # 00:48: the venue answers again, 59 minutes after the last reading.
    assert _demo(session, row, user, EQUITY, datetime(2026, 12, 5, 0, 48, tzinfo=UTC)) is False
    assert _active(session, org) is False
    assert row.demo_equity_baseline_date == TODAY


def test_reads_back_after_the_cap_arm_as_a_missed_snapshot_naming_the_reading(world) -> None:
    session, org, user, account = world
    row = _accounting(session, org, account)
    _demo(session, row, user, EQUITY, BEFORE)
    _report(session, org, account, LATE)
    assert _demo(session, row, user, EQUITY, datetime(2026, 12, 5, 0, 50, tzinfo=UTC)) is True
    reason = _switch_reason(session)
    assert "not a measured loss" in reason and "3660 s old, cap 3600 s" in reason


def _sweeper(
    org: UUID, user: UUID, account: UUID, provider: object, checked: list, clock=None
) -> object:
    from app.services.governed_blofin_demo import GovernedBloFinDemoLoop

    settings = _settings().model_copy(
        update={
            "governed_blofin_demo_organization_id": str(org),
            "governed_blofin_demo_user_id": str(user),
            "governed_blofin_demo_account_id": str(account),
            # Placeholders only; delivery goes to a fake provider in these tests.
            "telegram_bot_token": "test-placeholder",
            "telegram_chat_id": "1",
        }
    )
    stub = SimpleNamespace(
        _settings=settings,
        _clock=clock or SimpleNamespace(now=lambda: LATE),
        _uses_demo_risk_v2=lambda: True,
        _get_provider=lambda: provider,
        _check_demo_equity=lambda *args: checked.append(args),
    )
    stub._report_demo_equity_unreadable = lambda session, reason: (
        GovernedBloFinDemoLoop._report_demo_equity_unreadable(stub, session, reason)  # type: ignore[arg-type]
    )
    return stub


def _boom() -> None:
    raise RuntimeError("venue unavailable")


@pytest.mark.parametrize(
    "read,reason",
    [(_boom, None), (lambda: None, "equity_unusable"), (lambda: Decimal("0"), "equity_unusable")],
)
def test_the_demo_sweep_reports_a_failed_read_and_judges_nothing(
    world, monkeypatch: pytest.MonkeyPatch, read, reason
) -> None:
    from app.services import governed_blofin_demo
    from app.services.governed_blofin_demo import GovernedBloFinDemoLoop

    session, org, user, account = world
    _accounting(session, org, account)
    monkeypatch.setattr(governed_blofin_demo, "demo_posture_refusal", lambda _settings: None)
    reports: list[str] = []
    monkeypatch.setattr(
        governed_blofin_demo,
        "report_demo_equity_unreadable",
        lambda *args, reason, **kwargs: reports.append(reason),
    )
    checked: list[object] = []
    stub = _sweeper(org, user, account, SimpleNamespace(read_demo_equity=read), checked)
    GovernedBloFinDemoLoop.sweep_demo_equity(stub, session)  # type: ignore[arg-type]
    assert checked == []
    assert len(reports) == 1 and (reason is None or reports == [reason])
    assert _active(session, org) is False


def test_the_demo_sweep_sends_the_page_when_the_baseline_is_overdue(
    world, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import governed_blofin_demo, safety_alerts
    from app.services.governed_blofin_demo import GovernedBloFinDemoLoop

    session, org, user, account = world
    row = _accounting(session, org, account)
    _demo(session, row, user, EQUITY, BEFORE)
    session.commit()
    monkeypatch.setattr(governed_blofin_demo, "demo_posture_refusal", lambda _settings: None)
    sent: list[object] = []
    monkeypatch.setattr(
        safety_alerts, "deliver_safety_alert", lambda _s, alert, **_k: sent.append(alert) or True
    )
    stub = _sweeper(org, user, account, SimpleNamespace(read_demo_equity=_boom), [])
    GovernedBloFinDemoLoop.sweep_demo_equity(stub, session)  # type: ignore[arg-type]
    assert [alert.code for alert in sent] == ["demo_equity_unreadable"]
    assert sent[0].fields["reason"] != ""
    assert _active(session, org) is False


def test_a_demo_entry_with_unreadable_equity_is_refused_without_arming(world) -> None:
    from app.services.governed_blofin_demo import GovernedBloFinDemoLoop

    session, org, user, account = world
    row = _accounting(session, org, account)
    for equity in (None, Decimal("0"), Decimal("NaN")):
        refusal = GovernedBloFinDemoLoop._check_demo_equity(
            SimpleNamespace(),
            session,
            org,
            user,
            account,
            equity,  # type: ignore[arg-type]
        )
        assert refusal == "demo_equity_unverified"
    assert _active(session, org) is False
    assert row.demo_equity_baseline_date == TODAY - timedelta(days=1)


# Review of #647: repeated failures, a durable cooldown, the cap edge, a clock behind.

GRACE_READ = datetime(2026, 12, 5, 0, 5, tzinfo=UTC)


def _today_baseline(session: Session, org: UUID, user: UUID, account: UUID):
    row = _accounting(session, org, account)
    _demo(session, row, user, EQUITY, GRACE_READ)  # inside grace: today's baseline
    assert row.demo_equity_baseline_date == TODAY
    return row


def _at(hour: int, minute: int, second: int = 0) -> datetime:
    return datetime(2026, 12, 5, hour, minute, second, tzinfo=UTC)


def test_reads_failing_all_day_page_after_three_in_a_row_with_the_baseline_set(world) -> None:
    session, org, user, account = world
    _today_baseline(session, org, user, account)
    assert _report(session, org, account, _at(10, 0)) is False
    assert _report(session, org, account, _at(10, 20)) is False
    assert _report(session, org, account, _at(10, 40)) is True
    (alert,) = _queued(session)
    assert "3 checks in a row since 10:00 UTC" in alert.message
    assert "equity stop cannot be checked" in alert.message
    assert "baseline is not set" not in alert.message
    assert _active(session, org) is False


def test_a_good_read_ends_the_run_of_failures(world) -> None:
    from app.services.demo_risk_v2 import note_demo_equity_read_ok

    session, org, user, account = world
    _today_baseline(session, org, user, account)
    _report(session, org, account, _at(10, 0))
    _report(session, org, account, _at(10, 20))
    note_demo_equity_read_ok(session, account_id=account, now=_at(10, 40))
    assert _report(session, org, account, _at(11, 0)) is False
    assert _report(session, org, account, _at(11, 20)) is False
    assert _report(session, org, account, _at(11, 40)) is True
    (alert,) = _queued(session)
    assert "since 11:00 UTC" in alert.message


def test_the_page_cooldown_is_durable_across_a_restart(
    world, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import governed_blofin_demo, safety_alerts
    from app.services.governed_blofin_demo import GovernedBloFinDemoLoop

    session, org, user, account = world
    _today_baseline(session, org, user, account)
    session.commit()
    monkeypatch.setattr(governed_blofin_demo, "demo_posture_refusal", lambda _settings: None)
    pages: list[object] = []

    class _Provider:
        def __init__(self, _settings: object) -> None:
            pass

        def deliver(self, payload: object, **_kwargs: object) -> object:
            pages.append(payload)
            return SimpleNamespace(success=True, skipped=False)

    monkeypatch.setattr(safety_alerts, "TelegramAlertDeliveryProvider", _Provider)
    safety_alerts.reset_safety_alert_dedup()
    moment = [_at(10, 0)]
    clock = SimpleNamespace(now=lambda: moment[0])
    provider = SimpleNamespace(read_demo_equity=_boom)

    def sweep(at: datetime, *, restart: bool = False) -> None:
        if restart:
            # A new process: no in-memory dedup, a fresh session over the same rows.
            safety_alerts.reset_safety_alert_dedup()
            session.expire_all()
        moment[0] = at
        stub = _sweeper(org, user, account, provider, [], clock=clock)
        GovernedBloFinDemoLoop.sweep_demo_equity(stub, session)  # type: ignore[arg-type]

    for at in (_at(10, 0), _at(10, 20), _at(10, 40)):
        sweep(at)
    assert len(pages) == 1
    sweep(_at(11, 0), restart=True)  # within the hour, after a restart
    sweep(_at(11, 20))
    assert len(pages) == 1
    sweep(_at(11, 40), restart=True)  # one hour after the page
    assert len(pages) == 2
    safety_alerts.reset_safety_alert_dedup()


def test_the_page_at_exactly_the_cap_still_offers_the_carry(world) -> None:
    session, org, user, account = world
    row = _accounting(session, org, account)
    _demo(session, row, user, EQUITY, BEFORE)
    cap = BEFORE + timedelta(hours=1)  # 00:49:00
    assert _report(session, org, account, cap) is True
    (alert,) = _queued(session)
    assert "A good reading by 00:49:00 UTC" in alert.message
    # And a reading at that moment does carry, as the page says.
    assert _demo(session, row, user, EQUITY, cap) is False
    assert _active(session, org) is False


def test_the_page_one_second_past_the_cap_says_nothing_can_carry(world) -> None:
    session, org, user, account = world
    row = _accounting(session, org, account)
    _demo(session, row, user, EQUITY, BEFORE)
    assert _report(session, org, account, BEFORE + timedelta(hours=1, seconds=1)) is True
    (alert,) = _queued(session)
    assert "no reading from before midnight is recent enough" in alert.message


def test_a_clock_behind_the_baseline_day_is_not_a_missing_baseline(world) -> None:
    session, org, user, account = world
    _today_baseline(session, org, user, account)
    behind = datetime(2026, 12, 4, 23, 59, tzinfo=UTC)
    assert _report(session, org, account, behind) is False
    assert _report(session, org, account, behind) is False
    assert _report(session, org, account, behind) is True  # third failure in a row
    (alert,) = _queued(session)
    assert "baseline is not set" not in alert.message


def test_a_failed_demo_equity_read_logs_the_venue_code_without_the_message(
    world, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import logging

    from app.providers.exchange.errors import ExchangeRequestError, VenueErrorDetails
    from app.services import governed_blofin_demo
    from app.services.governed_blofin_demo import GovernedBloFinDemoLoop

    session, org, user, account = world
    _accounting(session, org, account)
    monkeypatch.setattr(governed_blofin_demo, "demo_posture_refusal", lambda _settings: None)
    monkeypatch.setattr(governed_blofin_demo, "report_demo_equity_unreadable", lambda *a, **k: None)

    def rejected() -> None:
        raise ExchangeRequestError(
            "BloFin error 152001: secret-ish venue text",
            details=VenueErrorDetails(
                venue_error_code="152001",
                venue_error_message="secret-ish venue text",
                http_status=200,
                endpoint_name="GET /api/v1/account/balance",
            ),
        )

    stub = _sweeper(org, user, account, SimpleNamespace(read_demo_equity=rejected), [])
    with caplog.at_level(logging.WARNING, logger=governed_blofin_demo.__name__):
        GovernedBloFinDemoLoop.sweep_demo_equity(stub, session)  # type: ignore[arg-type]
    line = next(
        r.getMessage() for r in caplog.records if "demo_equity_sweep_failed" in r.getMessage()
    )
    assert "reason=venue_request_rejected" in line
    assert "http_status=200" in line and "venue_error_code=152001" in line
    assert "secret-ish" not in line
