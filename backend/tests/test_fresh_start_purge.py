"""Classification and guard logic of scripts/fresh_start_purge.py (no database)."""

from __future__ import annotations

import importlib
import importlib.util
import pkgutil
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "fresh_start_purge.py"
_spec = importlib.util.spec_from_file_location("fresh_start_purge", SCRIPT)
assert _spec and _spec.loader
purge = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = purge  # dataclasses resolve annotations through it
_spec.loader.exec_module(purge)

STAGING = f"postgresql://u:pw@{purge.STAGING_HOST}.oregon-postgres.render.com/db"


def _metadata():  # type: ignore[no-untyped-def]
    import app.db as db_pkg

    for mod in pkgutil.iter_modules(db_pkg.__path__):
        if mod.name not in {"migrations", "session"}:
            importlib.import_module(f"app.db.{mod.name}")
    from app.db.base import Base

    return Base.metadata


def _orm_edges() -> list[tuple[str, str]]:
    return [
        (t.name, fk.column.table.name) for t in _metadata().tables.values() for fk in t.foreign_keys
    ]


def test_every_orm_table_is_classified_exactly_once() -> None:
    orm = set(_metadata().tables)
    for name in orm | purge.classified():
        assert len(purge.dispositions_of(name)) <= 1, (name, purge.dispositions_of(name))
    assert orm - purge.classified() == set()
    assert purge.classified() - orm == {"alembic_version"}


def test_orm_classification_passes_guards() -> None:
    live = [*_metadata().tables, "alembic_version"]
    assert purge.classification_errors(live, _orm_edges()) == []


def test_purge_order_is_children_first() -> None:
    order = {name: i for i, name in enumerate(purge.PURGE_TABLES)}
    for child, parent in _orm_edges():
        if child in order and parent in order and child != parent:
            if {child, parent} == {"trade_proposals", "trade_plan_revisions"}:
                continue  # FK cycle; one TRUNCATE statement handles it
            assert order[child] < order[parent], (child, parent)


@pytest.mark.parametrize(
    "keep",
    [
        "users",
        "organizations",
        "user_strategies",
        "user_strategy_versions",
        "setup_definitions",
        "bot_risk_settings",
        "autonomous_trading_settings",
        "exchange_accounts",
        "kill_switch_states",
        "alembic_version",
        "risk_policy_versions",
        "telegram_security_bindings",
        "audit_logs",
        "blofin_activity_cursors",
        "backtest_runs",
        "backtest_trades",
        "experiments",
        "trendpulse_screening_runs",
        "conversations",
        "account_safety_epochs",
        "conversation_messages",
    ],
)
def test_owner_keep_list_is_kept(keep: str) -> None:
    assert keep in purge.KEEP_TABLES and keep not in purge.PURGE_TABLES


@pytest.mark.parametrize(
    "gone",
    [
        "canonical_candidates",
        "setup_detections",
        "market_watcher_scan_records",
        "watcher_scan_attempts",
        "exchange_orders",
        "exchange_fills",
        "orders",
        "positions",
        "journal_trades",
        "journals",
        "performance_snapshots",
        "blofin_demo_sync_snapshots",
        "telegram_paper_notifications",
        "paper_trades",
        "telegram_security_outbox",
        "daily_risk_states",
        "risk_policy_breaker_states",
        "risk_policy_breaker_intervals",
        "risk_policy_breaker_resets",
        "risk_policy_calibration_samples",
        "risk_policy_grade_bindings",
        "watcher_symbol_status",
        "market_monitor_snapshots",
    ],
)
def test_owner_purge_list_is_purged(gone: str) -> None:
    assert gone in purge.PURGE_TABLES and gone not in purge.KEEP_TABLES


def test_open_position_tables_are_orm_purge_tables_with_status() -> None:
    tables = _metadata().tables
    for name in purge.OPEN_POSITION_TABLES:
        assert name in purge.PURGE_TABLES and "status" in tables[name].c


def test_open_positions_sql() -> None:
    plain = "SELECT count(*) FROM \"positions\" t WHERE upper(t.status::text) = 'OPEN'"
    guest = (
        "EXISTS (SELECT 1 FROM organizations o "
        "WHERE o.id = t.organization_id AND o.is_guest_sandbox)"
    )
    assert purge.open_positions_sql("positions") == plain
    # Guest demo sandboxes hold sample rows: counted apart, never part of the refusal.
    assert purge.open_positions_sql("positions", guest=False) == f"{plain} AND NOT {guest}"
    assert purge.open_positions_sql("positions", guest=True) == f"{plain} AND {guest}"
    with pytest.raises(purge.PurgeRefusedError):
        purge.open_positions_sql("users")


