# legs-10-40-30-20 on dev: FAIL the dev bar

Hypothesis: Owner exit study (c3), 8 Dec 2026: legs 10/40/30 with a 20% runner (weight moved from TP1 and TP2 to TP3 and the runner); on dev v2 a unit closed at TP1 earns about -0.04R (55% reach 0.75R, 45% stop first) against about +0.04R at TP2 and +0.12R at TP3, so the far legs carry the edge.

Candidate hash `12afe2e45067`; set `ceb1939b66e6`; 791 trades in the set; judged at 3 bps.

Failed because: diff +0.0177R < 0.05R per trade

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.033 | +0.050 | +0.017 | +0.001 to +0.034 | +26.1 | +39.9 | 30.4 | 26.1 | 37.2% | 36.2% | 791->767 |
| 3 | +0.005 | +0.023 | +0.018 | +0.001 to +0.035 | +4.2 | +18.2 | 37.5 | 35.4 | 37.2% | 36.0% | 791->767 |
| 5 | -0.013 | +0.005 | +0.018 | +0.001 to +0.035 | -10.3 | +3.8 | 45.5 | 43.4 | 37.2% | 36.0% | 791->767 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 15 of 497 baseline losers, +15.4R; flipped to no loss: 15; made worse: 136 (-12.7R)
- winners broken: 52 of 294 baseline winners, -21.4R; improved: 242 (+32.8R)
- skipped: 15 losers (+15.4R), 9 winners (-10.9R); reasons: {'live_checks': 24}
- trade count change: -24

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 328 | -0.062 | -0.057 | +0.005 | +1.6 | -10 |
| 2024-11..2025-10 | 463 | +0.053 | +0.080 | +0.027 | +12.3 | -14 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | +0.106 | +0.012 | +1.5 | -5 |
| ETHUSDT | 169 | +0.029 | +0.035 | +0.006 | +1.1 | -3 |
| HYPEUSDT | 56 | -0.332 | -0.325 | +0.006 | +0.3 | -1 |
| TAOUSDT | 218 | +0.084 | +0.101 | +0.017 | +3.8 | -10 |
| ZECUSDT | 218 | -0.057 | -0.024 | +0.033 | +7.3 | -5 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.148 | +0.008 | +1.2 | +0 |
| nested | 647 | -0.024 | -0.005 | +0.020 | +12.8 | -24 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 263 | +0.003 | +0.014 | +0.011 | +2.9 | -10 |
| 1h | 285 | +0.080 | +0.096 | +0.015 | +4.4 | -5 |
| 30m | 243 | -0.079 | -0.052 | +0.027 | +6.6 | -9 |

Better in 2 of 2 scored periods. Multiple testing: 55 dev trials so far (39 distinct candidates; one re-run on another trade set counts again; 29 on this set) and 0 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.
