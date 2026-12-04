"""Per-trade detail of one run, for the web app's comparison charts. Stdlib only.

``run.py`` writes ``results/<hash12>_<set>_detail.json`` next to the result of an UNLOCKED set
(never for the holdout). It holds the trades the candidate changed most at the primary slippage:

- ``improved``: baseline losers with a better candidate R, biggest gain first (at most ``TOP``);
- ``worsened``: baseline winners with a worse candidate R, biggest loss first (at most ``TOP``).

Each trade carries entry, the initial stop and, for both versions, the targets used, every fill
(time, fraction, price, kind) and R. No candles. This is display data only: it is built from the
same replay dicts the score uses and feeds nothing back into the score, the result file, the
leaderboard row or the candidate hash.
"""

from __future__ import annotations

VERSION = 1
TOP = 50


def _px(value: float) -> float:
    return float(f"{float(value):.10g}")


def _side(x: dict) -> dict:
    """One version of one trade. A skipped trade keeps only its reason and 0 R."""
    if not x["taken"]:
        return {"taken": False, "reason": x["reason"], "r": 0.0}
    ladder = [(_px(p), round(float(f), 6)) for p, f in x.get("ladder") or []]
    prices = {p for p, _ in ladder}
    fills = []
    for ms, fraction, price, is_stop in x.get("fills") or []:
        price = _px(price)
        # "stop" = the stop or a market exit; "target" = a ladder price; "other" = any other
        # exit (an extension limit, or the mark at the end of the data)
        kind = "stop" if is_stop else "target" if price in prices else "other"
        fills.append([int(ms), round(float(fraction), 6), price, kind])
    return {"taken": True, "r": round(float(x["r"]), 4), "targets": [list(t) for t in ladder],
            "fills": fills, "exit_ms": int(x["exit_ms"]), "hits": int(x["hits"])}


def _row(i: int, trade: dict, label: str, b: dict, c: dict) -> dict:
    return {
        "id": str(trade.get("id", f"slot-{i}")), "symbol": trade["symbol"], "tf": trade["tf"],
        "family": trade["family"], "direction": "long" if trade["sign"] > 0 else "short",
        "period": label, "signal_ms": int(trade["signal_ms"]), "entry_ms": int(trade["entry_ms"]),
        "entry": _px(trade["entry"]), "stop": _px(trade["stop"]),
        "base": _side(b), "cand": _side(c), "delta": round(float(c["r"]) - float(b["r"]), 4),
    }


def build(trades: list[dict], labels: list[str], base: list[dict], cand: list[dict], *,
          meta: dict, top: int = TOP) -> dict:
    """``base`` / ``cand`` = replay dicts at the primary slippage, in the order of ``trades``.

    The two lists use the same definitions as ``stats.compare``: ``improved`` = losers fixed,
    ``worsened`` = winners broken (so the totals equal those counts). Ties break by slot order.
    """
    diff = [float(c["r"]) - float(b["r"]) for b, c in zip(base, cand, strict=True)]
    fixed = [i for i, b in enumerate(base) if b["r"] < 0 and cand[i]["r"] > b["r"]]
    broken = [i for i, b in enumerate(base) if b["r"] > 0 and cand[i]["r"] < b["r"]]
    fixed.sort(key=lambda i: (-diff[i], i))
    broken.sort(key=lambda i: (diff[i], i))

    def rows(index):
        return [_row(i, trades[i], labels[i], base[i], cand[i]) for i in index[:top]]

    return {"version": VERSION, **meta, "slots": len(trades), "top": top,
            "improved_total": len(fixed), "worsened_total": len(broken),
            "improved": rows(fixed), "worsened": rows(broken)}
