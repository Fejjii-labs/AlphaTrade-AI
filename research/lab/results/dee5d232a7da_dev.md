# stop-be-on-close-beyond-tp1 on dev: FAIL the dev bar

Hypothesis: V2 (PREREG_stop_after_tp1_2026-12-04): keeping the original stop after TP1 until a trigger candle closes beyond TP1, then break-even plus fees, avoids break-even noise on wick-only TP1 fills and still protects trades with follow-through.

Candidate hash `daba30bbfd27`; set `deda70d865ee`; 795 trades in the set; judged at 3 bps.

Failed because: diff -0.0318R < 0.05R per trade; better in 0 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.038 | +0.010 | -0.028 | -0.071 to +0.016 | +30.2 | +8.2 | 27.5 | 35.5 | 37.4% | 48.7% | 795->795 |
| 3 | +0.010 | -0.021 | -0.032 | -0.076 to +0.012 | +8.3 | -17.0 | 34.6 | 49.9 | 37.4% | 48.6% | 795->795 |
| 5 | -0.008 | -0.041 | -0.033 | -0.078 to +0.012 | -6.3 | -32.6 | 42.6 | 57.6 | 37.4% | 48.4% | 795->795 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 90 of 498 baseline losers, +82.7R; flipped to no loss: 89; made worse: 0 (+0.0R)
- winners broken: 70 of 297 baseline winners, -117.6R; improved: 27 (+9.6R)
- skipped: 0 losers (+0.0R), 0 winners (+0.0R); reasons: none
- trade count change: +0

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 330 | -0.053 | -0.098 | -0.044 | -14.6 | +0 |
| 2024-11..2025-10 | 465 | +0.056 | +0.033 | -0.023 | -10.6 | +0 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | -0.003 | -0.097 | -12.6 | +0 |
| ETHUSDT | 169 | +0.029 | -0.014 | -0.042 | -7.1 | +0 |
| HYPEUSDT | 58 | -0.301 | -0.190 | +0.111 | +6.4 | +0 |
| TAOUSDT | 220 | +0.096 | +0.050 | -0.046 | -10.1 | +0 |
| ZECUSDT | 218 | -0.057 | -0.066 | -0.008 | -1.8 | +0 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.096 | -0.044 | -6.3 | +0 |
| nested | 651 | -0.018 | -0.047 | -0.029 | -19.0 | +0 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 268 | +0.013 | -0.027 | -0.040 | -10.8 | +0 |
| 1h | 285 | +0.080 | +0.051 | -0.030 | -8.5 | +0 |
| 30m | 242 | -0.075 | -0.100 | -0.025 | -6.0 | +0 |

Better in 0 of 2 scored periods. Multiple testing: 26 distinct candidates have been tried on dev and 0 on the holdout so far. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.
