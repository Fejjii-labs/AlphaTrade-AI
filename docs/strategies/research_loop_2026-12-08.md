# Nightly research loop, 8 Dec 2026: the owner's exit study and entry ideas

Research only. No production code, setting or env value changed; nothing changes on the bot. No
BloFin, Render or Telegram call. Network: `git` and the public candle archive
(`data.binance.vision`) only. Lab runs were offline.

## Short answer

**None of the nine new candidates passed dev, so the holdout was not run. It stays locked and
unread.** Item b) was already tested on dev v2 (on 5 Dec) and failed. Item d) is a description,
not a test.

Three findings matter for decisions:

1. **The resting limit entry for Nested (item h) is the cleanest result.** It gains +0.022R per
   trade. The interval is above zero, and it is better in both years, on every coin and on every
   Nested timeframe. It is still under half the +0.05R bar. Almost every Nested signal fills
   (642 of 647). The gain is the fee and slippage saving, about +17R over two years.
2. **The leg splits that look good are mostly a side effect.** A bigger TP1 or a bigger runner
   lowers the "planned reward" that the live 1:1 check computes (the runner counts as zero). That
   check then refuses up to 280 trades, and the refused trades were losers on balance. The splits
   themselves gain little or lose. For example, a 33% TP1 costs about 17R on the trades it still
   takes.
3. **Two of the screen diagnoses do not carry over to the live trade set.** On dev v2, far stops
   (over 3%) are about break-even, not heavy losers. The 4h-trend filter costs D-line 19R.

## What was run

The pre-registration was committed and pushed before any run:
`research/lab/PREREG_exit_study_2026-12-08.md`, commit `c708bef` on
`claude/research-loop-2026-12-08`.

- **Data.** Dev v2 `ceb1939b66e6` (791 trades) was rebuilt from the public archive, and the build
  printed the registered fingerprint. The companion files were rebuilt too (entry detail
  `0482c9fc6b34`, refused `6f09cac1c2ff`). Config `70c8b0e23495` is unchanged.
- **Owner ideas from the app.** None tonight (the export held 0), so nothing went into
  `idea_links.json` or `idea_outcomes.json`.
- **Harness.** Extended for this study in its own commit (`343323e`), as the owner allowed. It adds
  four new candidate options: TP3 cap, maximum stop distance, a 4h-trend filter limited to some
  families and timeframes, and the Nested limit entry. Unit tests are in
  `research/lab/tests/test_exit_study_2026_12_08.py`.
  - Every earlier candidate keeps its hash (all 56 rows from before tonight).
  - Every stored dev v2 result was reproduced exactly before the runs.
  - Lab and web-export tests: all pass.
  - Correction to the pre-registration: it says "57 leaderboard rows"; there were 56.
- **Slots.** N = 11. Ten slots were used: item b) counts as one, and there are nine new
  candidates. Slot 11 was left unused.
- **Pass rule (fixed).** At 3 bps: at least +0.05R per trade over all 791 slots, and better in both
  dev years.

## Results (dev v2, 3 bps)

Difference = candidate minus baseline, in R per trade over all 791 trades, with the 95% interval.
Baseline: +4.2R net, +0.005R per trade, worst drawdown 37.5R.

| Item | Candidate | Difference | Year 1 / Year 2 (net R) | Trades taken | Dev bar |
|---|---|---|---|---|---|
| a) TP3 cap at 3R | `tp3-cap-3r` | -0.012 [-0.027, +0.003] | -2.5 / -6.8 | 791 | fail |
| b) break-even after TP2 | `stop-be-after-tp2` (5 Dec run, not re-run) | -0.007 [-0.020, +0.005] | -5.4 / -0.4 | 791 | fail |
| c1) 15/35/35/15 | `legs-15-35-35-15` | +0.011 [+0.001, +0.020] | +3.3 / +5.0 | 791 | fail |
| c2) 15/40/20/25 | `legs-15-40-20-25` | +0.048 [+0.009, +0.086] | +13.6 / +24.1 | 611 | fail (just under) |
| c3) 10/40/30/20 | `legs-10-40-30-20` | +0.018 [+0.001, +0.035] | +1.6 / +12.3 | 767 | fail |
| e) skip stops over 3% | `skip-stop-over-3pct` | +0.005 [-0.038, +0.048] | +2.2 / +1.9 | 602 | fail |
| f) TP1 33% | `legs-tp1-33` | +0.029 [-0.005, +0.063] | +14.1 / +9.1 | 664 | fail |
| f) TP1 50% | `legs-tp1-50` | +0.005 [-0.050, +0.060] | +8.5 / -4.3 | 511 | fail |
| g) 4h trend on Nested 30m/1h and D-line | `trend-4h-n30-n1h-dline` | -0.010 [-0.065, +0.044] | +4.5 / -12.8 | 598 | fail |
| h) Nested limit at the signal price | `nested-limit-signal-close` | +0.022 [+0.008, +0.036] | +6.1 / +11.3 | 783 | fail |

