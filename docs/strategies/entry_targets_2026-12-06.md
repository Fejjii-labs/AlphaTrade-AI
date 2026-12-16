# Entry and target-placement ideas, 6 Dec 2026: the lab extension and four tests

Research only. No production code, setting or env value changed. No BloFin, Render or Telegram
call. Network: `git` only; the candles were already in the data folder. Owner decision (Sofien,
6 Dec 2026): extend the lab so it can test entry and target-placement ideas, then test three.

## Short answer

**None of the four candidates passed. All four made results slightly worse.**

- **Skipping a TP2 that sits less than 0.3R beyond TP1** barely matters for the trades the bot
  takes today: only 10 of 791 have such a TP2, because the 1:1 planned-reward check already
  refuses the rest. Taking those refused signals with the next level as TP2 lost money.
- **Entries that closed far past the break level are not the bad ones.** The 46 trades that
  closed more than 0.5R past the level made +9.3R between them. Skipping them costs R.
- **A retest entry is, in practice, the same as skipping.** Of those 46 trades, 36 never came
  back to the break level within 4 candles. Only 3 ended up as retest trades.
- **The 1:1 planned-reward check earns its place.** It refuses 1,251 signals in two years, more
  than the 791 trades the bot takes. Letting in the ones with a far enough next level lost
  31R on 214 trades.

The holdout was not run. It stays locked and unread.

## What was tested

Set: dev v2 `ceb1939b66e6` (791 trades, 2023-11 to 2025-10, five coins). Config `70c8b0e23495`.
Judged at 3 bps slippage. The bar: at least +0.05R per trade and better in both years. The
numbers and rules were fixed in `research/lab/PREREG_entry_targets_2026-12-06.md`, committed and
pushed (`e240fb63`) before any run.

| # | Candidate | Rule |
|---|---|---|
| 1 | `tp2-gap-03r` | A ladder level less than 0.3R beyond TP1 is not used as TP2; the next level is. Applied before the 1:1 check, as live would apply it, so a refused signal is taken when its new ladder passes. |
| 2 | `entry-far-skip-05r` | Skip a trade whose confirmation candle closed more than 0.5R past the break level. |
| 3 | `entry-far-retest-05r-n4` | For those trades: a limit entry at the break level, filled only if price retests it within 4 candles; otherwise no trade. |
| 4 | `planned-reward-next-level` | Take a signal the 1:1 check refused when the check passes with the next level in place of the first one. TP2 stays at the first level. |

## Results (dev v2, 3 bps)

Difference = candidate minus baseline, in R per trade, with a 95% interval. For candidates 1 and
4 the average runs over the 791 trades plus every refused signal the rule admits (the baseline
scores 0 on those), so more admitted trades make the bar harder, not easier.

| Candidate | All | Nested | D-line | First year / second year | Dev bar |
|---|---|---|---|---|---|
| `tp2-gap-03r` | -0.008 [-0.048, +0.032] | -0.008 [-0.051, +0.036] | -0.007 [-0.104, +0.089] | -0.003 / -0.011 | fail |
| `entry-far-skip-05r` | -0.012 [-0.034, +0.011] | -0.018 [-0.043, +0.007] | +0.017 [-0.034, +0.067] | +0.000 / -0.020 | fail |
| `entry-far-retest-05r-n4` | -0.013 [-0.035, +0.009] | -0.019 [-0.043, +0.005] | +0.017 [-0.034, +0.067] | +0.000 / -0.022 | fail |
| `planned-reward-next-level` | -0.028 [-0.060, +0.004] | -0.037 [-0.073, -0.002] | +0.038 [-0.027, +0.103] | -0.014 / -0.038 | fail |

Trade counts, and losers saved against winners broken:

| Candidate | Trades taken | Admitted or removed | Baseline losers made better | Baseline winners made worse | Net R |
|---|---|---|---|---|---|
| `tp2-gap-03r` | 791 -> 944 | 411 refused signals admitted: 245 taken, 166 blocked by an open position. 92 set trades displaced. | 60 (+60.4R), all displaced | 35 (-57.7R): 32 displaced, 3 with a new TP2 | +4.2 -> -5.0 |
| `entry-far-skip-05r` | 791 -> 745 | 46 removed (38 Nested, 8 D-line) | 24 skipped (+24.9R) | 22 skipped (-34.2R) | +4.2 -> -5.0 |
| `entry-far-retest-05r-n4` | 791 -> 748 | 43 removed: 36 never retested, 4 failed the live checks at the new entry, 3 failed the D-line 1.5% stop rule. 3 traded as retests. | 22 (+22.8R) | 22 (-32.9R) | +4.2 -> -5.9 |
| `planned-reward-next-level` | 791 -> 937 | 364 refused signals admitted: 214 taken, 150 blocked. 68 set trades displaced. | 42 (+42.7R), all displaced | 26 (-43.9R), all displaced | +4.2 -> -28.2 |

