# Pre-registration: owner exit study and entry ideas, 8 Dec 2026 (dev v2)

Written and pushed **before any candidate run**. Owner-confirmed one-off for the 8 Dec nightly loop
(Sofien, in chat on 7 and 8 Dec). Research only: nothing changes on the bot.

- Set: dev v2 `ceb1939b66e6` (791 trades), rebuilt tonight from the public archive (the build must
  print the registered fingerprint). Config `70c8b0e23495`, unchanged. Holdout v2 `481647ac3bc4`
  stays locked: it is run only for a candidate that passes dev, once.
- Pass rule (fixed, `config.json`): at 3 bps, at least +0.05R per trade over all slots and better in
  both dev years. Holdout: +0.05R per trade, paired 95% interval above zero, better in 3 of 4 periods.
- App ideas: none in tonight's export (0 ideas, 0 skipped after a changed confirmation), so there is
  nothing to link in `idea_links.json` or to record in `idea_outcomes.json` from the app.
- N tonight: up to 11 (owner one-off). Items a)-c) and e)-h) take 10 slots (c) takes 3); the 11th
  slot is left unused (section "Slot 11").
- Harness: the owner allowed extending `schema.py` / `replay.py` for a)-c) and e)-h). The extension is
  its own commit (`343323e`, "owner-confirmed harness extension"), with unit tests in
  `tests/test_exit_study_2026_12_08.py`. Every earlier candidate keeps its hash (the test checks all
  57 leaderboard rows); the new keys exist in a candidate only when used.
- Items e)-h) come from a diagnosis read after the results of a 3-year screen
  (`docs/strategies/coins_batch2_and_trade_anatomy_2026-12-08.md`, section 6). They are judged here on
  dev v2 with the normal rule and the locked holdout, never on the screen data they came from.

## Which ladder

The live stepped ladder is TP1 15% (Nested at 0.75R; D-line halfway to the structure extreme), TP2
50% at the next chart level, TP3 20% at the level after (TP2 70% when there is no TP3), 15% runner.
Both families use the 15/50/20/15 split, so a), c) and f) apply to **every trade** (Nested and
D-line); the report gives each family apart. Leg changes go through the live pre-trade checks; a
trade whose new ladder fails them is not taken and is counted.

## Candidates (fixed numbers)

| # | Item | Candidate | Rule | Hash (12) |
|---|---|---|---|---|
| 1 | a) TP3 cap | `tp3-cap-3r` | `tp3_cap_r: 3`. TP3 at the nearer of its chart level and entry + 3R (nearest tick). Never before TP2: when TP2 is already beyond 3R, TP3 fills with TP2 at TP2's price. Trades without TP3 unchanged. | `bd187b0b5db8` |
| 2 | b) stop to break-even after TP2 | `stop-be-after-tp2` (existing) | Not re-run: see below. | `7304a45b2eae` |
| 3-5 | c) leg splits | see "Leg splits" | | |
| 6 | e) maximum stop distance | `skip-stop-over-3pct` | `filters.max_stop_pct: 3`: skip a trade whose stop is more than 3% of the entry away (all strategies). | `debb462680a1` |
| 7 | f) TP1 33% | `legs-tp1-33` | legs 33 / 39.41 / 15.76, runner 11.83 (50:20:15 of the remaining 67%). Same levels, same stop. | `762ce8bb3c45` |
| 8 | f) TP1 50% | `legs-tp1-50` | legs 50 / 29.41 / 11.76, runner 8.83 (50:20:15 of the remaining 50%). Same levels, same stop. | `1afdef9cfaf5` |
| 9 | g) 4h trend on Nested 30m, 1h and D-line | `trend-4h-n30-n1h-dline` | `filters.trend_4h: {families: [nested, dline], timeframes: [30m, 1h]}`: long only above, short only below the EMA-50 of the 4h closes (the lab's reading, last closed 4h candle); unknown skips. Nested 15m untouched (live already applies its own trend rule there). | `09639b83dcb3` |
| 10 | h) Nested limit entry | `nested-limit-signal-close` | `limit_entry: {price: signal_close, until: signal_expiry, families: [nested]}` (below). | `dcc72ca1ef14` |

On a 2-target ladder (TP2 70%, no TP3) the TP2 and TP3 legs of c) and f) merge at TP2, as the
baseline merges them.

### b) Stop to break-even once TP2 has filled: already tested on dev v2, not re-run

This is not one of the failed stop-after-TP1 variants (break-even or -0.5R right after TP1, or on a
close beyond TP1): the stop stays where it is through TP1 and moves only once TP2 has filled. But
exactly this rule was pre-registered on 4 Dec (`PREREG_stop_after_tp1_2026-12-04.md`, V3) and is
already on the leaderboard on dev v2 under the current config: `stop-be-after-tp2`, hash
`7304a45b2eae`, run 2026-12-05 18:47 UTC (result `results/97327b8e1609_dev.json`). The lab's
break-even is the entry plus the round-trip fee, so the stop is not moved to a loss after fees;
moving to the bare entry would differ only by those 0.12% and is not a separate idea. A rerun of
the same hash on the same set adds a trial and cannot change the numbers (AGENT_LOOP rule: do not
repeat an idea already on the leaderboard on the current set). Its stored result is reported
tonight as the answer to b): -0.007R per trade [-0.020, +0.005], -5.9R, year 1 -5.4R, year 2 -0.4R,
failed dev. It counts as one of tonight's slots.

