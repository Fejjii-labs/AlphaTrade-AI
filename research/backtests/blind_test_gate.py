"""Pre-registered blind-test promotion gate for research backtests (research only).

A strategy may be considered for the BloFin demo only if its blind-period trades pass
every check below. The defaults are the criteria in the task brief; they are fixed
before a blind run and must not be loosened after seeing a result.

- min_trades: at least 50 blind trades;
- min_expectancy_r: net expectancy (after fees, slippage and funding) >= +0.15R per trade;
- max_drawdown_r: worst peak-to-trough fall of cumulative net R, in exit order, <= 20R
  (a placeholder bound: the brief names a drawdown bound without a value, so Sofien
  sets the real one);
- max_symbol_profit_share: no single coin contributes more than 50% of total net profit
  (a losing coin does not reduce the denominator's meaning: share = coin net / total net,
  so one coin carrying the others shows up above 50%).

Input rows: {"symbol": str, "net_r": float, "exit_at": sortable} where net_r already
includes fees, slippage and funding. The gate fails closed on an empty result.
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict, dataclass, field


@dataclass(frozen=True)
class BlindGateCriteria:
    min_trades: int = 50
    min_expectancy_r: float = 0.15
    max_drawdown_r: float = 20.0
    max_symbol_profit_share: float = 0.50


@dataclass(frozen=True)
class BlindGateResult:
    passed: bool
    trades: int
    net_r: float
    expectancy_r: float | None
    max_drawdown_r: float
    top_symbol: str | None
    top_symbol_share: float | None
    per_symbol_net_r: dict[str, float] = field(default_factory=dict)
    checks: dict[str, bool] = field(default_factory=dict)
    failures: list[str] = field(default_factory=list)
    criteria: dict = field(default_factory=dict)


def evaluate_blind_gate(rows: list[dict], criteria: BlindGateCriteria | None = None) -> BlindGateResult:
    c = criteria or BlindGateCriteria()
    for r in rows:
        if "net_r" not in r or r["net_r"] is None:
            raise ValueError("every blind trade needs net_r (after fees, slippage and funding)")
        if "symbol" not in r:
            raise ValueError("every blind trade needs a symbol")
    ordered = sorted(enumerate(rows), key=lambda ir: (str(ir[1].get("exit_at", "")), ir[0]))
    vals = [float(r["net_r"]) for _, r in ordered]
    n = len(vals)
    net = sum(vals)
    expectancy = net / n if n else None
    eq = peak = dd = 0.0
    for v in vals:
        eq += v
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    per_symbol: dict[str, float] = {}
    for r in rows:
        per_symbol[r["symbol"]] = per_symbol.get(r["symbol"], 0.0) + float(r["net_r"])
    per_symbol = dict(sorted(per_symbol.items()))
    top_symbol, top_share = None, None
    if per_symbol:
        top_symbol = max(per_symbol, key=lambda sname: (per_symbol[sname], sname))
        if net > 0:
            top_share = per_symbol[top_symbol] / net

    checks = {
        "min_trades": n >= c.min_trades,
        "expectancy": expectancy is not None and expectancy >= c.min_expectancy_r,
        "max_drawdown": n > 0 and dd <= c.max_drawdown_r,
        "concentration": top_share is not None and top_share <= c.max_symbol_profit_share,
    }
    failures = []
    if not checks["min_trades"]:
        failures.append(f"trades: {n} blind trades < {c.min_trades}")
    if not checks["expectancy"]:
        shown = "n/a" if expectancy is None else f"{expectancy:+.3f}R"
        failures.append(f"expectancy: {shown}/trade < {c.min_expectancy_r:+.2f}R")
    if not checks["max_drawdown"]:
        failures.append(f"drawdown: {dd:.2f}R > {c.max_drawdown_r:.2f}R" if n else "drawdown: no trades")
    if not checks["concentration"]:
        if top_share is None:
            failures.append("concentration: total net profit is not positive")
        else:
            failures.append(f"concentration: {top_symbol} is {top_share:.1%} of total net profit "
                            f"> {c.max_symbol_profit_share:.0%}")
    return BlindGateResult(
        passed=all(checks.values()), trades=n, net_r=net, expectancy_r=expectancy, max_drawdown_r=dd,
        top_symbol=top_symbol, top_symbol_share=top_share, per_symbol_net_r=per_symbol,
        checks=checks, failures=failures, criteria=asdict(c),
    )


def main(argv: list[str]) -> int:
    """python blind_test_gate.py <trades.json> [min_trades] [min_expectancy_r] [max_dd_r] [max_share]

    trades.json: a list of {"symbol", "net_r", "exit_at"} (net of fees, slippage, funding).
    Exit code 0 when the gate passes, 1 otherwise.
    """
    if len(argv) < 2:
        print(main.__doc__)
        return 2
    with open(argv[1]) as handle:
        rows = json.load(handle)
    c = BlindGateCriteria(*(type(d)(v) for d, v in zip(
        (50, 0.15, 20.0, 0.5), argv[2:6], strict=False)))
    res = evaluate_blind_gate(rows, c)
    print(json.dumps(asdict(res), indent=2, sort_keys=True))
    return 0 if res.passed else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
