# Nightly research loop, 14 Dec 2026: a 1h level in the way, on top of the Nested limit entry

Research only. No production code, setting or env value changed; nothing changes on the bot. No
BloFin, Render or Telegram call. Network: `git` and the public candle archive
(`data.binance.vision`) only. Lab runs were offline.

## Short answer

- **No owner ideas tonight.** The export held 0 ideas.
- **One candidate was tested, and it failed the dev bar.** The holdout was not opened.
- **The rule (`limit-opposing-1h-level-2r`):**
  - Nested enters with the resting limit at the signal price.
  - No trade is taken when a confirmed 1h swing level stands within 2R ahead of the entry.
- **Dev result:** +0.031R per trade [-0.051, +0.112], against a bar of +0.05R.
  - Year 1 improved by 28.1R.
  - Year 2 got worse by 3.7R.
- **Why it failed:** the filter cannot be limited to Nested.
  - Almost every D-line trade has a 1h level within 2R. The filter removed 142 of the 144 D-line
    trades, and D-line is the profitable family (-13.6R).
  - This risk was written down before the run.
  - On Nested trades alone, the rule gained +37.9R.
- **Two of the three slots were left unused.** The diagnostics did not support a second idea that
  avoids the filters already used up on the holdout. Reasons are below.

## What was run

- **Pre-registration.** It was written, committed and pushed before the run:
  `research/lab/PREREG_opposing_level_on_limit_2026-12-14.md`, commit `4927c54` on
  `claude/research-loop-2026-12-14`.
- **Data.**
  - Dev v2 was rebuilt from the public archive. The build printed the registered fingerprint
    `ceb1939b66e6` (791 trades).
  - The companion-file step (`build_entry.py --set dev`) printed the registered fingerprints:
    entry detail `0482c9fc6b34` and refused `6f09cac1c2ff`.
  - Config `70c8b0e23495` is unchanged.
  - The holdout was not built or opened, because no candidate passed dev.
- **Harness.** Not changed. The lab tests pass (219 passed, 1 skipped).
- **Ideas from the app.** None. Nothing went into `idea_links.json` or `idea_outcomes.json`.

## How the candidate was chosen, and how many variants were looked at

The holdout has been opened four times: once on 12 Dec and three times on 13 Dec. So tonight's
idea could not refine any filter those candidates used:
- coins;
- Nested 30m;
- the 4h trend on Nested 1h;
- stage N3;
- the volatility top quarter;
- stops over 4%.

The 13 Dec candidates were picked from 78 pairs on dev. Tonight's look at the data was smaller,
and it was fixed before any number was read:

- **4 baseline tables, 16 groups, split by dev year.** No candidate was scored before the run,
  and no threshold was varied. The four tables were:
  1. family x direction;
  2. D-line x 4h trend;
  3. Nested x distance to the nearest 1h level ahead;
  4. Nested x timeframe x direction.
- **The reason was written from those tables before the dev run.** Nested trades with a 1h level
  within 2R lost in both years: -24.8R and -7.6R, over 385 trades. The same setups with no level
  in the way, or a level 2R or more away, made +16.5R.
- **No other group fitted.** Each other group either made money in one of the two years, or it
  sat inside a filter already used up on the holdout. For example, Nested 30m shorts lost in both
  years, but they belong to the Nested 30m skip.

## Result (dev v2, 791 trades, 3 bps)

| Candidate | Difference per trade [95%] | Net R change | Year 1 / Year 2 | Trades | Worst drawdown | Dev bar |
|---|---|---|---|---|---|---|
| `limit-opposing-1h-level-2r` | +0.031 [-0.051, +0.112] | +24.4R | +28.1 / -3.7 | 791 -> 260 | 37.5R -> 15.9R | fail |

- **Across slippage:** +0.007R per trade at 0 bps, +0.031R at 3 bps, +0.047R at 5 bps.
- **Holdout:** not run.

## Per coin, BTC and ETH first

Net R change against the baseline, on dev.

| Coin | Baseline net R (trades) | Change | Trades kept |
|---|---|---|---|
| **BTC** | +12.2 (130) | **+3.6** | 53 |
| **ETH** | +4.8 (169) | **+10.3** | 59 |
| TAO | +18.2 (218) | -15.4 | 66 |
| ZEC | -12.5 (218) | +17.5 | 60 |
| HYPE | -18.6 (56) | +8.3 | 22 |

- **BTC and ETH both improved**, BTC a little and ETH more.
- **It does this by dropping about 60% of their trades.**
- **The rule failed overall,** so this is not a lead for either coin.
- **TAO lost the most.** Its D-line trades were removed.

## What it tells us

1. **A 1h level close ahead does mark weaker Nested entries.** Nested gained +37.9R from the rule.
   But it only works if D-line is left alone, and the lab's level filter has no family switch. A
   Nested-only version would need a small harness change (a `families` field on
   `min_opposing_level_r`). That is your decision, and it was not made here.
2. **D-line and Nested need different setup rules.** D-line trades aim far, so a nearby level is
   normal for them. Nested trades aim close, so a nearby level blocks them. This matches 13 Dec,
   where the 4h-trend rule helped only once D-line was left out.
3. **Do not retry this filter with another distance or timeframe.** That would be a sweep.

## Slots 2 and 3, left unused

- **Direction.** Nested longs made money in year 2, and D-line with the 4h trend made money in
  year 2. So neither skip could be better in both years.
- **Hours of the day.** Closed on 12 Dec; trying another window would be a sweep.
- **Entry distance past the break.** The 6 Dec report showed that far entries are not the bad
  ones.
- **Stage, timeframe, volatility and stop distance.** Each is a filter already used up on the
  holdout.

## Sources not used

- The stored Day review findings and the weekly loss review live in the app database. The lab
  does not read a database, so they were not used.

## Multiple testing

- **Tonight:** 1 new dev trial and 0 holdout trials.
- **In total:** 72 dev trials (56 distinct candidates, 46 on dev v2) and 4 holdout trials, 3 of
  which passed.

## What to decide (question for you)

**A family switch on the 1h-level filter?** Should the lab's level filter get a `families` field?
That would let "no Nested trade with a 1h level within 2R" be tested without touching D-line.
- It is a harness change, so it needs your OK.
- On dev, the Nested part gained +37.9R. That number is from tonight's run, so a Nested-only
  version would need to pass the holdout to count.