Full reports: `research/lab/results/<key>_dev.md`. Journal: `research/lab/JOURNAL.md`.

## Each item in plain words

### a) TP3 capped at 3R

Worse, by 9.4R. No loser is helped, because none of the losers ever reached TP2. The cap only
cuts winners whose TP3 level lay further out (40 winners, -18R). Keep TP3 at its chart level.

### b) Stop to break-even once TP2 has filled

This is not one of the failed stop-after-TP1 variants: the stop stays put through TP1. But this
exact rule was pre-registered on 4 Dec and already run on dev v2 on 5 Dec, with the same hash and
the same set. Re-running it would only add a trial, so its stored result stands:

- -0.007R per trade (-5.9R in total).
- Worse in both years.
- Failed dev.

The lab's break-even is the entry plus the round-trip fee. Moving to the bare entry would differ
by 0.12% of price.

### c) Leg-size splits, chosen from the excursion report before any run

| Split (TP1 / TP2 / TP3 / runner) | Trades refused by the 1:1 check | Net change | From the split itself on the trades taken |
|---|---|---|---|
| 15 / 35 / 35 / 15 | 0 | +8.3R | +8.3R |
| 15 / 40 / 20 / 25 | 180 | +37.7R | about +1R (the refusals give +36.4R) |
| 10 / 40 / 30 / 20 | 24 | +14.0R | +9.5R |

- **15/40/20/25 came within 0.002R of the bar, but not because of the bigger runner.** With a 25%
  runner, the live 1:1 planned-reward check (which counts the runner as zero reward) refuses 180
  trades, and those trades lost 36R. This is a lead for a separate idea: **a stricter
  planned-reward floor**. That idea must be pre-registered on its own on another night. It was not
  added tonight, because it was found by looking at tonight's results.
- **Moving weight toward TP3 and the runner helps a little (+8 to +10R)**, steadily in both years.
  That is far from the 40R the bar needs.

### d) Where profit could have been taken (descriptive, no pass/fail)

Full report: `research/lab/results/excursion_dev_v2.md`. It measures the best move for each trade
before price came back to the original stop.

| Strategy | Winners: median best move | Losers: median best move | Losers that reached 0.75R / 1R |
|---|---|---|---|
| All | 5.3R | 0.45R | 33% / 23% |
| Nested 15m | 5.6R | 0.44R | 34% / 21% |
| Nested 30m | 4.9R | 0.40R | 29% / 17% |
| Nested 1h | 6.4R | 0.44R | 26% / 22% |
| D-line 1h | 5.2R | 0.59R | 46% / 35% |

- **Losers are wrong early.** About two-thirds never get to 0.75R, and none reach their TP2 level.
  The only profit a loser could have given is a part of TP1.
- **Winners run far.** 53% go past 5R before the stop. Once a trade reaches TP2, 84% of the time it
  also reaches TP3.
- **D-line losers go further** than Nested losers before turning (35% reach 1R), but D-line's TP1
  sits at a median of 1.4R.
- **The BloFin demo trades of the last two weeks could not be read.** The lab reads only committed
  files, and no demo-trade export is committed: `export_live.py` has never been run. Two weeks of
  live trades would in any case be far too few to choose settings from.

### e) Skip stops more than 3% away

