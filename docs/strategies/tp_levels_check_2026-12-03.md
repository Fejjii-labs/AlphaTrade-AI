---
title: "Where should take-profits go? Swing-level targets versus fixed R, a fresh-data check"
subtitle: "Nested and D-line. Plan committed before any data was downloaded or any result seen."
date: "3 December 2026"
---

# Part 1. Pre-registered plan

Research only. No production code, setting or env value is changed. No Render, BloFin, Telegram or staging call is made. No secret is read. Sofien asked for this on 3 Dec.

## 1.1 Question

Recent demo losers mostly never reached TP1 (ETH long, 1 Dec: about +0.38R, then back to the stop). Live Nested puts TP1 at a fixed 0.75R. Would TP1 and TP2 at **real local support and resistance** do better than fixed R? And would keeping the original stop (S0) have beaten moving it to break-even after TP1 (S1)?

## 1.2 Data (fixed)

- Binance USD-M perpetuals from `data.binance.vision` via `research/backtests/download_klines.py`, stored outside the repo, never committed. If the host is blocked the run stops.
- **Fresh (the test): entries 2020-01-01 to 2023-10-31**, BTC, ETH, ZEC (ZEC from Feb 2020). No Nested, D-line or exit choice has seen this period.
- **Seen (describe only, never used to accept or reject): entries 2023-11-01 to 2026-11-30**, BTC, ETH, ZEC plus TAO and HYPE (whatever history exists).
- Intervals 15m, 30m, 1h, 2h, 4h, 1d; 1m for every exit; funding rates.

## 1.3 Signals, trade set and simulator (nothing tuned)

