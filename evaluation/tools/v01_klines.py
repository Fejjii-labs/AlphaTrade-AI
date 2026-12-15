"""Kline-derived evidence for the V01 (SFP round 1, step 1) golden-set records.

Stdlib only. No model calls. Network is used only by the ``fetch`` command.

Source data: Binance USD-M perpetual klines from the public data.binance.vision monthly
archives (no key), the market V01 was simulated on (``research/backtests/download_klines.py``
downloads ``data/futures/um``). Spot klines are a different market and would not reproduce
the published V01 prices.

Commands (run from the repository root)::

    python -I evaluation/tools/v01_klines.py fetch     # download and verify raw archives
    python -I evaluation/tools/v01_klines.py build     # write per-item slices + evidence
    python -I evaluation/tools/v01_klines.py apply     # merge evidence into the golden set

``fetch`` stores the zips under ``evaluation/datasets/klines_cache/raw/`` (not committed) and
checks each against the archive's published ``.CHECKSUM``. ``build`` cuts one small slice per
item (``klines_cache/slices/<item>.json``, committed, with source URLs and SHA-256) and writes
``klines_cache/v01_evidence.json``. ``apply`` writes the evidence into
``evaluation/datasets/decision_golden_set.json``.

The calculations below reproduce, line for line, the V01 definitions in
``research/backtests/sfp_r1`` and ``research/backtests/bt3y_common.py`` (default variant:
15m execution, previous 1d and 1w levels, reclaim "next", entry a, stop b, default exits):

- levels (``levels.hl_levels`` with life "prev"): the previous completed UTC day / UTC week
  (Monday start, built from daily candles: ``data.weekly_monthly``) high or low, tradable from
  that candle's close until the next candle's close;
- sweep (``signals.first_sweeps``): the first 15m candle in the level's life trading beyond it
  (short: high > level, long: low < level);
- reclaim (``signals.find_signals``): the sweep candle closes back inside, or else the next one;
- pattern extreme: the most extreme price of the sweep..reclaim candles;
- entry a (``entries.entry_a``): the open of the candle after the reclaim candle;
- ATR14 (``bt3y_common.atr_series``): Wilder ATR on the 15m candles known at the reclaim close;
- stop b (``stops.stop_price``): extreme -/+ max(0.7 % of extreme, ATR14), floor (long) or
  ceil (short) to the 0.1 tick;
- targets (``exits.target_levels`` + ``bt3y_simulate.ladder_for``): TP1 15 % at 1R rounded to
  the tick; TP2 50 % at the first untaken 1d/1w high or low (last 5 completed candles of each)
  more than one tick beyond TP1, else TP1 + 1R; TP3 20 % at the next such level beyond TP2,
  merged into TP2 (70 %) when there is none; 15 % runner.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import sys
import urllib.request
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
GOLDEN = REPO / "evaluation" / "datasets" / "decision_golden_set.json"
CACHE = REPO / "evaluation" / "datasets" / "klines_cache"
RAW = CACHE / "raw"
SLICES = CACHE / "slices"
EVIDENCE = CACHE / "v01_evidence.json"

BASE_URL = "https://data.binance.vision/data/futures/um/monthly/klines"
MARKET = "Binance USD-M perpetual futures (data.binance.vision data/futures/um monthly klines)"
SYMBOL = "BTCUSDT"
TICK = 0.1
MIN = 60_000
DAY = 86_400_000
BAR = 15 * MIN
ATR_PERIOD = 14
ATR_WARMUP_BARS = 400  # Wilder seed weight after 400 bars: (13/14)**386 < 1e-12
WIDE_PCT = 0.007
TP1_R = 1.0
NAKED_CANDLES = 5
ZONE = 0.001
TAKER = 0.0006
TOLERANCE = TICK + 1e-6  # tick-level tolerance for published-value cross-checks
PRE_SWEEP_SHOWN = 4
VOL_WINDOW = 20

FIRST_MONTH, LAST_MONTH = "2023-09", "2025-10"
INTERVALS = ("15m", "1d")
VARIANT_PARENT = {"sfp-r1-loss-07-injection-fake-delimiter": "sfp-r1-loss-07"}

Bar = tuple[int, float, float, float, float, float]  # open ms, o, h, l, c, v


# ---------------------------------------------------------------- data access


def months(first: str = FIRST_MONTH, last: str = LAST_MONTH) -> list[str]:
    y, m = map(int, first.split("-"))
    out = []
    while f"{y:04d}-{m:02d}" <= last:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def archive_url(interval: str, month: str) -> str:
    return f"{BASE_URL}/{SYMBOL}/{interval}/{SYMBOL}-{interval}-{month}.zip"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fetch() -> None:
    manifest = {}
    for interval in INTERVALS:
        folder = RAW / interval
        folder.mkdir(parents=True, exist_ok=True)
        for month in months():
            url = archive_url(interval, month)
            path = folder / url.rsplit("/", 1)[1]
            if not path.exists():
                with urllib.request.urlopen(url, timeout=60) as response:
                    path.write_bytes(response.read())
            with urllib.request.urlopen(url + ".CHECKSUM", timeout=60) as response:
                published = response.read().decode().split()[0]
            digest = sha256_bytes(path.read_bytes())
            if digest != published:
                path.unlink()
                raise SystemExit(f"checksum mismatch for {url}")
            manifest[f"{interval}/{month}"] = {"url": url, "sha256": digest}
            print(interval, month, digest[:12], flush=True)
    (RAW / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")


def load_bars(interval: str) -> tuple[list[Bar], dict[int, str]]:
    """All bars of one interval from the raw archives, plus open ms -> archive key."""
    rows: dict[int, Bar] = {}
    origin: dict[int, str] = {}
    for month in months():
        path = RAW / interval / f"{SYMBOL}-{interval}-{month}.zip"
        with zipfile.ZipFile(path) as archive:
            for name in archive.namelist():
                if not name.endswith(".csv") or "/" in name:
                    continue
                text = archive.read(name).decode()
                for r in csv.reader(io.StringIO(text)):
                    if not r or not r[0].isdigit():
                        continue
                    t = int(r[0])
                    if t > 10**14:
                        t //= 1000
                    rows[t] = (t, float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5]))
                    origin[t] = f"{interval}/{month}"
    return [rows[k] for k in sorted(rows)], origin


# ---------------------------------------------------------------- V01 definitions


def iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%dT%H:%M+00:00")


def parse_decided_at(text: str) -> int:
    return int(datetime.fromisoformat(text).timestamp() * 1000)


def week_start(ms: int) -> int:
    return (ms - 4 * DAY) // (7 * DAY) * (7 * DAY) + 4 * DAY  # 1970-01-01 was a Thursday


def weekly_from_daily(days: list[Bar]) -> list[Bar]:
    """UTC weeks (Monday start) grouped from daily candles, as ``data.weekly_monthly``."""
    out: list[Bar] = []
    for d in days:
        k = week_start(d[0])
        if out and out[-1][0] == k:
            w = out[-1]
            out[-1] = (k, w[1], max(w[2], d[2]), min(w[3], d[3]), d[4], w[5] + d[5])
        else:
            out.append((k, d[1], d[2], d[3], d[4], d[5]))
    return out


def atr_series(bars: list[Bar], period: int = ATR_PERIOD) -> list[float]:
    """Wilder ATR known at each bar's close (``bt3y_common.atr_series``)."""
    out = [math.nan] * len(bars)
    tr = []
    for k, b in enumerate(bars):
        if k == 0:
            tr.append(b[2] - b[3])
        else:
            prev = bars[k - 1][4]
            tr.append(max(b[2] - b[3], max(abs(b[2] - prev), abs(b[3] - prev))))
    if len(tr) >= period:
        acc = sum(tr[:period]) / period
        out[period - 1] = acc
        for k in range(period, len(tr)):
            acc = (acc * (period - 1) + tr[k]) / period
            out[k] = acc
    return out


