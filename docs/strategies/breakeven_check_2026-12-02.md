---
title: "AlphaTrade: protecting a trade after TP1, a fresh-data check"
subtitle: "Break-even variants for the stepped-exit strategies, tested on 2020-2023 data no earlier choice has seen"
date: "2 December 2026"
---

# 0. Status of this document

**Part 1 (this commit) is the plan. It was written and committed before any variant was run.** Part 2 (results and recommendation) was appended afterwards; the plan above it was not edited.

Research only. No production code, setting or environment value is changed. No Render, BloFin, Telegram or staging call is made. No secret is read.

# 1. Why

On 1 Dec a demo BTC long (Nested 30m) hit TP1, which closed 15% of the position. The other 85% then went back to the original stop: about -0.85R. Break-even after TP1 is off (`GOVERNED_DEMO_LADDER_BREAKEVEN=false`) because the 26 Nov three-year report found that moving the stop to entry after TP1 cost about 0.03 to 0.07R per trade (D-line) and about 0.12R per trade (Nested). That report tested one rule (stop to entry plus fees after TP1) on data the earlier choices had already seen. This note tests four stop rules on data they have not seen.

Facts taken from the repository (not from Render, whose values are UNKNOWN here):

- Code default `governed_demo_ladder_breakeven = True` (`config.py`); `docs/governed_blofin_demo_execution.md` lists the demo value as `false`. The 1 Dec trade shows it is off in the running demo.
- Nested live ladder (`first_level_ladder_legs`): TP1 at 0.75R (15%), TP2 (50%) at the first of the measured move and the higher-chart swings beyond TP1 (TP1 + 1R when none), TP3 (20%) at the next level beyond TP2 (TP2 then takes 70% when there is none), 15% runner on a 5-closed-candle trail. This is the `nested|0.75|*|5|first` scenario of `bt3y_simulate.py`.
- D-line live ladder (`dline_ladder`): the targets stored on the detector's signal (TP1 halfway to the structure, TP2 at the structure, TP3 at the higher-timeframe swing, 15% runner, 5-candle trail). Market entry at the next open (the retest entry is refused on demo), 1h, stop at least 1.5% away.
- Break-even in code: entry plus the per-unit round-trip cost allowance, after TP1 is fully filled (`position.breakeven_stop`).
- SFP has one full-size target, no ladder: out of scope.

# 2. Variants (fixed before running)

Entries, stops at entry, targets, sizes and the runner trail are identical in every variant. Only the stop after entry changes. A stop move takes effect from the minute after the event that triggers it. Inside one minute the stop is checked before targets (as in `bt3y_common.simulate`).

