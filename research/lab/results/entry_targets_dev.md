# Entry and target candidates on dev v2 (6 Dec 2026)

From the stored dev results, at 3 bps. Difference = candidate minus baseline, in R per slot, with a 95% interval (mean +/- 1.96 standard errors). A slot is a trade of the set, or a refused signal the candidate admits (0 R for the baseline).

| Candidate | Slots | All | Nested | D-line | Trades base -> cand | Losers fixed | Winners broken | Dev bar |
|---|---|---|---|---|---|---|---|---|
| `tp2-gap-03r` | 1202 | -0.008 [-0.048, +0.032] | -0.008 [-0.051, +0.036] | -0.007 [-0.104, +0.089] | 791 -> 944 | 60 (+60.4R) | 35 (-57.7R) | fail |
| `entry-far-skip-05r` | 791 | -0.012 [-0.034, +0.011] | -0.018 [-0.043, +0.007] | +0.017 [-0.034, +0.067] | 791 -> 745 | 24 (+24.9R) | 22 (-34.2R) | fail |
| `entry-far-retest-05r-n4` | 791 | -0.013 [-0.035, +0.009] | -0.019 [-0.043, +0.005] | +0.017 [-0.034, +0.067] | 791 -> 748 | 22 (+22.8R) | 22 (-32.9R) | fail |
| `planned-reward-next-level` | 1155 | -0.028 [-0.060, +0.004] | -0.037 [-0.073, -0.002] | +0.038 [-0.027, +0.103] | 791 -> 937 | 42 (+42.7R) | 26 (-43.9R) | fail |

## `tp2-gap-03r` (41c766095b07)

- Net R: baseline +4.2, candidate -5.0 (-9.2R over 1202 slots). Win rate 37.2% -> 37.3%. Max drawdown 37.5R -> 65.6R.
- Baseline losers: 497. Better with the candidate: 60 (+60.4R), of which skipped 60 (+60.4R); worse: 0 (+0.0R).
- Baseline winners: 294. Worse with the candidate: 35 (-57.7R), of which skipped 32 (-55.7R); better: 3 (+7.7R).
- Not taken, by reason: {'position_open_admitted_trade': 92, 'position_open_on_coin': 166}.
- Better in 0 of 2 periods. Failed because: diff -0.0077R < 0.05R per trade; better in 0 of 2 periods; needs 2.
- Refused signals: 1251; admitted 411; taken 245; blocked by an open position 166; trades of the set displaced 92.

| Period | slots | base R/slot | cand R/slot | diff [95%] | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 506 | -0.040 | -0.043 | -0.003 [-0.069, +0.063] | -1.4 | +69 |
| 2024-11..2025-10 | 696 | +0.036 | +0.024 | -0.011 [-0.061, +0.039] | -7.8 | +84 |

| Coin | slots | base R/slot | cand R/slot | diff [95%] | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 210 | +0.058 | +0.001 | -0.058 [-0.162, +0.047] | -12.1 | +40 |
| ETHUSDT | 272 | +0.018 | +0.005 | -0.012 [-0.095, +0.070] | -3.4 | +40 |
| HYPEUSDT | 78 | -0.238 | -0.294 | -0.056 [-0.167, +0.055] | -4.4 | +10 |
| TAOUSDT | 329 | +0.055 | +0.061 | +0.005 [-0.077, +0.088] | +1.8 | +23 |
| ZECUSDT | 313 | -0.040 | -0.012 | +0.028 [-0.045, +0.102] | +8.9 | +40 |

| Family | slots | base R/slot | cand R/slot | diff [95%] | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.132 | -0.007 [-0.104, +0.089] | -1.0 | -18 |
| nested | 1058 | -0.015 | -0.023 | -0.008 [-0.051, +0.036] | -8.2 | +171 |

| Timeframe | slots | base R/slot | cand R/slot | diff [95%] | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 417 | +0.002 | +0.020 | +0.019 [-0.052, +0.089] | +7.8 | +55 |
| 1h | 379 | +0.060 | +0.029 | -0.032 [-0.100, +0.037] | -12.0 | +30 |
| 30m | 406 | -0.048 | -0.060 | -0.012 [-0.080, +0.056] | -5.0 | +68 |

