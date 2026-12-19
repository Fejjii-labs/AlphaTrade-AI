"""Telegram getUpdates blips: diagnosable errors, and a duration-based page (30 Nov 2026)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from structlog.testing import capture_logs

from app.core.config import Settings
from app.telegram_activation.errors import TelegramActivationError
from app.telegram_activation.intake import HttpTelegramUpdateSource
from app.workers.paper_worker import CycleOutcome, PaperWorkerSupervisor

TOKEN = "123456789:AAExampleSecretTokenValue_xyz"


class _Response:
    def __init__(self, payload: object, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code

    def json(self) -> object:
        return self._payload


def _source(post: object) -> HttpTelegramUpdateSource:
    return HttpTelegramUpdateSource(
        token=TOKEN,
        timeout_seconds=5.0,
        network_permitted=True,
        http_post=post,  # type: ignore[arg-type]
    )


def test_transport_failure_records_exception_class_never_token() -> None:
    def post(url: str, **_: object) -> object:
        raise httpx.ConnectTimeout(f"timed out calling {url}")

    with capture_logs() as logs, pytest.raises(TelegramActivationError) as info:
        _source(post).fetch(offset=None, limit=20)
    assert info.value.reason == "transport_failure"
    assert "ConnectTimeout" in str(info.value)
    assert info.value.__cause__ is None
    event = next(row for row in logs if row["event"] == "telegram_getupdates_transport_failure")
    assert event["error_class"] == "ConnectTimeout"
    assert TOKEN not in repr(logs)
    assert TOKEN not in str(info.value)
    assert "api.telegram.org" not in repr(logs) + str(info.value)


def test_rejection_records_error_code_status_and_sanitised_description() -> None:
    body = {
        "ok": False,
        "error_code": 502,
        "description": f"Bad Gateway for bot{TOKEN}\n" + "x" * 300,
    }
    with capture_logs() as logs, pytest.raises(TelegramActivationError) as info:
        _source(lambda url, **_: _Response(body, 502)).fetch(offset=None, limit=20)
    assert info.value.reason == "transport_rejected"
    message = str(info.value)
    assert "http 502" in message and "error_code 502" in message and "Bad Gateway" in message
    event = next(row for row in logs if row["event"] == "telegram_getupdates_rejected")
    assert event["http_status"] == 502
    assert event["telegram_error_code"] == 502
    assert len(event["description"]) <= 80
    assert TOKEN not in repr(logs) and TOKEN not in message
    assert "AAExample" not in repr(logs) + message


def test_rejection_without_json_body_still_reports_status() -> None:
    with pytest.raises(TelegramActivationError) as info:
        _source(lambda url, **_: _Response(None, 503)).fetch(offset=None, limit=20)
    assert "http 503" in str(info.value)


class _Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 11, 30, 1, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


def _supervisor(
    clock: _Clock, paged: list[tuple[str, int, str]], *, after: float = 1800.0
) -> PaperWorkerSupervisor:
    return PaperWorkerSupervisor(
        watcher_cycle=lambda: CycleOutcome(status="ok"),
        telegram_cycle=lambda: CycleOutcome(status="ok"),
        clock=clock,
        on_failing=lambda name, streak, error: paged.append((name, streak, error)),
        outage_page_after_seconds=after,
    )


def _fail_every(sup: PaperWorkerSupervisor, clock: _Clock, comp: object, seconds: int, n: int):
    for _ in range(n):
        sup._fail(comp, TelegramActivationError("Telegram getUpdates failed.", reason="x"))  # type: ignore[arg-type]
        clock.now += timedelta(seconds=seconds)


def test_two_minute_telegram_burst_does_not_page() -> None:
    clock, paged = _Clock(), []
    sup = _supervisor(clock, paged)
    _fail_every(sup, clock, sup._telegram, 20, 6)  # 6 cycles, 100 s: used to page at 5
    assert paged == []
    sup._succeed(sup._telegram, CycleOutcome(status="running"))
    assert sup._telegram.failing_since is None


def test_thirty_minutes_of_telegram_failures_pages_once() -> None:
    clock, paged = _Clock(), []
    sup = _supervisor(clock, paged)
    _fail_every(sup, clock, sup._telegram, 20, 30)  # 10 minutes: the old page, now silent
    assert paged == []
    _fail_every(sup, clock, sup._telegram, 20, 70)  # 2000 s in total
    assert [p[:2] for p in paged] == [("telegram", 91)]  # first failure at/after 1800 s
    # A recovery re-arms the page for the next outage.
    sup._succeed(sup._telegram, CycleOutcome(status="running"))
    _fail_every(sup, clock, sup._telegram, 60, 31)
    assert len(paged) == 2


def test_other_components_wait_for_the_same_window() -> None:
    clock, paged = _Clock(), []
    sup = _supervisor(clock, paged)
    _fail_every(sup, clock, sup._watcher, 1, 6)
    assert paged == []
    sup.attach_exit_monitor(
        lambda: CycleOutcome(status="ok"), poll_seconds=15.0, request_stop=lambda: None
    )
    assert sup._exit_monitor is not None
    _fail_every(sup, clock, sup._exit_monitor, 60, 31)
    assert [p[0] for p in paged] == ["exit_monitor"]


def test_telegram_page_text_says_duration_and_threshold_is_configurable(monkeypatch) -> None:
    sent: list[object] = []
    monkeypatch.setattr(
        "app.services.safety_alerts.deliver_safety_alert",
        lambda settings, alert, **kw: sent.append(alert) or True,
    )
    from app.workers import paper_worker

    settings = Settings(_env_file=None, outage_alert_min_seconds=2400)
    paper_worker.page_component_failing(settings, "telegram", 31, "TelegramActivationError: x")
    (alert,) = sent
    assert "failing for at least 40 minutes" in alert.message
