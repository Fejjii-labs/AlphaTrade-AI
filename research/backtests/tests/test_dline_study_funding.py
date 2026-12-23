"""Funding inside the D-line study simulation (costs opt-in)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import dline_1m_study as study
import pytest
from app.schemas.common import TradeDirection
from execution_costs import ExecutionCosts


class _NoMinutes:
    def window(self, bar):
        return None


def _bars(direction_up: bool):
    # starts 2026-01-01 05:00 UTC, drifts to the targets after crossing 08:00 and 16:00
    t = datetime(2026, 1, 1, 5, tzinfo=UTC)
    sgn = 1 if direction_up else -1
    bars = []
    for k in range(14):
        px = 100 + sgn * (0.0 if k < 12 else 6.5)
        bars.append(SimpleNamespace(interval_start=t + timedelta(hours=k), interval_end=t + timedelta(hours=k + 1),
                                    open=Decimal(str(px)), high=Decimal(str(px + 0.1)),
                                    low=Decimal(str(px - 0.1)), close=Decimal(str(px))))
    return bars


def _signal(long: bool):
    sgn = 1 if long else -1
    return SimpleNamespace(direction=TradeDirection.LONG if long else TradeDirection.SHORT,
                           stop=Decimal(str(100 - sgn * 2)),
                           targets=[SimpleNamespace(price=Decimal(str(100 + sgn * x)), fraction=Decimal(f))
                                    for x, f in ((2, "0.15"), (4, "0.5"), (6, "0.2"))])


@pytest.mark.parametrize("long", [True, False])
def test_constant_funding_is_charged_per_settlement_and_sign_aware(long):
    bars = _bars(long)
    base = study.simulate(bars, _signal(long), Decimal("100"), 0, retest=False, maker_entry=False,
                          minutes=_NoMinutes(), costs=ExecutionCosts(slippage_bps=0.0))
    funded = study.simulate(bars, _signal(long), Decimal("100"), 0, retest=False, maker_entry=False,
                            minutes=_NoMinutes(), costs=ExecutionCosts(slippage_bps=0.0, funding_rate=0.0001))
    assert base["funding_r"] == 0.0
    # entry 05:00, exits during the day after 16:00: settlements 08:00 and 16:00 at least
    assert abs(funded["funding_r"]) > 0
    if long:
        assert funded["funding_r"] > 0  # positive rate: long pays
    else:
        assert funded["funding_r"] < 0  # positive rate: short receives
    assert funded["net_after_costs_r"] == pytest.approx(funded["net_r"] - funded["funding_r"])


def test_funding_series_is_used_when_given():
    bars = _bars(True)
    t0 = int(datetime(2026, 1, 1, tzinfo=UTC).timestamp() * 1000)
    h = 3_600_000
    series = ([t0 + 8 * h, t0 + 16 * h], [0.0002, 0.0002])
    out = study.simulate(bars, _signal(True), Decimal("100"), 0, retest=False, maker_entry=False,
                         minutes=_NoMinutes(), costs=ExecutionCosts(slippage_bps=0.0), funding=series)
    assert out["funding_r"] > 0
