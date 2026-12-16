# Pre-registration: runner rules for Nested trades (2026-12-03)

Written and committed **before any code change or run**. Nothing below is changed after a result
is seen; any deviation is reported as a deviation in
`docs/strategies/runner_rules_check_2026-12-03.md`.

## Question (from the owner)

Can the Nested runner keep more of its profit instead of letting a trade reverse on us? The
structure-stops check (`PREREG_structure_stops.md`, `docs/strategies/structure_stops_check_2026-12-03.md`)
found that structure stops after each target barely act. Only 185 of 749 Nested trades reach TP2
under the live break-even trial (291 without it). This check tests three rules for what happens
**after** the trade is well in profit.

## Fixed setting

- Harness: `research/lab` (`run.py`, fixed `config.json`, pass rule judged at 3 bps). Trade set:
  `dev` (entries 2023-11 to 2025-10), rebuilt from the README recipe; it must match SHA-256
  `ef7c37ad19a1`, otherwise nothing is run. The holdout (2020-01 to 2023-10) is built and run only
  for a variant that passes the dev bar, once per variant.
- Ladder unchanged (baseline TP prices and fractions: TP1 0.75R 15%, TP2 50%, TP3 20%, runner 15%).
  Only the stop changes.
- **Scope: Nested trades only** (`stop.families = ["nested"]`). D-line trades replay their own
  baseline exits unchanged in every variant (paired difference 0). The pass rule still averages over
  every slot of the set (the harness's fixed rule); Nested-only rows are reported too.
- **Two references**, as in the structure-stops check:
  1. **Harness baseline**: Nested with no break-even, 15% runner trails the lowest low / highest
     high of the last 5 closed trigger candles after the last target. The pass rule uses this one.
  2. **Live trial**: break-even plus costs after TP1 (`candidates/stop-be-after-tp1.json`, hash
     `0a89840ffd74`). Descriptive only: paired difference with a 95% interval, same slots, same
     costs. It does not decide pass/fail.
- **Each rule is run twice**: without break-even after TP1 (as the harness baseline) and with
  break-even plus costs after TP1 (as the live trial). That is six candidates.

## Fixed numbers shared by the rules

- **Swing trail** (R1, R2): the stop goes just beyond the most recent confirmed swing low (long) /
  swing high (short) on the named chart: pivot width 2 (two closed candles each side), searched over
  the last 120 closed candles of that chart (close time <= now; no look-ahead), stop = swing minus
  (long) / plus (short) 0.1 x Wilder ATR(14) of that chart at its last closed candle. The newest
  swing whose stop is strictly on the protective side of the latest 1-minute close is used (below
  it for a long); otherwise the next older swing; none = no move. Unlike the structure stops, the
  swing does **not** have to be formed during the trade or lie beyond the entry: it is a trail, like
  the 5-candle trail it replaces. Never loosen.
- **When the trail is evaluated**: once at the end of the 1-minute bar in which trailing starts,
  then at every close of a trigger-chart candle until the trade is closed. A stop move takes effect
  from the next minute (the harness's existing rule).
- **Chart 4x up**: 15m -> 1h, 30m -> 2h, 1h -> 4h. The 4x chart's candles close on trigger-candle
  closes, so evaluating at every trigger close sees every new 4x candle.
- Break-even = entry fill plus the round-trip fee (the harness's existing level).

## Variants (one candidate each, one dev run each)

| Id | Candidate file | Rule |
|---|---|---|
| R1 | `candidates/runner-swing-x4.json` | No break-even. After the last target, the 15% runner trails the swing trail on the **chart 4x up**, instead of the 5-candle low/high on the trigger chart. Before the last target: as the harness baseline. |
| R1-BE | `candidates/runner-swing-x4-be.json` | R1 plus break-even after TP1. |
| R2 | `candidates/runner-swing-from-tp2.json` | No break-even. Trailing starts **right after TP2 fills** (not after the last target) for everything still open (the TP3 leg and the runner), using the swing trail on the **trigger chart**. The TP3 limit order stays in place. After TP3 the runner keeps the same swing trail (no 5-candle trail). On a ladder with only two targets, TP2 is the last target, so only the trail rule changes. |
| R2-BE | `candidates/runner-swing-from-tp2-be.json` | R2 plus break-even after TP1. |
| R3 | `candidates/runner-giveback-lock.json` | No break-even. **Give-back lock**: once the trade's best open profit has reached **+2R**, the stop is never further from the best price than **50%** of that best profit: lock = entry + 0.5 x best (in price, long; mirrored for a short). Best open profit = the best 1-minute high (long) / low (short) since entry, in R of the initial risk measured from the entry price. The lock follows each new best from the next minute, in every phase (before and after the last target). The stop in force is whichever is tighter: the lock or the harness-baseline rule (initial stop, then the 5-candle runner trail). |
| R3-BE | `candidates/runner-giveback-lock-be.json` | R3 plus break-even after TP1. |

Hypotheses (one sentence each):
- R1: the 5-candle trail on the trigger chart is too tight for a runner, so trailing a confirmed
  swing on the bigger chart lets runners reach bigger moves more often than it gives back.
- R2: 35% of the position (TP3 leg plus runner) sits at the initial stop or break-even between TP2
  and TP3, so trailing from TP2 locks in profit on trades that reach TP2 and then reverse.
- R3: trades that run to +2R or more and then reverse to break-even or worse are the costliest
  give-backs; a lock that keeps half of the best open profit removes them while leaving room for the
  trade to breathe.

## Pass rule (the harness's fixed rule, unchanged)

`config.json` at 3 bps, against the harness baseline. **Dev**: >= +0.05 R per trade over all 1,128
slots and better in both historical periods. **Holdout** (only for dev passers, once each): >= +0.05
R per trade, paired 95% interval above zero, better in >= 3 of 4 periods. With six more candidates
(17 distinct dev candidates so far), a single holdout pass is a lead for the live demo, not proof.
Because only Nested trades change, +0.05 per slot means about +0.075 R per Nested trade.

## What is reported per variant (dev, 3 bps)

From the harness report: R per trade vs the harness baseline with the 95% interval, losers fixed /
winners broken, max drawdown, by period and by coin, PASS/FAIL.

From a separate read-only script (`runner_rules_report.py`, dev set only, never reads the holdout,
writes no leaderboard row), for each variant and both references:
1. R per Nested trade and the paired difference vs the harness baseline **and** vs the live trial,
   with the 95% interval (mean +/- 1.96 standard errors), all slots and Nested only.
2. The same Nested difference by period (2023-11..2024-10, 2024-11..2025-10) and by coin (BTC, ETH,
   HYPE, TAO, ZEC).
3. Max drawdown (cumulative net R by exit time), all slots and Nested only.
4. For Nested trades that reached TP2 (in that variant's own replay): their count and the
   **average R given back from the best open profit** = mean of (best open profit in R - net R).
5. Of Nested trades whose best open profit reached **+1R or more**: how many, and the share that
   **ended at or below break-even** (net R <= 0, after costs).

## Harness extension

The candidate schema cannot express these rules. A new `stop.mode = "runner"` is added in a separate,
clearly labelled commit with unit tests (authorised by the owner for this task only), with keys
`be_after_tp1` (bool), `trail` (`candles` | `swing`), `trail_tf` (`trade` | `x4`), `trail_from`
(`last` | `tp2`), `lock` (bool) and `families`. The fixed numbers above live in `replay.py`, not in
the candidate (no sweeping). It must leave every existing candidate hash and every baseline replay
unchanged (existing tests plus a new test over every logged candidate). The pass rule, `config.json`,
the trade sets and existing leaderboard rows are not touched.

## Recommendation rule (fixed now)

- Recommend a variant for a live-demo trial only if it passes dev **and** holdout.
- If none passes: recommend keeping the current runner logic, and say which direction (if any) the
  dev numbers point to, labelled as unproven.
- State separately, for the with-break-even variants, how each compares with the live trial
  (descriptive, dev only).