About break-even: +4.2R, from 189 skipped trades. On the 3-year screen, far stops lost 356R. On the
trade set that the live entry rules produce, they do not. One likely reason: v2 already requires
D-line stops of at least 1.5%, and every trade passes the 1:1 check. D-line would gain +6.8R and
Nested would lose 2.7R. Do not add this rule.

### f) Bigger TP1 share (33% and 50%)

The raw numbers look positive (+23R and +4R). Almost all of that comes from the 1:1 check refusing
127 and 280 trades. On the trades still taken, a bigger TP1 costs money:

- 33% at TP1: about -17R.
- 50% at TP1: about -28R.

Banking more at TP1 saves some of the trades that touch TP1 and come back. It loses more on the
winners, whose median move is over 5R.

### g) 4h trend on Nested 30m, Nested 1h and D-line

- Worse overall: -8.3R, and -12.8R in year 2.
- It costs D-line 19.2R, because the 63 counter-trend D-line trades were good ones.
- It helps Nested by +10.8R.

On this set, counter-trend trades are not worse than with-trend trades. Do not apply it to D-line.
A Nested-only version would be a new idea, chosen after seeing this result.

### h) Resting limit entry for Nested at the signal price

The limit sits at the signal price (the close of the confirmation candle). It stays open until the
signal's own expiry: the impulse candle's close plus 24 trigger candles. It fills only if price
trades through the limit. The entry fee is 0.02% instead of 0.06%, with no entry slippage.

- **Result:** +17.4R, about +0.027R per Nested trade.
- **Steady:** better in both years, on all five coins and on 15m, 30m and 1h.
- **Drawdown:** 37.5R -> 30.5R.
- **Fills:** 642 of 647 Nested trades fill. Of the 8 trades not taken (5 never filled, 3 failed the
  live checks after the ladder was rebuilt), 6 were winners worth -12R. That is the expected cost
  of a limit order: the best breakouts never come back.
- **Caveat:** the lab assumes every trade-through fills (no queue position) and uses Binance candles
  in place of the BloFin book.
- **Harness:** no change to `config.json` was needed. The maker fee was already in the replay
  engine.

## What it tells us

- **The ladder is not where the edge or the loss is.** No exit tweak tonight came near 40R on its
  own. Losers do not get far enough for any target change to save them, and winners already go
  far. This agrees with the 8 Dec anatomy: the entries are the problem, then fees.
- **Fees are real money, and a limit entry gets some of it back without changing any setup.** It
  is the only item tonight with an interval above zero that also comes from the change itself.
- **The 1:1 planned-reward check keeps showing up.** On 6 Dec, the trades it refused were losers
  (admitting them cost 20-31R). Tonight, trades it would refuse under a heavier runner or TP1 were
  also losers on balance. A stricter planned-reward floor is the best next entry idea from the
  data. It has to be pre-registered with fixed numbers on its own night.
- **Multiple testing.** 60 dev trials so far (44 distinct candidates, 34 on dev v2), and 0 holdout
  trials.

## Questions for Sofien (nothing changes on the bot)

1. **Limit entry for Nested.** Should the demo try a resting limit at the signal price on Nested,
   for a few weeks, to measure real BloFin limit fills and fees? It did not pass the lab bar. It is
   the steadiest gain we have measured, and the live fill rate is the unknown.
2. **Planned-reward floor.** Should a later night pre-register a planned-reward floor above 1:1 as
   an entry filter (for example 1.2:1 with the live ladder)? The number would be fixed before any
   run.
3. **Ideas to drop.** Should these be marked as tested and dropped on v2: TP3 cap, break-even after
   TP2, a bigger TP1, the 3% stop cap and the 4h trend on D-line?

## Housekeeping notes

- `backend/.venv` is committed to `main` as a symlink into another session's scratch folder (added
  in #684). It breaks `uv sync` in a fresh checkout. Tonight used a separate environment and left
  the symlink untouched. The maintainer may want to remove it from the repository.
- The test failure reported on 6 and 7 Dec
  (`test_the_planned_reward_check_is_the_live_one_at_the_lines_the_build_cites`) passes on tonight's
  base.
