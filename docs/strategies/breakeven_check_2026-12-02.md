---
title: "AlphaTrade: protecting a trade after TP1, a fresh-data check"
subtitle: "Break-even variants for the stepped-exit strategies, tested on 2020-2023 data no earlier choice has seen"
date: "2 December 2026"
---

# 0. Status of this document

**Part 1 (this commit) is the plan. It was written and committed before any variant was run.** Part 2 (results and recommendation) is appended in a later commit. Nothing below the line "Part 2" exists yet.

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

*Not yet run. This section is added after the runs, in a later commit.*
