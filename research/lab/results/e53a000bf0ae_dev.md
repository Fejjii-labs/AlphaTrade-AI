# nested-limit-signal-close on dev: FAIL the dev bar

Hypothesis: Owner exit study (h), 8 Dec 2026: Nested enters with a resting limit at the signal price (the confirmation close), maker fee 0.02% instead of 0.06%, filled only if price trades through it before the signal expires (no fill = no trade), so fees cost less on the close Nested stops.

Candidate hash `dcc72ca1ef14`; set `ceb1939b66e6`; 791 trades in the set; judged at 3 bps.

Failed because: diff +0.0220R < 0.05R per trade

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.033 | +0.041 | +0.008 | -0.006 to +0.022 | +26.1 | +32.1 | 30.4 | 27.7 | 37.2% | 36.9% | 791->783 |
| 3 | +0.005 | +0.027 | +0.022 | +0.008 to +0.036 | +4.2 | +21.7 | 37.5 | 30.5 | 37.2% | 36.9% | 791->783 |
| 5 | -0.013 | +0.019 | +0.032 | +0.018 to +0.046 | -10.3 | +14.7 | 45.5 | 33.6 | 37.2% | 36.9% | 791->783 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 399 of 497 baseline losers, +19.0R; flipped to no loss: 3; made worse: 1 (-0.2R)
- winners broken: 6 of 294 baseline winners, -12.0R; improved: 241 (+10.7R)
- skipped: 2 losers (+1.7R), 6 winners (-12.0R); reasons: {'live_checks': 3, 'limit_not_filled': 5}
- trade count change: -8

Entry extension: entry detail `0482c9fc6b34`.

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 328 | -0.062 | -0.044 | +0.019 | +6.1 | -3 |
| 2024-11..2025-10 | 463 | +0.053 | +0.078 | +0.024 | +11.3 | -5 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | +0.127 | +0.033 | +4.2 | -1 |
| ETHUSDT | 169 | +0.029 | +0.068 | +0.040 | +6.7 | +0 |
| HYPEUSDT | 56 | -0.332 | -0.300 | +0.032 | +1.8 | +0 |
| TAOUSDT | 218 | +0.084 | +0.095 | +0.011 | +2.4 | -2 |
| ZECUSDT | 218 | -0.057 | -0.047 | +0.011 | +2.3 | -5 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.139 | +0.000 | +0.0 | +0 |
| nested | 647 | -0.024 | +0.002 | +0.027 | +17.4 | -8 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 263 | +0.003 | +0.027 | +0.024 | +6.4 | -4 |
| 1h | 285 | +0.080 | +0.093 | +0.013 | +3.6 | -2 |
| 30m | 243 | -0.079 | -0.049 | +0.030 | +7.4 | -2 |

Better in 2 of 2 scored periods. Multiple testing: 60 dev trials so far (44 distinct candidates; one re-run on another trade set counts again; 34 on this set) and 0 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.
