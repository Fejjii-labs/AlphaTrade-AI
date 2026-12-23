"""D-line study rules as docB section 2 describes them (research only).

docB section 2 says every study applied the live demo checks:
- planned reward >= risk, measured from the edge of the 10 bps entry zone;
- fee rule (risk v2): (zone_upper + stop) * 0.06% <= nearest-edge stop distance / 5,
  which means a stop at least about 0.7% from the mid entry;
- one open position per coin per strategy.
and 0.06% taker on every entry. The committed one-year D-line scripts
(``dline_1m_study.py``, ``analyze1m.py``) applied neither check nor the position limit,
and charged the retest entry a 0.02% maker fee. This module holds the docB rules so the
study can run them behind ``--spec docb``; the legacy output stays the default.
"""

from __future__ import annotations

from decimal import Decimal

TAKER = Decimal("0.0006")
ZONE = Decimal("0.001")


def _sign(direction) -> int:
    value = getattr(direction, "value", direction)
    return 1 if str(value).lower() == "long" else -1


def fee_rule_ok(sign: int, entry: float, stop: float) -> bool:
    """Live fee rule (risk v2), same formula as ``bt3y_common.live_checks``."""
    upper, lower = entry * (1 + float(ZONE)), entry * (1 - float(ZONE))
    near = lower if sign > 0 else upper
    return not ((upper + stop) * float(TAKER) > abs(near - stop) / 5)


def docb_live_checks(signal, entry: Decimal) -> dict[str, bool]:
    """Geometry, planned reward >= risk from the adverse zone edge, and the fee rule."""
    sign = _sign(signal.direction)
    s = Decimal(sign)
    stop = signal.stop
    upper, lower = entry * (1 + ZONE), entry * (1 - ZONE)
    adverse, near = (upper, lower) if sign > 0 else (lower, upper)
    out = {"geometry": True, "reward_below_risk": False, "fees": False, "live_ok": True}
    if (near - stop) * s <= 0:
        out["geometry"] = False
    reward = Decimal(0)
    for target in signal.targets:
        if (target.price - adverse) * s <= 0:
            out["geometry"] = False
        reward += (target.price - adverse) * s * target.fraction
    if out["geometry"] and reward < (adverse - stop) * s:
        out["reward_below_risk"] = True
    if not fee_rule_ok(sign, float(entry), float(stop)):
        out["fees"] = True
    out["live_ok"] = out["geometry"] and not out["reward_below_risk"] and not out["fees"]
    return out


def one_position_per_coin(rows: list[dict], leg: str) -> list[dict]:
    """Greedy in entry order: skip a signal while its coin has an open ``leg`` position.

    One position per coin per strategy, across timeframes and directions (docB section 2).
    A new entry exactly at the previous exit time is allowed.
    """
    order = {"30m": 0, "1h": 1, "15m": 2}
    candidates = [r for r in rows if r.get(leg) and r[leg].get("entry_at")]
    candidates.sort(key=lambda r: (r[leg]["entry_at"], order.get(r["timeframe"], 9), r["timeframe"],
                                   r.get("direction", "")))
    busy: dict[str, str] = {}
    taken = []
    for r in candidates:
        entry_at = r[leg]["entry_at"]
        if r["symbol"] in busy and entry_at < busy[r["symbol"]]:
            continue
        taken.append(r)
        busy[r["symbol"]] = r[leg]["exit_at"]
    return taken


def apply_docb_costs(leg: dict) -> float:
    """Net R after fees, slippage and funding when present, else the fee-only net R."""
    return leg["net_after_costs_r"] if "net_after_costs_r" in leg else leg["net_r"]


def select_docb_trades(rows: list[dict], leg: str, *, timeframes=("30m", "1h"),
                       min_stop_pct: float = 1.0, live_checks: bool = True) -> list[dict]:
    """The docB chosen D-line rule: timeframes, live checks, minimum stop, one per coin."""
    kept = []
    for r in rows:
        part = r.get(leg)
        if not part or r["timeframe"] not in timeframes:
            continue
        if part["risk_pct"] < min_stop_pct:
            continue
        # the retest leg is checked from its own limit price when the study stored it
        checks = part.get("docb") or r.get("docb") or {}
        if live_checks and not checks.get("live_ok", False):
            continue
        kept.append(r)
    return one_position_per_coin(kept, leg)