| Slot | slots | base R/slot | cand R/slot | diff [95%] | diff net R | count change |
|---|---|---|---|---|---|---|
| admitted | 411 | +0.000 | -0.048 | -0.048 [-0.143, +0.047] | -19.7 | +245 |
| set | 791 | +0.005 | +0.019 | +0.013 [-0.022, +0.049] | +10.5 | -92 |

## `entry-far-skip-05r` (2f973a6a867c)

- Net R: baseline +4.2, candidate -5.0 (-9.3R over 791 slots). Win rate 37.2% -> 36.5%. Max drawdown 37.5R -> 43.4R.
- Baseline losers: 497. Better with the candidate: 24 (+24.9R), of which skipped 24 (+24.9R); worse: 0 (+0.0R).
- Baseline winners: 294. Worse with the candidate: 22 (-34.2R), of which skipped 22 (-34.2R); better: 0 (+0.0R).
- Not taken, by reason: {'entry_far_from_break': 46}.
- Better in 1 of 2 periods. Failed because: diff -0.0117R < 0.05R per trade; better in 1 of 2 periods; needs 2.

| Period | slots | base R/slot | cand R/slot | diff [95%] | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 328 | -0.062 | -0.062 | +0.000 [-0.035, +0.035] | +0.0 | -20 |
| 2024-11..2025-10 | 463 | +0.053 | +0.033 | -0.020 [-0.049, +0.009] | -9.3 | -26 |

| Coin | slots | base R/slot | cand R/slot | diff [95%] | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | +0.128 | +0.034 [-0.040, +0.107] | +4.4 | -16 |
| ETHUSDT | 169 | +0.029 | -0.001 | -0.030 [-0.077, +0.017] | -5.0 | -8 |
| HYPEUSDT | 56 | -0.332 | -0.365 | -0.034 [-0.100, +0.032] | -1.9 | -1 |
| TAOUSDT | 218 | +0.084 | +0.059 | -0.025 [-0.060, +0.011] | -5.4 | -7 |
| ZECUSDT | 218 | -0.057 | -0.064 | -0.006 [-0.049, +0.037] | -1.4 | -14 |

| Family | slots | base R/slot | cand R/slot | diff [95%] | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.156 | +0.017 [-0.034, +0.067] | +2.4 | -8 |
| nested | 647 | -0.024 | -0.042 | -0.018 [-0.043, +0.007] | -11.7 | -38 |

| Timeframe | slots | base R/slot | cand R/slot | diff [95%] | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 263 | +0.003 | -0.013 | -0.015 [-0.050, +0.020] | -4.0 | -13 |
| 1h | 285 | +0.080 | +0.093 | +0.013 [-0.025, +0.050] | +3.6 | -18 |
| 30m | 243 | -0.079 | -0.116 | -0.037 [-0.081, +0.007] | -8.9 | -15 |

## `entry-far-retest-05r-n4` (f84c0327a98f)

- Net R: baseline +4.2, candidate -5.9 (-10.1R over 791 slots). Win rate 37.2% -> 36.5%. Max drawdown 37.5R -> 44.5R.
- Baseline losers: 497. Better with the candidate: 22 (+22.8R), of which skipped 22 (+22.8R); worse: 2 (-0.0R).
- Baseline winners: 294. Worse with the candidate: 22 (-32.9R), of which skipped 21 (-32.7R); better: 0 (+0.0R).
- Not taken, by reason: {'dline_stop_too_close_for_fees': 3, 'live_checks': 4, 'retest_not_filled': 36}.
- Better in 1 of 2 periods. Failed because: diff -0.0128R < 0.05R per trade; better in 1 of 2 periods; needs 2.

| Period | slots | base R/slot | cand R/slot | diff [95%] | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 328 | -0.062 | -0.062 | +0.000 [-0.035, +0.035] | +0.0 | -20 |
| 2024-11..2025-10 | 463 | +0.053 | +0.031 | -0.022 [-0.050, +0.006] | -10.2 | -23 |

