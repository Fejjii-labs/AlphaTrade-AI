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

(Appended after the plan above was committed; the plan is not edited afterwards.)
