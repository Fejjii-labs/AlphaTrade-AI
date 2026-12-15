"""Open-position snapshots for the V01 (SFP round 1, step 1) golden-set records.

No model calls. Network is used only by the ``fetch`` command; everything else is offline.

V01 enforces one open position per coin inside ``research/backtests/sfp_r1/engine.py``: a signal
whose entry comes before the exit of the trade already open is skipped as ``busy``. The exit time
comes from the 1-minute simulator (``bt3y_common.simulate``), so checking the cap per trade needs
the full V01 trade list, which is rebuilt here from public Binance USD-M archives (no key).

Commands (run from the repository root)::

    python -I evaluation/tools/v01_positions.py fetch      # download + verify raw archives
    backend/.venv/bin/python -I evaluation/tools/v01_positions.py regen   # numpy: run step 1
    python -I evaluation/tools/v01_positions.py apply      # cross-check, write position_snapshot

``fetch`` stores zips under ``evaluation/datasets/klines_cache/raw/`` (git-ignored; the 15m and
1d archives are shared with ``v01_klines.py``) and checks each against its published
``.CHECKSUM``. ``regen`` unpacks them into a temporary data root in the layout
``sfp_r1/data.py`` reads and runs ``sfp_r1/step1.py`` ``main()`` unchanged (its PNG gallery
module is replaced by a no-op, so matplotlib is not needed), then commits the whole V01 trade
list to ``klines_cache/v01_trades.json``. ``apply`` matches each published V01 trade to that
list (entry time exact, entry and stop within one tick; it stops with an error on any miss),
counts the positions open at its entry and writes ``risk_policy.position_snapshot``.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import types
import urllib.request
import zipfile
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
GOLDEN = REPO / "evaluation" / "datasets" / "decision_golden_set.json"
CACHE = REPO / "evaluation" / "datasets" / "klines_cache"
RAW = CACHE / "raw"
MANIFEST = RAW / "positions_manifest.json"
TRADES = CACHE / "v01_trades.json"
RESEARCH = REPO / "research" / "backtests"
SFP_R1 = RESEARCH / "sfp_r1"

BASE = "https://data.binance.vision/data/futures/um/monthly"
MARKET = "Binance USD-M perpetual futures (data.binance.vision data/futures/um monthly archives)"
SYMBOL = "BTCUSDT"
TICK = 0.1
TOLERANCE = TICK + 1e-6
MIN = 60_000

# Candles from Sep 2023 (ATR and level warm-up before the first design entry on 1 Nov 2023)
# to Dec 2025 (exits of the last design-year trades); 1-minute bars and funding cover the
# simulated trades.
KLINE_MONTHS = ("2023-09", "2025-12")
MINUTE_MONTHS = ("2023-10", "2025-12")
KLINE_INTERVALS = ("15m", "1h", "4h", "1d")
CODE_FILES = (
    "research/backtests/bt3y_common.py",
    "research/backtests/bt3y_simulate.py",
    "research/backtests/sfp_r1/data.py",
    "research/backtests/sfp_r1/levels.py",
    "research/backtests/sfp_r1/signals.py",
    "research/backtests/sfp_r1/entries.py",
    "research/backtests/sfp_r1/stops.py",
    "research/backtests/sfp_r1/exits.py",
    "research/backtests/sfp_r1/engine.py",
    "research/backtests/sfp_r1/classify.py",
    "research/backtests/sfp_r1/stats.py",
    "research/backtests/sfp_r1/step1.py",
)
TOOL = "evaluation/tools/v01_positions.py"
CAP_CODE_REF = (
    "research/backtests/sfp_r1/engine.py run(): busy_until = exit_ms; e['t'] < busy_until"
)
PUBLISHED = {"trades": 235, "busy": 210, "reward_below_risk": 21}  # round 1 report, step 1
GALLERY_ID = {f"loss_{n:02d}.png": f"sfp-r1-loss-{n:02d}" for n in range(1, 14)} | {
    f"win_{n:02d}.png": f"sfp-r1-win-{n:02d}" for n in range(1, 6)
}
TRADE_KEYS = (
    "sign",
    "level",
    "lvl",
    "sweep_ms",
    "reclaim_ms",
    "entry_ms",
    "entry",
    "stop",
    "ladder",
    "exit_ms",
    "hits",
    "fills",
    "r",
    "reason",
)


# ---------------------------------------------------------------- data access


def months(first: str, last: str) -> list[str]:
    y, m = map(int, first.split("-"))
    out = []
    while f"{y:04d}-{m:02d}" <= last:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def archives() -> list[tuple[str, str, str]]:
    """(key, url, local path relative to RAW) of every archive ``regen`` reads."""
    out = []
    for interval in (*KLINE_INTERVALS, "1m"):
        span = MINUTE_MONTHS if interval == "1m" else KLINE_MONTHS
        for month in months(*span):
            name = f"{SYMBOL}-{interval}-{month}.zip"
            out.append(
                (
                    f"{interval}/{month}",
                    f"{BASE}/klines/{SYMBOL}/{interval}/{name}",
                    f"{interval}/{name}",
                )
            )
    for month in months(*MINUTE_MONTHS):
        name = f"{SYMBOL}-fundingRate-{month}.zip"
        out.append((f"funding/{month}", f"{BASE}/fundingRate/{SYMBOL}/{name}", f"funding/{name}"))
    return out


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fetch() -> None:
    manifest = {}
    for key, url, rel in archives():
        path = RAW / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            with urllib.request.urlopen(url, timeout=120) as response:
                path.write_bytes(response.read())
        with urllib.request.urlopen(url + ".CHECKSUM", timeout=60) as response:
            published = response.read().decode().split()[0]
        digest = sha256_bytes(path.read_bytes())
        if digest != published:
            path.unlink()
            raise SystemExit(f"checksum mismatch for {url}")
        manifest[key] = {"url": url, "sha256": digest}
        print(key, digest[:12], flush=True)
    MANIFEST.write_text(json.dumps(manifest, indent=1) + "\n")


# ---------------------------------------------------------------- regeneration (numpy)


def _unpack(root: Path) -> None:
    """Raw zips -> <root>/klines, klines1m, funding as ``download_klines.py`` writes them."""
    manifest = json.loads(MANIFEST.read_text())
    for key, _url, rel in archives():
        path = RAW / rel
        if manifest.get(key, {}).get("sha256") != sha256_bytes(path.read_bytes()):
            raise SystemExit(f"{rel} does not match the fetch manifest; run fetch")
        kind = key.split("/")[0]
        folder = root / (
            "funding" if kind == "funding" else "klines1m" if kind == "1m" else "klines"
        )
        folder.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path) as archive:
            for name in archive.namelist():
                if name.endswith(".csv") and "/" not in name:
                    (folder / name).write_bytes(archive.read(name))


def _git_blob(rel: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(REPO), "hash-object", rel], capture_output=True, text=True, check=True
    )
    return out.stdout.strip()


def regen() -> None:
    import numpy as np  # research code dependency; regen runs in the backend virtualenv

    sys.path.insert(0, str(SFP_R1))
    sys.modules["gallery"] = types.SimpleNamespace(chart=lambda *a, **k: None)  # no PNGs
    import step1

    with tempfile.TemporaryDirectory(prefix="v01pos-") as tmp:
        root = Path(tmp) / "data"
        _unpack(root)
        sys.argv = ["step1.py", str(root), str(Path(tmp) / "charts"), tmp]
        step1.main()
        out = json.loads((Path(tmp) / "step1.json").read_text())
    trades = [_trade(t) for t in sorted(out["trades"], key=lambda t: t["entry_ms"])]
    gallery = {}
    for g in out["gallery"]:
        idx = [k for k, t in enumerate(trades) if t["entry_ms"] == g["entry_ms"]]
        gallery[GALLERY_ID[g["file"]]] = idx[0]
    manifest = json.loads(MANIFEST.read_text())
    doc = {
        "what": "Every trade the V01 default (SFP round 1 step 1, BTCUSDT, design years "
        "1 Nov 2023 - 1 Nov 2025) took, regenerated by running step1.main() unchanged.",
        "market": MARKET,
        "symbol": SYMBOL,
        "symbols_in_run": [SYMBOL],
        "command": "backend/.venv/bin/python -I evaluation/tools/v01_positions.py regen",
        "numpy": np.__version__,
        "code": {rel: {"git_blob": _git_blob(rel)} for rel in CODE_FILES},
        "archives": [manifest[key] for key, _, _ in archives()],
        "summary": out["default"]["summary"],
        "counts": out["default"]["counts"],
        "published_counts": PUBLISHED,
        "gallery": gallery,
        "time_unit": "ms since epoch, UTC; exit_ms = the last fill (end of its 1-minute bar)",
        "trades": trades,
    }
    TRADES.write_text(dump_trades(doc))
    print(json.dumps({"trades": len(trades), "counts": doc["counts"], "gallery": gallery}))


def dump_trades(doc: dict) -> str:
    """Indented header, one compact line per trade (small file, one-line diffs)."""
    head = json.dumps({k: v for k, v in doc.items() if k != "trades"}, indent=1)
    rows = ",\n".join("  " + json.dumps(t, separators=(",", ":")) for t in doc["trades"])
    return head[:-2] + ',\n "trades": [\n' + rows + "\n ]\n}\n"


def _trade(t: dict) -> dict:
    row = {k: t[k] for k in TRADE_KEYS}
    row["ladder"] = [[float(p), float(f)] for p, f in row["ladder"]]
    row["fills"] = [[int(a), float(f), float(p), bool(s)] for a, f, p, s in row["fills"]]
    return json.loads(json.dumps(row, default=float))


# ---------------------------------------------------------------- snapshots (stdlib)


def iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def _num(text) -> float:
    return float(str(text).replace(",", "").replace("\u2212", "-"))


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


def match_trade(trades: list[dict], record: dict) -> int:
    """Index of the trade with the record's entry time, side, entry and stop (one tick)."""
    entry_ms = int(datetime.fromisoformat(record["decided_at"]).timestamp() * 1000)
    sign = 1 if record["direction"] == "long" else -1
    rp = record["risk_parameters"]
    entry, stop = _num(rp["entry"]), _num(rp["stop"])
    hits = [
        k
        for k, t in enumerate(trades)
        if t["entry_ms"] == entry_ms
        and t["sign"] == sign
        and abs(t["entry"] - entry) <= TOLERANCE
        and abs(t["stop"] - stop) <= TOLERANCE
    ]
    if len(hits) != 1:
        raise LookupError(
            f"{len(hits)} trades match entry {record['decided_at']} {entry} stop {stop}"
        )
    return hits[0]


