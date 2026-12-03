"""export_live against an in-memory SQLite table shaped like journal_trades (no real database)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import export_live
import pytest
from sqlalchemy import create_engine, text

DDL = """CREATE TABLE journal_trades (id TEXT, source TEXT, symbol TEXT, timeframe TEXT, direction TEXT,
strategy_label TEXT, planned_entry_price REAL, planned_stop_price REAL, planned_targets TEXT,
entry_price REAL, entry_time TEXT, exit_price REAL, exit_time TEXT, exit_reason TEXT, net_pnl REAL,
planned_risk_amount REAL)"""
TARGETS = json.dumps([{"price": "101", "size_fraction": 0.5}, {"price": "102", "size_fraction": 0.5}])


def seed(conn, rows):
    conn.execute(text(DDL))
    for i, r in enumerate(rows):
        base = {"id": f"id{i}", "source": "paper_execution", "symbol": "BTC-USDT", "timeframe": "1h",
                "direction": "long", "strategy_label": "nested", "planned_entry_price": 100.0,
                "planned_stop_price": 99.0, "planned_targets": TARGETS, "entry_price": 100.0,
                "entry_time": "2025-12-01T10:00:00+00:00", "exit_price": 101.0,
                "exit_time": "2025-12-01T12:00:00+00:00", "exit_reason": "tp", "net_pnl": 5.0,
                "planned_risk_amount": 10.0, **r}
        conn.execute(text(f"INSERT INTO journal_trades VALUES ({', '.join(':' + k for k in base)})"), base)


def test_export_converts_and_filters():
    engine = create_engine("sqlite://")
    with engine.connect() as conn:
        seed(conn, [{}, {"source": "blofin_live_manual"}, {"source": "manual"}, {"symbol": "DOGE-USDT"},
                    {"planned_stop_price": None}, {"direction": "SHORT", "planned_stop_price": 101.0,
                                                   "planned_targets": json.dumps([{"price": "99", "size_fraction": 1.0}])},
                    {"planned_stop_price": 100.5}, {"exit_time": None}])
        trades, skipped = export_live.export(conn, export_live.DEFAULT_SOURCES)
    assert [t["id"] for t in trades] == ["live-id0", "live-id5"]
    first = trades[0]
    ms = int(datetime(2025, 12, 1, 10, tzinfo=UTC).timestamp() * 1000)
    assert first["symbol"] == "BTCUSDT" and first["sign"] == 1 and first["signal_ms"] == ms
    assert first["ladder"] == [[101.0, 0.5], [102.0, 0.5]] and first["stop"] == 99.0
    assert first["actual_r"] == pytest.approx(0.5) and first["source"] == "live" and first["be"] is True
    assert trades[1]["sign"] == -1
    assert skipped == {"unknown_symbol": 1, "no_plan": 1, "bad_geometry": 1}


def test_real_money_source_is_refused_even_when_named():
    engine = create_engine("sqlite://")
    with engine.connect() as conn, pytest.raises(SystemExit, match="real-money"):
        export_live.export(conn, ["paper_execution", "blofin_live_manual"])


def test_symbol_normalisation():
    assert export_live.norm_symbol("btc-usdt-swap") == "BTCUSDT"
    assert export_live.norm_symbol("ETH/USDT") == "ETHUSDT"