### h) What the limit entry does

- Nested only. The limit sits at the signal price: the close of the confirmation candle (the
  detector's own `entry`, stored in the entry-detail companion as `close`).
- It rests from the market-entry time (the next candle's open) until the signal's own validity
  window ends: the detector's `expires_at` = the impulse candle's close + `confirmation_window` (24)
  trigger candles (`strategy_brain/detector.py`; live uses it as the assessment's `valid_until`).
  The impulse candle is found on the trigger chart as the newest candle within 24 candles before
  the confirmation whose high (long) / low (short) is the break level; a trade where none matches
  is not taken and counted (`no_signal_window`).
- It fills only in a 1-minute bar that trades **through** the limit (low strictly below a long
  limit, high strictly above a short one), at the limit, or at the minute's open when the open is
  already through it. No fill before expiry = no trade (0R).
- Cost: the maker fee 0.02% on the entry instead of the 0.06% taker fee, and no entry slippage
  (`bt3y_common.MAKER`, already in the engine; `config.json` is not touched). Exits unchanged.
- The ladder is rebuilt from the fill as live builds it (TP1 0.75R, TP2/TP3 at the stored levels,
  `replay.rebuilt_ladder`); the stop is unchanged, so R is measured on the risk from the fill; the
  live pre-trade checks apply. Needs the entry-detail companion (`0482c9fc6b34`), built tonight.
- Limits: the limit is assumed to fill whenever price trades through it (no queue position); a
  BloFin limit order and its exact expiry handling were not read from fills.

## Leg splits (item c)

Chosen from the written reading of `results/excursion_dev_v2.md` (baseline only, built tonight
before any candidate run), and fixed here before any run.

Reading of the favourable-excursion distribution (dev v2, 791 trades, best move before the
original stop):

- Losers (497) are wrong early: median best move 0.45R, 33% reach 0.75R (TP1), 23% reach 1R, 8%
  reach 1.5R, **none reach their TP2 level** (median 1.85R). A loser's ladder only ever banks TP1.
- Winners (294) run far: median 5.3R, p25 3.0R; 80% reach the TP3 level (median 2.7R), 53% reach 5R.
- All trades: 55% reach TP1, 37% reach the TP2 level, 31% the TP3 level, 20% reach 5R. So once a
  trade reaches TP2, 84% of the time it also reaches TP3; once at TP3, about two thirds reach 5R.
- A crude per-leg value (leg R if the level is reached, -1R if the stop comes first): TP1 about
  0.55 x 0.75 - 0.45 = -0.04R per unit, TP2 0.37 x 1.8 - 0.63 = +0.04R, TP3 0.31 x 2.63 - 0.69 =
  +0.12R. The far legs carry the edge on this set; the near leg does not. This points the other way
  from item f) (bigger TP1), which the owner fixed separately; both are run.
- Per strategy the picture is the same (Nested 15m/30m/1h, D-line 1h); D-line's levels sit further
  out (TP1 1.4R, TP2 2.8R, TP3 3.9R median) with similar reach shares.

Caveat: the splits are read from the same dev trades they are scored on, so a dev pass would be
weaker evidence than usual; the holdout decides.

| # | Candidate | TP1 / TP2 / TP3 / runner | Reason from the reading | Hash (12) |
|---|---|---|---|---|
| 3 | `legs-15-35-35-15` | 15 / 35 / 35 / 15 | 84% of TP2-reachers reach TP3: move 15 points from TP2 to TP3. | `a80ece5352f7` |
| 4 | `legs-15-40-20-25` | 15 / 40 / 20 / 25 | Winners' median move (5.3R) is twice the TP3 level: move 10 points from TP2 to the runner. | `ace11bb74c3f` |
| 5 | `legs-10-40-30-20` | 10 / 40 / 30 / 20 | The full reading: less at the weakest leg (TP1) and TP2, more at TP3 and the runner. | `12afe2e45067` |

None repeats a candidate on the leaderboard on dev v2 (the v1 rows `legs-front-loaded` 30/40/20 and
`runner-legs-bigger` 15/35/20 Nested-only are different rules).

## Item d) Descriptive excursion report (no pass/fail)

`research/lab/excursion_report.py` on dev v2 (`results/excursion_dev_v2.md`): for every baseline
trade, the best move for the trade before price came back to the original stop (1-minute bars, at
most 30 days), per strategy, winners and losers apart, next to the trade's own TP1/TP2/TP3. BloFin
demo trades of the last two weeks: the lab can read them only from committed files, and none are
committed (`export_live.py` has never been run; no demo-trade export exists in the repository), so
that half of d) cannot be done tonight. Two weeks of live trades would be too few to choose
settings from in any case.

## Slot 11

Left unused. Every setup group the harness can filter lost at most about 20R on dev v2
(`losers_dev_v2.md`; 7 Dec report), and a skip filter's result is that arithmetic; tonight already
adds nine new trials. Not repeated: runner and stop-after-TP1 variants, TP2 gap 0.3R, entry-distance
skip 0.5R, retest entry 0.5R/4 candles, next-level planned reward, ZEC/HYPE skip, stage N3+ skip,
30m skip, volatility cap.

## Multiple testing

Nine new dev trials tonight. With `T` holdout trials, about `0.025 * T` false passes are expected by
luck; a pass is a lead for the demo, not proof.