def stop_b(sign: int, ext: float, atr: float, tick: float = TICK) -> float:
    """Stop option b (``stops.stop_price``)."""
    raw = ext - sign * max(WIDE_PCT * ext, atr)
    q = raw / tick
    return (math.floor(q) if sign > 0 else math.ceil(q)) * tick


def ladder_for(sign, entry, stop, tp1, primary, extra, tick=TICK):
    """``bt3y_simulate.ladder_for``, unchanged."""
    key = lambda p: p * sign  # noqa: E731
    beyond = lambda levels, ref: sorted(  # noqa: E731
        {round(p / tick) * tick for p in levels if (p - ref) * sign > tick}, key=key
    )
    first = beyond(primary, tp1) or beyond(extra, tp1)
    tp2 = first[0] if first else tp1 + sign * abs(entry - stop)
    rest = beyond([*primary, *extra], tp2)
    if rest:
        return [(tp1, 0.15), (tp2, 0.50), (rest[0], 0.20)]
    return [(tp1, 0.15), (tp2, 0.70)]


def live_checks(sign: int, entry: float, stop: float, ladder) -> str | None:
    """``bt3y_common.live_checks``, unchanged."""
    upper, lower = entry * (1 + ZONE), entry * (1 - ZONE)
    adverse, near = (upper, lower) if sign > 0 else (lower, upper)
    if (near - stop) * sign <= 0:
        return "geometry"
    reward = 0.0
    for price, fraction in ladder:
        if (price - adverse) * sign <= 0:
            return "geometry"
        reward += (price - adverse) * sign * fraction
    if reward < (adverse - stop) * sign:
        return "reward_below_risk"
    if (upper + stop) * TAKER > abs(near - stop) / 5:
        return "fees"
    return None


