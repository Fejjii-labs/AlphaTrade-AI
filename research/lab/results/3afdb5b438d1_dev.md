# legs-tp1-33 on dev: FAIL the dev bar

Hypothesis: Owner exit study (f), 8 Dec 2026: close 33% at TP1 (same levels and stop) and keep the 50:20:15 proportions of TP2, TP3 and the runner in the remaining 67% (39.41/15.76/11.83), so trades that fill TP1 and then return to the stop lose less.

Candidate hash `762ce8bb3c45`; set `ceb1939b66e6`; 791 trades in the set; judged at 3 bps.

Failed because: diff +0.0293R < 0.05R per trade

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.033 | +0.057 | +0.024 | -0.010 to +0.057 | +26.1 | +44.8 | 30.4 | 22.5 | 37.2% | 38.3% | 791->664 |
| 3 | +0.005 | +0.035 | +0.029 | -0.005 to +0.063 | +4.2 | +27.5 | 37.5 | 24.7 | 37.2% | 38.3% | 791->664 |
| 5 | -0.013 | +0.020 | +0.033 | -0.001 to +0.067 | -10.3 | +15.9 | 45.5 | 26.2 | 37.2% | 38.3% | 791->664 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 201 of 497 baseline losers, +128.1R; flipped to no loss: 87; made worse: 0 (+0.0R)
- winners broken: 272 of 294 baseline winners, -106.0R; improved: 22 (+1.1R)
- skipped: 86 losers (+89.0R), 41 winners (-49.0R); reasons: {'live_checks': 127}
- trade count change: -127

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 328 | -0.062 | -0.019 | +0.043 | +14.1 | -54 |
| 2024-11..2025-10 | 463 | +0.053 | +0.073 | +0.020 | +9.1 | -73 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | +0.082 | -0.013 | -1.6 | -30 |
| ETHUSDT | 169 | +0.029 | +0.079 | +0.050 | +8.5 | -24 |
| HYPEUSDT | 56 | -0.332 | -0.248 | +0.084 | +4.7 | -8 |
| TAOUSDT | 218 | +0.084 | +0.091 | +0.008 | +1.7 | -33 |
| ZECUSDT | 218 | -0.057 | -0.012 | +0.046 | +10.0 | -32 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.118 | -0.022 | -3.1 | +0 |
| nested | 647 | -0.024 | +0.016 | +0.041 | +26.3 | -127 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 263 | +0.003 | +0.020 | +0.018 | +4.7 | -50 |
| 1h | 285 | +0.080 | +0.086 | +0.006 | +1.6 | -21 |
| 30m | 243 | -0.079 | -0.010 | +0.069 | +16.9 | -56 |

Better in 2 of 2 scored periods. Multiple testing: 57 dev trials so far (41 distinct candidates; one re-run on another trade set counts again; 31 on this set) and 0 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.