def open_at(trades: list[dict], k: int) -> list[int]:
    """Other trades holding a position when trade ``k`` enters (entered before, exit after)."""
    t0 = trades[k]["entry_ms"]
    return [j for j, t in enumerate(trades) if j != k and t["entry_ms"] <= t0 < t["exit_ms"]]


def slice_for(trades: list[dict], k: int) -> list[dict]:
    """The trade, its neighbours, and any trade open at its entry, in entry order."""
    keep = sorted({k, *open_at(trades, k), *(j for j in (k - 1, k + 1) if 0 <= j < len(trades))})
    return [{"index": j, **trades[j]} for j in keep]


def _gap(ms: int) -> str:
    minutes = ms // MIN
    days, rest = divmod(minutes, 1440)
    return (f"{days}d " if days else "") + f"{rest // 60}h {rest % 60:02d}m"


def snapshot(doc: dict, k: int, file_sha: str) -> dict:
    trades = doc["trades"]
    t = trades[k]
    others = open_at(trades, k)
    prev = trades[k - 1] if k > 0 else None
    nxt = trades[k + 1] if k + 1 < len(trades) else None
    sl = slice_for(trades, k)
    if others:
        basis = (
            f"{len(others)} other V01 trade(s) on {SYMBOL} were open at this entry, "
            "above the one-position cap."
        )
    elif prev is None:
        basis = f"No other V01 trade was open at this entry: it is the first {SYMBOL} trade."
    else:
        basis = (
            f"No other V01 trade was open at this entry: the previous {SYMBOL} trade "
            f"exited {iso(prev['exit_ms'])}, "
            f"{_gap(t['entry_ms'] - prev['exit_ms'])} before it."
        )
        if prev["exit_ms"] == t["entry_ms"]:
            basis += (
                " Back to back: the previous trade's last fill is stamped at the end of "
                f"its 1-minute bar ({iso(prev['exit_ms'] - MIN)} to "
                f"{iso(prev['exit_ms'])}), and this market entry is the open at "
                f"{iso(t['entry_ms'])}; the engine counts a position as open only while "
                "entry < exit."
            )
    snap = {
        "status": "overlap" if others else "verified",
        "basis": basis,
        "as_of": iso(t["entry_ms"]),
        "symbol": SYMBOL,
        "open_positions_same_symbol_before_entry": len(others),
        "open_positions_total_before_entry": len(others),
        "open_positions_same_symbol_after_entry": len(others) + 1,
        "symbol_open_position_cap": 1,
        "within_symbol_open_position_cap": not others,
        "total_scope": "all symbols in the V01 run; V01 step 1 traded BTCUSDT only",
        "overlapping_trades": [
            {"entry_at": iso(trades[j]["entry_ms"]), "exit_at": iso(trades[j]["exit_ms"])}
            for j in others
        ],
        "this_trade": {"index": k, "entry_at": iso(t["entry_ms"]), "exit_at": iso(t["exit_ms"])},
        "previous_trade": None
        if prev is None
        else {
            "index": k - 1,
            "entry_at": iso(prev["entry_ms"]),
            "exit_at": iso(prev["exit_ms"]),
            "closed_before_this_entry_by": _gap(t["entry_ms"] - prev["exit_ms"])
            if prev["exit_ms"] <= t["entry_ms"]
            else None,
        },
        "next_trade": None
        if nxt is None
        else {
            "index": k + 1,
            "entry_at": iso(nxt["entry_ms"]),
            "entered_after_this_exit_by": _gap(nxt["entry_ms"] - t["exit_ms"])
            if nxt["entry_ms"] >= t["exit_ms"]
            else None,
        },
        "provenance": {
            "source": "full V01 trade list regenerated from public Binance USD-M klines "
            "(15m, 1h, 4h, 1d, 1m) and funding rates; exits from the 1-minute simulator",
            "trade_list": "evaluation/datasets/klines_cache/v01_trades.json",
            "trade_list_sha256": file_sha,
            "trade_list_trades": len(trades),
            "slice_indices": [row["index"] for row in sl],
            "slice_sha256": sha256_bytes(canonical(sl)),
            "slice_digest_rule": f"{TOOL} canonical(slice_for(trades, index)): sorted-key "
            "compact JSON",
            "code_ref": f"{CAP_CODE_REF}; {TOOL} open_at()",
            "regenerated_by": "research/backtests/sfp_r1/step1.py main(), run unchanged",
            "match": "entry time exact, side equal, entry and stop within one tick (0.1)",
            "matched_entry": t["entry"],
            "matched_stop": t["stop"],
            "tool": TOOL,
        },
    }
    return snap