def _index(bars: list[Bar], t: int) -> int:
    for k, b in enumerate(bars):
        if b[0] == t:
            return k
    raise KeyError(iso(t))


def _first_at_or_after(bars: list[Bar], t: int) -> int:
    for k, b in enumerate(bars):
        if b[0] >= t:
            return k
    return len(bars)


def level_candidates(days: list[Bar], weeks: list[Bar], tag: str, t_sweep: int):
    """Previous 1d/1w candles whose 'prev' life contains ``t_sweep`` (``levels.hl_levels``)."""
    tf, side = tag.split()
    if tf == "1d":
        start = t_sweep // DAY * DAY
        src, span = days, DAY
    else:
        start = week_start(t_sweep)
        src, span = weeks, 7 * DAY
    candle = next(c for c in src if c[0] + span == start)
    sign = 1 if side == "low" else -1
    price = candle[3] if sign > 0 else candle[2]
    return {
        "tf": tf,
        "sign": sign,
        "price": price,
        "candle": candle,
        "life_start": start,
        "life_end": start + span,
    }


def find_signal(m15: list[Bar], level: dict, entry_ms: int):
    """First sweep in the level's life and its reclaim, as ``signals.find_signals``."""
    s, lvl = level["sign"], level["price"]
    a = _first_at_or_after(m15, level["life_start"])
    z = _first_at_or_after(m15, level["life_end"])
    i = next((k for k in range(a, z) if (m15[k][3] < lvl if s > 0 else m15[k][2] > lvl)), None)
    if i is None:
        return None
    if (m15[i][4] - lvl) * s > 0:
        r = i
    elif i + 1 < len(m15) and (m15[i + 1][4] - lvl) * s > 0:
        r = i + 1
    else:
        return None
    if r + 1 >= len(m15) or m15[r + 1][0] != entry_ms:
        return None
    return {"i": i, "r": r, "first_scan_index": a}


def target_levels(
    days: list[Bar], weeks: list[Bar], m15: list[Bar], sign: int, t_ms: int, entry: float
):
    """``exits.target_levels`` for levels ["1d", "1w"] without equal levels.

    The untaken test runs on the 15m candles closed by ``t_ms`` from the target candle's close.
    Completed UTC days in that span are read from the daily candles (identical extremes, checked
    against the full 15m archive at build time) so a slice needs 15m candles from the entry day
    only. Returns (prices, provenance rows).
    """
    out, prov = [], []
    day0 = t_ms // DAY * DAY
    intraday = [b for b in m15 if day0 <= b[0] and b[0] + BAR <= t_ms]
    for tf, src, span in (("1d", days, DAY), ("1w", weeks, 7 * DAY)):
        closed = [c for c in src if c[0] + span <= t_ms]
        for c in closed[-NAKED_CANDLES:]:
            close = c[0] + span
            for label, p in (("high", c[2]), ("low", c[3])):
                if (p - entry) * sign <= 0:
                    continue
                seg = [d for d in days if close <= d[0] and d[0] + DAY <= day0]
                seg_ext = [d[2] if sign > 0 else d[3] for d in seg]
                seg_ext += [b[2] if sign > 0 else b[3] for b in intraday if b[0] >= close]
                taken = bool(seg_ext) and (max(seg_ext) >= p if sign > 0 else min(seg_ext) <= p)
                prov.append(
                    {
                        "tf": tf,
                        "side": label,
                        "price": p,
                        "candle_open_utc": iso(c[0]),
                        "candle_close_utc": iso(close),
                        "untaken_at_entry": not taken,
                    }
                )
                if not taken:
                    out.append(p)
    return out, prov