def test_open_position_guard_refuses_unless_allowed() -> None:
    counts = {"positions": 2, "journal_trades": 0}
    errors = purge.open_position_errors(counts, allow=False)
    assert errors == ["positions has 2 open row(s); close them or pass --allow-open-positions"]
    assert purge.open_position_errors(counts, allow=True) == []
    assert purge.open_position_errors({"positions": 0}, allow=False) == []


def test_guard_rejects_unknown_table_and_keep_to_purge_fk() -> None:
    live = [*purge.PURGE_TABLES, *purge.KEEP_TABLES, "mystery_table"]
    errors = purge.classification_errors(live, [("users", "orders")])
    assert any("mystery_table" in e for e in errors)
    assert any("users references PURGE table orders" in e for e in errors)


def test_guard_rejects_missing_purge_table() -> None:
    live = [t for t in [*purge.PURGE_TABLES, *purge.KEEP_TABLES] if t != "orders"]
    assert any("orders" in e for e in purge.classification_errors(live, []))


@pytest.mark.parametrize(
    "url",
    [
        None,
        "",
        "not a url ::",
        "sqlite:///x.db",
        "postgresql://u:pw@dpg-other-a.oregon-postgres.render.com/db",
        f"postgresql://u:pw@evil-{purge.STAGING_HOST}.example.com/db",
        f"postgresql://u:pw@{purge.STAGING_HOST}x.render.com/db",
        "postgresql://u:pw@localhost/db",
    ],
)
def test_host_guard_refuses_and_hides_url(url: str | None) -> None:
    with pytest.raises(purge.PurgeRefusedError) as exc:
        purge.check_staging_url(url)
    assert "pw" not in str(exc.value) and "render.com" not in str(exc.value)


@pytest.mark.parametrize(
    "url",
    [
        STAGING,
        f"postgres://u:pw@{purge.STAGING_HOST}/db",
        f"postgresql+psycopg://u:pw@{purge.STAGING_HOST}/db",
    ],
)
def test_host_guard_accepts_staging(url: str) -> None:
    assert purge.check_staging_url(url).startswith("postgresql+psycopg://")


def test_truncate_sql_only_purge_tables_no_cascade() -> None:
    sql = purge.truncate_sql(list(purge.PURGE_TABLES))
    assert sql.startswith("TRUNCATE TABLE ") and sql.endswith(" RESTRICT")
    assert "CASCADE" not in sql
    for bad in (["users"], ["orders", "users"], ['orders"; DROP TABLE users; --']):
        with pytest.raises(purge.PurgeRefusedError):
            purge.truncate_sql(bad)


def test_lock_sql_only_keep_tables() -> None:
    assert purge.lock_keep_sql(["users"]) == 'LOCK TABLE "users" IN SHARE MODE'
    with pytest.raises(purge.PurgeRefusedError):
        purge.lock_keep_sql(["orders"])


def test_count_errors_detect_keep_change_and_leftover_rows() -> None:
    before = {"users": 3, "orders": 5}
    assert purge.count_errors(before, {"users": 3, "orders": 0}, ["users"]) == []
    errors = purge.count_errors(before, {"users": 2, "orders": 1}, ["users"])
    assert any("users changed" in e for e in errors)
    assert any("orders not empty" in e for e in errors)