- Signals are the bot's own detectors, run with `research/backtests/tpl_signals.py` (a copy of the 2 Dec `be_signals.py`, same parameters): `detect_nested` on a rolling 256-bar window (stage N2 and later) and `detect_dline_live` (1h; stop at least 1.5% from entry; reward:risk to TP2 at least 2 at the next open). Market entry at the next candle's open. Live demo pre-trade checks (`bt3y_common.live_checks`).
- Nested 15m uses the live 4h-trend filter (last closed 4h close above its EMA-50 for longs, below for shorts, unknown skips). 30m and 1h have no filter.
- **Cells** (analysed separately, never mixed): Nested 1h (BTC, ETH, ZEC), Nested 30m (BTC, ETH, ZEC), Nested 15m + 4h trend (ETH, ZEC; seen period also TAO), D-line 1h (BTC, ETH, ZEC; seen period also TAO, HYPE). On the seen period HYPE is added to Nested 1h, Nested 30m and D-line; it is not added to Nested 15m (dropped for 15m on 30 Nov).
- **One position per coin, trade set fixed.** The trade set of a cell is built once from V0 at 3 bps (a signal arriving while that coin's V0 trade is open is skipped). Every variant and every slippage level is replayed on exactly that set, so all comparisons are paired. A variant's ladder that fails the live pre-trade checks falls back to V0's ladder for that trade; the number of such trades is reported.
- Simulator: `bt3y_common.simulate` (minute by minute; the stop is checked first inside a minute; targets fill at their price, no slippage; 5-closed-candle runner trail; taker fee 0.06% on the entry and every exit). Headline R is net of fees and slippage; funding is estimated from Binance rates and reported separately.
- **Slippage:** 3 bps per side on the market entry and on stop fills (primary); 0 and 5 bps also reported.
- R = profit and loss divided by (initial stop distance x size).

## 1.4 Level rules (exact)

All levels come from **closed candles only**: a candle counts only if its close time is at or before the entry time (the trigger candle's close). There is no look-ahead.

- **Swing level.** On a chart of timeframe X, a bar is a pivot high if its high is strictly above the highs of the 2 bars before and the 2 bars after it (pivot width 2, the detector's `pivot_sensitivity`); a pivot low is the mirror. A pivot is known only after its 2 later bars have closed. Only the last 120 closed bars of X are searched (the helper `bt3y_common.pivot_levels`, which the 2 Dec runs and the live higher-chart builder both use).
- **Opposing level** for a long is a pivot **high** above the entry price; for a short, a pivot **low** below it. Distance in R = |level - entry| / (initial stop distance at the market entry).
- **Nearest** = the opposing level closest to the entry price, at any distance. If it is inside the band, it is used; if it is outside the band the variant uses V0's value. (The rule does not skip over a too-near level to a farther one.)
- **Band** for TP1 = 0.4R to 1.5R inclusive. A level used as a target is placed exactly at the level price, rounded to the tick toward the entry (so a touch fills it).
- **V0 (live today).** Nested: TP1 15% at 0.75R; TP2 50% at the first level beyond TP1 among {measured move, swings of the chart four times the trigger timeframe (15m to 1h, 30m to 2h, 1h to 4h)}, else TP1 + 1R; TP3 20% at the next level in that same pool beyond TP2 (merged into TP2 at 70% when none); 15% runner on a 5-candle trail. Stop stays at the original level (break-even off). This is the 2 Dec scenario `B|0.75|0|5|first` and `first_level_ladder_legs` in the live code. D-line: the detector's own ladder (TP1 halfway to the structure, TP2 at the structure, TP3 at the higher-chart swing, runner, 5-candle trail), as in the 2 Dec D-line cell.
- **L1:** TP1 at the nearest opposing swing level of the **trade's own timeframe** (15m, 30m or 1h chart), if its distance is 0.4R to 1.5R; else V0's TP1. TP2 and TP3 are then built exactly as in V0 from the new TP1 (Nested: by `ladder_for`; D-line: the detector's TP2 and TP3 stay, and a level at or beyond the detector's TP2 is not used).
- **L2:** TP1 at the nearest opposing swing level among the **1h and 4h** charts (pooled), if 0.4R to 1.5R; else V0's TP1. Rest as in L1.
- **L3:** V0's TP1. TP2 (50%) at the nearest opposing **4h** swing level beyond TP1 (more than one tick), **instead of** the measured move or the higher-chart level; if the 4h chart has none beyond TP1, V0's TP2. TP3 = the nearest level in V0's pool strictly beyond the new TP2, else merged into TP2 at 70%. On 15m and 30m the 4h chart is not the chart V0 uses, which is part of the test. On D-line, L3 replaces the detector's TP2 (the structure) the same way.
- **L4:** L2's TP1 and L3's TP2/TP3 together.
- **S0 vs S1:** V0's targets in both. S0 = stop stays (that is V0). S1 = after TP1 fills, the stop moves to entry plus round-trip fees (the live break-even level), from the next minute. Reported as a comparison only; it is **not** part of the pass rule, since the 2 Dec check covered it.

## 1.5 Diagnostics (describe only, no pass rule)

For every trade of the cell, from the V0 trade set at 3 bps:

1. **Maximum favourable excursion (MFE) in R**: the best price reached in the trade's direction, from the entry minute until the V0 trade ends (the original stop is hit, or the last V0 exit fills, or the data ends), divided by the initial stop distance. Distribution per strategy and timeframe (percentiles 10, 25, 50, 75, 90 and the mean), all trades and losers separately.
2. **Losers that reached 0.25R, 0.5R, 0.75R and 1R first**: among trades with V0 net R below zero at 3 bps, the share whose MFE reached each threshold before the V0 exit. Also the share of **all** trades that reached each threshold, for contrast.
3. **Nearest opposing swing level in R** on the trigger timeframe, the 1h chart and the 4h chart: median and quartiles, the share with no level, and the share inside 0.4R to 1.5R. Also the **hit rate of the level**: how often the price trades through the nearest in-band level before the original stop, compared with the same for a 0.75R target.
4. Per variant: how many trades change TP1 or TP2 versus V0, TP1 hit rate, win rate, mean TP1 distance in R.

## 1.6 Pass rule (set now, judged on the fresh data at 3 bps)

A variant L1, L2, L3 or L4 **beats V0 in a cell** only if both hold:

1. R per trade improves by at least **+0.05R** (mean of the per-trade paired difference, variant minus V0) and the **95% interval of that paired difference lies above zero** (percentile bootstrap of the per-trade differences, 10,000 resamples, seed 1);
2. the mean paired difference is above zero in **at least 3 of the 4 calendar blocks** 2020, 2021, 2022 and 2023 (January to October). A block with fewer than 10 trades in the cell counts as failed.

A pooled result (all four cells together, same rule) is also shown. Per cell the recommendation is the single passing variant with the higher R per trade, otherwise **keep V0**. Sixteen variant-by-cell tests are run, so about one false pass in twenty is expected by chance; a lone pass whose sibling cells do not agree is reported as weak, and a pass in the fresh data that reverses on the seen data is flagged. The seen period (2023-11 to 2026-11) is described in its own tables and in three yearly blocks (Nov to Oct) but never used to accept or reject.

## 1.7 What would make the result weak (stated in advance)

- 2 Dec found V0 itself negative on the fresh data for Nested (about -0.07R to -0.12R per trade at 3 bps) and for D-line (-0.21R). A variant that improves a losing strategy proves little about a winning one.
- Differences are paired but trades on different coins at the same time are correlated, so the intervals are somewhat too narrow.
- Nested 1h has about 200 trades on the fresh data: a true +0.05R is hard to detect.
- A level used as a TP1 changes the **hit rate** and the **size** of the win together. A higher hit rate with a smaller payoff can look good in win rate and not in R; the table reports both.
- Binance candles stand in for BloFin prices; slippage is an assumption; targets fill on touch with no queue or slippage, which flatters every target-based variant equally.
- Which of the many possible band and pivot settings is "right" was not searched. The band (0.4R to 1.5R), pivot width (2), lookback (120) and the fallback rule are fixed above and not tuned.

# Part 2. Results

## 2.1 Short answer

**No variant passes the pre-registered rule, in any cell or pooled.** On the fresh data (2020-01 to 2023-10, 3 bps) the best Nested result is L3 on 30m at +0.032R per trade (paired interval -0.021 to +0.085); the best overall is L4 on D-line at +0.069R (interval -0.003 to +0.143, 3 of 4 years positive). Both miss the interval condition, and L3/L4 on D-line turn **negative** on the seen data (-0.031R and -0.026R). Targets at swing levels, as defined in Part 1, do not beat the current ladder.

| Variant | Nested 1h | Nested 30m | Nested 15m + trend | D-line 1h | Pooled (1081) |
|---|---|---|---|---|---|
| L1 (own-chart level for TP1) | -0.001 | -0.004 | -0.002 | +0.002 | -0.002 |
| L2 (1h/4h level for TP1) | -0.000 | +0.005 | +0.000 | +0.005 | +0.003 |
| L3 (4h level for TP2) | +0.002 | +0.032 | +0.005 | +0.059 | +0.025 |
| L4 (L2 + L3) | +0.000 | +0.028 | -0.011 | +0.069 | +0.022 |
| S1 vs S0 (comparison only) | +0.024 | -0.034 | -0.039 | +0.080 | n/a |

Fresh data, 3 bps, mean paired Δ in R per trade versus V0 (full intervals and blocks in 2.3). All 16 variant-by-cell tests and all 4 pooled tests fail. Seen data (describe only): L1 and L2 about 0 everywhere (-0.002 to +0.007); L3 and L4 -0.027 and -0.022 on Nested 1h and -0.031 and -0.026 on D-line; S1 is -0.03 to -0.09 in every cell.

## 2.2 Diagnostics headline

- **Most losers never get near TP1.** Of V0's losing trades, only 28% to 34% of Nested losers reached 0.75R before the V0 trade ended (fresh: 29%, 28%, 33% on 1h, 30m, 15m; seen: 31%, 29%, 34%). Half of them never reached 0.5R (41% to 48% reached it), and only 17% to 24% reached 1R. For D-line losers 48% fresh and 46% seen reached 0.75R. So about 7 in 10 Nested losers fail before any plausible TP1; no target placement can rescue them.
- **MFE of all trades is bimodal.** Nested median MFE is 0.9R to 1.4R, mean 1.5R to 1.8R; winners all went at least 1.5R, with a median 2.5R to 2.8R. The money is in the few trades that run.
- **A real swing level near the entry is mostly too near or absent.** The nearest opposing swing on the trigger chart is below 0.4R from entry in 29% to 41% of Nested trades (64% for D-line, whose stop is built from the structure), absent in 35% to 57%, and inside the 0.4R to 1.5R band in only 11% to 20% (D-line 33% to 37%). Median distance is 0.2R to 0.3R. On 1h plus 4h charts the band hit rate is 15% to 28% (Nested). So the L1 and L2 rules moved TP1 in only 8% to 21% of Nested trades, and the cell result barely changes (|Δ| at most 0.005R).
- **A level is not a more reachable target than a fixed R.** On trades that had an in-band level, price reached the level before the original stop about as often as it reached 0.75R: 49% vs 47% (Nested 1h fresh), 45% vs 53% (30m), 58% vs 65% (15m), 67% vs 64% (D-line); on the seen data 72% vs 68%, 46% vs 48%, 61% vs 59%, 66% vs 63%. Mean level distance is 0.7R to 0.8R, almost the same as 0.75R.
- **The rule that matters is the TP2 level, not TP1.** L3 moves TP2 in 35% to 49% of Nested trades (79% of D-line trades), farther out in Nested (mean TP2 1.7R to 1.9R becomes 2.1R to 2.4R, because 4h swings are far from a 15m or 30m entry) and closer in D-line (3.2R becomes 2.6R). It also makes the ladder fail the live reward:risk check on 46 to 52 of 279 to 335 30m and 15m trades, which then fall back to V0.

## 2.3 How it was run

- Data: Binance USD-M from `data.binance.vision` (reachable), kept in the session scratchpad outside the repo. Fresh 2020-01 to 2023-10: BTC, ETH, ZEC. Seen 2023-11 to 2026-11: BTC, ETH, ZEC, TAO, HYPE (TAO from Apr 2024, HYPE from May 2025 on Binance).
- Pipeline: `tpl_signals.py` (the bot's detectors), `tpl_variants.py` (V0, L1 to L4, S1 on one trade set per cell and coin, `bt3y_common.simulate`), `tpl_analyze.py` (tables, 10,000-resample paired bootstrap with seed 1, pass rule). Self-test: V0 rebuilt by `tpl_variants.py` equals `bt3y_simulate.ladder_for` on every tested Nested trade. V0 trade counts for Nested match the 2 Dec runs exactly (214, 335, 279); D-line has 253 here against 269 on 2 Dec (not reconciled: the trade set here chains one position per coin across the 2023 boundary and the signals were regenerated; V0 R per trade is -0.256 here against -0.211 there).
- Headline R is net of fees and slippage, without funding. "TP1 hit" in the tables means at least one target filled.
- Per-block and per-coin tables, slippage rows at 0, 3 and 5 bps, the pass-rule table and the diagnostics follow, generated by `tpl_analyze.py` without edits.

## 2.4 Tables (generated)

### Fresh data, 2020-01 to 2023-10 (BTC, ETH, ZEC): the test

### Per-variant tables at 3 bps


**Nested 1h** (214 trades)

| Variant | R / trade | 95% interval | Win rate | TP1 hit | Max DD (R) | Δ vs V0 | 95% paired interval | Blocks Δ>0 |
|---|---|---|---|---|---|---|---|---|
| V0 | -0.117 | -0.28 to +0.04 | 37% | 56% | 49.9 | | | |
| L1 | -0.118 | -0.28 to +0.04 | 37% | 56% | 50.1 | -0.001 | -0.005 to +0.004 | 2/4 |
| L2 | -0.117 | -0.28 to +0.05 | 37% | 56% | 49.9 | -0.000 | -0.015 to +0.013 | 2/4 |
| L3 | -0.116 | -0.29 to +0.06 | 34% | 56% | 52.9 | +0.002 | -0.037 to +0.039 | 2/4 |
| L4 | -0.117 | -0.29 to +0.06 | 33% | 56% | 53.2 | +0.000 | -0.041 to +0.039 | 3/4 |
| S1 | -0.093 | -0.23 to +0.04 | 56% | 56% | 45.0 | +0.024 | -0.069 to +0.109 | 3/4 |

**Nested 30m** (335 trades)

| Variant | R / trade | 95% interval | Win rate | TP1 hit | Max DD (R) | Δ vs V0 | 95% paired interval | Blocks Δ>0 |
|---|---|---|---|---|---|---|---|---|
| V0 | -0.080 | -0.22 to +0.06 | 37% | 55% | 33.7 | | | |
| L1 | -0.084 | -0.22 to +0.05 | 37% | 53% | 34.3 | -0.004 | -0.009 to -0.000 | 0/4 |
| L2 | -0.076 | -0.21 to +0.06 | 37% | 53% | 33.5 | +0.005 | -0.006 to +0.017 | 2/4 |
| L3 | -0.048 | -0.20 to +0.11 | 35% | 55% | 29.5 | +0.032 | -0.021 to +0.085 | 3/4 |
| L4 | -0.052 | -0.21 to +0.10 | 34% | 53% | 29.9 | +0.028 | -0.025 to +0.082 | 3/4 |
| S1 | -0.114 | -0.23 to -0.00 | 55% | 55% | 38.1 | -0.034 | -0.110 to +0.038 | 1/4 |

**Nested 15m + 4h trend** (279 trades)

| Variant | R / trade | 95% interval | Win rate | TP1 hit | Max DD (R) | Δ vs V0 | 95% paired interval | Blocks Δ>0 |
|---|---|---|---|---|---|---|---|---|
| V0 | -0.066 | -0.22 to +0.09 | 37% | 58% | 30.3 | | | |
| L1 | -0.068 | -0.22 to +0.08 | 37% | 57% | 30.6 | -0.002 | -0.005 to +0.000 | 2/4 |
| L2 | -0.066 | -0.22 to +0.09 | 37% | 58% | 29.5 | +0.000 | -0.010 to +0.009 | 1/4 |
| L3 | -0.061 | -0.23 to +0.11 | 35% | 58% | 26.7 | +0.005 | -0.062 to +0.074 | 2/4 |
| L4 | -0.077 | -0.24 to +0.09 | 34% | 58% | 29.1 | -0.011 | -0.083 to +0.062 | 1/4 |
| S1 | -0.105 | -0.23 to +0.02 | 58% | 58% | 33.7 | -0.039 | -0.134 to +0.051 | 1/4 |

**D-line 1h** (253 trades)

| Variant | R / trade | 95% interval | Win rate | TP1 hit | Max DD (R) | Δ vs V0 | 95% paired interval | Blocks Δ>0 |
|---|---|---|---|---|---|---|---|---|
| V0 | -0.256 | -0.44 to -0.08 | 22% | 39% | 69.6 | | | |
| L1 | -0.254 | -0.43 to -0.08 | 22% | 47% | 69.4 | +0.002 | -0.010 to +0.014 | 2/4 |
| L2 | -0.251 | -0.43 to -0.07 | 22% | 47% | 68.6 | +0.005 | -0.006 to +0.016 | 3/4 |
| L3 | -0.197 | -0.37 to -0.03 | 29% | 39% | 56.7 | +0.059 | -0.012 to +0.133 | 3/4 |
| L4 | -0.187 | -0.35 to -0.02 | 30% | 46% | 54.0 | +0.069 | -0.003 to +0.143 | 3/4 |
| S1 | -0.176 | -0.35 to -0.01 | 39% | 39% | 47.3 | +0.080 | +0.006 to +0.150 | 3/4 |

### Slippage 0, 3 and 5 bps (R per trade; Δ = L variant minus V0)


| Cell | Slippage | V0 R/trade | L1 R/trade | L2 R/trade | L3 R/trade | L4 R/trade | S1 R/trade | ΔL1 | ΔL2 | ΔL3 | ΔL4 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Nested 1h (214) | 0 bps | -0.098 | -0.098 | -0.098 | -0.096 | -0.097 | -0.076 | -0.001 | -0.000 | +0.002 | +0.000 |
| Nested 1h (214) | 3 bps | -0.117 | -0.118 | -0.117 | -0.116 | -0.117 | -0.093 | -0.001 | -0.000 | +0.002 | +0.000 |
| Nested 1h (214) | 5 bps | -0.130 | -0.131 | -0.131 | -0.129 | -0.131 | -0.105 | -0.001 | -0.000 | +0.002 | -0.000 |
| Nested 30m (335) | 0 bps | -0.054 | -0.058 | -0.049 | -0.022 | -0.025 | -0.091 | -0.004 | +0.005 | +0.032 | +0.029 |
| Nested 30m (335) | 3 bps | -0.080 | -0.084 | -0.076 | -0.048 | -0.052 | -0.114 | -0.004 | +0.005 | +0.032 | +0.028 |
| Nested 30m (335) | 5 bps | -0.098 | -0.102 | -0.093 | -0.066 | -0.069 | -0.129 | -0.004 | +0.005 | +0.032 | +0.028 |
| Nested 15m + 4h trend (279) | 0 bps | -0.036 | -0.038 | -0.036 | -0.031 | -0.046 | -0.079 | -0.002 | +0.000 | +0.005 | -0.010 |
| Nested 15m + 4h trend (279) | 3 bps | -0.066 | -0.068 | -0.066 | -0.061 | -0.077 | -0.105 | -0.002 | +0.000 | +0.005 | -0.011 |
| Nested 15m + 4h trend (279) | 5 bps | -0.086 | -0.088 | -0.086 | -0.081 | -0.097 | -0.127 | -0.002 | -0.000 | +0.005 | -0.011 |
| D-line 1h (253) | 0 bps | -0.234 | -0.232 | -0.229 | -0.175 | -0.165 | -0.155 | +0.002 | +0.005 | +0.058 | +0.069 |
| D-line 1h (253) | 3 bps | -0.256 | -0.254 | -0.251 | -0.197 | -0.187 | -0.176 | +0.002 | +0.005 | +0.059 | +0.069 |
| D-line 1h (253) | 5 bps | -0.271 | -0.269 | -0.266 | -0.212 | -0.201 | -0.189 | +0.002 | +0.005 | +0.059 | +0.070 |

### Per coin at 3 bps (R per trade)


| Cell | Coin | Trades | V0 | L1 | L2 | L3 | L4 | S1 |
|---|---|---|---|---|---|---|---|---|
| Nested 1h | BTC | 61 | -0.054 | -0.056 | -0.078 | -0.064 | -0.088 | -0.049 |
| Nested 1h | ETH | 76 | -0.163 | -0.161 | -0.158 | -0.163 | -0.157 | -0.151 |
| Nested 1h | ZEC | 77 | -0.122 | -0.125 | -0.109 | -0.109 | -0.101 | -0.071 |
| Nested 30m | BTC | 93 | -0.235 | -0.239 | -0.235 | -0.233 | -0.246 | -0.265 |
| Nested 30m | ETH | 118 | -0.092 | -0.092 | -0.081 | -0.052 | -0.060 | -0.075 |
| Nested 30m | ZEC | 124 | +0.047 | +0.039 | +0.049 | +0.093 | +0.102 | -0.037 |
| Nested 15m + 4h trend | ETH | 156 | -0.025 | -0.027 | -0.017 | -0.025 | -0.060 | -0.054 |
| Nested 15m + 4h trend | ZEC | 123 | -0.118 | -0.120 | -0.128 | -0.107 | -0.098 | -0.170 |
| D-line 1h | BTC | 61 | -0.039 | -0.048 | -0.043 | -0.013 | +0.010 | +0.056 |
| D-line 1h | ETH | 93 | -0.299 | -0.304 | -0.299 | -0.187 | -0.171 | -0.172 |
| D-line 1h | ZEC | 99 | -0.350 | -0.335 | -0.334 | -0.321 | -0.323 | -0.322 |

### Per block at 3 bps (trades, V0 R/trade, mean paired Δ)


| Cell | Variant | 2020: n, V0 R, Δ | 2021: n, V0 R, Δ | 2022: n, V0 R, Δ | 2023: n, V0 R, Δ |
|---|---|---|---|---|---|
| Nested 1h | L1 | 53, +0.25, +0.001 | 80, -0.12, -0.005 | 60, -0.48, +0.003 | 21, +0.00, -0.002 |
| Nested 1h | L2 | 53, +0.25, +0.001 | 80, -0.12, +0.010 | 60, -0.48, -0.014 | 21, +0.00, -0.002 |
| Nested 1h | L3 | 53, +0.25, +0.025 | 80, -0.12, -0.003 | 60, -0.48, -0.024 | 21, +0.00, +0.035 |
| Nested 1h | L4 | 53, +0.25, +0.025 | 80, -0.12, +0.004 | 60, -0.48, -0.039 | 21, +0.00, +0.033 |
| Nested 1h | S1 | 53, +0.25, +0.018 | 80, -0.12, -0.051 | 60, -0.48, +0.063 | 21, +0.00, +0.213 |
| Nested 30m | L1 | 83, -0.23, -0.003 | 118, -0.07, -0.005 | 106, +0.01, -0.003 | 28, +0.01, -0.010 |
| Nested 30m | L2 | 83, -0.23, -0.001 | 118, -0.07, +0.019 | 106, +0.01, -0.009 | 28, +0.01, +0.012 |
| Nested 30m | L3 | 83, -0.23, +0.050 | 118, -0.07, +0.008 | 106, +0.01, +0.068 | 28, +0.01, -0.059 |
| Nested 30m | L4 | 83, -0.23, +0.049 | 118, -0.07, +0.004 | 106, +0.01, +0.070 | 28, +0.01, -0.087 |
| Nested 30m | S1 | 83, -0.23, +0.104 | 118, -0.07, -0.010 | 106, +0.01, -0.109 | 28, +0.01, -0.257 |
| Nested 15m + 4h trend | L1 | 88, -0.02, -0.007 | 98, -0.09, +0.001 | 67, +0.03, -0.001 | 26, -0.38, +0.001 |
| Nested 15m + 4h trend | L2 | 88, -0.02, -0.011 | 98, -0.09, +0.013 | 67, +0.03, -0.004 | 26, -0.38, -0.001 |
| Nested 15m + 4h trend | L3 | 88, -0.02, +0.034 | 98, -0.09, -0.107 | 67, +0.03, +0.173 | 26, -0.38, -0.103 |
| Nested 15m + 4h trend | L4 | 88, -0.02, -0.023 | 98, -0.09, -0.102 | 67, +0.03, +0.174 | 26, -0.38, -0.105 |
| Nested 15m + 4h trend | S1 | 88, -0.02, -0.022 | 98, -0.09, -0.055 | 67, +0.03, -0.060 | 26, -0.38, +0.017 |
| D-line 1h | L1 | 71, -0.29, -0.009 | 104, -0.14, +0.011 | 44, -0.22, -0.020 | 34, -0.59, +0.024 |
| D-line 1h | L2 | 71, -0.29, +0.001 | 104, -0.14, +0.008 | 44, -0.22, -0.014 | 34, -0.59, +0.030 |
| D-line 1h | L3 | 71, -0.29, +0.138 | 104, -0.14, +0.014 | 44, -0.22, -0.035 | 34, -0.59, +0.152 |
| D-line 1h | L4 | 71, -0.29, +0.133 | 104, -0.14, +0.051 | 44, -0.22, -0.066 | 34, -0.59, +0.169 |
| D-line 1h | S1 | 71, -0.29, +0.113 | 104, -0.14, +0.082 | 44, -0.22, +0.091 | 34, -0.59, -0.005 |

### Pass rule (Δ ≥ +0.05R, paired interval above 0, Δ>0 in ≥3 of 4 blocks)


| Cell | Variant | Δ R/trade | 95% paired interval | Δ ≥ +0.05 | Interval > 0 | Blocks Δ>0 (of 4) | Verdict |
|---|---|---|---|---|---|---|---|
| Nested 1h (214) | L1 | -0.001 | -0.005 to +0.004 | no | no | 2 | **fail** |
| Nested 1h (214) | L2 | -0.000 | -0.015 to +0.013 | no | no | 2 | **fail** |
| Nested 1h (214) | L3 | +0.002 | -0.037 to +0.039 | no | no | 2 | **fail** |
| Nested 1h (214) | L4 | +0.000 | -0.041 to +0.039 | no | no | 3 | **fail** |
| Nested 30m (335) | L1 | -0.004 | -0.009 to -0.000 | no | no | 0 | **fail** |
| Nested 30m (335) | L2 | +0.005 | -0.006 to +0.017 | no | no | 2 | **fail** |
| Nested 30m (335) | L3 | +0.032 | -0.021 to +0.085 | no | no | 3 | **fail** |
| Nested 30m (335) | L4 | +0.028 | -0.025 to +0.082 | no | no | 3 | **fail** |
| Nested 15m + 4h trend (279) | L1 | -0.002 | -0.005 to +0.000 | no | no | 2 | **fail** |
| Nested 15m + 4h trend (279) | L2 | +0.000 | -0.010 to +0.009 | no | no | 1 | **fail** |
| Nested 15m + 4h trend (279) | L3 | +0.005 | -0.062 to +0.074 | no | no | 2 | **fail** |
| Nested 15m + 4h trend (279) | L4 | -0.011 | -0.083 to +0.062 | no | no | 1 | **fail** |
| D-line 1h (253) | L1 | +0.002 | -0.010 to +0.014 | no | no | 2 | **fail** |
| D-line 1h (253) | L2 | +0.005 | -0.006 to +0.016 | no | no | 3 | **fail** |
| D-line 1h (253) | L3 | +0.059 | -0.012 to +0.133 | yes | no | 3 | **fail** |
| D-line 1h (253) | L4 | +0.069 | -0.003 to +0.143 | yes | no | 3 | **fail** |
| All four cells pooled (1081) | L1 | -0.002 | -0.005 to +0.002 | no | no | 2 | **fail** |
| All four cells pooled (1081) | L2 | +0.003 | -0.003 to +0.008 | no | no | 2 | **fail** |
| All four cells pooled (1081) | L3 | +0.025 | -0.005 to +0.056 | no | no | 3 | **fail** |
| All four cells pooled (1081) | L4 | +0.022 | -0.008 to +0.054 | no | no | 3 | **fail** |

Passing: none

### Diagnostics


**MFE (R) before the V0 trade ends, distribution; and the share reaching each level first**

| Cell | Group | n | p10 | p25 | median | p75 | p90 | mean | ≥0.25R | ≥0.5R | ≥0.75R | ≥1R |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Nested 1h | all | 214 | 0.10 | 0.25 | 0.86 | 2.13 | 3.76 | 1.49 | 75% | 63% | 56% | 48% |
| Nested 1h | losers (V0 net R < 0) | 134 | 0.05 | 0.14 | 0.37 | 0.81 | 1.20 | 0.52 | 60% | 41% | 29% | 17% |
| Nested 1h | winners | 80 | 1.52 | 1.93 | 2.61 | 3.81 | 4.90 | 3.10 | 100% | 100% | 100% | 100% |
| Nested 30m | all | 335 | 0.12 | 0.30 | 0.90 | 2.35 | 3.73 | 1.58 | 77% | 64% | 55% | 49% |
| Nested 30m | losers (V0 net R < 0) | 211 | 0.08 | 0.18 | 0.42 | 0.82 | 1.29 | 0.55 | 64% | 44% | 28% | 19% |
| Nested 30m | winners | 124 | 1.90 | 2.25 | 2.83 | 3.84 | 5.57 | 3.33 | 100% | 100% | 100% | 100% |
| Nested 15m + 4h trend | all | 279 | 0.08 | 0.36 | 1.10 | 2.18 | 3.78 | 1.61 | 80% | 67% | 58% | 52% |
| Nested 15m + 4h trend | losers (V0 net R < 0) | 175 | 0.03 | 0.17 | 0.48 | 0.96 | 1.38 | 0.62 | 69% | 48% | 33% | 24% |
| Nested 15m + 4h trend | winners | 104 | 1.75 | 1.97 | 2.48 | 3.88 | 5.57 | 3.27 | 100% | 100% | 100% | 100% |
| D-line 1h | all | 253 | 0.11 | 0.33 | 1.05 | 2.57 | 4.62 | 1.75 | 79% | 68% | 59% | 53% |
| D-line 1h | losers (V0 net R < 0) | 198 | 0.08 | 0.22 | 0.73 | 1.45 | 2.39 | 1.00 | 73% | 59% | 48% | 40% |
| D-line 1h | winners | 55 | 2.56 | 3.25 | 4.08 | 5.42 | 6.34 | 4.45 | 100% | 100% | 100% | 100% |

**Nearest opposing swing level, in R from entry (all trades; nearest level at any distance)**

| Cell | Chart | n | none found | p25 | median | p75 | in 0.4R-1.5R | below 0.4R | above 1.5R |
|---|---|---|---|---|---|---|---|---|---|
| Nested 1h | trigger chart | 214 | 35% | 0.08 | 0.24 | 0.57 | 20% | 40% | 5% |
| Nested 1h | 1h | 214 | 35% | 0.08 | 0.24 | 0.57 | 20% | 40% | 5% |
| Nested 1h | 4h | 214 | 22% | 0.22 | 0.48 | 1.59 | 23% | 33% | 21% |
| Nested 30m | trigger chart | 335 | 39% | 0.08 | 0.21 | 0.54 | 16% | 41% | 4% |
| Nested 30m | 1h | 335 | 31% | 0.11 | 0.31 | 1.15 | 18% | 39% | 12% |
| Nested 30m | 4h | 335 | 17% | 0.22 | 0.71 | 2.37 | 23% | 29% | 31% |
| Nested 15m + 4h trend | trigger chart | 279 | 50% | 0.11 | 0.23 | 0.53 | 11% | 34% | 5% |
| Nested 15m + 4h trend | 1h | 279 | 41% | 0.19 | 0.37 | 1.17 | 15% | 31% | 13% |
| Nested 15m + 4h trend | 4h | 279 | 23% | 0.27 | 0.64 | 1.70 | 28% | 28% | 22% |
| D-line 1h | trigger chart | 253 | 0% | 0.09 | 0.24 | 0.52 | 33% | 64% | 3% |
| D-line 1h | 1h | 253 | 0% | 0.09 | 0.24 | 0.52 | 33% | 64% | 3% |
| D-line 1h | 4h | 253 | 0% | 0.23 | 0.66 | 1.61 | 35% | 37% | 28% |

**Does price reach the nearest in-band level before the original stop? (trigger chart; and 1h+4h pooled) versus a 0.75R target on the same trades**

| Cell | Rule | trades with an in-band level | reached before stop | reached 0.75R before stop (same trades) | mean level distance (R) |
|---|---|---|---|---|---|
| Nested 1h | L1: trigger chart | 43 (20%) | 49% | 47% | 0.71 |
| Nested 1h | L2: 1h/4h | 51 (24%) | 49% | 47% | 0.73 |
| Nested 30m | L1: trigger chart | 53 (16%) | 45% | 53% | 0.82 |
| Nested 30m | L2: 1h/4h | 80 (24%) | 55% | 60% | 0.83 |
| Nested 15m + 4h trend | L1: trigger chart | 31 (11%) | 58% | 65% | 0.74 |
| Nested 15m + 4h trend | L2: 1h/4h | 71 (25%) | 54% | 51% | 0.76 |
| D-line 1h | L1: trigger chart | 83 (33%) | 67% | 64% | 0.73 |
| D-line 1h | L2: 1h/4h | 69 (27%) | 70% | 62% | 0.71 |

**What each variant changes (3 bps)**

| Cell | Variant | trades with TP1 moved | trades with TP2 moved | mean TP1 (R) | mean TP2 (R) | fell back to V0 (live check) |
|---|---|---|---|---|---|---|
| Nested 1h | V0 | 0% | 0% | 0.75 | 1.68 | 0 |
| Nested 1h | L1 | 15% | 0% | 0.75 | 1.68 | 10 |
| Nested 1h | L2 | 18% | 2% | 0.76 | 1.69 | 12 |
| Nested 1h | L3 | 0% | 35% | 0.75 | 2.09 | 0 |
| Nested 1h | L4 | 20% | 36% | 0.76 | 2.10 | 9 |
| Nested 30m | V0 | 0% | 0% | 0.75 | 1.73 | 0 |
| Nested 30m | L1 | 12% | 1% | 0.77 | 1.74 | 12 |
| Nested 30m | L2 | 19% | 3% | 0.78 | 1.75 | 15 |
| Nested 30m | L3 | 0% | 49% | 0.75 | 2.39 | 46 |
| Nested 30m | L4 | 18% | 50% | 0.78 | 2.42 | 49 |
| Nested 15m + 4h trend | V0 | 0% | 0% | 0.75 | 1.85 | 0 |
| Nested 15m + 4h trend | L1 | 8% | 1% | 0.76 | 1.86 | 8 |
| Nested 15m + 4h trend | L2 | 21% | 4% | 0.76 | 1.87 | 13 |
| Nested 15m + 4h trend | L3 | 0% | 41% | 0.75 | 2.36 | 52 |
| Nested 15m + 4h trend | L4 | 18% | 43% | 0.77 | 2.42 | 53 |
| D-line 1h | V0 | 0% | 0% | 1.61 | 3.23 | 0 |
| D-line 1h | L1 | 33% | 0% | 1.29 | 3.23 | 0 |
| D-line 1h | L2 | 27% | 0% | 1.34 | 3.23 | 0 |
| D-line 1h | L3 | 0% | 79% | 1.61 | 2.55 | 4 |
| D-line 1h | L4 | 25% | 79% | 1.36 | 2.45 | 9 |

### Seen data, 2023-11 to 2026-11 (BTC, ETH, ZEC, TAO, HYPE): describe only

### Per-variant tables at 3 bps


**Nested 1h** (278 trades)

| Variant | R / trade | 95% interval | Win rate | TP1 hit | Max DD (R) | Δ vs V0 | 95% paired interval | Blocks Δ>0 |
|---|---|---|---|---|---|---|---|---|
| V0 | +0.129 | -0.02 to +0.28 | 45% | 62% | 15.1 | | | |
| L1 | +0.131 | -0.02 to +0.28 | 45% | 63% | 14.8 | +0.001 | -0.002 to +0.005 | 3/3 |
| L2 | +0.129 | -0.03 to +0.28 | 45% | 63% | 14.5 | -0.001 | -0.016 to +0.011 | 2/3 |
| L3 | +0.103 | -0.06 to +0.27 | 41% | 62% | 19.9 | -0.027 | -0.069 to +0.013 | 1/3 |
| L4 | +0.108 | -0.06 to +0.27 | 41% | 63% | 19.1 | -0.022 | -0.066 to +0.020 | 2/3 |
| S1 | +0.040 | -0.08 to +0.17 | 62% | 62% | 17.2 | -0.089 | -0.177 to -0.003 | 0/3 |

**Nested 30m** (498 trades)

| Variant | R / trade | 95% interval | Win rate | TP1 hit | Max DD (R) | Δ vs V0 | 95% paired interval | Blocks Δ>0 |
|---|---|---|---|---|---|---|---|---|
| V0 | -0.040 | -0.15 to +0.07 | 39% | 57% | 32.6 | | | |
| L1 | -0.039 | -0.15 to +0.07 | 39% | 57% | 32.6 | +0.000 | -0.002 to +0.002 | 1/3 |
| L2 | -0.041 | -0.15 to +0.07 | 39% | 57% | 33.3 | -0.002 | -0.007 to +0.003 | 1/3 |
| L3 | -0.037 | -0.17 to +0.09 | 34% | 57% | 33.0 | +0.002 | -0.050 to +0.057 | 2/3 |
| L4 | -0.040 | -0.17 to +0.09 | 34% | 57% | 34.1 | -0.000 | -0.053 to +0.055 | 2/3 |
| S1 | -0.074 | -0.17 to +0.02 | 57% | 57% | 41.0 | -0.034 | -0.101 to +0.030 | 0/3 |

**Nested 15m + 4h trend** (356 trades)

| Variant | R / trade | 95% interval | Win rate | TP1 hit | Max DD (R) | Δ vs V0 | 95% paired interval | Blocks Δ>0 |
|---|---|---|---|---|---|---|---|---|
| V0 | +0.004 | -0.13 to +0.14 | 40% | 60% | 26.2 | | | |
| L1 | +0.009 | -0.13 to +0.15 | 40% | 61% | 26.2 | +0.004 | -0.001 to +0.011 | 3/3 |
| L2 | +0.012 | -0.13 to +0.15 | 40% | 60% | 26.1 | +0.007 | -0.000 to +0.017 | 2/3 |
| L3 | +0.005 | -0.16 to +0.16 | 36% | 60% | 24.0 | +0.000 | -0.083 to +0.088 | 2/3 |
| L4 | +0.001 | -0.16 to +0.16 | 36% | 60% | 24.5 | -0.003 | -0.086 to +0.084 | 2/3 |
| S1 | -0.023 | -0.13 to +0.09 | 60% | 60% | 28.1 | -0.027 | -0.105 to +0.048 | 1/3 |

**D-line 1h** (331 trades)

| Variant | R / trade | 95% interval | Win rate | TP1 hit | Max DD (R) | Δ vs V0 | 95% paired interval | Blocks Δ>0 |
|---|---|---|---|---|---|---|---|---|
| V0 | +0.092 | -0.11 to +0.29 | 29% | 43% | 21.1 | | | |
| L1 | +0.093 | -0.10 to +0.29 | 29% | 51% | 20.5 | +0.001 | -0.008 to +0.011 | 1/3 |
| L2 | +0.093 | -0.10 to +0.29 | 29% | 50% | 21.0 | +0.001 | -0.007 to +0.010 | 2/3 |
| L3 | +0.061 | -0.12 to +0.25 | 33% | 43% | 19.9 | -0.031 | -0.079 to +0.019 | 1/3 |
| L4 | +0.066 | -0.11 to +0.25 | 34% | 50% | 15.8 | -0.026 | -0.080 to +0.029 | 1/3 |
| S1 | +0.008 | -0.16 to +0.18 | 43% | 43% | 28.5 | -0.084 | -0.183 to +0.006 | 0/3 |

### Slippage 0, 3 and 5 bps (R per trade; Δ = L variant minus V0)


| Cell | Slippage | V0 R/trade | L1 R/trade | L2 R/trade | L3 R/trade | L4 R/trade | S1 R/trade | ΔL1 | ΔL2 | ΔL3 | ΔL4 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Nested 1h (278) | 0 bps | +0.150 | +0.151 | +0.149 | +0.124 | +0.129 | +0.058 | +0.001 | -0.001 | -0.026 | -0.021 |
| Nested 1h (278) | 3 bps | +0.129 | +0.131 | +0.129 | +0.103 | +0.108 | +0.040 | +0.001 | -0.001 | -0.027 | -0.022 |
| Nested 1h (278) | 5 bps | +0.116 | +0.117 | +0.115 | +0.089 | +0.094 | +0.024 | +0.001 | -0.001 | -0.027 | -0.022 |
| Nested 30m (498) | 0 bps | -0.013 | -0.013 | -0.014 | -0.010 | -0.012 | -0.036 | +0.000 | -0.002 | +0.003 | +0.001 |
| Nested 30m (498) | 3 bps | -0.040 | -0.039 | -0.041 | -0.037 | -0.040 | -0.074 | +0.000 | -0.002 | +0.002 | -0.000 |
| Nested 30m (498) | 5 bps | -0.057 | -0.057 | -0.059 | -0.055 | -0.058 | -0.090 | +0.000 | -0.002 | +0.002 | -0.000 |
| Nested 15m + 4h trend (356) | 0 bps | +0.036 | +0.040 | +0.043 | +0.036 | +0.033 | +0.019 | +0.004 | +0.007 | +0.001 | -0.003 |
| Nested 15m + 4h trend (356) | 3 bps | +0.004 | +0.009 | +0.012 | +0.005 | +0.001 | -0.023 | +0.004 | +0.007 | +0.000 | -0.003 |
| Nested 15m + 4h trend (356) | 5 bps | -0.016 | -0.012 | -0.009 | -0.017 | -0.020 | -0.041 | +0.004 | +0.007 | -0.000 | -0.004 |
| D-line 1h (331) | 0 bps | +0.114 | +0.115 | +0.115 | +0.083 | +0.088 | +0.028 | +0.001 | +0.001 | -0.031 | -0.026 |
| D-line 1h (331) | 3 bps | +0.092 | +0.093 | +0.093 | +0.061 | +0.066 | +0.008 | +0.001 | +0.001 | -0.031 | -0.026 |
| D-line 1h (331) | 5 bps | +0.077 | +0.078 | +0.079 | +0.046 | +0.052 | -0.006 | +0.001 | +0.002 | -0.031 | -0.025 |

### Per coin at 3 bps (R per trade)


| Cell | Coin | Trades | V0 | L1 | L2 | L3 | L4 | S1 |
|---|---|---|---|---|---|---|---|---|
| Nested 1h | BTC | 43 | +0.048 | +0.051 | +0.051 | +0.082 | +0.085 | +0.081 |
| Nested 1h | ETH | 53 | -0.027 | -0.020 | -0.021 | +0.008 | +0.015 | -0.070 |
| Nested 1h | HYPE | 37 | +0.158 | +0.159 | +0.168 | +0.115 | +0.132 | +0.045 |
| Nested 1h | TAO | 73 | +0.295 | +0.294 | +0.270 | +0.241 | +0.227 | +0.050 |
| Nested 1h | ZEC | 72 | +0.111 | +0.108 | +0.122 | +0.039 | +0.057 | +0.084 |
| Nested 30m | BTC | 69 | -0.019 | -0.019 | -0.036 | -0.016 | -0.033 | +0.000 |
| Nested 30m | ETH | 80 | +0.001 | -0.003 | +0.000 | +0.030 | +0.007 | -0.050 |
| Nested 30m | HYPE | 79 | -0.155 | -0.146 | -0.150 | -0.130 | -0.126 | -0.088 |
| Nested 30m | TAO | 137 | -0.003 | -0.003 | -0.003 | +0.028 | +0.029 | -0.082 |
| Nested 30m | ZEC | 133 | -0.044 | -0.046 | -0.043 | -0.101 | -0.091 | -0.111 |
| Nested 15m + 4h trend | ETH | 89 | -0.205 | -0.203 | -0.207 | -0.226 | -0.242 | -0.115 |
| Nested 15m + 4h trend | TAO | 142 | +0.016 | +0.026 | +0.024 | +0.048 | +0.059 | -0.072 |
| Nested 15m + 4h trend | ZEC | 125 | +0.140 | +0.139 | +0.154 | +0.120 | +0.108 | +0.100 |
| D-line 1h | BTC | 25 | +0.007 | +0.002 | +0.002 | -0.003 | -0.008 | -0.029 |
| D-line 1h | ETH | 53 | +0.489 | +0.477 | +0.481 | +0.311 | +0.296 | +0.376 |
| D-line 1h | HYPE | 52 | -0.380 | -0.377 | -0.378 | -0.307 | -0.274 | -0.226 |
| D-line 1h | TAO | 93 | +0.122 | +0.127 | +0.131 | +0.076 | +0.093 | -0.018 |
| D-line 1h | ZEC | 108 | +0.118 | +0.122 | +0.118 | +0.117 | +0.111 | -0.030 |

### Per block at 3 bps (trades, V0 R/trade, mean paired Δ)


| Cell | Variant | Nov23-Oct24: n, V0 R, Δ | Nov24-Oct25: n, V0 R, Δ | Nov25-Nov26: n, V0 R, Δ |
|---|---|---|---|---|
| Nested 1h | L1 | 69, +0.10, +0.000 | 82, +0.00, +0.001 | 127, +0.23, +0.002 |
| Nested 1h | L2 | 69, +0.10, -0.027 | 82, +0.00, +0.017 | 127, +0.23, +0.002 |
| Nested 1h | L3 | 69, +0.10, +0.025 | 82, +0.00, -0.019 | 127, +0.23, -0.059 |
| Nested 1h | L4 | 69, +0.10, +0.006 | 82, +0.00, +0.008 | 127, +0.23, -0.056 |
| Nested 1h | S1 | 69, +0.10, -0.130 | 82, +0.00, -0.046 | 127, +0.23, -0.095 |
| Nested 30m | L1 | 116, -0.14, -0.001 | 175, +0.01, -0.000 | 207, -0.03, +0.002 |
| Nested 30m | L2 | 116, -0.14, -0.003 | 175, +0.01, +0.001 | 207, -0.03, -0.004 |
| Nested 30m | L3 | 116, -0.14, -0.113 | 175, +0.01, +0.058 | 207, -0.03, +0.020 |
| Nested 30m | L4 | 116, -0.14, -0.131 | 175, +0.01, +0.068 | 207, -0.03, +0.016 |
| Nested 30m | S1 | 116, -0.14, -0.003 | 175, +0.01, -0.010 | 207, -0.03, -0.072 |
| Nested 15m + 4h trend | L1 | 107, -0.13, +0.000 | 128, +0.17, +0.004 | 121, -0.06, +0.008 |
| Nested 15m + 4h trend | L2 | 107, -0.13, +0.001 | 128, +0.17, +0.022 | 121, -0.06, -0.003 |
| Nested 15m + 4h trend | L3 | 107, -0.13, +0.098 | 128, +0.17, -0.086 | 121, -0.06, +0.005 |
| Nested 15m + 4h trend | L4 | 107, -0.13, +0.098 | 128, +0.17, -0.097 | 121, -0.06, +0.006 |
| Nested 15m + 4h trend | S1 | 107, -0.13, -0.065 | 128, +0.17, -0.024 | 121, -0.06, +0.003 |
| D-line 1h | L1 | 74, +0.26, -0.016 | 116, +0.17, -0.001 | 141, -0.06, +0.013 |
| D-line 1h | L2 | 74, +0.26, -0.012 | 116, +0.17, +0.002 | 141, -0.06, +0.008 |
| D-line 1h | L3 | 74, +0.26, -0.098 | 116, +0.17, -0.061 | 141, -0.06, +0.029 |
| D-line 1h | L4 | 74, +0.26, -0.122 | 116, +0.17, -0.044 | 141, -0.06, +0.040 |
| D-line 1h | S1 | 74, +0.26, -0.040 | 116, +0.17, -0.127 | 141, -0.06, -0.072 |

### Pass rule (Δ ≥ +0.05R, paired interval above 0, Δ>0 in ≥3 of 4 blocks)


| Cell | Variant | Δ R/trade | 95% paired interval | Δ ≥ +0.05 | Interval > 0 | Blocks Δ>0 (of 4) | Verdict |
|---|---|---|---|---|---|---|---|
| Nested 1h (278) | L1 | +0.001 | -0.002 to +0.005 | no | no | 3 | **fail** |
| Nested 1h (278) | L2 | -0.001 | -0.016 to +0.011 | no | no | 2 | **fail** |
| Nested 1h (278) | L3 | -0.027 | -0.069 to +0.013 | no | no | 1 | **fail** |
| Nested 1h (278) | L4 | -0.022 | -0.066 to +0.020 | no | no | 2 | **fail** |
| Nested 30m (498) | L1 | +0.000 | -0.002 to +0.002 | no | no | 1 | **fail** |
| Nested 30m (498) | L2 | -0.002 | -0.007 to +0.003 | no | no | 1 | **fail** |
| Nested 30m (498) | L3 | +0.002 | -0.050 to +0.057 | no | no | 2 | **fail** |
| Nested 30m (498) | L4 | -0.000 | -0.053 to +0.055 | no | no | 2 | **fail** |
| Nested 15m + 4h trend (356) | L1 | +0.004 | -0.001 to +0.011 | no | no | 3 | **fail** |
| Nested 15m + 4h trend (356) | L2 | +0.007 | -0.000 to +0.017 | no | no | 2 | **fail** |
| Nested 15m + 4h trend (356) | L3 | +0.000 | -0.083 to +0.088 | no | no | 2 | **fail** |
| Nested 15m + 4h trend (356) | L4 | -0.003 | -0.086 to +0.084 | no | no | 2 | **fail** |
| D-line 1h (331) | L1 | +0.001 | -0.008 to +0.011 | no | no | 1 | **fail** |
| D-line 1h (331) | L2 | +0.001 | -0.007 to +0.010 | no | no | 2 | **fail** |
| D-line 1h (331) | L3 | -0.031 | -0.079 to +0.019 | no | no | 1 | **fail** |
| D-line 1h (331) | L4 | -0.026 | -0.080 to +0.029 | no | no | 1 | **fail** |
| All four cells pooled (1463) | L1 | +0.002 | -0.001 to +0.005 | no | no | 2 | **fail** |
| All four cells pooled (1463) | L2 | +0.001 | -0.003 to +0.005 | no | no | 2 | **fail** |
| All four cells pooled (1463) | L3 | -0.011 | -0.042 to +0.020 | no | no | 1 | **fail** |
| All four cells pooled (1463) | L4 | -0.011 | -0.042 to +0.022 | no | no | 1 | **fail** |

Passing: none  (describe only: not used to accept or reject)

### Diagnostics


**MFE (R) before the V0 trade ends, distribution; and the share reaching each level first**

| Cell | Group | n | p10 | p25 | median | p75 | p90 | mean | ≥0.25R | ≥0.5R | ≥0.75R | ≥1R |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Nested 1h | all | 278 | 0.13 | 0.45 | 1.38 | 2.59 | 3.88 | 1.81 | 84% | 71% | 62% | 57% |
| Nested 1h | losers (V0 net R < 0) | 152 | 0.08 | 0.22 | 0.49 | 0.90 | 1.31 | 0.63 | 71% | 47% | 31% | 22% |
| Nested 1h | winners | 126 | 1.77 | 2.16 | 2.72 | 3.74 | 5.14 | 3.24 | 100% | 100% | 100% | 99% |
| Nested 30m | all | 498 | 0.10 | 0.29 | 1.00 | 2.43 | 3.82 | 1.64 | 78% | 64% | 57% | 50% |
| Nested 30m | losers (V0 net R < 0) | 302 | 0.04 | 0.16 | 0.36 | 0.81 | 1.22 | 0.54 | 63% | 41% | 29% | 18% |
| Nested 30m | winners | 196 | 1.77 | 2.10 | 2.78 | 3.84 | 5.25 | 3.33 | 100% | 100% | 100% | 99% |
| Nested 15m + 4h trend | all | 356 | 0.11 | 0.33 | 1.07 | 2.42 | 3.63 | 1.72 | 80% | 69% | 60% | 52% |
| Nested 15m + 4h trend | losers (V0 net R < 0) | 215 | 0.05 | 0.17 | 0.44 | 0.94 | 1.31 | 0.60 | 67% | 48% | 34% | 20% |
| Nested 15m + 4h trend | winners | 141 | 1.80 | 2.22 | 2.79 | 3.64 | 5.28 | 3.41 | 100% | 100% | 100% | 100% |
| D-line 1h | all | 331 | 0.16 | 0.41 | 1.20 | 3.07 | 5.32 | 2.30 | 86% | 71% | 62% | 55% |
| D-line 1h | losers (V0 net R < 0) | 235 | 0.09 | 0.31 | 0.67 | 1.36 | 2.15 | 0.93 | 80% | 59% | 46% | 37% |
| D-line 1h | winners | 96 | 2.80 | 3.31 | 4.31 | 6.13 | 9.51 | 5.65 | 100% | 100% | 100% | 100% |

**Nearest opposing swing level, in R from entry (all trades; nearest level at any distance)**

| Cell | Chart | n | none found | p25 | median | p75 | in 0.4R-1.5R | below 0.4R | above 1.5R |
|---|---|---|---|---|---|---|---|---|---|
| Nested 1h | trigger chart | 278 | 37% | 0.09 | 0.26 | 0.67 | 18% | 39% | 6% |
| Nested 1h | 1h | 278 | 37% | 0.09 | 0.26 | 0.67 | 18% | 39% | 6% |
| Nested 1h | 4h | 278 | 22% | 0.15 | 0.42 | 1.62 | 19% | 38% | 21% |
| Nested 30m | trigger chart | 498 | 44% | 0.10 | 0.24 | 0.58 | 14% | 37% | 5% |
| Nested 30m | 1h | 498 | 36% | 0.15 | 0.34 | 0.82 | 20% | 35% | 9% |
| Nested 30m | 4h | 498 | 19% | 0.25 | 0.65 | 2.22 | 21% | 31% | 29% |
| Nested 15m + 4h trend | trigger chart | 356 | 57% | 0.10 | 0.23 | 0.59 | 12% | 29% | 3% |
| Nested 15m + 4h trend | 1h | 356 | 37% | 0.15 | 0.36 | 1.24 | 16% | 33% | 13% |
| Nested 15m + 4h trend | 4h | 356 | 18% | 0.19 | 0.53 | 1.91 | 22% | 35% | 25% |
| D-line 1h | trigger chart | 331 | 0% | 0.12 | 0.30 | 0.56 | 37% | 59% | 4% |
| D-line 1h | 1h | 331 | 0% | 0.12 | 0.30 | 0.56 | 37% | 59% | 4% |
| D-line 1h | 4h | 331 | 1% | 0.29 | 0.86 | 2.21 | 34% | 32% | 33% |

**Does price reach the nearest in-band level before the original stop? (trigger chart; and 1h+4h pooled) versus a 0.75R target on the same trades**

| Cell | Rule | trades with an in-band level | reached before stop | reached 0.75R before stop (same trades) | mean level distance (R) |
|---|---|---|---|---|---|
| Nested 1h | L1: trigger chart | 50 (18%) | 72% | 68% | 0.81 |
| Nested 1h | L2: 1h/4h | 59 (21%) | 71% | 68% | 0.82 |
| Nested 30m | L1: trigger chart | 69 (14%) | 46% | 48% | 0.76 |
| Nested 30m | L2: 1h/4h | 117 (23%) | 53% | 52% | 0.72 |
| Nested 15m + 4h trend | L1: trigger chart | 41 (12%) | 61% | 59% | 0.80 |
| Nested 15m + 4h trend | L2: 1h/4h | 78 (22%) | 53% | 51% | 0.74 |
| D-line 1h | L1: trigger chart | 123 (37%) | 66% | 63% | 0.73 |
| D-line 1h | L2: 1h/4h | 106 (32%) | 63% | 59% | 0.70 |

**What each variant changes (3 bps)**

| Cell | Variant | trades with TP1 moved | trades with TP2 moved | mean TP1 (R) | mean TP2 (R) | fell back to V0 (live check) |
|---|---|---|---|---|---|---|
| Nested 1h | V0 | 0% | 0% | 0.75 | 1.78 | 0 |
| Nested 1h | L1 | 17% | 0% | 0.77 | 1.78 | 4 |
| Nested 1h | L2 | 19% | 3% | 0.77 | 1.78 | 6 |
| Nested 1h | L3 | 0% | 35% | 0.75 | 2.16 | 0 |
| Nested 1h | L4 | 20% | 36% | 0.77 | 2.17 | 4 |
| Nested 30m | V0 | 0% | 0% | 0.75 | 1.78 | 0 |
| Nested 30m | L1 | 11% | 1% | 0.76 | 1.78 | 12 |
| Nested 30m | L2 | 18% | 2% | 0.76 | 1.79 | 26 |
| Nested 30m | L3 | 0% | 49% | 0.75 | 2.46 | 65 |
| Nested 30m | L4 | 17% | 49% | 0.76 | 2.46 | 74 |
| Nested 15m + 4h trend | V0 | 0% | 0% | 0.75 | 1.83 | 0 |
| Nested 15m + 4h trend | L1 | 10% | 1% | 0.76 | 1.83 | 4 |
| Nested 15m + 4h trend | L2 | 18% | 4% | 0.76 | 1.85 | 15 |
| Nested 15m + 4h trend | L3 | 0% | 49% | 0.75 | 2.65 | 66 |
| Nested 15m + 4h trend | L4 | 16% | 51% | 0.76 | 2.66 | 63 |
| D-line 1h | V0 | 0% | 0% | 1.62 | 3.24 | 0 |
| D-line 1h | L1 | 37% | 0% | 1.25 | 3.24 | 0 |
| D-line 1h | L2 | 32% | 0% | 1.28 | 3.24 | 0 |
| D-line 1h | L3 | 0% | 74% | 1.62 | 2.65 | 6 |
| D-line 1h | L4 | 30% | 74% | 1.30 | 2.50 | 13 |


# 2.5 Pass or fail

Fresh data, 3 bps, rule of section 1.6: **every L1, L2, L3 and L4 variant fails in every cell and pooled.** The two closest are D-line L3 (+0.059R, interval -0.012 to +0.133) and L4 (+0.069R, interval -0.003 to +0.143): both clear +0.05R and 3 of 4 blocks but not the interval condition, and they reverse on the seen data (-0.031R and -0.026R, 1 of 3 blocks), so they are not a near miss worth acting on. Nested 30m L3 (+0.032R) and L4 (+0.028R) also have 3 of 4 blocks, but neither the size nor the interval is there, and the seen period shows +0.002R and -0.000R. Sixteen cell tests were run, so one or two accidental passes would not have been surprising; none occurred.

# 2.6 Recommendation in plain words

- **TP1: keep it at a fixed 0.75R.** Putting TP1 at the nearest real swing level changes nothing measurable: a level sits in the usable 0.4R to 1.5R band in only about 1 trade in 5 (1 in 3 for D-line) and where it does it is reached no more often than 0.75R. Δ is within ±0.005R in every cell.
- **TP2: keep the current rule (the nearer of the measured move and the higher-chart swing).** Using the 4h swing instead helped on paper in 30m Nested and D-line on 2020-2023 (+0.03R, +0.06R) but not with any confidence, and it hurt or did nothing on 2023-2026. It also makes many 15m and 30m ladders fail the reward:risk check.
- **Stop: keep the original stop (S0) for Nested.** S1 is negative in 5 of 6 Nested comparisons across the two periods (Nested 1h on the fresh data is the one positive, +0.024R, interval -0.07 to +0.11) and in all three on the seen data. D-line is the same split as on 2 Dec (S1 +0.08R fresh, -0.084R seen); the result follows whether the entries have an edge, not the stop rule.
- **The ETH 1 Dec case (+0.38R, then reversal) is the normal case, not a placement error.** About 70% of Nested losers never reach 0.75R, and the median loser peaks at 0.4R to 0.5R. Moving a target to a nearby level cannot catch a trade that never gets there. What this check does show is that the ladder is not the weak part: V0 is negative on 2020-2023 in every cell (-0.07R to -0.26R) for the entry reasons already found on 2 Dec.

# 2.7 Caveats

- **A fixed definition of "level" was tested once.** Pivot width 2, lookback 120 bars, band 0.4R to 1.5R, nearest level only. Wider pivots, a band that skips a too-near level to a farther one, or levels that count only after a retest could behave differently. They were not searched, on purpose, to avoid fitting.
- **Nearest level inside 0.4R is common (30% to 40%).** In those trades the rule falls back to 0.75R; that is the pre-registered behaviour, not a bug, but it is why L1 and L2 are almost inert.
- **Targets fill on touch with no slippage and no queue**, which flatters every target variant equally. Binance candles stand in for BloFin prices; the 3 bps slippage is an assumption.
- **Intervals are too narrow.** Trades on different coins overlap in time; the paired bootstrap treats them as independent. Nested 1h has 214 fresh trades, so a true +0.05R is hard to detect.
- **L3 and L4 on 15m and 30m use the 4h chart, which is farther than the chart V0 uses** (1h and 2h). That is the literal brief; a 2h or 1h version of L3 was not tested.
- **D-line V0 differs from 2 Dec** (253 against 269 trades, -0.256R against -0.211R); not reconciled. The conclusions do not depend on it (every D-line L variant fails on both).
- **Fallback to V0 when a variant's ladder fails the live check** affects 0 to 74 trades per cell (listed in the tables); those trades then show Δ = 0.
- **Not verified:** Render's real live values (assumed to be the scenario `B|0.75|0|5|first`), live demo evidence, TAO and HYPE on the fresh period (no data).
- No production code, setting or env was changed. This is a recommendation for Sofien.
