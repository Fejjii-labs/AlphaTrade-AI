# Nightly research loop, 12 Dec 2026: setup filters on top of the Nested limit entry

Research only. No production code, setting or env value changed; nothing changes on the bot. No
BloFin, Render or Telegram call. Network: `git` and the public candle archive
(`data.binance.vision`) only. Lab runs were offline.

## Short answer

**For the first time, a candidate passed both the dev bar and the locked holdout.** It is a lead
for the demo, not proof.

- **`limit-skip-zec-hype`:** Nested enters with a resting limit at the signal price (the 8 Dec
  idea now being built for the demo), and no trades are taken on ZEC or HYPE.
  - Dev (2023-11 to 2025-10): +0.056R per trade, better in both years, worst drawdown 37.5R
    becomes 19.4R.
  - Holdout (2020 to 2023-10, run once): +0.061R per trade, interval +0.012 to +0.110 (above
    zero), better in all four periods.
- **Read this carefully.** On the holdout years the strategy loses money with or without the
  change: -173R before, -113R after, on 980 trades. The change makes a losing strategy lose less.
  It does not make 2020 to 2023 profitable.
- **Most of the holdout gain is skipping ZEC** (+42.9R of +59.9R). 2021 and 2022 gained almost
  nothing (+0.6R and +3.2R). The limit entry alone added +7.9R on BTC and +9.0R on ETH, the same
  size as on dev.
- **The second candidate (no signals 22:00 to 06:59 UTC, with the limit entry) failed dev**:
  +0.044R per trade. The holdout was not run for it.

## What was run

The pre-registration was committed and pushed before any run:
`research/lab/PREREG_setups_on_limit_2026-12-12.md`, commit `d322edb` on
`claude/research-loop-2026-12-12`.

- **Data.** Dev v2 `ceb1939b66e6` (791 trades) was rebuilt from the public archive, and the build
  printed the registered fingerprint. The dev companion files matched too (`0482c9fc6b34`,
  `6f09cac1c2ff`). Config `70c8b0e23495` is unchanged.
- **Holdout data.** Built only after the dev pass, in a new folder: BTC, ETH and ZEC from 2020.
  Every fingerprint matched the register: set `481647ac3bc4` (980 trades), entry detail
  `86271704a271`, refused `9471904bc3e1`. Only counts and fingerprints were printed. Nothing else
  was run on it apart from the one `run.py --set holdout`.
- **Ideas from the app.** None tonight (the export held 0). Nothing went into `idea_links.json` or
  `idea_outcomes.json`.
- **Harness.** Not changed.
- **Slots.** N = 3. Two were used and slot 3 was left unused (reasons below).
- **Pass rules (fixed).**
  - Dev, at 3 bps: at least +0.05R per trade, and better in both years.
  - Holdout: at least +0.05R per trade, the interval above zero, and better in at least 3 of the 4
    periods.

## Why these two candidates

- **No single setup group loses enough to filter on its own.** The baseline breakdown (coin,
  stage, timeframe, direction, hour, 4h trend, weekday) showed this again, as on 7 Dec. To reach
  the bar, a skip filter needs a group that lost about 40R. The biggest groups lose 20R to 30R.
- **What changed since 7 Dec.** The Nested resting limit entry is now being built for the demo
  (commit `9b16526`, flag off). On 8 Dec it gave +0.022R per trade, from lower fees. That is a
  cost saving on almost every Nested trade, while a filter removes whole trades. The two should
  roughly add up, so tonight asks: on top of the limit entry, does a setup filter reach the bar?
- **Both filters were chosen from the dev numbers.** That is what dev is for; the holdout is the
  check.

| Candidate | Rule | Reason |
|---|---|---|
| `limit-skip-zec-hype` | Limit entry for Nested, and no trades on ZEC or HYPE | ZEC and HYPE are the only coins that lose on both trade-set versions. Skipping them gave +31.1R on 7 Dec. |
| `limit-quiet-hours-22-06` | Limit entry for Nested, and no signals from 22:00 to 06:59 UTC | Time of day. That window (from the US close to the London open) lost 26.5R on 291 trades, in both years. The window was read from the hour table. |

## Results

Difference = candidate minus baseline, in R per trade over all trades, with the 95% interval.
All numbers are at 3 bps slippage.

### Dev v2 (791 trades; baseline +4.2R)

| Candidate | Difference | Net R change | Year 1 / Year 2 | Trades | Worst drawdown | Dev bar |
|---|---|---|---|---|---|---|
| `limit-skip-zec-hype` | +0.056 [-0.001, +0.114] | +44.4R | +23.4 / +21.0 | 791 -> 514 | 37.5R -> 19.4R | **pass** |
| `limit-quiet-hours-22-06` | +0.044 [-0.017, +0.104] | +34.6R | +23.5 / +11.1 | 791 -> 494 | 37.5R -> 16.0R | fail |