def test_execute_requires_exact_confirm(monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    called: list[object] = []
    monkeypatch.setattr(purge, "run", lambda options: called.append(options) or 0)
    assert purge.main(["--execute"]) == 2
    assert purge.main(["--execute", "--confirm", "fresh-start-2026-11-22"]) == 2
    assert called == []
    assert purge.main([]) == 0 and called == [purge.PurgeOptions()]
    called.clear()
    assert purge.main(["--dry-run"]) == 0
    argv = ["--execute", "--confirm", purge.CONFIRM_TOKEN, "--allow-open-positions"]
    assert purge.main(argv) == 0
    assert called == [
        purge.PurgeOptions(),
        purge.PurgeOptions(execute=True, allow_open_positions=True),
    ]


def test_same_day_risk_flag_is_passed_and_printed_loudly(monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    called: list[object] = []
    monkeypatch.setattr(purge, "run", lambda options: called.append(options) or 0)
    argv = ["--execute", "--confirm", purge.CONFIRM_TOKEN, "--allow-same-day-risk-reset"]
    assert purge.main(argv) == 0
    assert called == [purge.PurgeOptions(execute=True, allow_same_day_risk_reset=True)]
    assert purge.SAME_DAY_RESET_BANNER in capsys.readouterr().out


def test_demo_risk_ledger_is_carried_and_epochs_kept() -> None:
    assert purge.dispositions_of("account_risk_accounting_states") == ["CARRY"]
    assert purge.dispositions_of("account_safety_epochs") == ["KEEP"]
    for table in purge.SAME_DAY_RISK_CHECKS:
        assert purge.dispositions_of(table) == ["PURGE"]


def test_carry_sql_keeps_todays_loss_and_baseline_and_releases_reservations() -> None:
    (sql,) = purge.carry_sql(release_actual_exposure=True)
    for released in ("reserved_notional = 0", "demo_reserved_daily_loss = 0", "actual_notional"):
        assert released in sql
    for kept in ("actual_daily_loss", "demo_equity", "daily_locked", "demo_loss_utc_date"):
        assert kept not in sql
    (held,) = purge.carry_sql(release_actual_exposure=False)
    assert "actual_notional" not in held


def test_same_day_risk_sql_is_guest_scoped() -> None:
    sql = purge.same_day_risk_sql("daily_risk_states", guest=False)
    assert sql.startswith("SELECT count(*) FROM daily_risk_states t WHERE (")
    assert sql.endswith("AND NOT " + purge._GUEST_ROW)
    assert purge.same_day_risk_sql("daily_risk_states") == (
        purge.SAME_DAY_RISK_CHECKS["daily_risk_states"].replace(" WHERE ", " WHERE (", 1) + ")"
    )
    with pytest.raises(purge.PurgeRefusedError):
        purge.same_day_risk_sql("users")
    assert purge.same_day_risk_errors({"daily_risk_states": 1}, allow=True) == []
    assert purge.same_day_risk_errors({"daily_risk_states": 0}, allow=False) == []
    (error,) = purge.same_day_risk_errors({"daily_risk_states": 2}, allow=False)
    assert "--allow-same-day-risk-reset" in error


def test_missing_env_refuses_without_connecting(monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.delenv(purge.URL_ENV, raising=False)
    assert purge.main([]) == 2
    assert "REFUSED" in capsys.readouterr().out


def test_new_override_flags_are_passed_and_running_processes_is_loud(monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    called: list[object] = []
    monkeypatch.setattr(purge, "run", lambda options: called.append(options) or 0)
    argv = [
        "--execute",
        "--confirm",
        purge.CONFIRM_TOKEN,
        "--allow-resting-venue-orders",
        "--allow-running-processes",
    ]
    assert purge.main(argv) == 0
    assert called == [
        purge.PurgeOptions(
            execute=True, allow_resting_venue_orders=True, allow_running_processes=True
        )
    ]
    assert purge.RUNNING_PROCESSES_BANNER in capsys.readouterr().out


def test_outbound_queues_are_purge_and_moving_one_fails_the_guard(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    for queue in purge.OUTBOUND_QUEUE_TABLES:
        assert purge.dispositions_of(queue) == ["PURGE"]
    keep = dict(purge.KEEP_TABLES, telegram_security_outbox="moved by mistake")
    purge_tables = {k: v for k, v in purge.PURGE_TABLES.items() if k != "telegram_security_outbox"}
    monkeypatch.setattr(purge, "PURGE_TABLES", purge_tables)
    monkeypatch.setattr(purge, "KEEP_TABLES", keep)
    monkeypatch.setitem(purge.DISPOSITIONS, "PURGE", purge_tables)
    monkeypatch.setitem(purge.DISPOSITIONS, "KEEP", keep)
    errors = purge.classification_errors(list(purge.classified()), [])
    assert any("outbound queue telegram_security_outbox must be PURGE" in e for e in errors)


def test_liveness_and_order_guards_refuse_unless_allowed() -> None:
    (error,) = purge.liveness_errors({"watcher heartbeat": 1, "x": 0}, allow=False)
    assert "--allow-running-processes" in error
    assert purge.liveness_errors({"watcher heartbeat": 1}, allow=True) == []
    (error,) = purge.resting_order_errors({"orders": 3}, allow=False)
    assert "--allow-resting-venue-orders" in error
    assert purge.resting_order_errors({"orders": 3}, allow=True) == []


def test_every_guard_reads_a_classified_table() -> None:
    tables = {table for _, table, _ in purge.LIVENESS_CHECKS}
    tables |= set(purge.RESTING_ORDER_CHECKS) | set(purge.SAME_DAY_RISK_CHECKS)
    assert tables <= purge.classified()
    for table in purge.RESTING_ORDER_CHECKS:
        assert purge.dispositions_of(table) == ["PURGE"]


def test_resting_order_sql_is_guest_scoped_where_rows_have_an_org() -> None:
    scoped = purge.resting_orders_sql("blofin_demo_sync_snapshots", guest=False)
    assert scoped.endswith("WHERE (t.position_count > 0) AND NOT " + purge._GUEST_ROW)
    unscoped = purge.resting_orders_sql("execution_projections", guest=False)
    assert purge._GUEST_ROW not in unscoped
    with pytest.raises(purge.PurgeRefusedError):
        purge.resting_orders_sql("users")
