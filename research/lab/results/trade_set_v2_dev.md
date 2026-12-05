# Trade set v2 against v1 on dev (set `ceb1939b66e6` vs `ef7c37ad19a1`)

Baseline = the live exits (config `70c8b0e23495`, version 3), 3 bps. Two separate readings: the sets hold different trades.

## Trades kept

| | v1 | v2 |
|---|---|---|
| All | 1128 | 791 |
| nested | 749 | 647 |
| dline | 379 | 144 |
| nested 15m | 416 | 263 |
| nested 30m | 212 | 243 |
| nested 1h | 121 | 141 |
| dline 1h | 379 | 144 |
| BTCUSDT | 177 | 130 |
| ETHUSDT | 264 | 169 |
| HYPEUSDT | 70 | 56 |
| TAOUSDT | 313 | 218 |
| ZECUSDT | 304 | 218 |
| 2023-11..2024-10 | 482 | 328 |
| 2024-11..2025-10 | 646 | 463 |

Trades in both sets (same id): 637; with the same ladder: 549.

Why the v2 build dropped signals (dev period):

| Signals of | Reason | Count |
|---|---|---|
| dline 1h | dline_stop_too_close_for_fees | 303 |
| dline 1h | position_open_on_coin | 67 |
| nested 15m | live_checks | 601 |
| nested 15m | nested_against_4h_trend | 798 |
| nested 15m | nested_stage_below_minimum | 6097 |
| nested 15m | position_open_on_coin | 135 |
| nested 1h | live_checks | 253 |
| nested 1h | nested_stage_below_minimum | 1579 |
| nested 1h | position_open_on_coin | 85 |
| nested 30m | live_checks | 460 |
| nested 30m | nested_stage_below_minimum | 3078 |
| nested 30m | position_open_on_coin | 167 |

## Baseline R per trade [95% interval]

| | v1 | v2 |
|---|---|---|
| All | -0.014 [-0.103, +0.075] (n=1128, net -16.0R) | +0.005 [-0.094, +0.105] (n=791, net +4.2R) |
| Nested | -0.047 [-0.140, +0.046] (n=749, net -35.1R) | -0.024 [-0.127, +0.078] (n=647, net -15.8R) |
| D-line | +0.050 [-0.142, +0.243] (n=379, net +19.1R) | +0.139 [-0.150, +0.429] (n=144, net +20.1R) |
| nested 15m | -0.055 [-0.180, +0.071] (n=416, net -22.7R) | +0.003 [-0.162, +0.167] (n=263, net +0.7R) |
| nested 30m | -0.054 [-0.224, +0.115] (n=212, net -11.5R) | -0.079 [-0.245, +0.086] (n=243, net -19.3R) |
| nested 1h | -0.007 [-0.246, +0.231] (n=121, net -0.9R) | +0.020 [-0.198, +0.238] (n=141, net +2.8R) |
| dline 1h | +0.050 [-0.142, +0.243] (n=379, net +19.1R) | +0.139 [-0.150, +0.429] (n=144, net +20.1R) |
| BTCUSDT | +0.019 [-0.216, +0.253] (n=177, net +3.3R) | +0.094 [-0.146, +0.334] (n=130, net +12.2R) |
| ETHUSDT | +0.137 [-0.059, +0.333] (n=264, net +36.2R) | +0.029 [-0.185, +0.242] (n=169, net +4.8R) |
| HYPEUSDT | -0.302 [-0.581, -0.022] (n=70, net -21.1R) | -0.332 [-0.647, -0.016] (n=56, net -18.6R) |
| TAOUSDT | -0.003 [-0.172, +0.165] (n=313, net -1.0R) | +0.084 [-0.113, +0.281] (n=218, net +18.2R) |
| ZECUSDT | -0.110 [-0.276, +0.056] (n=304, net -33.4R) | -0.057 [-0.247, +0.133] (n=218, net -12.5R) |

Stops wider than 4.5% of the entry on v2 (liquidation buffer not modelled): 70 of 791 trades (57 Nested, 13 D-line).

