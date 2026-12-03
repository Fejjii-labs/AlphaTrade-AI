"""Export live DEMO trades from the journal to a trade-set file for the lab. Run by the owner.

  ALPHATRADE_EXPORT_DB_URL=postgresql://... python -I research/lab/export_live.py --out live_trades.json

The DB URL is read from the environment (or --db-url) and is never printed or written. The
connection is read-only (one SELECT on ``journal_trades``, in a READ ONLY transaction). Needs
``sqlalchemy`` and a driver (``psycopg``); run it with the backend virtualenv's python.

Only closed trades of the demo / paper sources are exported. ``blofin_live_manual`` (real
money) is refused, even if named in --sources. Each record keeps the planned entry/stop/targets
(the baseline), the actual fill, the exit and the realised R (``actual_r`` = net PnL / planned
risk amount, None when the risk amount is missing).

ASSUMPTIONS (UNKNOWN until checked against a real database; flagged, not verified here):
- ``planned_targets`` is a JSON list of {"price", "size_fraction"} (schemas/journal_trades.py);
- ``entry_price`` / ``entry_time`` are the actual fill; ``planned_stop_price`` is the stop;
- break-even after TP1 is assumed ON for live trades (``be: true``) unless --no-be is given.

Then merge into the dev set:  python -I research/lab/build_trades.py --data <dir> --set dev --live live_trades.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys

DEFAULT_SOURCES = ["paper_execution", "system", "blofin_demo_manual", "manual_demo_test"]
FORBIDDEN = {"blofin_live_manual"}
KNOWN = {"BTCUSDT", "ETHUSDT", "ZECUSDT", "TAOUSDT", "HYPEUSDT"}
SQL = """
SELECT id, source, symbol, timeframe, direction, strategy_label, planned_entry_price,
       planned_stop_price, planned_targets, entry_price, entry_time, exit_price, exit_time,
       exit_reason, net_pnl, planned_risk_amount
FROM journal_trades
WHERE exit_time IS NOT NULL AND entry_time IS NOT NULL AND entry_price IS NOT NULL
  AND lower(CAST(source AS TEXT)) IN ({marks})
ORDER BY entry_time
"""


def norm_symbol(raw: str) -> str:
    s = raw.upper().replace("-SWAP", "").replace("/", "").replace("-", "").replace("_", "")
    return s.removesuffix("PERP")


def to_ms(value) -> int:
    from datetime import UTC, datetime

    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return int(value.timestamp() * 1000)


def convert(row: dict, *, be: bool = True) -> tuple[dict | None, str | None]:
    """One journal row -> a lab trade record, or (None, reason)."""
    symbol = norm_symbol(str(row["symbol"]))
    if symbol not in KNOWN:
        return None, "unknown_symbol"
    targets = row.get("planned_targets")
    if isinstance(targets, str):
        targets = json.loads(targets)
    if not targets or row.get("planned_stop_price") is None:
        return None, "no_plan"
    direction = str(row["direction"]).lower().split(".")[-1]
    if direction not in ("long", "short"):
        return None, "bad_direction"
    sign = 1 if direction == "long" else -1
    entry, stop = float(row["entry_price"]), float(row["planned_stop_price"])
    ladder = [[float(t["price"]), float(t.get("size_fraction", 1.0))] for t in targets]
    if (entry - stop) * sign <= 0 or any((p - entry) * sign <= 0 for p, _ in ladder):
        return None, "bad_geometry"
    if sum(f for _, f in ladder) > 1.0 + 1e-9:
        return None, "bad_fractions"
    risk_amount = row.get("planned_risk_amount")
    actual_r = float(row["net_pnl"]) / float(risk_amount) if risk_amount and row.get("net_pnl") is not None and float(risk_amount) else None
    ms = to_ms(row["entry_time"])
    return {
        "id": f"live-{row['id']}", "source": "live", "family": "live", "symbol": symbol,
        "tf": str(row["timeframe"]), "sign": sign, "signal_ms": ms, "entry_ms": ms,
        "entry": entry, "stop": stop, "ladder": ladder, "be": be, "trail": 5, "stage": None,
        "label": row.get("strategy_label"), "exit_reason": row.get("exit_reason"),
        "exit_ms": to_ms(row["exit_time"]), "exit_price": float(row["exit_price"]) if row.get("exit_price") is not None else None,
        "actual_r": actual_r, "recorded_r": {},
    }, None


def export(conn, sources, *, be=True) -> tuple[list[dict], dict]:
    from sqlalchemy import text

    sources = [s.lower() for s in sources]
    bad = FORBIDDEN & set(sources)
    if bad:
        raise SystemExit(f"refused: {sorted(bad)} is a real-money source and is never exported")
    marks = ", ".join(f":s{i}" for i in range(len(sources)))
    rows = conn.execute(text(SQL.format(marks=marks)), {f"s{i}": s for i, s in enumerate(sources)})
    trades, skipped = [], {}
    for row in rows.mappings():
        trade, why = convert(dict(row), be=be)
        if trade:
            trades.append(trade)
        else:
            skipped[why] = skipped.get(why, 0) + 1
    return trades, skipped


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--db-url", help="prefer the ALPHATRADE_EXPORT_DB_URL environment variable")
    ap.add_argument("--sources", default=",".join(DEFAULT_SOURCES))
    ap.add_argument("--no-be", action="store_true", help="assume break-even after TP1 is OFF")
    a = ap.parse_args()
    url = a.db_url or os.environ.get("ALPHATRADE_EXPORT_DB_URL")
    if not url:
        print("set ALPHATRADE_EXPORT_DB_URL (or --db-url)", file=sys.stderr)
        return 2
    from sqlalchemy import create_engine, text

    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    engine = create_engine(url)
    with engine.connect() as conn:
        if engine.dialect.name == "postgresql":
            conn.execute(text("SET TRANSACTION READ ONLY"))
        trades, skipped = export(conn, a.sources.split(","), be=not a.no_be)
    with open(a.out, "w") as handle:
        json.dump(trades, handle, indent=1)
    print(f"exported {len(trades)} trades to {a.out}; skipped {skipped or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
