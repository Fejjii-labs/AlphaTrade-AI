# entry-far-retest-05r-n4 on dev: FAIL the dev bar

Hypothesis: When the confirmation candle closed more than 0.5R past the break level, a limit entry at the break level that fills only if price retests it within 4 candles should keep the breaks that come back at a tighter risk and drop the stretched entries that do not, without touching the other trades.

Candidate hash `f84c0327a98f`; set `ceb1939b66e6`; 791 trades in the set; judged at 3 bps.

Failed because: diff -0.0128R < 0.05R per trade; better in 1 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.033 | +0.019 | -0.014 | -0.036 to +0.008 | +26.1 | +15.0 | 30.4 | 33.0 | 37.2% | 36.5% | 791->748 |
| 3 | +0.005 | -0.007 | -0.013 | -0.035 to +0.009 | +4.2 | -5.9 | 37.5 | 44.5 | 37.2% | 36.5% | 791->748 |
| 5 | -0.013 | -0.025 | -0.012 | -0.034 to +0.010 | -10.3 | -19.8 | 45.5 | 52.2 | 37.2% | 36.5% | 791->748 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 22 of 497 baseline losers, +22.8R; flipped to no loss: 22; made worse: 2 (-0.0R)
- winners broken: 22 of 294 baseline winners, -32.9R; improved: 0 (+0.0R)
- skipped: 22 losers (+22.8R), 21 winners (-32.7R); reasons: {'retest_not_filled': 36, 'live_checks': 4, 'dline_stop_too_close_for_fees': 3}
- trade count change: -43

Entry extension: entry detail `0482c9fc6b34`.

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 328 | -0.062 | -0.062 | +0.000 | +0.0 | -20 |
| 2024-11..2025-10 | 463 | +0.053 | +0.031 | -0.022 | -10.2 | -23 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | +0.130 | +0.036 | +4.6 | -14 |
| ETHUSDT | 169 | +0.029 | -0.001 | -0.030 | -5.0 | -8 |
| HYPEUSDT | 56 | -0.332 | -0.365 | -0.034 | -1.9 | -1 |
| TAOUSDT | 218 | +0.084 | +0.054 | -0.030 | -6.4 | -6 |
| ZECUSDT | 218 | -0.057 | -0.064 | -0.006 | -1.4 | -14 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.156 | +0.017 | +2.4 | -8 |
| nested | 647 | -0.024 | -0.044 | -0.019 | -12.5 | -35 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 263 | +0.003 | -0.012 | -0.014 | -3.7 | -11 |
| 1h | 285 | +0.080 | +0.089 | +0.009 | +2.5 | -17 |
| 30m | 243 | -0.079 | -0.116 | -0.037 | -8.9 | -15 |

Better in 1 of 2 scored periods. Multiple testing: 46 dev trials so far (30 distinct candidates; one re-run on another trade set counts again; 20 on this set) and 0 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.