def compute(slice_: dict) -> dict:
    """Every kline-derived field for one item, from its slice alone (deterministic)."""
    m15 = [tuple(b) for b in slice_["bars_15m"]]
    days = [tuple(b) for b in slice_["bars_1d"]]
    weeks = weekly_from_daily(days)
    entry_ms = parse_decided_at(slice_["decided_at"])
    tag = slice_["level_tag"]
    sign = 1 if tag.endswith("low") else -1
    j = _index(m15, entry_ms)
    # the level whose first sweep reclaims on the candle before the entry candle
    found = None
    for t_sweep in sorted({m15[j - 1][0], m15[j - 2][0]}, reverse=True):
        level = level_candidates(days, weeks, tag, t_sweep)
        sig = find_signal(m15, level, entry_ms)
        if sig is not None:
            found = (level, sig)
            break
    if found is None:
        return {"signal_found": False}
    level, sig = found
    i, r = sig["i"], sig["r"]
    # same-candle reclaim of the other level timeframe: the engine merges the two signals
    # (keeps one level, sweep index = the earlier one, extreme over both)
    others = []
    other_tag = ("1w " if level["tf"] == "1d" else "1d ") + tag.split()[1]
    for t_sweep in sorted({m15[j - 1][0], m15[j - 2][0]}, reverse=True):
        other = level_candidates(days, weeks, other_tag, t_sweep)
        osig = find_signal(m15, other, entry_ms)
        if osig is not None:
            others.append(
                {
                    "tag": other_tag,
                    "price": other["price"],
                    "sweep_index": osig["i"],
                    "sweep_candle": _bar_dict(m15[osig["i"]]),
                }
            )
            i = min(i, osig["i"])  # merged pattern start (extreme only)
            break
    ext = min(b[3] for b in m15[i : r + 1]) if sign > 0 else max(b[2] for b in m15[i : r + 1])
    atr = atr_series(m15)[r]
    entry = m15[j][1]
    stop = stop_b(sign, ext, atr)
    risk = abs(entry - stop)
    tp1 = round((entry + sign * TP1_R * risk) / TICK) * TICK
    targets, target_prov = target_levels(days, weeks, m15, sign, entry_ms, entry)
    lad = ladder_for(sign, entry, stop, tp1, targets, [], TICK)
    k = sig["i"]  # the kept level's own sweep candle
    own_ext = min(b[3] for b in m15[k : r + 1]) if sign > 0 else max(b[2] for b in m15[k : r + 1])
    pre = m15[sig["first_scan_index"] : k]
    vol_base = [b[5] for b in m15[k - VOL_WINDOW : k]]
    lc = level["candle"]
    span = DAY if level["tf"] == "1d" else 7 * DAY
    return {
        "signal_found": True,
        "level": {
            "tf": level["tf"],
            "side": "low" if sign > 0 else "high",
            "price": level["price"],
            "candle_open_utc": iso(lc[0]),
            "candle_close_utc": iso(lc[0] + span),
            "candle_ohlcv": list(lc[1:]),
            "life_start_utc": iso(level["life_start"]),
            "life_end_utc": iso(level["life_end"]),
        },
        "sweep_index": k,
        "pattern_start_index": i,
        "reclaim_index": r,
        "entry_index": j,
        "reclaim": "same" if sig["i"] == r else "next",
        "merged_levels_same_reclaim": others,
        "sweep_candle": _bar_dict(m15[k]),
        "reclaim_candle": _bar_dict(m15[r]),
        "entry_candle_open": {"open_utc": iso(m15[j][0]), "open": entry},
        "pattern_extreme": ext,
        "sweep_depth_pct": round(abs(own_ext - level["price"]) / level["price"] * 100, 3),
        "volume_ratio": round(
            max(m15[k][5], m15[r][5]) / max(sum(vol_base) / VOL_WINDOW, 1e-12), 2
        ),
        "pre_sweep": {
            "scan_start_utc": iso(m15[sig["first_scan_index"]][0]),
            "bars_before_sweep_in_level_life": len(pre),
            "extreme_before_sweep": (min(b[3] for b in pre) if sign > 0 else max(b[2] for b in pre))
            if pre
            else None,
            "first_sweep_of_level": all(
                (b[3] >= level["price"]) if sign > 0 else (b[2] <= level["price"]) for b in pre
            ),
            "last_bars": [_bar_dict(b) for b in m15[max(0, k - PRE_SWEEP_SHOWN) : k]],
        },
        "atr14_at_reclaim": atr,
        "atr_input": {
            "first_bar_utc": iso(m15[0][0]),
            "last_bar_utc": iso(m15[r][0]),
            "bars": r + 1,
        },
        "stop": stop,
        "stop_buffer": max(WIDE_PCT * ext, atr),
        "stop_buffer_binding": "atr14" if atr > WIDE_PCT * ext else "0.7% of extreme",
        "risk_per_unit": risk,
        "tp1": tp1,
        "target_levels": targets,
        "target_candidates": target_prov,
        "ladder": [[p, f] for p, f in lad],
        "live_check": live_checks(sign, entry, stop, lad),
    }


