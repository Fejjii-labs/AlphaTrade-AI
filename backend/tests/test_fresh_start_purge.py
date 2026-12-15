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
MANUAL_TOKEN = "CHECKED-BLOFIN-DEMO-BY-HAND"  # purge.MANUAL_VENUE_CHECK_TOKEN
_EXECUTE = ["--execute", "--confirm", purge.CONFIRM_TOKEN, "--operator", "sofien"]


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
    argv = [*_EXECUTE, "--allow-open-positions"]
    assert purge.main(argv) == 0
    assert called == [
        purge.PurgeOptions(),
        purge.PurgeOptions(execute=True, allow_open_positions=True, operator="sofien"),
    ]


def test_same_day_risk_flag_is_passed_and_printed_loudly(monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    called: list[object] = []
    monkeypatch.setattr(purge, "run", lambda options: called.append(options) or 0)
    argv = [*_EXECUTE, "--allow-same-day-risk-reset"]
    assert purge.main(argv) == 0
    assert called == [
        purge.PurgeOptions(execute=True, allow_same_day_risk_reset=True, operator="sofien")
    ]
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
    argv = [*_EXECUTE, "--allow-resting-venue-orders", "--allow-running-processes"]
    assert purge.main(argv) == 0
    assert called == [
        purge.PurgeOptions(
            execute=True,
            allow_resting_venue_orders=True,
            allow_running_processes=True,
            operator="sofien",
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


# ---------------------------------------------------------------- venue check (C2)

DEMO_HOST = "https://demo-trading-openapi.blofin.com"


def _venue(**counts: int):  # type: ignore[no-untyped-def]
    return purge.VenueState(
        **{"open_orders": 0, "algo_orders": 0, "tpsl_orders": 0, "positions": 0, **counts}
    )


def test_venue_state_refuses_unless_allowed() -> None:
    assert purge.venue_errors(_venue(), allow=False) == []
    errors = purge.venue_errors(_venue(tpsl_orders=1, positions=2), allow=False)
    assert len(errors) == 2
    assert all("BloFin demo" in e and "--allow-resting-venue-orders" in e for e in errors)
    assert purge.venue_errors(_venue(open_orders=1, algo_orders=1, positions=1), allow=True) == []


def test_unreachable_venue_fails_closed_without_echoing_the_error() -> None:
    def boom() -> object:
        raise RuntimeError("api-key-abc123 at https://demo-trading-openapi.blofin.com")

    state, error = purge.query_venue(boom, timeout_seconds=1)
    assert state is None
    assert "could not be queried" in error and "RuntimeError" in error
    assert "--skip-venue-check" in error
    assert "abc123" not in error and "https://" not in error


def test_a_hanging_venue_read_times_out_and_fails_closed() -> None:
    import threading

    release = threading.Event()
    try:
        state, error = purge.query_venue(lambda: release.wait(5) and _venue(), timeout_seconds=0.05)
    finally:
        release.set()
    assert state is None
    assert "timed out" in error and "--skip-venue-check" in error


def test_no_venue_reader_fails_closed() -> None:
    state, error = purge.query_venue(None, timeout_seconds=1)
    assert state is None and "--skip-venue-check" in error


def test_venue_reader_result_must_be_a_venue_state() -> None:
    state, error = purge.query_venue(lambda: {"open_orders": 0}, timeout_seconds=1)
    assert state is None and "--skip-venue-check" in error


def _readonly_settings(**overrides: object):  # type: ignore[no-untyped-def]
    from app.core.config import Settings

    values: dict[str, object] = {
        "_env_file": None,
        "environment": "local",
        "provider_mode": "mock",
        "rate_limit_use_redis": False,
        "market_data_cache_use_redis": False,
        "execution_mode": "paper",
        "enable_real_trading": False,
        "exchange_mode": "paper_internal",
        "blofin_demo_enabled": False,
        "blofin_readonly_sync_enabled": False,
        "blofin_readonly_api_key": "ro-key",
        "blofin_readonly_api_secret": "ro-secret",
        "blofin_readonly_api_passphrase": "ro-pass",
        "blofin_demo_rest_base_url": DEMO_HOST,
        "blofin_max_retries": 0,
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def _venue_transport(  # type: ignore[no-untyped-def]
    seen: list[object],
    *,
    pending_rows: int = 1,
    positions_rows: int | None = None,
    endless: bool = False,
    status: int = 200,
    code: str = "0",
):
    """A fake BloFin demo. Pending lists page with ``after`` (descending ids) like BloFin."""
    import httpx

    def page(prefix: str, total: int, after: str | None) -> list[dict[str, str]]:
        ids = [f"{prefix}{n:06d}" for n in range(total, 0, -1)]  # newest first
        if after and after not in ids:
            return []
        start = ids.index(after) + 1 if after else 0
        return [{f"{prefix}Id": i} for i in ids[start : start + 100]]

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if status != 200 or code != "0":
            return httpx.Response(status, json={"code": code, "msg": "secret-ish detail"})
        params = dict(request.url.params)
        after = params.get("after")
        path = request.url.path
        if path == "/api/v1/account/positions":
            data: list[dict[str, str]] = (
                [{"instId": f"C{i}-USDT", "positions": "1"} for i in range(positions_rows)]
                if positions_rows is not None
                else [
                    {"instId": "BTC-USDT", "positions": "0.1"},
                    {"instId": "ETH-USDT", "positions": "0"},
                ]
            )
        elif endless:
            n = int(after[1:]) if after else 10**6
            data = [
                {
                    "orderId": f"o{n - k - 1:07d}",
                    "algoId": f"a{n - k - 1:07d}",
                    "tpslId": f"t{n - k - 1:07d}",
                }
                for k in range(100)
            ]
        elif path == "/api/v1/trade/orders-pending":
            data = [{"orderId": r["oId"]} for r in page("o", pending_rows, after)]
        elif path == "/api/v1/trade/orders-algo-pending":
            kind = params.get("orderType")
            data = {"trigger": [{"algoId": "a1"}], "trailing_stop": [{"algoId": "a2"}]}.get(
                kind or "", []
            )
        else:
            data = [{"tpslId": "t1"}, {"tpslId": "t2"}]
        return httpx.Response(200, json={"code": "0", "data": data})

    return httpx.MockTransport(handle)


def test_blofin_reader_reads_the_demo_venue_with_get_only() -> None:
    seen: list[object] = []
    state = purge.blofin_demo_venue_state(
        settings=_readonly_settings(), transport=_venue_transport(seen)
    )
    assert state == purge.VenueState(open_orders=1, algo_orders=2, tpsl_orders=2, positions=1)
    assert {r.method for r in seen} == {"GET"}  # type: ignore[attr-defined]
    assert {r.url.host for r in seen} == {"demo-trading-openapi.blofin.com"}  # type: ignore[attr-defined]
    assert {r.url.path for r in seen} == {  # type: ignore[attr-defined]
        "/api/v1/account/positions",
        "/api/v1/trade/orders-pending",
        "/api/v1/trade/orders-algo-pending",
        "/api/v1/trade/orders-tpsl-pending",
    }


def test_blofin_reader_queries_every_algo_order_type() -> None:
    """BloFin lists algo orders per ``orderType`` (trigger, trailing_stop): ask for each."""
    seen: list[object] = []
    state = purge.blofin_demo_venue_state(
        settings=_readonly_settings(), transport=_venue_transport(seen)
    )
    algo = [r for r in seen if r.url.path.endswith("orders-algo-pending")]  # type: ignore[attr-defined]
    assert sorted(r.url.params["orderType"] for r in algo) == ["trailing_stop", "trigger"]  # type: ignore[attr-defined]
    assert set(purge.VENUE_ALGO_ORDER_TYPES) == {"trigger", "trailing_stop"}
    assert state.algo_orders == 2


def test_blofin_reader_pages_pending_orders_until_a_short_page() -> None:
    seen: list[object] = []
    state = purge.blofin_demo_venue_state(
        settings=_readonly_settings(), transport=_venue_transport(seen, pending_rows=250)
    )
    assert state.open_orders == 250
    pages = [r for r in seen if r.url.path.endswith("/orders-pending")]  # type: ignore[attr-defined]
    assert len(pages) == 3
    assert "after" not in pages[0].url.params  # type: ignore[attr-defined]
    assert pages[1].url.params["after"] == "o000151"  # type: ignore[attr-defined]
    assert all(r.url.params["limit"] == "100" for r in pages)  # type: ignore[attr-defined]


def test_blofin_reader_exactly_one_full_page_asks_for_the_next() -> None:
    seen: list[object] = []
    state = purge.blofin_demo_venue_state(
        settings=_readonly_settings(), transport=_venue_transport(seen, pending_rows=100)
    )
    assert state.open_orders == 100
    assert len([r for r in seen if r.url.path.endswith("/orders-pending")]) == 2  # type: ignore[attr-defined]


def test_blofin_reader_page_cap_fails_closed() -> None:
    seen: list[object] = []
    state, error = purge.query_venue(
        lambda: purge.blofin_demo_venue_state(
            settings=_readonly_settings(), transport=_venue_transport(seen, endless=True)
        ),
        timeout_seconds=10,
    )
    assert state is None and "--skip-venue-check" in error
    pages = [r for r in seen if r.url.path.endswith("/orders-pending")]  # type: ignore[attr-defined]
    assert len(pages) == purge.VENUE_MAX_PAGES


def test_blofin_reader_refuses_a_positions_list_that_may_be_truncated() -> None:
    """``/account/positions`` has no cursor: 100 rows or more cannot prove completeness."""
    seen: list[object] = []
    state, error = purge.query_venue(
        lambda: purge.blofin_demo_venue_state(
            settings=_readonly_settings(), transport=_venue_transport(seen, positions_rows=100)
        ),
        timeout_seconds=5,
    )
    assert state is None and "--skip-venue-check" in error


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (500, "0"),
        (503, "0"),
        (429, "0"),
        (401, "0"),
        (403, "0"),
        (400, "0"),
        (404, "0"),
        (200, "152401"),
        (200, "1"),
        (200, "401"),
    ],
)
def test_blofin_http_errors_and_nonzero_codes_fail_closed(status: int, code: str) -> None:
    seen: list[object] = []
    state, error = purge.query_venue(
        lambda: purge.blofin_demo_venue_state(
            settings=_readonly_settings(),
            transport=_venue_transport(seen, status=status, code=code),
        ),
        timeout_seconds=10,
    )
    assert state is None
    assert "could not be queried" in error and "--skip-venue-check" in error
    assert "secret-ish" not in error and "ro-key" not in error
    assert seen, "the venue was actually asked"


def test_blofin_reader_never_reads_a_non_list_page_as_empty() -> None:
    import httpx

    def handle(request: httpx.Request) -> httpx.Response:
        data = {} if request.url.path.endswith("orders-pending") else []
        return httpx.Response(200, json={"code": "0", "data": data})

    state, error = purge.query_venue(
        lambda: purge.blofin_demo_venue_state(
            settings=_readonly_settings(), transport=httpx.MockTransport(handle)
        ),
        timeout_seconds=5,
    )
    assert state is None and "--skip-venue-check" in error


@pytest.mark.parametrize(
    "overrides",
    [
        {"blofin_readonly_api_key": "", "blofin_readonly_api_secret": ""},
        {"blofin_demo_rest_base_url": ""},
        {"blofin_demo_rest_base_url": "https://openapi.blofin.com"},  # live host: never
        {"enable_real_trading": True},
    ],
)
def test_blofin_reader_without_demo_credentials_fails_closed_before_any_request(
    overrides: dict[str, object],
) -> None:
    seen: list[object] = []

    def read() -> object:
        return purge.blofin_demo_venue_state(
            settings=_readonly_settings(**overrides), transport=_venue_transport(seen)
        )

    state, error = purge.query_venue(read, timeout_seconds=5)
    assert state is None and "--skip-venue-check" in error
    assert seen == []


def test_readonly_client_still_refuses_order_writes_on_the_pending_paths() -> None:
    from app.core.blofin_readonly_access import BloFinReadOnlyClient
    from app.core.errors import ExchangeDemoInactiveError

    seen: list[object] = []
    client = BloFinReadOnlyClient(
        base_url=DEMO_HOST,
        api_key="k",
        api_secret="s",
        api_passphrase="p",
        transport=_venue_transport(seen),
    )
    for path in purge.VENUE_PENDING_PATHS.values():
        with pytest.raises(ExchangeDemoInactiveError):
            client.request("POST", path, body={}, signed=True)
        with pytest.raises(ExchangeDemoInactiveError):
            client.request("GET", path, params={"instId": "BTC-USDT", "x": "1"}, signed=True)
        with pytest.raises(ExchangeDemoInactiveError):
            client.request("GET", path, params={"limit": "100"}, signed=False)
    for path in ("/api/v1/trade/cancel-order", "/api/v1/trade/cancel-algo", "/api/v1/trade/order"):
        with pytest.raises(ExchangeDemoInactiveError):
            client.request("POST", path, body={}, signed=True)
    algo = "/api/v1/trade/orders-algo-pending"
    for params in (
        {"limit": "100"},  # orderType is required on the algo path
        {"limit": "100", "orderType": "oco"},
        {"limit": "100", "orderType": "conditional"},
        {"limit": "100", "orderType": "trigger", "after": "a b"},
        {"limit": "100", "orderType": "trigger", "after": ""},
        {"limit": "100", "orderType": "trigger", "before": "a1"},
        {"limit": "101", "orderType": "trigger"},
    ):
        with pytest.raises(ExchangeDemoInactiveError):
            client.request("GET", algo, params=params, signed=True)
    with pytest.raises(ExchangeDemoInactiveError):  # orderType only on the algo path
        client.request(
            "GET",
            "/api/v1/trade/orders-pending",
            params={"limit": "100", "orderType": "limit"},
            signed=True,
        )
    assert seen == []
    for order_type in ("trigger", "trailing_stop"):
        client.request(
            "GET",
            algo,
            params={"limit": "100", "orderType": order_type, "after": "a_1-2"},
            signed=True,
        )
    client.request(
        "GET", "/api/v1/trade/orders-pending", params={"limit": "100", "after": "o1"}, signed=True
    )
    assert len(seen) == 3


def test_skip_venue_check_flag_is_passed_and_printed_loudly(monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    called: list[object] = []
    monkeypatch.setattr(purge, "run", lambda options: called.append(options) or 0)
    argv = [*_EXECUTE, "--skip-venue-check", *_MANUAL]
    assert purge.main(argv) == 0
    assert called == [
        purge.PurgeOptions(
            execute=True,
            skip_venue_check=True,
            operator="sofien",
            manual_venue_check=MANUAL_TOKEN,
            skip_venue_reason="BloFin demo API 503; checked the demo UI: flat, no orders",
        )
    ]
    assert purge.SKIP_VENUE_CHECK_BANNER in capsys.readouterr().out
    assert purge.MANUAL_VENUE_CHECK_TOKEN == MANUAL_TOKEN


_MANUAL = [
    "--manual-venue-check",
    MANUAL_TOKEN,
    "--skip-venue-reason",
    "BloFin demo API 503; checked the demo UI: flat, no orders",
]


@pytest.mark.parametrize(
    "extra",
    [
        ["--skip-venue-check"],  # no manual confirmation, no reason
        ["--skip-venue-check", "--skip-venue-reason", "api down"],  # no confirmation
        ["--skip-venue-check", "--manual-venue-check", MANUAL_TOKEN],
        ["--skip-venue-check", "--manual-venue-check", "yes", "--skip-venue-reason", "x"],
        [
            "--skip-venue-check",
            "--manual-venue-check",
            MANUAL_TOKEN,
            "--skip-venue-reason",
            "   ",
        ],
        _MANUAL,  # confirmation without --skip-venue-check: refuse, it means nothing alone
    ],
)
def test_skip_venue_check_needs_the_manual_confirmation_and_a_reason(
    monkeypatch, capsys, extra: list[str]
) -> None:  # type: ignore[no-untyped-def]
    called: list[object] = []
    monkeypatch.setattr(purge, "run", lambda options: called.append(options) or 0)
    assert purge.main([*_EXECUTE, *extra]) == 2
    assert called == []
    assert "REFUSED" in capsys.readouterr().out


@pytest.mark.parametrize("operator", [None, "", "   ", "x" * 81, "bad\nname"])
def test_execute_requires_an_explicit_operator(monkeypatch, capsys, operator) -> None:  # type: ignore[no-untyped-def]
    called: list[object] = []
    monkeypatch.setattr(purge, "run", lambda options: called.append(options) or 0)
    argv = ["--execute", "--confirm", purge.CONFIRM_TOKEN]
    if operator is not None:
        argv += ["--operator", operator]
    assert purge.main(argv) == 2
    assert called == []
    assert "--operator" in capsys.readouterr().out


def test_dry_run_does_not_need_an_operator(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    called: list[object] = []
    monkeypatch.setattr(purge, "run", lambda options: called.append(options) or 0)
    assert purge.main([]) == 0 and called == [purge.PurgeOptions()]


def test_receipt_actor_names_the_operator_and_the_os_user(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(purge.getpass, "getuser", lambda: "render")
    actor = purge.receipt_actor("sofien")
    assert "sofien" in actor and "render" in actor and len(actor) <= 128
    assert purge.receipt_identity("sofien") == {"operator": "sofien", "os_user": "render"}


# ---------------------------------------------------------------- liveness windows (C3)


def _le(field: str) -> float:
    from app.core.config import Settings

    (bound,) = [m.le for m in Settings.model_fields[field].metadata if hasattr(m, "le")]
    return float(bound)


def test_every_liveness_signal_has_a_window_derived_from_its_writer() -> None:
    labels = {label for label, _, _ in purge.LIVENESS_CHECKS}
    assert labels == set(purge.LIVENESS_WINDOWS)
    for label, (seconds, writer) in purge.LIVENESS_WINDOWS.items():
        assert seconds > 0 and writer, label
        assert f"{seconds} seconds" in {lb: sql for lb, _, sql in purge.LIVENESS_CHECKS}[label], (
            label
        )


def test_liveness_windows_cover_the_slowest_configurable_writer() -> None:
    """A running process must never look dead: each window is at least the longest gap its
    writer can leave between two beats at the largest value its Settings field allows."""
    from app.workers.paper_worker import _FAILURE_BACKOFF_MAX_MULTIPLIER

    loop = _le("watcher_paper_poll_interval_seconds") * _FAILURE_BACKOFF_MAX_MULTIPLIER
    assert loop < purge.SUPERVISED_LOOP_WINDOW_SECONDS
    for label in (
        "trading worker / exit monitor / watcher heartbeat",
        "Telegram runtime lease or heartbeat",
        "paper worker runtime state",
        "watcher heartbeat",
    ):
        assert purge.LIVENESS_WINDOWS[label][0] == purge.SUPERVISED_LOOP_WINDOW_SECONDS
    assert purge.LIVENESS_WINDOWS["Binance REST coordinator lease"][0] > _le(
        "binance_market_lease_heartbeat_seconds"
    )
    assert purge.LIVENESS_WINDOWS["legacy scan worker heartbeat"][0] > _le(
        "worker_scan_interval_seconds"
    )


def test_other_sessions_check_counts_every_role_and_warns_when_hidden() -> None:
    assert "usename = current_user" not in purge.OTHER_SESSIONS_SQL
    assert "current_database()" in purge.OTHER_SESSIONS_SQL
    assert "WARNING" in purge.other_sessions_note(full_visibility=False)
    assert "WARNING" not in purge.other_sessions_note(full_visibility=True)


def test_loss_source_checks_read_the_purged_trade_tables_and_are_guest_scoped() -> None:
    for table in purge.SAME_DAY_LOSS_SOURCE_CHECKS:
        assert purge.dispositions_of(table) == ["PURGE"]
        sql = purge.same_day_risk_sql(table, guest=False, source=True)
        assert sql.endswith("AND NOT " + purge._GUEST_ROW) and "< 0" in sql


def test_every_override_flag_is_receipted() -> None:
    from dataclasses import fields

    from app.schemas.common import AuditEventType

    flags = {f.name for f in fields(purge.PurgeOptions) if f.type in {bool, "bool"}}
    assert flags - {"execute"} == set(purge.OVERRIDE_FLAGS)
    assert AuditEventType.FRESH_START_PURGE_OVERRIDE.name == purge.RECEIPT_ACTION
    assert purge.dispositions_of("audit_logs") == ["KEEP"]
    options = purge.PurgeOptions(execute=True, allow_open_positions=True, skip_venue_check=True)
    assert purge.overrides_used(options) == ["--allow-open-positions", "--skip-venue-check"]
