"""SOL/XRP backtest, step 2: replay signals with the live exits only (research only).

Runs ``bt3y_simulate.main`` unchanged, but (a) knows the SOLUSDT/XRPUSDT tick sizes (and, since
8 Dec, those of the candidate coins BNB, DOGE, LINK, AVAX, ADA, SUI, LTC, DOT, NEAR, APT, ARB, OP,
INJ and BCH) and
(b) replays one scenario per strategy, the live exits:
- D-line  ``B|live|0|5|live``  market entry, the detector's own ladder (TP1 halfway to the
          structure, TP2 structure, TP3 next-chart swing), no break-even, 5-candle runner trail;
- Nested  ``B|0.75|0|5|first`` TP1 0.75R, TP2/TP3 first of measured move / higher-chart swing,
          no break-even, 5-candle trail;
- SFP     the same stepped ladder as Nested (``B|0.75|0|5|first``).
Results go to <data_root>/out/sim_<family>_<SYMBOL>.npz/.json, as bt3y_simulate writes them.
(``bt3y_common.COINS`` is not touched, so the older three-year outputs stay reproducible.)

Usage: python -I solxrp_simulate.py <data_root> <SYMBOL> [family,...]
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bt3y_common  # noqa: E402
import bt3y_simulate  # noqa: E402

bt3y_common.TICK.update({"SOLUSDT": 0.01, "XRPUSDT": 0.0001})
# Binance USD-M price ticks of the 8 Dec candidate coins (same values as solxrp_signals.py).
bt3y_common.TICK.update({"BNBUSDT": 0.01, "DOGEUSDT": 0.00001, "LINKUSDT": 0.001,
                         "AVAXUSDT": 0.001, "ADAUSDT": 0.0001, "SUIUSDT": 0.0001})
# Second batch (same values as solxrp_signals.py).
bt3y_common.TICK.update({"LTCUSDT": 0.01, "DOTUSDT": 0.0001, "NEARUSDT": 0.001, "APTUSDT": 0.0001,
                         "ARBUSDT": 0.0001, "OPUSDT": 0.0001, "INJUSDT": 0.001, "BCHUSDT": 0.01})

LIVE = {"dline": ["B|live|0|5|live"], "nested": ["B|0.75|0|5|first"], "sfp": ["B|0.75|0|5|first"]}
bt3y_simulate.scenarios = lambda family: LIVE[family]

if __name__ == "__main__":
    bt3y_simulate.main()