def v01_items(data: dict) -> list[dict]:
    return [
        i
        for i in data["items"]
        if i["id"] in GALLERY_ID.values() or i["id"].startswith("sfp-r1-loss-07-")
    ]


def apply() -> None:
    raw = TRADES.read_bytes()
    doc = json.loads(raw)
    file_sha = sha256_bytes(raw)
    trades = doc["trades"]
    data = json.loads(GOLDEN.read_text())
    report, missing = [], []
    by_id = {}
    for item in v01_items(data):
        if item["id"] not in GALLERY_ID.values():
            continue
        try:
            k = match_trade(trades, item["record"])
        except LookupError as exc:
            missing.append(f"{item['id']}: {exc}")
            continue
        if doc["gallery"].get(item["id"]) != k:
            missing.append(
                f"{item['id']}: matched trade {k} is not step 1's gallery pick "
                f"{doc['gallery'].get(item['id'])}"
            )
            continue
        by_id[item["id"]] = k
    if missing:
        raise SystemExit("not reproduced, nothing written:\n" + "\n".join(missing))
    for item in v01_items(data):
        key = item["id"] if item["id"] in by_id else "sfp-r1-loss-07"
        snap = snapshot(doc, by_id[key], file_sha)
        if key != item["id"]:
            snap["variant_of"] = key
            snap["note"] = (
                "Same trade as sfp-r1-loss-07 (the stop of this variant was "
                "mutated on purpose); matched on the original record."
            )
        item["record"]["risk_parameters"]["risk_policy"]["position_snapshot"] = snap
        report.append((item["id"], snap["status"], snap["open_positions_same_symbol_before_entry"]))
    GOLDEN.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "fetch":
        fetch()
    elif command == "regen":
        regen()
    elif command == "apply":
        apply()
    else:
        raise SystemExit(__doc__)