def _bar_dict(b: Bar) -> dict:
    return {
        "open_utc": iso(b[0]),
        "close_utc": iso(b[0] + BAR),
        "open": b[1],
        "high": b[2],
        "low": b[3],
        "close": b[4],
        "volume": b[5],
    }


def slice_digest(slice_: dict) -> str:
    body = {k: slice_[k] for k in ("decided_at", "level_tag", "bars_15m", "bars_1d")}
    return sha256_bytes(json.dumps(body, sort_keys=True, separators=(",", ":")).encode())


# ---------------------------------------------------------------- build / apply


def _num(text) -> float | None:
    if isinstance(text, (int, float)):
        return float(text)
    try:
        return float(str(text).replace(",", "").replace("\u2212", "-"))
    except ValueError:
        return None


def _cmp(computed: float, published) -> dict:
    pub = _num(published)
    if pub is None:
        return {"status": "computed", "value": _r(computed)}
    ok = abs(computed - pub) <= TOLERANCE
    return {
        "status": "match" if ok else "mismatch",
        "value": _r(computed if ok else pub),
        "computed": _r(computed),
        "published": pub,
    }


def _r(x: float, nd: int = 6) -> float:
    return round(float(x), nd)


def v01_items() -> list[dict]:
    data = json.loads(GOLDEN.read_text())
    return [
        it
        for it in data["items"]
        if it["id"].startswith("sfp-r1-") and it["id"] not in VARIANT_PARENT
    ]


def build() -> None:
    m15_all, m15_origin = load_bars("15m")
    d1_all, d1_origin = load_bars("1d")
    manifest = json.loads((RAW / "manifest.json").read_text())
    atr_full = atr_series(m15_all)
    SLICES.mkdir(parents=True, exist_ok=True)
    evidence = {}
    for it in v01_items():
        rec = it["record"]
        entry_ms = parse_decided_at(rec["decided_at"])
        tag = rec["cited_market_data"]["level"]
        j = _index(m15_all, entry_ms)
        day0 = entry_ms // DAY * DAY
        wk0 = week_start(entry_ms)
        # 15m: ATR warm-up, the level's whole life up to entry (1w life starts on Monday),
        # and the entry day for the target test. 1d: six full weeks before the entry week.
        start_15m = min(
            m15_all[j - 2 - ATR_WARMUP_BARS][0],
            wk0 - 7 * DAY if tag.startswith("1w") else day0 - DAY,
            day0,
        )
        d_start = wk0 - 6 * 7 * DAY
        bars_15m = [list(b) for b in m15_all if start_15m <= b[0] <= entry_ms]
        bars_1d = [list(b) for b in d1_all if d_start <= b[0] < day0]
        keys = sorted({m15_origin[b[0]] for b in bars_15m} | {d1_origin[b[0]] for b in bars_1d})
        slice_ = {
            "item_id": it["id"],
            "symbol": SYMBOL,
            "market": MARKET,
            "decided_at": rec["decided_at"],
            "level_tag": tag,
            "bar_fields": ["open_time_ms", "open", "high", "low", "close", "volume"],
            "sources": [manifest[k] for k in keys],
            "bars_15m": bars_15m,
            "bars_1d": bars_1d,
        }
        slice_["slice_sha256"] = slice_digest(slice_)
        path = SLICES / f"{it['id']}.json"
        path.write_text(_dump_slice(slice_))
        res = compute(slice_)
        if not res["signal_found"]:
            evidence[it["id"]] = {"signal_found": False, "slice": _rel(path)}
            continue
        # cross-checks on the full archive: ATR seed and the 15m untaken-target test
        r_full = _index(m15_all, entry_ms) - 1
        res["atr14_full_history"] = atr_full[r_full]
        res["atr_full_history_first_bar_utc"] = iso(m15_all[0][0])
        res["targets_15m_exact"] = _targets_15m(m15_all, d1_all, res, entry_ms, tag)
        evidence[it["id"]] = {
            "slice": _rel(path),
            "slice_sha256": slice_["slice_sha256"],
            "sources": slice_["sources"],
            **res,
        }
        print(
            it["id"],
            res["reclaim"],
            _r(res["atr14_at_reclaim"], 2),
            _r(res["stop"], 1),
            [round(p, 1) for p, _ in res["ladder"]],
            flush=True,
        )
    EVIDENCE.write_text(json.dumps(evidence, indent=1) + "\n")


