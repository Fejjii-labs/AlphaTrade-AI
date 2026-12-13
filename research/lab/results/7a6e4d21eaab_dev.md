# trend-4h-n30-n1h-dline on dev: FAIL the dev bar

Hypothesis: Owner exit study (g), 8 Dec 2026: on Nested 30m, Nested 1h and D-line 1h trade only with the 4h trend (long above, short below the EMA-50 of the 4h closes, the lab's reading; unknown skips), as Nested 15m already does live, so fewer entries pick the wrong direction.

Candidate hash `09639b83dcb3`; set `ceb1939b66e6`; 791 trades in the set; judged at 3 bps.

Failed because: diff -0.0105R < 0.05R per trade; better in 1 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.033 | +0.016 | -0.017 | -0.071 to +0.037 | +26.1 | +13.0 | 30.4 | 28.4 | 37.2% | 37.1% | 791->598 |
| 3 | +0.005 | -0.005 | -0.010 | -0.065 to +0.044 | +4.2 | -4.1 | 37.5 | 37.7 | 37.2% | 37.1% | 791->598 |
| 5 | -0.013 | -0.020 | -0.006 | -0.061 to +0.048 | -10.3 | -15.4 | 45.5 | 43.8 | 37.2% | 37.1% | 791->598 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 121 of 497 baseline losers, +124.0R; flipped to no loss: 121; made worse: 0 (+0.0R)
- winners broken: 72 of 294 baseline winners, -132.3R; improved: 0 (+0.0R)
- skipped: 121 losers (+124.0R), 72 winners (-132.3R); reasons: {'filter_trend_4h': 193}
- trade count change: -193

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 328 | -0.062 | -0.049 | +0.014 | +4.5 | -85 |
| 2024-11..2025-10 | 463 | +0.053 | +0.026 | -0.028 | -12.8 | -108 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | +0.114 | +0.020 | +2.6 | -32 |
| ETHUSDT | 169 | +0.029 | -0.010 | -0.039 | -6.6 | -37 |
| HYPEUSDT | 56 | -0.332 | -0.263 | +0.068 | +3.8 | -10 |
| TAOUSDT | 218 | +0.084 | +0.052 | -0.032 | -7.0 | -57 |
| ZECUSDT | 218 | -0.057 | -0.063 | -0.005 | -1.2 | -57 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.006 | -0.133 | -19.2 | -63 |
| nested | 647 | -0.024 | -0.008 | +0.017 | +10.8 | -130 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 263 | +0.003 | +0.003 | +0.000 | +0.0 | +0 |
| 1h | 285 | +0.080 | +0.054 | -0.026 | -7.4 | -102 |
| 30m | 243 | -0.079 | -0.083 | -0.004 | -0.9 | -91 |

Better in 1 of 2 scored periods. Multiple testing: 59 dev trials so far (43 distinct candidates; one re-run on another trade set counts again; 33 on this set) and 0 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.
