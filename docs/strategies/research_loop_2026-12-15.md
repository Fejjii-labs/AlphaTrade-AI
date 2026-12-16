# Nightly research loop, 15 Dec 2026: no candidate tonight, and the dev v2 search space is running out

Research only. No production code, setting or env value changed; nothing changes on the bot. No
BloFin, Render or Telegram call. Network: `git` and the public candle archive
(`data.binance.vision`) only. Lab runs were offline.

## Short answer

- **No owner ideas tonight.** The export held 0 ideas.
- **No candidate was tested.** All three slots were left unused. Nothing ran on dev or on the
  holdout.
- **Why:** none of the 26 setup groups I looked at qualified for a fair candidate.
  - A skip rule on top of the Nested limit entry must remove trades that lose at least 22.1R, and
    it must not make either dev year worse.
  - Only two groups lost money in both years: Nested N3 on 15m and on 30m. Stage N3 has already
    been judged on the holdout.
  - The biggest losing group that has not been used up, Nested 18:00–23:59 UTC, loses 11.3R. It
    made money in year 2.
- **The dev v2 search space is running out**, for the kind of idea the brief prefers: which setups
  to take. A sketch of what a fresh v3 trade set would need is at the end. Nothing was built.

## What was run

- **Pre-registration.** Written, committed and pushed before anything else:
  `research/lab/PREREG_setups_on_limit_2026-12-15.md`, commit `b40d62d5` on
  `claude/research-loop-2026-12-15`. It records the tables and why no candidate was registered.
- **Data.**
  - Dev v2 was rebuilt from the public archive. The build printed the registered fingerprint
    `ceb1939b66e6` (791 trades).
  - The companion-file step (`build_entry.py --set dev`) printed the registered fingerprints:
    entry detail `0482c9fc6b34` and refused `6f09cac1c2ff`.
  - Config `70c8b0e23495` is unchanged.
  - The holdout was not built or opened.
- **Harness.** Not changed. The lab tests pass (219 passed, 1 skipped).
- **Leaderboard and web page.** No new rows. `export_web.py` ran and changed nothing.
- **Ideas from the app.** None. Nothing went into `idea_links.json` or `idea_outcomes.json`.

## What I looked at, and how much

The tables were fixed in the script before any number was read:
- dev only;
- **5 tables, 26 groups**, split by dev year;
- no candidate was scored, no threshold was varied, and no pairs were scored.

Every number is net R on the base all recent candidates sit on: the Nested resting limit at the
signal price. That base makes +21.7R on dev, against the baseline's +4.2R.

| Table | Groups |
|---|---|
| T1 family x direction | 4 |
| T2 Nested stage x timeframe | 9 |
| T3 family x 6-hour UTC block | 8 |
| T4 D-line x 4h trend | 3 |
| T5 Nested 15m x direction | 2 |

These are the groups that lost money, plus the D-line groups that come closest:

| Group | Trades | Year 1 | Year 2 | Total | Why it is not a candidate |
|---|---|---|---|---|---|
| Nested N3 15m | 48 | -6.9 | -3.5 | -10.4 | Stage N3 is already judged on the holdout |
| Nested N3 30m | 24 | -1.9 | -8.0 | -9.9 | Stage N3 and Nested 30m are both already judged on the holdout |
| Nested 18-23h UTC | 155 | -19.3 | +8.0 | -11.3 | Made money in year 2; half the loss needed. An hours rule also hits D-line, which made +5.1R in those hours |
| Nested long | 366 | -21.1 | +12.7 | -8.4 | Made money in year 2. A direction skip also removes D-line longs (+6.7R) |
| Nested 15m long | 143 | -13.9 | +9.0 | -4.8 | Made money in year 2 |
| Nested 06-11h UTC | 164 | -6.9 | +2.7 | -4.2 | Made money in year 2; small |
| Nested N2 30m | 209 | -3.0 | +1.1 | -1.9 | Nested 30m is already judged on the holdout |
| D-line with the 4h trend | 81 | -4.3 | +5.3 | +0.9 | Made money in year 2 |

Every other group made money overall. Two of them are big:
- Nested N2 15m: +12.6R.
- D-line against the 4h trend: +15.3R.

Other ideas, and why none of them works:

- **Pairs of filters.** The three biggest losing groups not yet used up (Nested 18-23h, Nested
  long, Nested 06-11h) add up to less than 22.1R once the D-line trades those rules also remove
  are counted. Scoring pairs until one clears the bar would repeat the 13 Dec data-mining.
- **Entry options.** The lab's limit price is fixed at the signal close, and the entry options
  do not combine with it. Entry-distance skip, retest and next-level planned reward have been
  tried. The 6 Dec report found far entries are not the losing ones, so there is no reason in the
  data to try another distance.