## Re-test on dev v2 (paired difference vs the baseline, R per trade)

| Candidate | v2 diff [95%] | periods better | v2 Nested / D-line | passed | latest v1 diff [95%] | v1 config |
|---|---|---|---|---|---|---|
| stop-be-after-tp1 (`0a89840ffd74`) | -0.057 [-0.111, -0.003] | 0/2 | -0.051 / -0.085 | no | -0.024 [-0.060, +0.011] | `841c1e7f54cd` |
| stop-minus-half-after-tp1 (`18708def3f27`) | -0.034 [-0.071, +0.004] | 0/2 | -0.043 / +0.009 | no | -0.015 [-0.047, +0.016] | `21aa7b93c4b2` |
| stop-be-on-close-beyond-tp1 (`daba30bbfd27`) | -0.033 [-0.077, +0.011] | 0/2 | -0.031 / -0.044 | no | -0.036 [-0.073, +0.001] | `21aa7b93c4b2` |
| stop-be-after-tp2 (`7304a45b2eae`) | -0.007 [-0.020, +0.005] | 0/2 | -0.011 / +0.010 | no | -0.005 [-0.017, +0.007] | `21aa7b93c4b2` |
| tp1-30-minus-half (`de16af02ff50`) | +0.007 [-0.042, +0.056] | 1/2 | +0.010 / -0.008 | no | +0.004 [-0.037, +0.044] | `21aa7b93c4b2` |
| tp2-time-exit-12 (`387827137337`) | -0.057 [-0.104, -0.010] | 0/2 | -0.053 / -0.075 | no | -0.061 [-0.102, -0.021] | `21aa7b93c4b2` |
| runner-swing-x4 (`84acc7d4b98e`) | +0.007 [-0.007, +0.020] | 1/2 | +0.008 / +0.000 | no | -0.001 [-0.010, +0.008] | `841c1e7f54cd` |
| runner-swing-from-tp2 (`2ddf88602b84`) | -0.004 [-0.021, +0.013] | 0/2 | -0.005 / +0.000 | no | +0.002 [-0.010, +0.013] | `841c1e7f54cd` |
| runner-giveback-lock (`6944c2bac534`) | -0.025 [-0.049, -0.001] | 0/2 | -0.030 / +0.000 | no | -0.009 [-0.026, +0.008] | `841c1e7f54cd` |
| stop-struct-swing-trade (`434877d9e505`) | -0.042 [-0.090, +0.005] | 0/2 | -0.052 / +0.000 | no | -0.024 [-0.060, +0.011] | `841c1e7f54cd` |
| stop-struct-swing-htf (`5e80be129058`) | -0.042 [-0.089, +0.006] | 0/2 | -0.051 / +0.000 | no | -0.024 [-0.060, +0.011] | `841c1e7f54cd` |
| stop-struct-step-lock (`f1b81ea48562`) | -0.047 [-0.096, +0.001] | 0/2 | -0.058 / +0.000 | no | -0.028 [-0.065, +0.008] | `841c1e7f54cd` |
| stop-struct-range (`34e5b9febc16`) | -0.040 [-0.088, +0.007] | 0/2 | -0.049 / +0.000 | no | -0.023 [-0.058, +0.012] | `841c1e7f54cd` |
| stop-struct-no-be-swing-from-tp2 (`fc7429c4bd1e`) | -0.001 [-0.006, +0.004] | 1/2 | -0.002 / +0.000 | no | +0.001 [-0.004, +0.005] | `841c1e7f54cd` |

## Holdout v2 (counts only; never run, never read here)

Set `481647ac3bc4`: 980 trades; family {'dline': 213, 'nested': 767}; timeframe {'15m': 306, '1h': 389, '30m': 285}; coin {'BTCUSDT': 263, 'ETHUSDT': 381, 'ZECUSDT': 336}; period {'2020': 257, '2021': 341, '2022': 276, '2023-01..2023-10': 106}.
