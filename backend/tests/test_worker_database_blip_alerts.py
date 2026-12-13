"""A short database outage (provider restart, 9 Dec 2026 13:00-13:03 UTC) pages nobody;
one that lasts over 5 minutes pages once, and a paged outage ends with "back to normal"."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy.exc import OperationalError

from app.core.config import Settings
from app.workers.paper_worker import (
    CycleOutcome,
    PaperWorkerSupervisor,
    is_database_unavailable,
    page_component_failing,
    page_component_recovered,
)


class _Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 9, 13, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


def _db_down() -> OperationalError:
    return OperationalError(
        "SELECT 1",
        {},
        Exception("connection to server failed: FATAL:  the database system is shutting down"),
    )


def _supervisor(clock: _Clock, paged: list, recovered: list) -> PaperWorkerSupervisor:
    return PaperWorkerSupervisor(
        watcher_cycle=lambda: CycleOutcome(status="ok"),
        telegram_cycle=lambda: CycleOutcome(status="ok"),
        clock=clock,
        on_failing=lambda name, streak, error: paged.append((name, streak, error)),
        on_recovered=lambda name, failed_for: recovered.append((name, failed_for)),
    )


def _fail(
    sup: PaperWorkerSupervisor,
    clock: _Clock,
    comp: object,
    exc: BaseException,
    seconds: int,
    n: int,
) -> None:
    for _ in range(n):
        sup._fail(comp, exc)  # type: ignore[arg-type]
        clock.now += timedelta(seconds=seconds)


def test_database_errors_are_recognised() -> None:
    assert is_database_unavailable(_db_down())
    assert not is_database_unavailable(RuntimeError("database unavailable"))
    assert not is_database_unavailable(ValueError("bad row"))


def test_a_three_minute_database_restart_pages_nobody() -> None:
    clock, paged, recovered = _Clock(), [], []
    sup = _supervisor(clock, paged, recovered)
    _fail(sup, clock, sup._watcher, _db_down(), 15, 12)  # 12 cycles over 3 minutes
    assert paged == []
    sup._succeed(sup._watcher, CycleOutcome(status="running"))
    assert recovered == []  # nothing was paged, so no "back to normal" either


def test_a_long_database_outage_pages_once_then_says_back_to_normal() -> None:
    clock, paged, recovered = _Clock(), [], []
    sup = _supervisor(clock, paged, recovered)
    _fail(sup, clock, sup._watcher, _db_down(), 30, 14)  # 7 minutes
    assert [p[:2] for p in paged] == [("watcher", 11)]  # first failure at/after 300 s
    sup._succeed(sup._watcher, CycleOutcome(status="running"))
    assert [r[0] for r in recovered] == ["watcher"]
    assert recovered[0][1] >= timedelta(minutes=5)
    # Re-armed: a second long outage pages again, a recovery without a page says nothing.
    _fail(sup, clock, sup._watcher, _db_down(), 30, 11)
    assert len(paged) == 2
    sup._succeed(sup._watcher, CycleOutcome(status="running"))
    sup._succeed(sup._watcher, CycleOutcome(status="running"))
    assert len(recovered) == 2


def test_other_errors_still_page_at_five_cycles_and_then_recover() -> None:
    clock, paged, recovered = _Clock(), [], []
    sup = _supervisor(clock, paged, recovered)
    _fail(sup, clock, sup._watcher, RuntimeError("boom"), 1, 6)
    assert [p[:2] for p in paged] == [("watcher", 5)]
    sup._succeed(sup._watcher, CycleOutcome(status="running"))
    assert [r[0] for r in recovered] == ["watcher"]


def test_page_texts_and_codes(monkeypatch) -> None:
    from app.services import safety_alerts

    sent: list[object] = []
    monkeypatch.setattr(
        "app.services.safety_alerts.deliver_safety_alert",
        lambda settings, alert, **kw: sent.append(alert) or True,
    )
    settings = Settings(_env_file=None)
    assert page_component_failing(
        settings, "indexing", 11, "OperationalError: (psycopg.OperationalError) x"
    )
    assert page_component_recovered(settings, "watcher", timedelta(minutes=7, seconds=20))
    failing, back = sent
    assert failing.message.splitlines()[0] == (
        "⚠️ The bot can't reach its database: its indexing has failed for over "
        "5 minutes (11 cycles in a row)."
    )
    assert back.code == "worker_component_recovered"
    assert back.message == (
        "✅ Back to normal: the bot's scanning and trade management works again "
        "(it was failing for about 7 min)."
    )
    assert "worker_component_recovered" in safety_alerts.TELEGRAM_SAFETY_DEFAULT_CODES
