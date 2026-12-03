"""Fixtures: tiny synthetic markets. Everything here is deterministic and offline."""

from __future__ import annotations

import os
import sys

import numpy as np
import pytest

LAB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, LAB)

import replay  # noqa: E402

MIN = 60_000
HOUR = 60 * MIN
T0 = 1_700_006_400_000  # divisible by 4h (2023-11-14 22:40 is not the point; alignment is)
TF_MS = {"15m": 15 * MIN, "30m": 30 * MIN, "1h": HOUR, "2h": 2 * HOUR, "4h": 4 * HOUR}


def flat_bars(tf: str, n: int, price: float = 100.0, t0: int = T0) -> dict:
    step = TF_MS[tf]
    t = t0 + np.arange(n, dtype=np.int64) * step
    arr = np.full(n, price)
    return {"t": t, "o": arr.copy(), "h": arr.copy(), "l": arr.copy(), "c": arr.copy(), "v": arr.copy()}


def minute_grid(rows: list[tuple[float, float, float, float]], t0: int = T0) -> replay.Minutes:
    a = np.array(rows, dtype=float)
    return replay.minutes_from_arrays(t0, a[:, 0], a[:, 1], a[:, 2], a[:, 3])


def make_market(rows, n_bars: int = 400, price: float = 100.0, funding=None, t0: int = T0):
    """A Market whose 1-minute grid is ``rows`` [(o, h, l, c)...] and whose bars are flat."""
    bars = {tf: flat_bars(tf, n_bars if tf != "4h" else 120, price, t0) for tf in TF_MS}
    return replay.Market(minute_grid(rows, t0), bars, funding)


def flat_rows(n: int, price: float = 100.0):
    return [(price, price, price, price)] * n


@pytest.fixture
def lab_dir():
    return LAB