"Displaced" means a trade of today's set that could not be taken because an admitted trade was
open on the coin (one position per coin).

By coin (difference in R per trade):

| Candidate | BTC | ETH | ZEC | TAO | HYPE |
|---|---|---|---|---|---|
| `tp2-gap-03r` | -0.058 | -0.012 | +0.028 | +0.005 | -0.056 |
| `entry-far-skip-05r` | +0.034 | -0.030 | -0.006 | -0.025 | -0.034 |
| `entry-far-retest-05r-n4` | +0.036 | -0.030 | -0.006 | -0.030 | -0.034 |
| `planned-reward-next-level` | -0.029 | -0.041 | -0.069 | +0.003 | +0.049 |

Every per-coin interval includes zero except ZEC under candidate 4 (-0.069 [-0.130, -0.007]).
The full tables, with intervals, periods and timeframes, are in
`research/lab/results/entry_targets_dev.md`.

## What each one tells us

### 1. Minimum TP1 to TP2 gap (0.3R)

- **On today's trades the rule almost never applies.** 10 of 791 trades have a TP2 less than
  0.3R beyond TP1. Moving their TP2 to the next level gave +5.7R in total (3 winners did better,
  3 did worse). That is too few trades to call.
- **The close TP2 is mostly a reason trades are refused.** Of the 1,251 signals the 1:1 check
  refused, 704 have a TP2 less than 0.3R beyond TP1. With the gap rule, 411 of them get a ladder
  that passes the check.
- **Those admitted trades lose.** 245 were taken (the other 166 found a position already open).
  They lost 19.7R, about -0.08R each. Across the 411 admitted slots: -0.048 [-0.143, +0.047].
- They also crowd out today's trades: 92 set trades were displaced. That happened to help by
  4.7R (60 losers avoided, 32 winners lost), which is luck of timing, not a rule.
- Max drawdown rose from 37.5R to 65.6R.

### 2a. Skip entries more than 0.5R past the break level

- 46 trades (5.8%) closed more than 0.5R past the level. The typical trade closes 0.15R past it.
- Those 46 are **better** than average: 22 winners (+34.2R) and 24 losers (-24.9R), net +9.3R,
  about +0.20R each. The set as a whole makes +0.005R per trade.
- Nested pays for the skip (-11.7R on 38 trades). D-line gains a little (+2.4R on 8 trades).
  Eight trades are not evidence.
- A strong close through the level looks like a sign of strength here, not of a late entry.

### 2b. Retest limit entry at the break level, 4 candles

- 36 of the 46 trades never traded back to the break level within 4 candles.
- 7 came back but could not be traded: the stop is then too close to the entry. 4 failed the
  live pre-trade checks and 3 failed the D-line rule that the stop must be 1.5% away.
- 3 became retest trades. Each made within about 0.2R of what its market entry made, and
  together they lost 0.8R.
- So the retest version ends up 0.8R below the skip version. It adds work and almost no trades.

### 3. The first-level ladder against the 1:1 planned-reward check

How many trades does the check refuse because the first-level TP2 sits close?

| Dev v2, signals that passed every other entry rule | Count |
|---|---|
| Taken (the set) | 791 (647 Nested, 144 D-line) |
| Dropped because a position was already open on the coin | 454 |
| Refused by the 1:1 planned-reward check | 1,251 (15m 567, 30m 440, 1h 244), all Nested |
| ... with TP2 less than 0.3R beyond TP1 | 704 |
| ... with TP2 0.3R to 0.5R beyond TP1 | 309 |
| ... with TP2 0.5R to 1R beyond TP1 | 233 |
| ... with TP2 1R or more beyond TP1 | 5 |
| Refused by the fee rule (not part of this test) | 63 |

D-line is never refused by this check: its TP2 is at least 2R away.

For the 1,251 refused signals, what does the next level do?

| Next level beyond the first-level TP2 | Count |
|---|---|
| The check passes with it | 364 |
| The check still fails | 488 |
| There is no further level | 399 |

Using the next level for the check and keeping the first level as TP2 admits those 364. With one
position per coin, 214 were taken. **They lost 31.3R, about -0.15R each.** Across the 364
admitted slots: -0.086 [-0.168, -0.004], an interval entirely below zero. Today's trades barely
moved (-1.1R; 68 displaced).

This is worse than candidate 1 for a plain reason: the trade still banks half its size at a TP2
that sits right next to TP1. The check was refusing these for what they are: plans with little
reward.

## Reading the four together

- The live entry and the live 1:1 check look right on this evidence. No change is suggested.
- The signals with a close first level are weaker trades, not good trades with a bad ladder.
  Both ways of letting them in lost money.