- **Exits.** The brief deprioritizes target tweaks, and most have been tried. 331 of the 497
  baseline losers (67%) never get 0.75R in profit. They are wrong from the start.
- **Day review findings and the weekly loss review.** These live in the app database, which the
  lab does not read, so they were not used.

## Per coin, BTC and ETH first

There is no candidate, so there is no per-coin effect. For reference, here is the limit-entry base
on dev:

| Coin | Trades | Year 1 | Year 2 | Total | Nested 18-23h |
|---|---|---|---|---|---|
| **BTC** | 130 | +0.4 | +16.1 | +16.5 | -2.4 |
| **ETH** | 169 | -1.3 | +12.8 | +11.5 | -1.5 |
| TAO | 218 | +3.9 | +16.8 | +20.7 | +1.0 |
| ZEC | 218 | -17.3 | +7.1 | -10.2 | -7.0 |
| HYPE | 56 | 0.0 | -16.8 | -16.8 | -1.3 |

- BTC and ETH are flat in year 1 and make money in year 2 on this base.
- Most of Nested 18-23h's loss sits on ZEC, a coin already skipped in the 12 Dec holdout test. That
  is one more reason not to use it.

## Is the dev v2 search space running out? Yes

- **The holdout is used up for the strongest setup dimensions.** These have been judged on it:
  coins, Nested 30m, the 4h trend on Nested 1h, stage N3, high volatility and far stops. Any
  refinement of them is no longer a fair test.
- **What is left on dev does not reach the bar.** That means direction, hours, D-line context and
  stage N2. Each of those groups made money in at least one year. None loses close to 22R.
- **Dev has been looked at very often.** There have been 72 dev trials, 46 of them on dev v2, plus
  the 78 pairs of 13 Dec and the tables of 14 and 15 Dec. A new dev pass would mostly show that
  dev has been well read.
- **The family-switch question from 14 Dec is still open.** It asked for a `families` field on the
  level filter. Even if you approve it, it is a refinement found on dev, and it would need fresh
  data to be judged.

## Sketch: what a fresh v3 trade set would need (not built)

The aim is new locked data that the lab has never scored, and a short list of rules agreed before
it is built.

1. **A period and coins no lab filter has seen.**
   - The natural period is **Nov 2025 to Nov 2026**. It is after dev v2, and the lab marks it only
     as the report-only live-demo period.
   - **Caveat:** the 8 Dec anatomy report looked at this period on 18 coins, by strategy, year and
     long/short. So it is not perfectly clean, though no filter was scored on it. The pre-registration
     must say so.
   - The other clean option: **freeze the rules now and use only data from 16 Dec 2026 onward**,
     as forward data. That takes months.
2. **Enough trades.**
   - Holdout v2 had 980 trades, and the 95% interval was about ±0.05R per trade. A 13-month
     window on the five coins gives roughly 400 to 450 trades. That is too few to confirm a
     +0.05R effect.
   - v3 therefore needs more coins on the same window: about 1,000 trades or more. The 8 Dec batch
     coins are candidates, with the caveat above. Each coin must pass the bot's symbol check (OP
     fails it).
3. **A short list, agreed before the build, each rule run once.**
   - Candidates: the three holdout passers, i.e. ZEC/HYPE skip, 30m + 1h trend, and N3 + top-quartile
     volatility, all on the limit entry.
   - Possibly one stack of two of them.
   - Possibly the Nested-only 1h-level filter, if you approve the harness change first.
   - No more than about five rules, so luck stays small. With five trials, about 0.125 false
     passes are expected.
4. **The old sets become the new dev.**
   - Dev v2 and holdout v2 together cover 2020 to Oct 2025, about 1,770 trades. Both are spent as
     tests, so together they are only good for exploring.
5. **Maintainer steps, not agent steps.**
   - A new `set_version: 3` block in `config.json`, with the periods and a locked holdout.
   - Fingerprints registered in `trade_sets.json`.
   - A pre-registration of the build rules.
   - The build prints counts and fingerprints only.
   - All of this is your change to make. The nightly agent may not edit those files.

## Multiple testing

- **Tonight:** 0 new dev trials and 0 holdout trials.
- **In total:** 72 dev trials (56 distinct candidates, 46 on dev v2) and 4 holdout trials, 3 of
  which passed.

## What to decide (questions for you)

1. **Build a v3 set?** If yes, choose the data:
   - Nov 2025 to Nov 2026 on more coins: available now, but partly seen in aggregate.
   - Forward data only: clean, but slow.

   Also agree the short list of rules it will judge before it is built.
2. **Pause the nightly dev search until then?** Without new data, more dev candidates mostly add
   trials without adding evidence.
3. **The 14 Dec family switch on the 1h-level filter** is still waiting for your decision.