### Holdout v2 (980 trades; baseline -173.4R), run once for the dev-passer

| Candidate | Difference | Net R | 2020 | 2021 | 2022 | 2023-01..10 | Worst drawdown | Holdout bar |
|---|---|---|---|---|---|---|---|---|
| `limit-skip-zec-hype` | +0.061 [+0.012, +0.110] | -173.4 -> -113.5 | +36.1 | +0.6 | +3.2 | +20.0 | 174.2R -> 119.0R | **pass** |

Across slippage on the holdout: +0.044 at 0 bps (interval includes zero), +0.073 at 5 bps. The
gain grows with cost, because part of it is the fee and slippage saving.

## Per coin, BTC and ETH first

Net R change against the baseline. HYPE has no holdout trades. TAO is not in the holdout.

| Coin | Dev: baseline (trades) | Dev: skip ZEC/HYPE | Dev: quiet hours | Holdout: baseline (trades) | Holdout: skip ZEC/HYPE |
|---|---|---|---|---|---|
| **BTC** | +12.2 (130) | +4.2 (limit only) | -2.0 | -62.1 (263) | +7.9 (limit only) |
| **ETH** | +4.8 (169) | +6.7 (limit only) | +12.2 | -68.6 (381) | +9.0 (limit only) |
| TAO | +18.2 (218) | +2.4 (limit only) | -0.2 | - | - |
| ZEC | -12.5 (218) | +12.5 (skipped) | +9.6 | -42.9 (336) | +42.9 (skipped) |
| HYPE | -18.6 (56) | +18.6 (skipped) | +15.0 | - | - |

For BTC and ETH:

- **On BTC and ETH the candidate only changes the entry.** The limit entry helped both coins in both
  data sets, by +0.024 to +0.040R per trade. Only 7 of 943 BTC and ETH trades across the two sets
  were lost to a missed fill or the live checks.
- **On the holdout years, BTC and ETH lose about 0.2R per trade with the live rules,** and the
  limit entry does not change that.

## What it tells us

1. **The limit entry is worth having.** It is now positive on dev and on data it has never seen,
   on BTC and on ETH, at about +0.03R per trade. It assumes every price that trades through the
   limit fills it, with no queue. The demo flag that is being built is the right way to check
   real fills.
2. **Skipping ZEC held up out of sample. HYPE is untested.**
   - ZEC lost on dev (-12.5R) and on the holdout (-42.9R).
   - HYPE has no holdout trades, so its skip rests on dev only (56 trades, all in year 2).
3. **Neither part fixes the bigger problem.** With the live rules, 2020 to 2023 lose 0.18R per
   trade on BTC, ETH and ZEC. The holdout pass says the change helps. It does not say the strategy
   makes money in every market.
4. **Time-of-day windows are not worth more trials.** The best-looking window from the dev hour
   table still fell short with the limit entry. Trying other windows would be a sweep.

## Slot 3, left unused

- **Stage.** Skipping N3 and later gives about +29R with the limit entry. That is under the bar,
  it costs ETH 8.5R, and year 2 gains only +1.6R.
- **Timeframe.** Skipping Nested 30m also gives about +29R with the limit entry, under the bar.
- **Direction.** Nested longs made money in year 2, so skipping them cannot be better in both
  years.
- **Weekday.** Mondays and Wednesdays lost in both years, but the lab cannot filter by weekday.
- **A BTC/ETH-only rule.** No BTC or ETH group loses enough to filter.
- **Already tested.** Nothing on tonight's do-not-repeat list was used, and no target or exit
  option was tried.

## Harness note (not fixed; agents do not edit tests)

`research/lab/tests/test_export_web_runs.py` now has 4 failing tests (215 passed, 1 skipped).
This is the first real holdout row on the leaderboard. The tests' fixture copies only the
`*_dev.json` results and assumes there are no holdout rows. Without tonight's holdout row, all 14
tests in that file pass. The export itself ran normally. The fix belongs to the owner or the
maintainer. For example, the fixture could also copy `*_holdout.json`, and the holdout test could
count the rows that were already there.

## What to decide (questions for you)

1. **Limit entry on the demo.** It passed on new data as part of this candidate, and on its own it
   is positive on every coin in both sets. Turn the demo flag on to measure real fill rates?
2. **ZEC and HYPE.** Should the demo stop trading ZEC? The holdout supports that. HYPE rests on dev
   only.
3. **The losing holdout years.** The bigger question is why the live rules lose 0.18R per trade
   in 2020 to 2023. That needs its own study, not another filter.

## Multiple testing

Two new dev trials tonight: 68 dev trials so far (52 distinct candidates, 42 on dev v2). One
holdout trial so far, and it passed. With one holdout trial, about 0.03 false passes are expected
by luck alone. The candidate also combines two parts that were each chosen after seeing dev
results, so the dev numbers flatter it. The holdout is the only number here that was not looked
at in advance.