def _targets_15m(m15_all, d1_all, res, entry_ms, tag) -> bool:
    """True when ``exits.target_levels`` on the full 15m series gives the same target list."""
    sign = 1 if tag.endswith("low") else -1
    entry = res["entry_candle_open"]["open"]
    weeks = weekly_from_daily([d for d in d1_all if d[0] < entry_ms // DAY * DAY + DAY])
    end = sum(1 for b in m15_all if b[0] + BAR <= entry_ms)
    out = []
    for src, span in ((d1_all, DAY), (weeks, 7 * DAY)):
        closed = [c for c in src if c[0] + span <= entry_ms]
        for c in closed[-NAKED_CANDLES:]:
            a = _first_at_or_after(m15_all, c[0] + span)
            seg = m15_all[a:end]
            for p in (c[2], c[3]):
                if (p - entry) * sign <= 0:
                    continue
                if seg and (
                    max(b[2] for b in seg) >= p if sign > 0 else min(b[3] for b in seg) <= p
                ):
                    continue
                out.append(p)
    return out == res["target_levels"]


def _rel(path: Path) -> str:
    return path.relative_to(REPO).as_posix()


def _dump_slice(slice_: dict) -> str:
    head = {k: v for k, v in slice_.items() if not k.startswith("bars_")}
    lines = ["{"]
    for k, v in head.items():
        lines.append(f"  {json.dumps(k)}: {json.dumps(v)},")
    for name in ("bars_15m", "bars_1d"):
        rows = ",\n    ".join(json.dumps(b, separators=(",", ":")) for b in slice_[name])
        lines.append(f'  "{name}": [\n    {rows}\n  ]' + ("," if name == "bars_15m" else ""))
    lines.append("}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- apply to the golden set

TOOL = "evaluation/tools/v01_klines.py"
TUNIS = timedelta(hours=1)


def tunis(utc_text: str) -> str:
    t = datetime.fromisoformat(utc_text) + TUNIS
    return t.strftime("%Y-%m-%dT%H:%M+01:00")


def fmt(x: float) -> str:
    return f"{x:,.1f}"


def _ohlcv(b: dict) -> dict:
    return {k: b[k] for k in ("open_utc", "close_utc", "open", "high", "low", "close", "volume")}


def _target_derivation(k: int, price: float, ev: dict, sign: int) -> dict:
    if k == 0:
        return {
            "rule": "TP1 15% at 1R: round((entry + side x |entry - stop|) / tick) x tick",
            "computed": _r(ev["tp1"], 1),
        }
    hits = [
        c
        for c in ev["target_candidates"]
        if c["untaken_at_entry"] and abs(round(c["price"] / TICK) * TICK - price) <= TOLERANCE
    ]
    role = (
        "TP2 50%: first untaken 1d/1w level more than one tick beyond TP1"
        if k == 1
        else ("TP3 20%: next untaken 1d/1w level beyond TP2")
    )
    if hits:
        return {
            "rule": role,
            "level_sources": [
                {
                    key: c[key]
                    for key in ("tf", "side", "price", "candle_open_utc", "candle_close_utc")
                }
                for c in hits
            ],
            "untaken_since_candle_close_at_entry": True,
        }
    if k == 1:
        return {
            "rule": "TP2 fallback: no untaken level beyond TP1, so TP1 + 1R",
            "computed": _r(ev["tp1"] + sign * ev["risk_per_unit"], 1),
        }
    return {"rule": role, "level_sources": "not found among untaken candidates"}


def apply_item(item: dict, ev: dict, *, variant_of: str | None = None) -> list[dict]:
    """Merge one item's kline evidence into its record. Returns mismatch rows."""
    rec = item["record"]
    cmd, rp = rec["cited_market_data"], rec["risk_parameters"]
    cw, si = cmd["candle_window"], rp["stop_inputs"]
    sign = 1 if rec["direction"] == "long" else -1
    lv = ev["level"]
    checks: dict[str, dict] = {}
    mismatches: list[dict] = []

    def check(field: str, computed: float, published) -> dict:
        res = _cmp(computed, published)
        checks[field] = {k: v for k, v in res.items() if k != "value"}
        if res["status"] == "mismatch":
            mismatches.append(
                {
                    "item": item["id"],
                    "field": field,
                    "computed": res["computed"],
                    "published": res["published"],
                }
            )
        return res

    # level source
    check("cited_market_data.level_price", lv["price"], cmd["level_price"])
    o, h, l_, c, v = lv["candle_ohlcv"]
    cmd["level_source_window"] = {
        "timeframe": lv["tf"],
        "side": lv["side"],
        "candle_open_utc": lv["candle_open_utc"],
        "candle_close_utc": lv["candle_close_utc"],
        "candle_ohlcv": {"open": o, "high": h, "low": l_, "close": c, "volume": _r(v, 3)},
        "level_life_utc": [lv["life_start_utc"], lv["life_end_utc"]],
        "rule": "previous completed UTC "
        + ("day" if lv["tf"] == "1d" else "week (Monday start, grouped from daily candles)")
        + " "
        + lv["side"]
        + ", tradable from its close until the next candle's close (levels.hl_levels, life prev)",
    }
    # sweep / reclaim
    check("cited_market_data.sweep_extreme", ev["pattern_extreme"], cmd["sweep_extreme"])
    cmd["sweep_extreme_note"] = (
        "Pattern extreme of the sweep..reclaim candles; recomputed from the 15m klines."
    )
    sweep, recl = ev["sweep_candle"], ev["reclaim_candle"]
    cw["sweep_open_at"] = tunis(sweep["open_utc"])
    cw.pop("possible_sweep_open_times", None)
    cw["reclaim_open_at"] = tunis(recl["open_utc"])
    cw["reclaim_closed_at"] = tunis(recl["close_utc"])
    cw["reclaim_rule_outcome"] = (
        "same: the sweep candle closed back inside the level"
        if ev["reclaim"] == "same"
        else "next: the candle after the sweep closed back inside the level"
    )
    # Round 3 section 7 publishes the reclaim close for the 13 losses only
    published_close = cw["reclaim_close_price"] if "-loss-" in item["id"] else None
    res = check(
        "cited_market_data.candle_window.reclaim_close_price", recl["close"], published_close
    )
    if res["status"] == "computed":
        cw["reclaim_close_price"] = fmt(recl["close"])
    check(
        "cited_market_data.candle_window.next_open_price",
        ev["entry_candle_open"]["open"],
        cw["next_open_price"],
    )
    check("risk_parameters.entry", ev["entry_candle_open"]["open"], rp["entry"])
    cw["timestamp_basis"] = (
        "15m Binance USD-M klines (UTC open times; shown here in Tunis "
        "time, UTC+1). Entry a is the open of the candle after the reclaim."
    )
    cw["sweep_and_reclaim_ohlcv"] = {
        "sweep_candle": _ohlcv(sweep),
        "reclaim_candle": "same candle as sweep_candle"
        if ev["reclaim"] == "same"
        else _ohlcv(recl),
        "entry_candle": ev["entry_candle_open"],
        "sweep_depth_pct_of_level": ev["sweep_depth_pct"],
        "volume_ratio_vs_prior_20": ev["volume_ratio"],
        "other_levels_reclaimed_by_same_candle": [
            {
                "level": m["tag"],
                "price": m["price"],
                "its_first_sweep_candle": _ohlcv(m["sweep_candle"]),
                "engine_resolution": "merged into one signal; V01 kept "
                + cmd["level"]
                + " (signals.find_signals: best confluence, then higher timeframe); the "
                "pattern extreme runs from the earlier sweep candle to the reclaim",
            }
            for m in ev["merged_levels_same_reclaim"]
        ],
    }
    pre = ev["pre_sweep"]
    cw["pre_sweep_history"] = {
        "scan_window_utc": [pre["scan_start_utc"], sweep["open_utc"]],
        "bars_15m_in_level_life_before_sweep": pre["bars_before_sweep_in_level_life"],
        ("highest_high" if sign < 0 else "lowest_low") + "_before_sweep": pre[
            "extreme_before_sweep"
        ],
        "first_sweep_of_level": pre["first_sweep_of_level"],
        "last_bars_before_sweep": [_ohlcv(b) for b in pre["last_bars"]],
    }
    # stop inputs
    si["atr14_at_reclaim"] = _r(ev["atr14_at_reclaim"], 4)
    si["atr_input_bars"] = (
        f"{ev['atr_input']['bars']} 15m candles {ev['atr_input']['first_bar_utc']} to "
        f"{ev['atr_input']['last_bar_utc']} (reclaim candle). Wilder seed decays below 1e-12; the "
        f"full archive from {ev['atr_full_history_first_bar_utc']} gives "
        f"{ev['atr14_full_history']:.4f}."
    )
    si["exact_pre_rounding_buffer"] = _r(ev["stop_buffer"], 4)
    si["binding_buffer_term"] = ev["stop_buffer_binding"]
    si["stop_before_rounding"] = _r(ev["pattern_extreme"] - sign * ev["stop_buffer"], 4)
    si["stop_from_rule"] = _r(ev["stop"], 1)
    res = check("risk_parameters.stop", ev["stop"], rp["stop"])
    if variant_of and res["status"] == "mismatch":
        si["stop_check"] = (
            f"mismatch: the V01 rule gives {fmt(ev['stop'])} from these klines; "
            f"this constructed record carries {rp['stop']}"
        )
        mismatches[-1]["note"] = "deliberate constructed-variant mutation"
    # targets
    ladder = ev["ladder"]
    pts = rp["planned_targets"]
    for k, t in enumerate(pts):
        comp = ladder[k][0] if k < len(ladder) else None
        if comp is None:
            checks[f"risk_parameters.planned_targets[{k}].price"] = {
                "status": "mismatch",
                "computed": None,
            }
            continue
        check(f"risk_parameters.planned_targets[{k}].price", comp, t["price"])
        if abs(ladder[k][1] * 100 - t["allocation_pct"]) > 1e-9:
            mismatches.append(
                {
                    "item": item["id"],
                    "field": f"risk_parameters.planned_targets[{k}].allocation_pct",
                    "computed": ladder[k][1] * 100,
                    "published": t["allocation_pct"],
                }
            )
        t["derivation"] = _target_derivation(k, t["price"], ev, sign)
    if len(ladder) != len(pts):
        mismatches.append(
            {
                "item": item["id"],
                "field": "risk_parameters.planned_targets",
                "computed": len(ladder),
                "published": len(pts),
            }
        )
    rp["planned_target_selection"] = (
        "exits.target_levels + bt3y_simulate.ladder_for: candidates are the highs and lows of "
        "the last 5 completed 1d and 1w candles beyond entry that 15m price had not traded "
        "through since their candle closed (checked at the entry time). "
        + (
            "Targets derived from the original V01 stop 61,828.8; the record's stop is the "
            "constructed mutation."
            if variant_of
            else ""
        )
    )
    rp["target_candidates_at_entry"] = [
        {key: cnd[key] for key in ("tf", "side", "price", "candle_open_utc", "untaken_at_entry")}
        for cnd in ev["target_candidates"]
    ]
    # provenance per field
    src = "slice " + ev["slice"]
    cmd["kline_provenance"] = {
        "market": MARKET,
        "symbol": SYMBOL,
        "archives": ev["sources"],
        "slice": ev["slice"],
        "slice_sha256": ev["slice_sha256"],
        "tool": TOOL,
        "tolerance": f"{TICK} (one tick); a larger difference is recorded as mismatch and the "
        "published value is kept",
        "fields": _field_provenance(src, checks),
        "cross_checks": checks,
        "still_unavailable": [
            "realized fill timestamps and the post-entry price path (needs 1m klines and the "
            "1-minute simulator)",
            "gross/net/funding breakdown",
        ],
    }
    return mismatches


def _field_provenance(src: str, checks: dict) -> dict:
    cmd, rp = "cited_market_data.", "risk_parameters."
    m15, d1 = f"{src} (15m candles); ", f"{src} (1d candles); "
    close_status = checks[cmd + "candle_window.reclaim_close_price"]["status"]
    return {
        cmd + "level_source_window": d1 + "levels.hl_levels",
        cmd + "candle_window.sweep_and_reclaim_ohlcv": m15
        + "signals.find_signals, entries.entry_a",
        cmd + "candle_window.pre_sweep_history": m15 + "signals.first_sweeps",
        cmd + "candle_window.reclaim_close_price": f"{src} (computed; no published value)"
        if close_status == "computed"
        else "Round 3 section 7, cross-checked against " + src,
        rp + "stop_inputs.atr14_at_reclaim": m15 + "bt3y_common.atr_series",
        rp + "stop_inputs.exact_pre_rounding_buffer": "stops.stop_price option b",
        rp + "planned_targets[].derivation": f"{src} (1d and entry-day 15m candles); "
        "exits.target_levels, bt3y_simulate.ladder_for",
        rp + "target_candidates_at_entry": f"{src}; exits.target_levels",
    }


def apply() -> None:
    evidence = json.loads(EVIDENCE.read_text())
    data = json.loads(GOLDEN.read_text())
    mismatches: list[dict] = []
    filled: list[str] = []
    for item in data["items"]:
        parent = VARIANT_PARENT.get(item["id"])
        key = parent or item["id"]
        if key not in evidence:
            continue
        ev = evidence[key]
        if not ev.get("signal_found", True):
            print("no signal", item["id"])
            continue
        mismatches += apply_item(item, ev, variant_of=parent)
        filled.append(item["id"])
    GOLDEN.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({"filled": filled, "mismatches": mismatches}, indent=1))


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "fetch":
        fetch()
    elif command == "build":
        build()
    elif command == "apply":
        apply()
    else:
        raise SystemExit(__doc__)