| Variant | Stop handling |
|---|---|
| **V0** | Live today. The stop stays at the original level until the runner trail starts. |
| **V1** | After TP1 is filled, move the stop to entry plus enough to cover round-trip fees (entry x (1 + 2 x 0.06%) for a long, mirrored for a short; the existing break-even level). |
| **V2** | After TP1 is filled, move the stop to -0.5R: entry minus 0.5 x the initial stop distance (plus for a short). |
| **V3** | Once price trades at +1.0R (entry plus the initial stop distance, in the trade's direction), move the stop to the V1 level, whether or not TP1 has filled. |

A stop never loosens: a move applies only when it is tighter than the current stop. The runner trail then tightens it further as in V0.

# 3. Scope: strategies and cells

Cells are analysed separately and never mixed. One position per coin inside a cell (a new signal on a coin is skipped while that coin has an open V0 trade). **The trade set of a cell is built once, from V0 at 3 bps, and every variant and every slippage level is replayed on exactly that set.** A variant that exits earlier cannot add trades.

| Cell | Detector | Filters (as live) | Coins on the fresh data |
|---|---|---|---|
| Nested 1h | `detect_nested`, rolling 256-bar window | stage N2 and later, live pre-trade checks, no 4h-trend filter | BTC, ETH, ZEC |
| Nested 30m | same | same | BTC, ETH, ZEC |
| Nested 15m + 4h trend | same | same, plus a long needs the last closed 4h close above its EMA-50 (a short below; unknown trend skips) | ETH, ZEC (live also trades TAO, which has no fresh data; BTC and HYPE were dropped for 15m on 30 Nov) |
| D-line 1h | `detect_dline_live` | stop at least 1.5% from entry, reward:risk to TP2 at least 2 at the next open, live pre-trade checks, market entry | BTC, ETH, ZEC |

`GOVERNED_DEMO_LADDER_FAMILIES` defaults to empty in code and `.env.example`; the docs list `nested` as the demo value. D-line has its own ladder in the same stepped-exit machinery, and the 1 Dec session and the task brief treat both as laddered. The real Render value is UNKNOWN to this note; the tested cells are the ones the brief names.

Supplementary (reported, not gating): Nested 15m on BTC, ETH, ZEC without the filter; Nested 1h and 30m with the 4h-trend filter.

# 4. Data and costs

- Binance USD-M from `data.binance.vision`: BTCUSDT, ETHUSDT, ZECUSDT (ZEC from about Feb 2020), 2020-01-01 to 2023-10-31. Intervals 15m, 30m, 1h, 2h, 4h, 1d; 1m to settle every exit; funding. The data lives outside the repository.
- Signals come from the bot's own detectors (the same ones the 26 Nov study used). Prices are Binance candles standing in for BloFin.
- BloFin fees: 0.06% taker on a market entry and on every exit, as in `bt3y_common.simulate` (which also charges taker on TP exits, a small conservative bias that is the same in every variant). Funding is estimated from Binance funding rates and reported separately, not in the headline R.
- **Slippage: 3 bps per side on the market entry and on every stop fill** (the primary case). 0 bps and 5 bps are also reported. Target fills carry no slippage.
- R = profit and loss divided by (initial stop distance x size).

# 5. Pass rule (set before running)

All of this is judged on the fresh 2020-2023 data, at 3 bps, per cell, for a variant against V0 on the same trades.

A variant **beats V0** in a cell only if it passes route A or route B, **and** the yearly check.

- **Route A (R per trade).** The mean paired difference (variant minus V0, per trade) is at least **+0.05R**, and the 95% interval of that mean difference lies above zero. The interval is a percentile bootstrap of the per-trade paired differences (10,000 resamples, fixed seed).
- **Route B (drawdown).** R per trade is within 0.02R of V0 (variant minus V0 at least -0.02R), and the maximum drawdown (peak to trough of cumulative net R, trades ordered by exit time) is at least **25% smaller** than V0's.
- **Yearly check.** Four calendar blocks: 2020, 2021, 2022, 2023 (January to October). For route A the mean paired difference must be above zero in at least 3 of 4 blocks. For route B the block's max drawdown must be lower than V0's in at least 3 of 4. A block with fewer than 10 trades in the cell counts as a failed block.
- Trade counts are shown in every table. A cell with fewer than 100 trades cannot reach the interval above zero except by a large effect; this is not a separate gate, but it is called out in the text.

Per cell the recommendation is the single variant that passes (the one with the higher R per trade if two pass), otherwise **keep V0**. Twelve variant-by-cell tests are run, so about one false pass in twenty would be expected by chance even if no variant helped; a lone pass in one cell with its sibling cells failing or negative is reported as weak and the recommendation says so. A pooled result (all four cells together, same rule) is also shown.

# 6. Diagnostics (reported for every cell)

1. The share of V0 trades that hit TP1 and then stopped out at the original stop (the 1 Dec pattern), and their average R.
2. For each variant, how many V0 winners it cuts short: trades with V0 net R above zero where the variant's net R is lower, split into (a) variant still positive and (b) variant at or below zero; and the average R given up.
3. How many V0 losers or small winners each variant improves, and the average R saved (the benefit side of the same ledger).
4. Per year tables for each cell, and the exit-reason mix.

# 7. Reference period (seen data, describe only)

The same code is run on 2023-11-01 to 2026-11-30 for the same coins. It is labelled "seen data, describe only": earlier choices (the Nested ladder, the 15m trend filter, the D-line minimum stop) were made while looking at it. It is never used to accept or reject a variant.

# 8. Pipeline and files (committed, no data)

`research/backtests/be_signals.py` (detector signals, no simulation), `research/backtests/be_variants.py` (variant simulator, a check that V0 reproduces `bt3y_common.simulate`, paired statistics) and a short section in `research/backtests/README.md`. Run commands are in Part 2.

# Part 2: results and recommendation

## Summary

All numbers: 3 bps per side on market entry and stops, BloFin taker fees, same trades in every variant. "Δ" is variant minus V0 in R per trade, with the 95% bootstrap interval of the paired difference.

**Fresh data, 2020-01 to 2023-10 (BTC, ETH, ZEC). This is the test.**

| Cell | Trades | V0 R/trade | V1 Δ [95%] | V2 Δ [95%] | V3 Δ [95%] | Beats V0 by the pass rule |
|---|---|---|---|---|---|---|
| Nested 1h | 214 | -0.117 | +0.024 [-0.064, +0.109] | -0.011 [-0.086, +0.055] | -0.010 [-0.090, +0.063] | none |
| Nested 30m | 335 | -0.080 | -0.034 [-0.112, +0.041] | -0.026 [-0.080, +0.024] | -0.029 [-0.093, +0.034] | none |
| Nested 15m + 4h trend (ETH, ZEC) | 279 | -0.066 | -0.039 [-0.137, +0.051] | -0.058 [-0.137, +0.014] | -0.045 [-0.130, +0.037] | none |
| D-line 1h | 269 | -0.211 | +0.083 [+0.010, +0.150] | +0.061 [+0.026, +0.092] | +0.125 [+0.012, +0.227] | **V1, V2, V3 all pass** |

D-line max drawdown on the fresh data: V0 61.6R, V1 37.3R, V2 43.2R, V3 27.1R. All three variants improve R per trade in 3 or 4 of 4 years (V3: 4 of 4). The result holds at 0 and 5 bps (Δ +0.06 to +0.13).

**Seen data, 2023-11 to 2026-11 (same coins; describe only, not used to accept or reject).**

| Cell | Trades | V0 R/trade | V1 Δ [95%] | V2 Δ [95%] | V3 Δ [95%] |
|---|---|---|---|---|---|
| Nested 1h | 168 | +0.051 | -0.017 [-0.125, +0.086] | +0.017 [-0.049, +0.076] | +0.021 [-0.066, +0.103] |
| Nested 30m | 282 | -0.025 | -0.041 [-0.133, +0.047] | -0.013 [-0.083, +0.049] | -0.041 [-0.120, +0.033] |
| Nested 15m + 4h trend (ETH, ZEC) | 214 | -0.003 | +0.014 [-0.088, +0.113] | +0.006 [-0.066, +0.069] | -0.020 [-0.105, +0.062] |
| D-line 1h | 186 | +0.208 | -0.122 [-0.275, +0.015] | -0.003 [-0.076, +0.058] | **-0.218 [-0.426, -0.021]** |

## What the numbers say

1. **Nested: nothing beats V0, anywhere.** Of the nine Nested variant-by-cell tests on fresh data, none reaches +0.05R, none has an interval above zero, and signs flip between cells and between years. V1 raises the win rate a lot (37% to 56% on 1h) but gives the gain back by cutting winners: in the 30m and 15m cells V1 cuts short 49 of 124 and 44 of 104 V0 winners, each giving up about 1.4R, and loses about 11R net. Nothing is better on the seen period either (all intervals straddle zero). Keep V0.
   Separate finding for whoever owns the Nested decision: V0 itself is negative on the fresh data in all three Nested cells (-0.07 to -0.12R per trade at 3 bps). The parallel session on branch `claude/nested-fresh-check` is testing the same data for that question.
2. **D-line: all three variants pass on the fresh data, but only because V0 loses there.** D-line V0 makes -0.211R per trade on 2020-2023, and 55% of the trades that fill TP1 then hit the original stop (-0.28R each). Moving the stop saves about 0.8R on 58 to 94 trades and costs about 1.9 to 2.4R on 13 to 20 winners: a net gain only because the stop is hit so often. On the seen period, where D-line V0 makes +0.208R per trade, the same moves cost money: V1 -0.122R, V3 -0.218R (interval below zero, max drawdown 10.9R to 23.8R). V2 is about zero (-0.003R, drawdown 10.9R to 9.4R). Whether V1 and V3 help or hurt depends on whether the entries have an edge in that period, which is not knowable in advance. V2 is the only variant that passes on fresh data and does no harm on seen data.
3. **The 1 Dec pattern is common.** Across cells, 21% to 27% of all trades (37% to 55% of those that fill TP1) fill TP1 and then hit the original stop. Their mean V0 result is about -0.5R to -0.66R for Nested and -0.28R for D-line. The cost side is equally real: V1 and V3 cut short 20% to 45% of V0 winners, each costing roughly 1.3R to 2.9R.

## Recommendation

| Strategy | Recommendation | Why |
|---|---|---|
| Nested 1h, 30m, 15m (trend) | **Keep V0** (stop stays, break-even off) | No variant passes in any cell. Effects are inside the noise and change sign. |
| D-line 1h | **Keep V0 unless you want insurance. If you change it, use V2 (stop to -0.5R after TP1), not V1 or V3.** | By the written rule V1, V2 and V3 all pass on fresh data, and V3 has the best figures there (+0.125R, drawdown 62R to 27R, 4 of 4 years). But V3 and V1 reverse on the seen period (-0.218R and -0.122R) when D-line had an edge. V2 passes on fresh data and is neutral on seen data. Its expected gain is small (+0.06R fresh, about 0R seen). |

Strict reading of the plan: the pass rule picks **V3** for D-line (highest R per trade among the passing variants). This note recommends V2 instead and says why; the parent can overrule either way.

## Caveats

- **Twelve tests were run** (three variants, four cells), so about one false pass in twenty is expected by chance. The three passes are all in one cell and share the same trades, so they count as roughly one result. That one result is the fresh-versus-seen reversal above.
- **The D-line fresh result is mostly "V0 was losing".** A variant that cuts losses wins when the strategy loses. The test cannot separate "break-even is good" from "D-line entries were bad in 2020-2023".
- **Intervals are wide.** Nested 1h has 214 trades and an interval of about ±0.09R. A true effect of +0.03R would not be detectable. The finding is "no variant is shown to help", not "none helps".
- **Slippage:** target fills carry none; stops carry 3 bps, so a break-even stop can end slightly below break-even. Real BloFin demo stop fills and gaps are UNKNOWN (Binance candles stand in).
- **Model details:** TP exits are charged taker fees (conservative, equal across variants); funding is an estimate kept out of the R (about 0.00 to 0.01R per trade); a stop move takes effect one minute after its trigger; in V3 a +1R trigger not reached before all targets fill is ignored (rare); Nested higher-timeframe swings use the `pivot_levels` helper in `bt3y_common.py` (120 higher-chart candles), not the live builder, so TP2 and TP3 can differ a little from live. The D-line 1.5% minimum stop and reward:risk check use the next-open quote.
- **Data:** ZEC has a 5-day gap (7,200 minutes) in its 2020 1-minute bars, treated as no price movement. TAO and HYPE have no fresh data, so TAO's live 15m trades are not covered. The seen block "Nov26-Oct27" is November 2026 only (9 trades).
- **Not checked:** other trail rules, break-even after TP2, other TP1 levels, Render's real settings (UNKNOWN), live demo evidence.

## Reproduce

```bash
D=/path/outside/the/repo/bt-fresh          # klines/ klines1m/ funding/ sig/ cache/
cd backend
.venv/bin/python ../research/backtests/download_klines.py $D/klines BTCUSDT,ETHUSDT,ZECUSDT 15m,30m,1h,2h,4h,1d 2020-01 2023-10-31
.venv/bin/python ../research/backtests/download_klines.py $D/klines1m BTCUSDT,ETHUSDT,ZECUSDT 1m 2020-01 2023-10-31
.venv/bin/python ../research/backtests/download_klines.py $D/funding BTCUSDT,ETHUSDT,ZECUSDT funding 2020-01 2023-10-31
# signals, half-year chunks (one job per symbol / family / timeframe / chunk; file name nested_<SYM>_<tf>_<from>.json)
PYTHONPATH=src .venv/bin/python ../research/backtests/be_signals.py $D/klines $D/sig/nested_BTCUSDT_1h_2020-01-01.json BTCUSDT nested 1h 2020-01-01 2020-07-01
PYTHONPATH=src .venv/bin/python ../research/backtests/be_signals.py $D/klines $D/sig/dline_BTCUSDT_1h_2020-01-01.json BTCUSDT dline 1h 2020-01-01 2020-07-01
python3 -I ../research/backtests/be_variants.py --selftest $D BTCUSDT           # V0/V1 equal bt3y_common.simulate
python3 -I ../research/backtests/be_variants.py $D out_dline_1h.json dline_1h    # also nested_1h, nested_30m, nested_15m_trend, ...
python3 -I ../research/backtests/be_analyze.py trades.json fresh results.md      # trades.json = {"trades": [cells joined]}
```

The self-test compared 116 V0 and V1 replays with `bt3y_common.simulate`; the worst difference was zero.

## 9. Full tables, fresh data 2020-01 to 2023-10

### Pass-rule scoreboard (3 bps, per cell; plan section 5)

| Cell | Variant | Trades | R/trade V0 | Δ | 95% interval | Route A (≥+0.05R, interval>0) | Years Δ>0 (need 3 of 4) | Route B (DD −25%, R within 0.02) | Years DD lower | Beats V0? |
|---|---|---|---|---|---|---|---|---|---|---|
| nested_1h | V1 | 214 | -0.117 | +0.024 | -0.064 to +0.109 | no | 3/4 | no | 4/4 | **no** |
| nested_1h | V2 | 214 | -0.117 | -0.011 | -0.086 to +0.055 | no | 3/4 | no | 3/4 | **no** |
| nested_1h | V3 | 214 | -0.117 | -0.010 | -0.090 to +0.063 | no | 2/4 | no | 2/4 | **no** |
| nested_30m | V1 | 335 | -0.080 | -0.034 | -0.112 to +0.041 | no | 1/4 | no | 1/4 | **no** |
| nested_30m | V2 | 335 | -0.080 | -0.026 | -0.080 to +0.024 | no | 1/4 | no | 1/4 | **no** |
| nested_30m | V3 | 335 | -0.080 | -0.029 | -0.093 to +0.034 | no | 1/4 | no | 2/4 | **no** |
| nested_15m_trend | V1 | 279 | -0.066 | -0.039 | -0.137 to +0.051 | no | 1/4 | no | 1/4 | **no** |
| nested_15m_trend | V2 | 279 | -0.066 | -0.058 | -0.137 to +0.014 | no | 1/4 | no | 1/4 | **no** |
| nested_15m_trend | V3 | 279 | -0.066 | -0.045 | -0.130 to +0.037 | no | 0/4 | no | 2/4 | **no** |
| dline_1h | V1 | 269 | -0.211 | +0.083 | +0.010 to +0.150 | yes | 3/4 | yes | 4/4 | **PASS** |
| dline_1h | V2 | 269 | -0.211 | +0.061 | +0.026 to +0.092 | yes | 3/4 | yes | 4/4 | **PASS** |
| dline_1h | V3 | 269 | -0.211 | +0.125 | +0.012 to +0.227 | yes | 4/4 | yes | 4/4 | **PASS** |

Pooled over the four cells (not a gate; shown for context):

| Variant | Trades | R/trade V0 | Δ | 95% interval | Max DD V0 → variant |
|---|---|---|---|---|---|
| V1 | 1097 | -0.116 | +0.005 | -0.037 to +0.045 | 134.3 → 126.7 |
| V2 | 1097 | -0.116 | -0.010 | -0.041 to +0.019 | 134.3 → 145.0 |
| V3 | 1097 | -0.116 | +0.009 | -0.034 to +0.050 | 134.3 → 126.3 |

### nested_1h

214 trades (BTC 61, ETH 76, ZEC 77). R = net of fees and 3 bps slippage per side on entry and stops; max DD is peak to trough of cumulative net R, by exit time.

| Variant | Trades | Net R | R/trade | Δ vs V0 | 95% interval of Δ | Max DD | Win rate |
|---|---|---|---|---|---|---|---|
| V0 | 214 | -25.1 | -0.117 | - | - | 49.9R | 37% |
| V1 | 214 | -19.9 | -0.093 | +0.024 | -0.064 to +0.109 | 45.0R | 56% |
| V2 | 214 | -27.4 | -0.128 | -0.011 | -0.086 to +0.055 | 50.6R | 33% |
| V3 | 214 | -27.3 | -0.127 | -0.010 | -0.090 to +0.063 | 53.9R | 48% |

Slippage sensitivity (R/trade, and Δ vs V0 in brackets, same trade set):

| Variant | 0 bps | 3 bps | 5 bps |
|---|---|---|---|
| V0 | -0.098 | -0.117 | -0.130 |
| V1 | -0.076 (+0.022) | -0.093 (+0.024) | -0.105 (+0.026) |
| V2 | -0.108 (-0.010) | -0.128 (-0.011) | -0.141 (-0.011) |
| V3 | -0.109 (-0.012) | -0.127 (-0.010) | -0.140 (-0.009) |

Per block (Δ R/trade vs V0 at 3 bps; trades in brackets; max DD V0 → variant):

| Variant | 2020 | 2021 | 2022 | 2023 |
|---|---|---|---|---|
| V0 R/trade | +0.251 (53) | -0.119 (80) | -0.482 (60) | +0.002 (21) |
| V1 Δ | +0.018 (DD 15.0→13.1) | -0.051 (DD 19.4→18.7) | +0.063 (DD 31.0→27.2) | +0.213 (DD 4.6→2.5) |
| V2 Δ | +0.006 (DD 15.0→14.7) | -0.086 (DD 19.4→22.8) | +0.037 (DD 31.0→29.4) | +0.098 (DD 4.6→3.4) |
| V3 Δ | +0.060 (DD 15.0→12.4) | -0.083 (DD 19.4→22.6) | -0.022 (DD 31.0→32.3) | +0.124 (DD 4.6→2.5) |

Diagnostics (V0 trades; Δ at 3 bps):

- 119 of 214 V0 trades (56%) filled TP1. 55 (26% of all trades, 46% of the TP1 trades) filled TP1 and then hit the original stop; their mean V0 R is -0.471.

| Variant | V0 winners cut short | of which now ≤ 0 | mean R given up | trades improved | mean R saved | net effect (R) | exits: orig stop / moved stop / runner trail |
|---|---|---|---|---|---|---|---|
| V1 | 25 of 80 | 0 | +1.405 | 53 | +0.760 | +5.2 | 95 / 78 / 41 |
| V2 | 10 of 80 | 10 | +2.147 | 54 | +0.356 | -2.3 | 95 / 64 / 55 |
| V3 | 19 of 80 | 0 | +1.496 | 38 | +0.691 | -2.2 | 111 / 57 / 46 |

Funding estimate (V0, not in the R above): -0.007 R/trade (-1.6R total).

### nested_30m

335 trades (BTC 93, ETH 118, ZEC 124). R = net of fees and 3 bps slippage per side on entry and stops; max DD is peak to trough of cumulative net R, by exit time.

| Variant | Trades | Net R | R/trade | Δ vs V0 | 95% interval of Δ | Max DD | Win rate |
|---|---|---|---|---|---|---|---|
| V0 | 335 | -26.9 | -0.080 | - | - | 33.7R | 37% |
| V1 | 335 | -38.1 | -0.114 | -0.034 | -0.112 to +0.041 | 38.1R | 55% |
| V2 | 335 | -35.6 | -0.106 | -0.026 | -0.080 to +0.024 | 39.6R | 32% |
| V3 | 335 | -36.4 | -0.109 | -0.029 | -0.093 to +0.034 | 37.6R | 49% |

Slippage sensitivity (R/trade, and Δ vs V0 in brackets, same trade set):

| Variant | 0 bps | 3 bps | 5 bps |
|---|---|---|---|
| V0 | -0.054 | -0.080 | -0.098 |
| V1 | -0.091 (-0.036) | -0.114 (-0.034) | -0.129 (-0.032) |
| V2 | -0.080 (-0.026) | -0.106 (-0.026) | -0.124 (-0.027) |
| V3 | -0.085 (-0.031) | -0.109 (-0.029) | -0.125 (-0.027) |

Per block (Δ R/trade vs V0 at 3 bps; trades in brackets; max DD V0 → variant):

| Variant | 2020 | 2021 | 2022 | 2023 |
|---|---|---|---|---|
| V0 R/trade | -0.232 (83) | -0.074 (118) | +0.008 (106) | +0.007 (28) |
| V1 Δ | +0.104 (DD 29.7→20.3) | -0.010 (DD 17.9→19.8) | -0.109 (DD 12.1→15.2) | -0.257 (DD 4.0→7.6) |
| V2 Δ | +0.076 (DD 29.7→23.6) | -0.040 (DD 17.9→23.3) | -0.077 (DD 12.1→17.2) | -0.079 (DD 4.0→4.4) |
| V3 Δ | +0.085 (DD 29.7→23.1) | -0.027 (DD 17.9→19.8) | -0.108 (DD 12.1→14.8) | -0.072 (DD 4.0→3.8) |

Diagnostics (V0 trades; Δ at 3 bps):

- 183 of 335 V0 trades (55%) filled TP1. 72 (21% of all trades, 39% of the TP1 trades) filled TP1 and then hit the original stop; their mean V0 R is -0.597.

| Variant | V0 winners cut short | of which now ≤ 0 | mean R given up | trades improved | mean R saved | net effect (R) | exits: orig stop / moved stop / runner trail |
|---|---|---|---|---|---|---|---|
| V1 | 49 of 124 | 0 | +1.396 | 68 | +0.840 | -11.3 | 152 / 117 / 66 |
| V2 | 20 of 124 | 17 | +1.791 | 71 | +0.381 | -8.8 | 152 / 91 / 92 |
| V3 | 38 of 124 | 0 | +1.320 | 50 | +0.812 | -9.6 | 170 / 88 / 77 |

Funding estimate (V0, not in the R above): -0.005 R/trade (-1.6R total).

### nested_15m_trend

279 trades (ETH 156, ZEC 123). R = net of fees and 3 bps slippage per side on entry and stops; max DD is peak to trough of cumulative net R, by exit time.

| Variant | Trades | Net R | R/trade | Δ vs V0 | 95% interval of Δ | Max DD | Win rate |
|---|---|---|---|---|---|---|---|
| V0 | 279 | -18.4 | -0.066 | - | - | 30.3R | 37% |
| V1 | 279 | -29.3 | -0.105 | -0.039 | -0.137 to +0.051 | 33.7R | 58% |
| V2 | 279 | -34.7 | -0.124 | -0.058 | -0.137 to +0.014 | 43.7R | 31% |
| V3 | 279 | -30.9 | -0.111 | -0.045 | -0.130 to +0.037 | 37.3R | 52% |

Slippage sensitivity (R/trade, and Δ vs V0 in brackets, same trade set):

| Variant | 0 bps | 3 bps | 5 bps |
|---|---|---|---|
| V0 | -0.036 | -0.066 | -0.086 |
| V1 | -0.079 (-0.043) | -0.105 (-0.039) | -0.127 (-0.041) |
| V2 | -0.093 (-0.058) | -0.124 (-0.058) | -0.145 (-0.059) |
| V3 | -0.084 (-0.048) | -0.111 (-0.045) | -0.134 (-0.048) |

Per block (Δ R/trade vs V0 at 3 bps; trades in brackets; max DD V0 → variant):

| Variant | 2020 | 2021 | 2022 | 2023 |
|---|---|---|---|---|
| V0 R/trade | -0.017 (88) | -0.094 (98) | +0.031 (67) | -0.377 (26) |
| V1 Δ | -0.022 (DD 14.7→9.1) | -0.055 (DD 11.4→16.3) | -0.060 (DD 10.2→10.4) | +0.017 (DD 9.8→10.2) |
| V2 Δ | -0.009 (DD 14.7→12.5) | -0.105 (DD 11.4→21.2) | -0.082 (DD 10.2→11.9) | +0.010 (DD 9.8→9.8) |
| V3 Δ | -0.031 (DD 14.7→11.8) | -0.052 (DD 11.4→16.0) | -0.052 (DD 10.2→9.4) | -0.046 (DD 9.8→11.8) |

Diagnostics (V0 trades; Δ at 3 bps):

- 161 of 279 V0 trades (58%) filled TP1. 68 (24% of all trades, 42% of the TP1 trades) filled TP1 and then hit the original stop; their mean V0 R is -0.659.

| Variant | V0 winners cut short | of which now ≤ 0 | mean R given up | trades improved | mean R saved | net effect (R) | exits: orig stop / moved stop / runner trail |
|---|---|---|---|---|---|---|---|
| V1 | 44 of 104 | 0 | +1.503 | 63 | +0.876 | -10.9 | 118 / 107 / 54 |
| V2 | 19 of 104 | 18 | +2.224 | 67 | +0.388 | -16.3 | 118 / 86 / 75 |
| V3 | 34 of 104 | 0 | +1.609 | 50 | +0.844 | -12.5 | 133 / 84 / 62 |

Funding estimate (V0, not in the R above): -0.007 R/trade (-2.0R total).

### dline_1h

269 trades (BTC 61, ETH 93, ZEC 115). R = net of fees and 3 bps slippage per side on entry and stops; max DD is peak to trough of cumulative net R, by exit time.

| Variant | Trades | Net R | R/trade | Δ vs V0 | 95% interval of Δ | Max DD | Win rate |
|---|---|---|---|---|---|---|---|
| V0 | 269 | -56.8 | -0.211 | - | - | 61.6R | 23% |
| V1 | 269 | -34.4 | -0.128 | +0.083 | +0.010 to +0.150 | 37.3R | 41% |
| V2 | 269 | -40.3 | -0.150 | +0.061 | +0.026 to +0.092 | 43.2R | 23% |
| V3 | 269 | -23.1 | -0.086 | +0.125 | +0.012 to +0.227 | 27.1R | 32% |

Slippage sensitivity (R/trade, and Δ vs V0 in brackets, same trade set):

| Variant | 0 bps | 3 bps | 5 bps |
|---|---|---|---|
| V0 | -0.189 | -0.211 | -0.226 |
| V1 | -0.108 (+0.081) | -0.128 (+0.083) | -0.142 (+0.085) |
| V2 | -0.127 (+0.061) | -0.150 (+0.061) | -0.165 (+0.061) |
| V3 | -0.065 (+0.123) | -0.086 (+0.125) | -0.098 (+0.128) |

Per block (Δ R/trade vs V0 at 3 bps; trades in brackets; max DD V0 → variant):

| Variant | 2020 | 2021 | 2022 | 2023 |
|---|---|---|---|---|
| V0 R/trade | -0.287 (71) | -0.143 (104) | -0.026 (60) | -0.588 (34) |
| V1 Δ | +0.113 (DD 24.3→14.5) | +0.082 (DD 20.6→14.9) | +0.100 (DD 9.4→8.5) | -0.005 (DD 25.9→23.0) |
| V2 Δ | +0.066 (DD 24.3→20.7) | +0.081 (DD 20.6→16.1) | +0.065 (DD 9.4→8.4) | -0.016 (DD 25.9→24.5) |
| V3 Δ | +0.090 (DD 24.3→14.0) | +0.167 (DD 20.6→11.5) | +0.099 (DD 9.4→5.4) | +0.118 (DD 25.9→19.9) |

Diagnostics (V0 trades; Δ at 3 bps):

- 109 of 269 V0 trades (41%) filled TP1. 60 (22% of all trades, 55% of the TP1 trades) filled TP1 and then hit the original stop; their mean V0 R is -0.281.

| Variant | V0 winners cut short | of which now ≤ 0 | mean R given up | trades improved | mean R saved | net effect (R) | exits: orig stop / moved stop / runner trail |
|---|---|---|---|---|---|---|---|
| V1 | 13 of 62 | 0 | +1.862 | 58 | +0.804 | +22.4 | 160 / 71 / 38 |
| V2 | 3 of 62 | 2 | +1.919 | 60 | +0.371 | +16.5 | 160 / 63 / 46 |
| V3 | 20 of 62 | 9 | +2.394 | 94 | +0.868 | +33.7 | 123 / 114 / 32 |

Funding estimate (V0, not in the R above): +0.005 R/trade (+1.5R total).

### nested_15m_all

586 trades (BTC 131, ETH 245, ZEC 210). R = net of fees and 3 bps slippage per side on entry and stops; max DD is peak to trough of cumulative net R, by exit time.

| Variant | Trades | Net R | R/trade | Δ vs V0 | 95% interval of Δ | Max DD | Win rate |
|---|---|---|---|---|---|---|---|
| V0 | 586 | -83.6 | -0.143 | - | - | 87.1R | 36% |
| V1 | 586 | -89.1 | -0.152 | -0.009 | -0.070 to +0.050 | 89.1R | 56% |
| V2 | 586 | -93.5 | -0.160 | -0.017 | -0.062 to +0.026 | 97.5R | 31% |
| V3 | 586 | -94.4 | -0.161 | -0.018 | -0.074 to +0.035 | 95.1R | 50% |

Slippage sensitivity (R/trade, and Δ vs V0 in brackets, same trade set):

| Variant | 0 bps | 3 bps | 5 bps |
|---|---|---|---|
| V0 | -0.108 | -0.143 | -0.165 |
| V1 | -0.116 (-0.008) | -0.152 (-0.009) | -0.180 (-0.014) |
| V2 | -0.125 (-0.016) | -0.160 (-0.017) | -0.183 (-0.017) |
| V3 | -0.125 (-0.016) | -0.161 (-0.018) | -0.185 (-0.020) |

Per block (Δ R/trade vs V0 at 3 bps; trades in brackets; max DD V0 → variant):

| Variant | 2020 | 2021 | 2022 | 2023 |
|---|---|---|---|---|
| V0 R/trade | -0.080 (154) | -0.155 (219) | -0.132 (152) | -0.283 (61) |
| V1 Δ | -0.009 (DD 17.3→17.1) | +0.005 (DD 35.7→34.8) | -0.027 (DD 30.6→30.3) | -0.020 (DD 18.9→20.3) |
| V2 Δ | +0.004 (DD 17.3→18.7) | -0.032 (DD 35.7→43.5) | -0.015 (DD 30.6→31.0) | -0.023 (DD 18.9→20.3) |
| V3 Δ | -0.005 (DD 17.3→15.4) | -0.033 (DD 35.7→42.2) | -0.020 (DD 30.6→29.4) | +0.005 (DD 18.9→20.1) |

Diagnostics (V0 trades; Δ at 3 bps):

- 328 of 586 V0 trades (56%) filled TP1. 160 (27% of all trades, 49% of the TP1 trades) filled TP1 and then hit the original stop; their mean V0 R is -0.538.

| Variant | V0 winners cut short | of which now ≤ 0 | mean R given up | trades improved | mean R saved | net effect (R) | exits: orig stop / moved stop / runner trail |
|---|---|---|---|---|---|---|---|
| V1 | 92 of 210 | 0 | +1.363 | 143 | +0.838 | -5.5 | 258 / 235 / 93 |
| V2 | 34 of 210 | 30 | +1.958 | 155 | +0.365 | -9.9 | 258 / 189 / 139 |
| V3 | 69 of 210 | 0 | +1.478 | 117 | +0.780 | -10.8 | 293 / 186 / 107 |

Funding estimate (V0, not in the R above): -0.004 R/trade (-2.4R total).

### nested_1h_trend

158 trades (BTC 45, ETH 56, ZEC 57). R = net of fees and 3 bps slippage per side on entry and stops; max DD is peak to trough of cumulative net R, by exit time.

| Variant | Trades | Net R | R/trade | Δ vs V0 | 95% interval of Δ | Max DD | Win rate |
|---|---|---|---|---|---|---|---|
| V0 | 158 | -17.3 | -0.109 | - | - | 30.7R | 36% |
| V1 | 158 | -13.7 | -0.087 | +0.022 | -0.085 to +0.121 | 30.9R | 54% |
| V2 | 158 | -19.0 | -0.120 | -0.011 | -0.101 to +0.064 | 34.0R | 32% |
| V3 | 158 | -20.1 | -0.127 | -0.018 | -0.113 to +0.069 | 38.6R | 47% |

Slippage sensitivity (R/trade, and Δ vs V0 in brackets, same trade set):

| Variant | 0 bps | 3 bps | 5 bps |
|---|---|---|---|
| V0 | -0.091 | -0.109 | -0.122 |
| V1 | -0.071 (+0.020) | -0.087 (+0.022) | -0.098 (+0.024) |
| V2 | -0.101 (-0.010) | -0.120 (-0.011) | -0.133 (-0.011) |
| V3 | -0.110 (-0.019) | -0.127 (-0.018) | -0.138 (-0.017) |

Per block (Δ R/trade vs V0 at 3 bps; trades in brackets; max DD V0 → variant):

| Variant | 2020 | 2021 | 2022 | 2023 |
|---|---|---|---|---|
| V0 R/trade | +0.109 (40) | -0.104 (61) | -0.406 (39) | +0.033 (18) |
| V1 Δ | +0.072 (DD 12.8→10.9) | -0.095 (DD 14.8→17.6) | +0.076 (DD 19.6→16.7) | +0.196 (DD 3.7→2.5) |
| V2 Δ | +0.060 (DD 12.8→12.5) | -0.119 (DD 14.8→19.6) | +0.040 (DD 19.6→18.0) | +0.090 (DD 3.7→2.9) |
| V3 Δ | +0.128 (DD 12.8→10.2) | -0.147 (DD 14.8→22.0) | -0.015 (DD 19.6→19.9) | +0.092 (DD 3.7→2.5) |

Diagnostics (V0 trades; Δ at 3 bps):

- 86 of 158 V0 trades (54%) filled TP1. 37 (23% of all trades, 43% of the TP1 trades) filled TP1 and then hit the original stop; their mean V0 R is -0.549.

| Variant | V0 winners cut short | of which now ≤ 0 | mean R given up | trades improved | mean R saved | net effect (R) | exits: orig stop / moved stop / runner trail |
|---|---|---|---|---|---|---|---|
| V1 | 17 of 57 | 0 | +1.481 | 36 | +0.798 | +3.5 | 72 / 53 / 33 |
| V2 | 7 of 57 | 7 | +2.178 | 36 | +0.376 | -1.7 | 72 / 43 / 43 |
| V3 | 13 of 57 | 0 | +1.622 | 25 | +0.731 | -2.8 | 84 / 38 / 36 |

Funding estimate (V0, not in the R above): -0.011 R/trade (-1.7R total).

### nested_30m_trend

229 trades (BTC 57, ETH 86, ZEC 86). R = net of fees and 3 bps slippage per side on entry and stops; max DD is peak to trough of cumulative net R, by exit time.

| Variant | Trades | Net R | R/trade | Δ vs V0 | 95% interval of Δ | Max DD | Win rate |
|---|---|---|---|---|---|---|---|
| V0 | 229 | -8.3 | -0.036 | - | - | 21.5R | 38% |
| V1 | 229 | -12.9 | -0.056 | -0.020 | -0.106 to +0.064 | 19.9R | 56% |
| V2 | 229 | -13.8 | -0.060 | -0.024 | -0.088 to +0.035 | 20.5R | 33% |
| V3 | 229 | -10.5 | -0.046 | -0.009 | -0.082 to +0.061 | 19.0R | 51% |

Slippage sensitivity (R/trade, and Δ vs V0 in brackets, same trade set):

| Variant | 0 bps | 3 bps | 5 bps |
|---|---|---|---|
| V0 | -0.013 | -0.036 | -0.052 |
| V1 | -0.035 (-0.023) | -0.056 (-0.020) | -0.070 (-0.018) |
| V2 | -0.036 (-0.023) | -0.060 (-0.024) | -0.076 (-0.024) |
| V3 | -0.024 (-0.011) | -0.046 (-0.009) | -0.060 (-0.008) |

Per block (Δ R/trade vs V0 at 3 bps; trades in brackets; max DD V0 → variant):

| Variant | 2020 | 2021 | 2022 | 2023 |
|---|---|---|---|---|
| V0 R/trade | -0.145 (55) | -0.053 (84) | +0.117 (65) | -0.141 (25) |
| V1 Δ | +0.139 (DD 16.1→8.4) | +0.006 (DD 17.4→15.7) | -0.103 (DD 11.9→10.4) | -0.242 (DD 8.1→9.6) |
| V2 Δ | +0.085 (DD 16.1→11.8) | -0.029 (DD 17.4→19.2) | -0.114 (DD 11.9→13.2) | -0.009 (DD 8.1→7.3) |
| V3 Δ | +0.127 (DD 16.1→10.0) | +0.002 (DD 17.4→15.4) | -0.105 (DD 11.9→10.7) | -0.097 (DD 8.1→8.3) |

Diagnostics (V0 trades; Δ at 3 bps):

- 128 of 229 V0 trades (56%) filled TP1. 47 (21% of all trades, 37% of the TP1 trades) filled TP1 and then hit the original stop; their mean V0 R is -0.647.

| Variant | V0 winners cut short | of which now ≤ 0 | mean R given up | trades improved | mean R saved | net effect (R) | exits: orig stop / moved stop / runner trail |
|---|---|---|---|---|---|---|---|
| V1 | 32 of 88 | 0 | +1.350 | 46 | +0.839 | -4.6 | 101 / 78 / 50 |
| V2 | 13 of 88 | 12 | +1.796 | 46 | +0.389 | -5.4 | 101 / 59 / 69 |
| V3 | 24 of 88 | 0 | +1.273 | 35 | +0.813 | -2.1 | 112 / 59 / 58 |

Funding estimate (V0, not in the R above): -0.008 R/trade (-1.9R total).


## 10. Full tables, seen data 2023-11 to 2026-11 (describe only)

### nested_1h

168 trades (BTC 43, ETH 53, ZEC 72). R = net of fees and 3 bps slippage per side on entry and stops; max DD is peak to trough of cumulative net R, by exit time.

| Variant | Trades | Net R | R/trade | Δ vs V0 | 95% interval of Δ | Max DD | Win rate |
|---|---|---|---|---|---|---|---|
| V0 | 168 | +8.6 | +0.051 | - | - | 18.2R | 41% |
| V1 | 168 | +5.8 | +0.035 | -0.017 | -0.125 to +0.086 | 17.5R | 60% |
| V2 | 168 | +11.5 | +0.069 | +0.017 | -0.049 to +0.076 | 17.4R | 38% |
| V3 | 168 | +12.2 | +0.073 | +0.021 | -0.066 to +0.103 | 18.2R | 55% |

Slippage sensitivity (R/trade, and Δ vs V0 in brackets, same trade set):

| Variant | 0 bps | 3 bps | 5 bps |
|---|---|---|---|
| V0 | +0.075 | +0.051 | +0.036 |
| V1 | +0.055 (-0.019) | +0.035 (-0.017) | +0.014 (-0.022) |
| V2 | +0.092 (+0.018) | +0.069 (+0.017) | +0.053 (+0.017) |
| V3 | +0.094 (+0.019) | +0.073 (+0.021) | +0.058 (+0.023) |

Per block (Δ R/trade vs V0 at 3 bps; trades in brackets; max DD V0 → variant):

| Variant | Nov23-Oct24 | Nov24-Oct25 | Nov25-Oct26 | Nov26-Oct27 |
|---|---|---|---|---|
| V0 R/trade | -0.063 (53) | -0.123 (49) | +0.221 (61) | +0.895 (5) |
| V1 Δ | -0.079 (DD 14.7→14.1) | +0.066 (DD 18.2→17.5) | -0.023 (DD 4.6→4.2) | -0.077 (DD 0.8→0.0) |
| V2 Δ | +0.004 (DD 14.7→13.9) | +0.055 (DD 18.2→17.4) | -0.007 (DD 4.6→4.7) | +0.085 (DD 0.8→0.4) |
| V3 Δ | +0.000 (DD 14.7→13.1) | +0.015 (DD 18.2→18.2) | +0.031 (DD 4.6→4.8) | +0.188 (DD 0.8→0.0) |

Diagnostics (V0 trades; Δ at 3 bps):

- 101 of 168 V0 trades (60%) filled TP1. 37 (22% of all trades, 37% of the TP1 trades) filled TP1 and then hit the original stop; their mean V0 R is -0.632.

| Variant | V0 winners cut short | of which now ≤ 0 | mean R given up | trades improved | mean R saved | net effect (R) | exits: orig stop / moved stop / runner trail |
|---|---|---|---|---|---|---|---|
| V1 | 23 of 69 | 0 | +1.432 | 37 | +0.814 | -2.8 | 67 / 60 / 41 |
| V2 | 6 of 69 | 6 | +1.897 | 36 | +0.397 | +2.9 | 67 / 42 / 59 |
| V3 | 14 of 69 | 0 | +1.406 | 30 | +0.776 | +3.6 | 75 / 44 / 49 |

Funding estimate (V0, not in the R above): +0.001 R/trade (+0.1R total).

### nested_30m

282 trades (BTC 69, ETH 80, ZEC 133). R = net of fees and 3 bps slippage per side on entry and stops; max DD is peak to trough of cumulative net R, by exit time.

| Variant | Trades | Net R | R/trade | Δ vs V0 | 95% interval of Δ | Max DD | Win rate |
|---|---|---|---|---|---|---|---|
| V0 | 282 | -7.1 | -0.025 | - | - | 16.9R | 39% |
| V1 | 282 | -18.7 | -0.066 | -0.041 | -0.133 to +0.047 | 21.7R | 59% |
| V2 | 282 | -10.6 | -0.038 | -0.013 | -0.083 to +0.049 | 21.0R | 35% |
| V3 | 282 | -18.8 | -0.067 | -0.041 | -0.120 to +0.033 | 21.2R | 51% |

Slippage sensitivity (R/trade, and Δ vs V0 in brackets, same trade set):

| Variant | 0 bps | 3 bps | 5 bps |
|---|---|---|---|
| V0 | +0.004 | -0.025 | -0.045 |
| V1 | -0.021 (-0.025) | -0.066 (-0.041) | -0.084 (-0.039) |
| V2 | -0.008 (-0.012) | -0.038 (-0.013) | -0.058 (-0.013) |
| V3 | -0.022 (-0.027) | -0.067 (-0.041) | -0.085 (-0.040) |

Per block (Δ R/trade vs V0 at 3 bps; trades in brackets; max DD V0 → variant):

| Variant | Nov23-Oct24 | Nov24-Oct25 | Nov25-Oct26 | Nov26-Oct27 |
|---|---|---|---|---|
| V0 R/trade | -0.167 (85) | +0.074 (105) | -0.001 (84) | -0.080 (8) |
| V1 Δ | +0.015 (DD 16.9→18.1) | -0.032 (DD 9.1→9.3) | -0.114 (DD 8.2→12.8) | +0.000 (DD 3.4→3.4) |
| V2 Δ | -0.036 (DD 16.9→21.0) | +0.022 (DD 9.1→6.8) | -0.034 (DD 8.2→9.8) | +0.000 (DD 3.4→3.4) |
| V3 Δ | -0.034 (DD 16.9→19.8) | -0.040 (DD 9.1→8.4) | -0.054 (DD 8.2→10.6) | +0.000 (DD 3.4→3.4) |

Diagnostics (V0 trades; Δ at 3 bps):

- 165 of 282 V0 trades (59%) filled TP1. 70 (25% of all trades, 42% of the TP1 trades) filled TP1 and then hit the original stop; their mean V0 R is -0.558.

| Variant | V0 winners cut short | of which now ≤ 0 | mean R given up | trades improved | mean R saved | net effect (R) | exits: orig stop / moved stop / runner trail |
|---|---|---|---|---|---|---|---|
| V1 | 43 of 111 | 0 | +1.513 | 64 | +0.834 | -11.7 | 117 / 107 / 58 |
| V2 | 12 of 111 | 11 | +2.440 | 70 | +0.368 | -3.5 | 117 / 82 / 83 |
| V3 | 30 of 111 | 0 | +1.608 | 48 | +0.761 | -11.7 | 137 / 78 / 67 |

Funding estimate (V0, not in the R above): -0.002 R/trade (-0.7R total).

### nested_15m_trend

214 trades (ETH 89, ZEC 125). R = net of fees and 3 bps slippage per side on entry and stops; max DD is peak to trough of cumulative net R, by exit time.

| Variant | Trades | Net R | R/trade | Δ vs V0 | 95% interval of Δ | Max DD | Win rate |
|---|---|---|---|---|---|---|---|
| V0 | 214 | -0.7 | -0.003 | - | - | 12.8R | 39% |
| V1 | 214 | +2.2 | +0.010 | +0.014 | -0.088 to +0.113 | 10.7R | 63% |
| V2 | 214 | +0.5 | +0.003 | +0.006 | -0.066 to +0.069 | 12.6R | 35% |
| V3 | 214 | -5.0 | -0.023 | -0.020 | -0.105 to +0.062 | 14.9R | 53% |

Slippage sensitivity (R/trade, and Δ vs V0 in brackets, same trade set):

| Variant | 0 bps | 3 bps | 5 bps |
|---|---|---|---|
| V0 | +0.031 | -0.003 | -0.026 |
| V1 | +0.055 (+0.025) | +0.010 (+0.014) | -0.009 (+0.017) |
| V2 | +0.037 (+0.007) | +0.003 (+0.006) | -0.021 (+0.006) |
| V3 | +0.023 (-0.008) | -0.023 (-0.020) | -0.044 (-0.018) |

Per block (Δ R/trade vs V0 at 3 bps; trades in brackets; max DD V0 → variant):

| Variant | Nov23-Oct24 | Nov24-Oct25 | Nov25-Oct26 | Nov26-Oct27 |
|---|---|---|---|---|
| V0 R/trade | -0.086 (63) | +0.111 (75) | -0.130 (70) | +0.907 (6) |
| V1 Δ | -0.047 (DD 10.5→10.4) | +0.043 (DD 8.6→8.8) | +0.027 (DD 12.2→10.3) | +0.147 (DD 1.1→1.1) |
| V2 Δ | -0.061 (DD 10.5→12.6) | +0.030 (DD 8.6→9.8) | +0.035 (DD 12.2→9.7) | +0.071 (DD 1.1→1.1) |
| V3 Δ | -0.129 (DD 10.5→14.7) | +0.060 (DD 8.6→7.7) | -0.022 (DD 12.2→11.6) | +0.147 (DD 1.1→1.1) |

Diagnostics (V0 trades; Δ at 3 bps):

- 135 of 214 V0 trades (63%) filled TP1. 55 (26% of all trades, 41% of the TP1 trades) filled TP1 and then hit the original stop; their mean V0 R is -0.776.

| Variant | V0 winners cut short | of which now ≤ 0 | mean R given up | trades improved | mean R saved | net effect (R) | exits: orig stop / moved stop / runner trail |
|---|---|---|---|---|---|---|---|
| V1 | 33 of 84 | 0 | +1.412 | 55 | +0.902 | +3.0 | 79 / 88 / 47 |
| V2 | 11 of 84 | 9 | +1.916 | 55 | +0.407 | +1.3 | 79 / 66 / 69 |
| V3 | 24 of 84 | 0 | +1.390 | 33 | +0.881 | -4.3 | 101 / 57 / 56 |

Funding estimate (V0, not in the R above): -0.004 R/trade (-0.8R total).

### dline_1h

186 trades (BTC 25, ETH 53, ZEC 108). R = net of fees and 3 bps slippage per side on entry and stops; max DD is peak to trough of cumulative net R, by exit time.

| Variant | Trades | Net R | R/trade | Δ vs V0 | 95% interval of Δ | Max DD | Win rate |
|---|---|---|---|---|---|---|---|
| V0 | 186 | +38.8 | +0.208 | - | - | 10.9R | 31% |
| V1 | 186 | +16.0 | +0.086 | -0.122 | -0.275 to +0.015 | 11.4R | 46% |
| V2 | 186 | +38.2 | +0.205 | -0.003 | -0.076 to +0.058 | 9.4R | 28% |
| V3 | 186 | -1.7 | -0.009 | -0.218 | -0.426 to -0.021 | 23.8R | 37% |

Slippage sensitivity (R/trade, and Δ vs V0 in brackets, same trade set):

| Variant | 0 bps | 3 bps | 5 bps |
|---|---|---|---|
| V0 | +0.230 | +0.208 | +0.194 |
| V1 | +0.106 (-0.124) | +0.086 (-0.122) | +0.073 (-0.121) |
| V2 | +0.227 (-0.003) | +0.205 (-0.003) | +0.191 (-0.003) |
| V3 | +0.009 (-0.221) | -0.009 (-0.218) | -0.022 (-0.216) |

Per block (Δ R/trade vs V0 at 3 bps; trades in brackets; max DD V0 → variant):

| Variant | Nov23-Oct24 | Nov24-Oct25 | Nov25-Oct26 | Nov26-Oct27 |
|---|---|---|---|---|
| V0 R/trade | +0.272 (46) | +0.244 (71) | +0.192 (60) | -0.290 (9) |
| V1 Δ | -0.060 (DD 8.5→7.6) | -0.092 (DD 10.9→10.3) | -0.215 (DD 7.3→11.4) | -0.068 (DD 3.9→3.5) |
| V2 Δ | -0.031 (DD 8.5→7.7) | -0.012 (DD 10.9→9.4) | +0.013 (DD 7.3→7.5) | +0.095 (DD 3.9→3.1) |
| V3 Δ | -0.097 (DD 8.5→4.6) | -0.301 (DD 10.9→18.0) | -0.264 (DD 7.3→14.8) | +0.127 (DD 3.9→2.2) |

Diagnostics (V0 trades; Δ at 3 bps):

- 85 of 186 V0 trades (46%) filled TP1. 33 (18% of all trades, 39% of the TP1 trades) filled TP1 and then hit the original stop; their mean V0 R is -0.421.

| Variant | V0 winners cut short | of which now ≤ 0 | mean R given up | trades improved | mean R saved | net effect (R) | exits: orig stop / moved stop / runner trail |
|---|---|---|---|---|---|---|---|
| V1 | 20 of 57 | 0 | +2.460 | 32 | +0.826 | -22.8 | 101 / 52 / 33 |
| V2 | 5 of 57 | 4 | +2.641 | 32 | +0.394 | -0.6 | 101 / 37 / 48 |
| V3 | 30 of 57 | 13 | +2.941 | 53 | +0.900 | -40.5 | 80 / 83 / 23 |

Funding estimate (V0, not in the R above): +0.003 R/trade (+0.5R total).

### nested_15m_all

433 trades (BTC 88, ETH 139, ZEC 206). R = net of fees and 3 bps slippage per side on entry and stops; max DD is peak to trough of cumulative net R, by exit time.

| Variant | Trades | Net R | R/trade | Δ vs V0 | 95% interval of Δ | Max DD | Win rate |
|---|---|---|---|---|---|---|---|
| V0 | 433 | -20.6 | -0.048 | - | - | 36.8R | 38% |
| V1 | 433 | -40.2 | -0.093 | -0.045 | -0.121 to +0.029 | 46.5R | 60% |
| V2 | 433 | -37.4 | -0.086 | -0.039 | -0.094 to +0.014 | 48.2R | 33% |
| V3 | 433 | -45.9 | -0.106 | -0.058 | -0.121 to +0.004 | 52.6R | 51% |

Slippage sensitivity (R/trade, and Δ vs V0 in brackets, same trade set):

| Variant | 0 bps | 3 bps | 5 bps |
|---|---|---|---|
| V0 | -0.012 | -0.048 | -0.072 |
| V1 | -0.052 (-0.040) | -0.093 (-0.045) | -0.114 (-0.042) |
| V2 | -0.049 (-0.038) | -0.086 (-0.039) | -0.111 (-0.039) |
| V3 | -0.064 (-0.052) | -0.106 (-0.058) | -0.128 (-0.056) |

Per block (Δ R/trade vs V0 at 3 bps; trades in brackets; max DD V0 → variant):

| Variant | Nov23-Oct24 | Nov24-Oct25 | Nov25-Oct26 | Nov26-Oct27 |
|---|---|---|---|---|
| V0 R/trade | +0.043 (136) | -0.033 (148) | -0.185 (139) | +0.410 (10) |
| V1 Δ | -0.132 (DD 7.9→19.0) | -0.020 (DD 19.1→16.3) | -0.003 (DD 27.4→26.3) | +0.182 (DD 2.2→2.2) |
| V2 Δ | -0.071 (DD 7.9→12.7) | -0.028 (DD 19.1→17.3) | -0.027 (DD 27.4→32.4) | +0.085 (DD 2.2→2.2) |
| V3 Δ | -0.163 (DD 7.9→25.1) | -0.016 (DD 19.1→15.8) | -0.012 (DD 27.4→27.5) | +0.088 (DD 2.2→2.2) |

Diagnostics (V0 trades; Δ at 3 bps):

- 258 of 433 V0 trades (60%) filled TP1. 112 (26% of all trades, 43% of the TP1 trades) filled TP1 and then hit the original stop; their mean V0 R is -0.640.

| Variant | V0 winners cut short | of which now ≤ 0 | mean R given up | trades improved | mean R saved | net effect (R) | exits: orig stop / moved stop / runner trail |
|---|---|---|---|---|---|---|---|
| V1 | 76 of 166 | 0 | +1.462 | 105 | +0.872 | -19.6 | 175 / 181 / 77 |
| V2 | 31 of 166 | 24 | +1.902 | 110 | +0.384 | -16.7 | 175 / 141 / 117 |
| V3 | 59 of 166 | 0 | +1.400 | 69 | +0.831 | -25.3 | 212 / 128 / 93 |

Funding estimate (V0, not in the R above): -0.001 R/trade (-0.5R total).

### nested_1h_trend

128 trades (BTC 33, ETH 41, ZEC 54). R = net of fees and 3 bps slippage per side on entry and stops; max DD is peak to trough of cumulative net R, by exit time.

| Variant | Trades | Net R | R/trade | Δ vs V0 | 95% interval of Δ | Max DD | Win rate |
|---|---|---|---|---|---|---|---|
| V0 | 128 | +10.1 | +0.079 | - | - | 14.7R | 41% |
| V1 | 128 | +8.8 | +0.069 | -0.010 | -0.136 to +0.108 | 13.4R | 61% |
| V2 | 128 | +15.6 | +0.122 | +0.043 | -0.022 to +0.098 | 14.1R | 38% |
| V3 | 128 | +13.1 | +0.102 | +0.024 | -0.077 to +0.118 | 13.9R | 56% |

Slippage sensitivity (R/trade, and Δ vs V0 in brackets, same trade set):

| Variant | 0 bps | 3 bps | 5 bps |
|---|---|---|---|
| V0 | +0.101 | +0.079 | +0.064 |
| V1 | +0.089 (-0.013) | +0.069 (-0.010) | +0.056 (-0.008) |
| V2 | +0.145 (+0.044) | +0.122 (+0.043) | +0.107 (+0.043) |
| V3 | +0.123 (+0.022) | +0.102 (+0.024) | +0.089 (+0.025) |

Per block (Δ R/trade vs V0 at 3 bps; trades in brackets; max DD V0 → variant):

| Variant | Nov23-Oct24 | Nov24-Oct25 | Nov25-Oct26 | Nov26-Oct27 |
|---|---|---|---|---|
| V0 R/trade | -0.005 (42) | -0.012 (38) | +0.177 (44) | +0.735 (4) |
| V1 Δ | -0.123 (DD 14.0→13.4) | +0.023 (DD 14.7→12.1) | +0.077 (DD 4.6→3.1) | -0.097 (DD 0.8→0.0) |
| V2 Δ | -0.005 (DD 14.0→13.2) | +0.029 (DD 14.7→14.1) | +0.097 (DD 4.6→3.5) | +0.106 (DD 0.8→0.4) |
| V3 Δ | -0.022 (DD 14.0→11.6) | -0.024 (DD 14.7→13.9) | +0.089 (DD 4.6→3.1) | +0.235 (DD 0.8→0.0) |

Diagnostics (V0 trades; Δ at 3 bps):

- 78 of 128 V0 trades (61%) filled TP1. 27 (21% of all trades, 35% of the TP1 trades) filled TP1 and then hit the original stop; their mean V0 R is -0.766.

| Variant | V0 winners cut short | of which now ≤ 0 | mean R given up | trades improved | mean R saved | net effect (R) | exits: orig stop / moved stop / runner trail |
|---|---|---|---|---|---|---|---|
| V1 | 17 of 52 | 0 | +1.483 | 28 | +0.855 | -1.3 | 50 / 45 / 33 |
| V2 | 3 of 52 | 3 | +1.893 | 27 | +0.416 | +5.5 | 50 / 30 / 48 |
| V3 | 11 of 52 | 0 | +1.408 | 22 | +0.841 | +3.0 | 56 / 33 / 39 |

Funding estimate (V0, not in the R above): -0.001 R/trade (-0.1R total).

### nested_30m_trend

201 trades (BTC 52, ETH 59, ZEC 90). R = net of fees and 3 bps slippage per side on entry and stops; max DD is peak to trough of cumulative net R, by exit time.

| Variant | Trades | Net R | R/trade | Δ vs V0 | 95% interval of Δ | Max DD | Win rate |
|---|---|---|---|---|---|---|---|
| V0 | 201 | +0.9 | +0.005 | - | - | 9.9R | 39% |
| V1 | 201 | -2.3 | -0.012 | -0.016 | -0.124 to +0.086 | 12.5R | 59% |
| V2 | 201 | -3.3 | -0.016 | -0.021 | -0.102 to +0.049 | 12.9R | 35% |
| V3 | 201 | -2.5 | -0.012 | -0.017 | -0.105 to +0.067 | 11.2R | 52% |

Slippage sensitivity (R/trade, and Δ vs V0 in brackets, same trade set):

| Variant | 0 bps | 3 bps | 5 bps |
|---|---|---|---|
| V0 | +0.033 | +0.005 | -0.014 |
| V1 | +0.037 (+0.004) | -0.012 (-0.016) | -0.028 (-0.014) |
| V2 | +0.012 (-0.020) | -0.016 (-0.021) | -0.035 (-0.021) |
| V3 | +0.037 (+0.005) | -0.012 (-0.017) | -0.029 (-0.015) |

Per block (Δ R/trade vs V0 at 3 bps; trades in brackets; max DD V0 → variant):

| Variant | Nov23-Oct24 | Nov24-Oct25 | Nov25-Oct26 | Nov26-Oct27 |
|---|---|---|---|---|
| V0 R/trade | -0.100 (58) | +0.042 (76) | +0.031 (61) | +0.279 (6) |
| V1 Δ | +0.056 (DD 9.9→6.5) | +0.000 (DD 8.9→7.6) | -0.107 (DD 9.8→12.5) | +0.000 (DD 2.2→2.2) |
| V2 Δ | -0.021 (DD 9.9→11.2) | +0.022 (DD 8.9→6.4) | -0.076 (DD 9.8→12.9) | +0.000 (DD 2.2→2.2) |
| V3 Δ | -0.042 (DD 9.9→10.2) | -0.004 (DD 8.9→8.3) | -0.010 (DD 9.8→10.3) | +0.000 (DD 2.2→2.2) |

Diagnostics (V0 trades; Δ at 3 bps):

- 119 of 201 V0 trades (59%) filled TP1. 45 (22% of all trades, 38% of the TP1 trades) filled TP1 and then hit the original stop; their mean V0 R is -0.706.

| Variant | V0 winners cut short | of which now ≤ 0 | mean R given up | trades improved | mean R saved | net effect (R) | exits: orig stop / moved stop / runner trail |
|---|---|---|---|---|---|---|---|
| V1 | 26 of 79 | 0 | +1.608 | 45 | +0.857 | -3.2 | 82 / 71 / 48 |
| V2 | 10 of 79 | 9 | +2.206 | 45 | +0.397 | -4.2 | 82 / 55 / 64 |
| V3 | 18 of 79 | 0 | +1.634 | 32 | +0.813 | -3.4 | 96 / 50 / 55 |

Funding estimate (V0, not in the R above): -0.003 R/trade (-0.6R total).