- These are four more looks at a set that has now been looked at 21 times. All four intervals
  include zero. The honest reading is "no sign of a gain", not "proven harmful". The one
  exception is candidate 4: its Nested result and its admitted trades are below zero.

## Holdout

**Not run.** No candidate passed dev. The holdout companion files were built so that a later
dev-passer can be confirmed at once; building them printed counts and fingerprints only (980
trades reproduced, 1,701 refused signals). Nothing of the holdout was read. Holdout trials so
far: 0. Dev trials so far: 47 (31 distinct candidates, 21 on dev v2).

## What was built, and how the record stayed intact

Nothing existing changed: same config (version 3), same sets, same fingerprints, no new set
version.

- **Entry detail in a side file**, keyed by trade id: the break level, the confirmation candle's
  close, and the levels the ladder is built from. It is registered in
  `research/lab/trade_sets.json` under the set it belongs to.
- **A "refused by planned reward" companion set**: the signals that passed every other entry rule
  and were refused only by the 1:1 check. No result is stored in it. The baseline never takes
  them. They count only for a candidate that says it admits them.
- **Four candidate options**, each off unless a candidate uses it: `tp2_min_gap_r`,
  `admit_refused`, `entry` (skip or retest) and `planned_reward`.

| File | Fingerprint (12) |
|---|---|
| dev v2 set (unchanged) | `ceb1939b66e6` |
| holdout v2 set (unchanged, locked) | `481647ac3bc4` |
| config (unchanged) | `70c8b0e23495` |
| `dev_v2_entry.json` | `0482c9fc6b34` |
| `dev_v2_refused_rr.json` (1,251 signals) | `6f09cac1c2ff` |
| `holdout_v2_entry.json` | `86271704a271` |
| `holdout_v2_refused_rr.json` (1,701 signals) | `9471904bc3e1` |

Checks that the record is intact (`research/lab/tests/test_entry_extension.py`):

- The 27 earlier candidates keep their hashes.
- The first 48 leaderboard rows and the 163 earlier result files are byte-identical
  (`results/RESULTS_BEFORE_ENTRY_EXTENSION.sha256`).
- The extended harness replays the 17 stored dev v2 results and gives the stored numbers exactly.
  This needs the data folder (`LAB_DATA=<dir>`); it was run before the pre-registration.
- Synthetic runs equal the numbers computed by the harness as it was on `main`.
- A companion file that is edited, unregistered or built for another set is refused. The
  holdout lock is checked before any companion file is read.

Where the new values come from in the live code:

| Value | Live code |
|---|---|
| Nested break level, confirmation close, measured move | `backend/src/app/strategy_brain/detector.py` lines 151, 197, 214, 217 |
| D-line break level, confirmation close, structure extreme | `backend/src/app/strategy_brain/dline/live.py` lines 504, 365, 331, 505 |
| The 1:1 planned-reward check | `backend/src/app/services/planned_reward_risk.py` lines 56, 81-96, 115; called at `services/governed_blofin_demo.py:1688` and `services/canonical_trade_plan.py:282` (`services/automated_paper_loop.py:515` calls it for SFP) |
| Nested first-level ladder and its swings | `backend/src/app/services/automated_paper_loop.py` lines 1646 and 1604 |
| Limit fills never beat the open | `backend/src/app/strategy_brain/dline/live.py` line 555 |

`entry_detail.py` calls the bot's own detectors and stops if a signal differs from the stored
one (7,257 Nested and 1,216 D-line signals checked). The tests compare the lab's planned-reward
check and first-level ladder with the live functions and fail if a cited line moves.

## Deviations from the pre-registration

None in the rules, numbers or runs.

## Limits

- Dev only: 2023-11 to 2025-10, five coins. Binance candles stand in for BloFin; funding is an
  estimate.
- The sets are fixed. An admitted trade can displace a later set trade, but a displaced trade
  does not bring back a signal that was dropped at build time because that trade was open.
- The 454 signals dropped at build time because a position was open are in neither file.
- A limit entry is assumed filled whenever a 1-minute bar touches the level (no queue), with the
  maker fee and no slippage. This favours the retest candidate; it still did not help.
- If a 1-minute bar opens beyond the stop while the retest limit is resting, the lab drops the
  trade (0R, `bad_geometry`) where live would likely take a small loss. It did not happen on dev.
- Live D-line uses a split entry (half at the breakout; the retest half is not sent on the
  demo). The lab's baseline is one market entry, as before.
- The lab's Nested ladder counts a level only when it is more than one tick beyond the previous
  target and rounds to the nearest tick; live counts any level beyond. The tests compare the two
  on examples, not on every signal.
- One threshold per idea was tested (0.3R, 0.5R, 4 candles). Other values are untested.