| Coin | slots | base R/slot | cand R/slot | diff [95%] | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | +0.130 | +0.036 [-0.032, +0.104] | +4.6 | -14 |
| ETHUSDT | 169 | +0.029 | -0.001 | -0.030 [-0.077, +0.017] | -5.0 | -8 |
| HYPEUSDT | 56 | -0.332 | -0.365 | -0.034 [-0.100, +0.032] | -1.9 | -1 |
| TAOUSDT | 218 | +0.084 | +0.054 | -0.030 [-0.064, +0.004] | -6.4 | -6 |
| ZECUSDT | 218 | -0.057 | -0.064 | -0.006 [-0.049, +0.037] | -1.4 | -14 |

| Family | slots | base R/slot | cand R/slot | diff [95%] | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.156 | +0.017 [-0.034, +0.067] | +2.4 | -8 |
| nested | 647 | -0.024 | -0.044 | -0.019 [-0.043, +0.005] | -12.5 | -35 |

| Timeframe | slots | base R/slot | cand R/slot | diff [95%] | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 263 | +0.003 | -0.012 | -0.014 [-0.047, +0.019] | -3.7 | -11 |
| 1h | 285 | +0.080 | +0.089 | +0.009 [-0.028, +0.045] | +2.5 | -17 |
| 30m | 243 | -0.079 | -0.116 | -0.037 [-0.081, +0.007] | -8.9 | -15 |

## `planned-reward-next-level` (53fc45819ede)

- Net R: baseline +4.2, candidate -28.2 (-32.4R over 1155 slots). Win rate 37.2% -> 39.5%. Max drawdown 37.5R -> 55.9R.
- Baseline losers: 497. Better with the candidate: 42 (+42.7R), of which skipped 42 (+42.7R); worse: 0 (+0.0R).
- Baseline winners: 294. Worse with the candidate: 26 (-43.9R), of which skipped 26 (-43.9R); better: 0 (+0.0R).
- Not taken, by reason: {'position_open_admitted_trade': 68, 'position_open_on_coin': 150}.
- Better in 0 of 2 periods. Failed because: diff -0.0280R < 0.05R per trade; better in 0 of 2 periods; needs 2.
- Refused signals: 1251; admitted 364; taken 214; blocked by an open position 150; trades of the set displaced 68.

| Period | slots | base R/slot | cand R/slot | diff [95%] | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 473 | -0.043 | -0.058 | -0.014 [-0.064, +0.035] | -6.8 | +61 |
| 2024-11..2025-10 | 682 | +0.036 | -0.001 | -0.038 [-0.080, +0.005] | -25.6 | +85 |

| Coin | slots | base R/slot | cand R/slot | diff [95%] | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 189 | +0.065 | +0.035 | -0.029 [-0.105, +0.046] | -5.5 | +29 |
| ETHUSDT | 267 | +0.018 | -0.023 | -0.041 [-0.107, +0.025] | -10.9 | +45 |
| HYPEUSDT | 72 | -0.258 | -0.209 | +0.049 [-0.052, +0.150] | +3.5 | +8 |
| TAOUSDT | 328 | +0.056 | +0.059 | +0.003 [-0.064, +0.070] | +1.0 | +30 |
| ZECUSDT | 299 | -0.042 | -0.110 | -0.069 [-0.130, -0.007] | -20.5 | +34 |

| Family | slots | base R/slot | cand R/slot | diff [95%] | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.178 | +0.038 [-0.027, +0.103] | +5.5 | -12 |
| nested | 1011 | -0.016 | -0.053 | -0.037 [-0.073, -0.002] | -37.9 | +158 |

| Timeframe | slots | base R/slot | cand R/slot | diff [95%] | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 382 | +0.002 | -0.031 | -0.033 [-0.090, +0.025] | -12.4 | +47 |
| 1h | 380 | +0.060 | +0.036 | -0.025 [-0.082, +0.033] | -9.3 | +33 |
| 30m | 393 | -0.049 | -0.076 | -0.027 [-0.080, +0.026] | -10.6 | +66 |

| Slot | slots | base R/slot | cand R/slot | diff [95%] | diff net R | count change |
|---|---|---|---|---|---|---|
| admitted | 364 | +0.000 | -0.086 | -0.086 [-0.168, -0.004] | -31.3 | +214 |
| set | 791 | +0.005 | +0.004 | -0.001 [-0.030, +0.027] | -1.1 | -68 |
