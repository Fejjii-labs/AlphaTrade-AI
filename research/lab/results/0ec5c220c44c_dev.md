# tp2-time-exit-12 on dev: FAIL the dev bar

Hypothesis: V5 (PREREG_stop_after_tp1_2026-12-04): a trade that reached TP1 but has not reached TP2 within 12 closed trigger candles is more likely to reverse than to reach TP2, so closing the rest at the next candle open keeps the TP1 gain.

Candidate hash `387827137337`; set `deda70d865ee`; 795 trades in the set; judged at 3 bps.

Failed because: diff -0.0580R < 0.05R per trade; better in 0 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.038 | -0.018 | -0.056 | -0.103 to -0.010 | +30.2 | -14.5 | 27.5 | 32.1 | 37.4% | 45.3% | 795->795 |
| 3 | +0.010 | -0.048 | -0.058 | -0.105 to -0.011 | +8.3 | -37.8 | 34.6 | 50.7 | 37.4% | 44.8% | 795->795 |
| 5 | -0.008 | -0.067 | -0.059 | -0.106 to -0.012 | -6.3 | -53.4 | 42.6 | 65.5 | 37.4% | 44.7% | 795->795 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 90 of 498 baseline losers, +99.2R; flipped to no loss: 72; made worse: 0 (+0.0R)
- winners broken: 120 of 297 baseline winners, -147.3R; improved: 6 (+2.0R)
- skipped: 0 losers (+0.0R), 0 winners (+0.0R); reasons: none
- trade count change: +0

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 330 | -0.053 | -0.086 | -0.032 | -10.7 | +0 |
| 2024-11..2025-10 | 465 | +0.056 | -0.021 | -0.076 | -35.4 | +0 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | +0.015 | -0.079 | -10.3 | +0 |
| ETHUSDT | 169 | +0.029 | -0.023 | -0.052 | -8.7 | +0 |
| HYPEUSDT | 58 | -0.301 | -0.213 | +0.088 | +5.1 | +0 |
| TAOUSDT | 220 | +0.096 | -0.021 | -0.117 | -25.8 | +0 |
| ZECUSDT | 218 | -0.057 | -0.087 | -0.029 | -6.4 | +0 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.064 | -0.075 | -10.8 | +0 |
| nested | 651 | -0.018 | -0.072 | -0.054 | -35.3 | +0 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 268 | +0.013 | -0.069 | -0.082 | -22.0 | +0 |
| 1h | 285 | +0.080 | +0.012 | -0.068 | -19.4 | +0 |
| 30m | 242 | -0.075 | -0.095 | -0.020 | -4.7 | +0 |

Better in 0 of 2 scored periods. Multiple testing: 26 distinct candidates have been tried on dev and 0 on the holdout so far. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.
