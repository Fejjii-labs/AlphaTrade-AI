# Exit ideas: extra dev metrics (3 bps, set `ef7c37ad19a1`)

1128 slots, 749 Nested (the ideas apply to Nested only). Read-only; the pass rule is run.py's. Extension file sha256 `48b0b23bb365`. Best open profit = best 1-minute high (long) / low (short) between entry and exit, in R. Give-back = best open profit - net R. Big moves = the fixed set of 35 Nested trades whose best open profit reached >= 5R in the baseline replay (average best 7.26R); capture = their net R / their baseline best.

| | R/trade all [95%] | R/trade Nested [95%] | Nested net R | maxDD all | maxDD Nested | reached TP2 | TP2: best / kept / give-back R | big moves: kept R, capture | own >=5R: n, best, kept, capture |
|---|---|---|---|---|---|---|---|---|---|
| base | -0.034 [-0.117, +0.050] | -0.047 [-0.140, +0.046] | -35.1 | 56.1 | 47.3 | 291 | 3.33 / 1.50 / 1.83 | 2.34, 32.3% | 35, 7.26, 2.34, 32.3% |
| A | -0.008 [-0.084, +0.068] | -0.007 [-0.084, +0.070] | -5.4 | 44.1 | 23.2 | 155 | 3.73 / 1.66 / 2.07 | 2.32, 32.0% | 28, 7.34, 2.90, 39.5% |
| B | -0.032 [-0.116, +0.052] | -0.044 [-0.137, +0.050] | -32.7 | 54.4 | 46.3 | 291 | 3.57 / 1.50 / 2.07 | 2.34, 32.2% | 48, 7.22, 2.25, 31.1% |
| C | -0.033 [-0.117, +0.050] | -0.046 [-0.139, +0.047] | -34.2 | 55.3 | 46.8 | 291 | 3.33 / 1.50 / 1.83 | 2.30, 31.8% | 35, 7.26, 2.30, 31.8% |
| D | -0.033 [-0.117, +0.050] | -0.046 [-0.139, +0.047] | -34.6 | 55.7 | 47.0 | 291 | 3.32 / 1.50 / 1.83 | 2.35, 32.4% | 35, 7.26, 2.35, 32.4% |

## Versus the harness baseline

| Idea | diff/slot all [95%] | diff/trade Nested [95%] | Nested net R | losers saved (R) | winners cut (R) |
|---|---|---|---|---|---|
| A | +0.026 [-0.012, +0.064] | +0.040 [-0.017, +0.097] | +29.7 | 202 (+207.4) | 227 (-193.7) |
| B | +0.002 [-0.002, +0.006] | +0.003 [-0.003, +0.010] | +2.4 | 0 (+0.0) | 150 (-9.8) |
| C | +0.001 [-0.001, +0.002] | +0.001 [-0.001, +0.003] | +0.9 | 0 (+0.0) | 19 (-1.9) |
| D | +0.000 [+0.000, +0.001] | +0.001 [+0.000, +0.001] | +0.5 | 0 (+0.0) | 2 (-0.0) |

Nested diff per trade by period [95%]:

| Idea | 2023-11..2024-10 | 2024-11..2025-10 |
|---|---|---|
| A | +0.094 [+0.01, +0.18] (n=313) | +0.000 [-0.07, +0.07] (n=436) |
| B | +0.003 [-0.01, +0.01] (n=313) | +0.003 [-0.01, +0.01] (n=436) |
| C | +0.001 [-0.00, +0.00] (n=313) | +0.002 [-0.00, +0.00] (n=436) |
| D | +0.001 [+0.00, +0.00] (n=313) | +0.000 [-0.00, +0.00] (n=436) |

Nested diff per trade by coin [95%]:

| Idea | BTCUSDT | ETHUSDT | HYPEUSDT | TAOUSDT | ZECUSDT |
|---|---|---|---|---|---|
| A | +0.029 [-0.14, +0.20] (n=113) | +0.102 [-0.02, +0.22] (n=164) | +0.034 [-0.18, +0.25] (n=53) | +0.000 [-0.10, +0.10] (n=217) | +0.039 [-0.06, +0.14] (n=202) |
| B | -0.007 [-0.02, +0.01] (n=113) | +0.012 [-0.01, +0.03] (n=164) | -0.001 [-0.02, +0.02] (n=53) | -0.001 [-0.01, +0.01] (n=217) | +0.007 [-0.00, +0.02] (n=202) |
| C | +0.002 [-0.00, +0.01] (n=113) | -0.005 [-0.01, +0.00] (n=164) | +0.003 [-0.00, +0.01] (n=53) | +0.004 [+0.00, +0.01] (n=217) | +0.003 [-0.00, +0.01] (n=202) |
| D | +0.001 [-0.00, +0.00] (n=113) | +0.001 [+0.00, +0.00] (n=164) | +0.000 [+0.00, +0.00] (n=53) | +0.001 [-0.00, +0.00] (n=217) | +0.000 [-0.00, +0.00] (n=202) |

How often each rule acted (Nested):

```
{
 "nested_reached_last_target_base": 251,
 "A": {
  "two_target_ladders": 303,
  "three_target_ladders": 446,
  "skipped_by_live_checks": 338,
  "r_changed": 493
 },
 "B": {
  "runner_exit_changed": 251
 },
 "C": {
  "extension_known": 749,
  "orders_placed": 172,
  "filled": 64
 },
 "D": {
  "runner_exit_changed": 13
 }
}
```
