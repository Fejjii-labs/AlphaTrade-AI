# Pre-registration: D-line baseline corrected to live, stop-after-TP1 V1-V5 re-tested (2026-12-05)

Written and committed **before the baseline change and before any run**. Nothing below changes
after a result is seen; a deviation is reported as a deviation in
`docs/strategies/dline_baseline_retest_2026-12-05.md`.

Owner decision (Sofien, 5 Dec 2026): make the lab's D-line baseline match the live bot, then
re-test the five stop-after-TP1 variants of `PREREG_stop_after_tp1_2026-12-04.md`.

## Why

The 4 Dec run compared D-line trades with a harness baseline that moves the stop to break-even
after TP1. The live bot does not: `GOVERNED_DEMO_LADDER_BREAKEVEN=false` (staging, read 5 Dec) is
passed to the one partial-exit manager that handles every demo ladder, D-line included
(`backend/src/app/services/governed_blofin_demo.py`, the `breakeven=` argument of
`GovernedDemoPartialExitManager`). Live evidence: a D-line 1h TAO short filled TP1 (15%) on 4 Dec
05:57 UTC and no stop move followed.

## What changes (the only change)

- `config.json` version 1 -> 2. New machine-read block `baseline_rules`: per family,
  `be_after_tp1` overrides the break-even flag that `build_trades.py` stored on each trade.
  D-line: `false`. Nested: `false` (already false on every stored trade; listed so it is pinned).
- Baseline D-line exits after the change = the live rules: the detector's own ladder (TP1 15%
  halfway to the structure extreme, TP2 50% at the structure extreme, TP3 20% at the latest
  higher-timeframe swing beyond TP2; TP2 70% when there is no TP3), **no stop move after any
  target**, 15% runner trailing the last 5 closed trigger candles once the last target has filled.
- Not changed: the trade sets (dev stays `ef7c37ad19a1...`, 1,128 slots: 749 Nested, 379 D-line),
  the manifest, the pass rule, the slippage levels, the periods, the candidate schema, every
  candidate file and therefore every candidate hash, every existing leaderboard row and every
  existing result file. Old rows stay as the record under config `841c1e7f54cd`.
- Because a candidate hash does not change, a re-run under the new config must not overwrite the
  old result file. From config version 2 the result files are named by the first 12 hex digits of
  SHA-256(`<candidate hash>:<config sha12>`) instead of the candidate hash (same pattern
  `<12 hex>_<set>.json`); the candidate hash and config SHA stay inside the file and on the
  leaderboard row. `stop_after_tp1_report.py` writes `stop_after_tp1_dev_extra_v2.{json,md}`.

## Same candidates, same order, same numbers

| Id | Candidate file | Hash |
|---|---|---|
| V1 | `candidates/stop-minus-half-after-tp1.json` | `18708def3f27` |
| V2 | `candidates/stop-be-on-close-beyond-tp1.json` | `daba30bbfd27` |
| V3 | `candidates/stop-be-after-tp2.json` | `7304a45b2eae` |
| V4 | `candidates/tp1-30-minus-half.json` | `de16af02ff50` |
| V5 | `candidates/tp2-time-exit-12.json` | `387827137337` |

Rules exactly as registered on 4 Dec. One consequence of the corrected baseline, stated before the
run: V1 to V4 now *add* protection to D-line (before, they replaced its break-even with something
looser), and V5 ("keeps each family's baseline stop rule") now keeps the original stop on D-line
and only adds the time exit. No new candidate, no second variant, no number sweep.

## Pass rule (fixed, unchanged)

`config.json` at 3 bps, against the corrected baseline. **Dev**: >= +0.05 R per trade over all
slots and better in both historical periods. **Holdout** (dev passers only, once each, through
`run.py` only): >= +0.05 R per trade, paired 95% interval above zero, better in >= 3 of 4 periods.
The holdout lock accepts only a passing dev row under the current (new) config. These five
candidates have now been looked at on dev twice (two baselines), so a pass is a lead for the live
demo, not proof.

## Reported

Per variant, dev, 3 bps, from `run.py` and `stop_after_tp1_report.py`: R per trade with its 95%
interval and the paired difference vs the corrected baseline for all / Nested / D-line; of trades
that reached TP1, how many ended net negative (baseline vs variant); baseline TP2/TP3 trades the
variant cut short and the R that cost; PASS/FAIL.

Report-only, no pass rule attached:
1. **New baseline vs old baseline** on D-line: R per trade with interval, paired difference, and
   how many TP1 trades ended net negative under each. Nested must be identical (checked).
2. **Entry filters the dev set does not apply** (found while reading the live code, before any
   run; they are in the trade set, which is not rebuilt here): live refuses a D-line trade whose
   stop is closer than 1.5% of the entry (`GOVERNED_DEMO_DLINE_MIN_STOP_DISTANCE_PERCENT=1.5`;
   179 of the 379 dev D-line trades are closer), and live takes Nested 15m only with the 4h trend
   (`GOVERNED_DEMO_NESTED_HTF_TREND_TIMEFRAMES=15m`; 175 of the 416 dev Nested 15m trades are
   against it or unknown). The extra report repeats the D-line and Nested rows on the "live would
   take it" subset as a sensitivity reading. The pass rule stays on all slots.

## Limits

Binance candles stand in for BloFin; funding is an estimate. The dev set's one-position-per-coin
rule was applied with the old D-line exits; with no break-even some D-line trades stay open
longer, so a few later signals in the set would have been blocked live. The set is not rebuilt
(owner rule: the fingerprint stays `ef7c37ad19a1`); the report counts those overlaps.
