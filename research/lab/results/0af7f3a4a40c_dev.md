# limit-opposing-1h-level-2r on dev: FAIL the dev bar

Hypothesis: Nested enters with the resting limit at the signal close, and no trade is taken when the nearest confirmed 1h swing level ahead of the entry is closer than 2R: on dev, Nested trades with a 1h level in their way inside 2R lost in both years, while those with no level or a level 2R or more away made money, so price stalling at that level should be what kills these entries.

Candidate hash `b12cac70ec1c`; set `ceb1939b66e6`; 791 trades in the set; judged at 3 bps.

Failed because: diff +0.0308R < 0.05R per trade; better in 1 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.033 | +0.040 | +0.007 | -0.074 to +0.088 | +26.1 | +31.3 | 30.4 | 15.2 | 37.2% | 40.4% | 791->260 |
| 3 | +0.005 | +0.036 | +0.031 | -0.051 to +0.112 | +4.2 | +28.6 | 37.5 | 15.9 | 37.2% | 40.4% | 791->260 |
| 5 | -0.013 | +0.034 | +0.047 | -0.035 to +0.129 | -10.3 | +26.8 | 45.5 | 16.3 | 37.2% | 40.4% | 791->260 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 495 of 497 baseline losers, +353.9R; flipped to no loss: 342; made worse: 1 (-0.2R)
- winners broken: 189 of 294 baseline winners, -333.3R; improved: 104 (+4.0R)
- skipped: 342 losers (+347.8R), 189 winners (-333.3R); reasons: {'filter_opposing_level': 527, 'limit_not_filled': 4}
- trade count change: -531

Entry extension: entry detail `0482c9fc6b34`.

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 328 | -0.062 | +0.023 | +0.086 | +28.1 | -223 |
| 2024-11..2025-10 | 463 | +0.053 | +0.045 | -0.008 | -3.7 | -308 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | +0.122 | +0.028 | +3.6 | -77 |
| ETHUSDT | 169 | +0.029 | +0.090 | +0.061 | +10.3 | -110 |
| HYPEUSDT | 56 | -0.332 | -0.183 | +0.149 | +8.3 | -34 |
| TAOUSDT | 218 | +0.084 | +0.013 | -0.070 | -15.4 | -152 |
| ZECUSDT | 218 | -0.057 | +0.023 | +0.080 | +17.5 | -158 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.045 | -0.094 | -13.6 | -142 |
| nested | 647 | -0.024 | +0.034 | +0.059 | +37.9 | -389 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 263 | +0.003 | +0.044 | +0.042 | +11.0 | -157 |
| 1h | 285 | +0.080 | +0.031 | -0.049 | -14.0 | -232 |
| 30m | 243 | -0.079 | +0.033 | +0.113 | +27.4 | -142 |

Better in 1 of 2 scored periods. Multiple testing: 72 dev trials so far (56 distinct candidates; one re-run on another trade set counts again; 46 on this set) and 4 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.10 false holdout passes by now.
