# tp2-time-exit-12 on dev: FAIL the dev bar

Hypothesis: V5 (PREREG_stop_after_tp1_2026-12-04): a trade that reached TP1 but has not reached TP2 within 12 closed trigger candles is more likely to reverse than to reach TP2, so closing the rest at the next candle open keeps the TP1 gain.

Candidate hash `387827137337`; set `ceb1939b66e6`; 791 trades in the set; judged at 3 bps.

Failed because: diff -0.0568R < 0.05R per trade; better in 0 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.033 | -0.022 | -0.055 | -0.102 to -0.008 | +26.1 | -17.4 | 30.4 | 34.7 | 37.2% | 45.1% | 791->791 |
| 3 | +0.005 | -0.051 | -0.057 | -0.104 to -0.010 | +4.2 | -40.7 | 37.5 | 53.5 | 37.2% | 44.6% | 791->791 |
| 5 | -0.013 | -0.071 | -0.058 | -0.105 to -0.011 | -10.3 | -56.2 | 45.5 | 68.3 | 37.2% | 44.5% | 791->791 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 90 of 497 baseline losers, +99.2R; flipped to no loss: 72; made worse: 0 (+0.0R)
- winners broken: 118 of 294 baseline winners, -146.1R; improved: 6 (+2.0R)
- skipped: 0 losers (+0.0R), 0 winners (+0.0R); reasons: none
- trade count change: +0

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 328 | -0.062 | -0.094 | -0.032 | -10.4 | +0 |
| 2024-11..2025-10 | 463 | +0.053 | -0.021 | -0.075 | -34.5 | +0 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | +0.015 | -0.079 | -10.3 | +0 |
| ETHUSDT | 169 | +0.029 | -0.023 | -0.052 | -8.7 | +0 |
| HYPEUSDT | 56 | -0.332 | -0.226 | +0.106 | +5.9 | +0 |
| TAOUSDT | 218 | +0.084 | -0.033 | -0.117 | -25.5 | +0 |
| ZECUSDT | 218 | -0.057 | -0.087 | -0.029 | -6.4 | +0 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.064 | -0.075 | -10.8 | +0 |
| nested | 647 | -0.024 | -0.077 | -0.053 | -34.1 | +0 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 263 | +0.003 | -0.077 | -0.079 | -20.8 | +0 |
| 1h | 285 | +0.080 | +0.012 | -0.068 | -19.4 | +0 |
| 30m | 243 | -0.079 | -0.099 | -0.020 | -4.7 | +0 |

Better in 0 of 2 scored periods. Multiple testing: 32 dev trials so far (26 distinct candidates; one re-run on another trade set counts again; 6 on this set) and 0 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.
