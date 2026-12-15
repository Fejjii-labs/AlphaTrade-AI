# filter-trend-4h on dev: FAIL the dev bar

Hypothesis: Trades against the 4h EMA-50 trend lose more often, so only taking trades with the 4h trend should cut losers more than it cuts winners.

Candidate hash `05caadabdea9`; set `ef7c37ad19a1`; 1128 trades in the set; judged at 3 bps.

Failed because: diff +0.0177R < 0.05R per trade

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | -0.003 | +0.003 | +0.005 | -0.048 to +0.059 | -3.2 | +2.9 | 36.3 | 31.7 | 39.9% | 39.9% | 1128->691 |
| 3 | -0.034 | -0.016 | +0.018 | -0.036 to +0.071 | -38.3 | -18.3 | 56.1 | 44.0 | 39.9% | 39.9% | 1128->691 |
| 5 | -0.055 | -0.029 | +0.026 | -0.028 to +0.080 | -61.6 | -32.5 | 78.4 | 52.2 | 39.9% | 39.9% | 1128->691 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 263 of 678 baseline losers, +278.1R; flipped to no loss: 263; made worse: 0 (+0.0R)
- winners broken: 174 of 450 baseline winners, -258.1R; improved: 0 (+0.0R)
- skipped: 263 losers (+278.1R), 174 winners (-258.1R); reasons: {'filter_trend_4h': 437}
- trade count change: -437

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 482 | -0.032 | -0.017 | +0.015 | +7.1 | -186 |
| 2024-11..2025-10 | 646 | -0.036 | -0.016 | +0.020 | +12.8 | -251 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 177 | +0.015 | +0.026 | +0.011 | +1.9 | -64 |
| ETHUSDT | 264 | +0.119 | +0.025 | -0.094 | -24.8 | -105 |
| HYPEUSDT | 70 | -0.272 | -0.099 | +0.173 | +12.1 | -26 |
| TAOUSDT | 313 | -0.063 | -0.025 | +0.038 | +11.8 | -121 |
| ZECUSDT | 304 | -0.110 | -0.048 | +0.062 | +18.8 | -121 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 379 | -0.008 | -0.079 | -0.071 | -27.0 | -166 |
| nested | 749 | -0.047 | +0.016 | +0.063 | +46.9 | -271 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 416 | -0.055 | +0.023 | +0.077 | +32.2 | -175 |
| 1h | 500 | -0.008 | -0.034 | -0.026 | -12.9 | -199 |
| 30m | 212 | -0.054 | -0.052 | +0.003 | +0.6 | -63 |

Better in 2 of 2 scored periods. Multiple testing: 2 distinct candidates have been tried on dev and 0 on the holdout so far. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.
