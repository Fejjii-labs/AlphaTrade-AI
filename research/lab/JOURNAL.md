# Lab journal

One short entry per attempt, appended by the agent (never edited afterwards). Format:

```
## <UTC date> <candidate id> (<hash12>)
Hypothesis: <one sentence>
Dev: <diff per trade> R [<low>, <high>], periods better <n>/<m>, passed <yes/no>
Holdout: <not run | diff, interval, periods better, passed>
Note: <what it suggests; what to try or avoid next>
```

---
## 2026-12-03 filter-opposing-level-1r (e94b33edfcc4)
Hypothesis: see candidates/filter-opposing-level-1r.json
Dev: +0.023 R per trade [-0.036, +0.081], periods better 2/2, passed no; trades 1128->565, losers fixed 341, winners broken 222
Holdout: not run (did not pass dev)
Note: Positive in both periods but below the bar (+0.023R), interval spans zero. Skips 563 trades (341 losers, +363R avoided; 222 winners, -338R lost), halving the trade count. The 4h-level distance filter looks like the more promising lead, but unproven.

## 2026-12-03 filter-trend-4h (05caadabdea9)
Hypothesis: see candidates/filter-trend-4h.json
Dev: +0.018 R per trade [-0.036, +0.071], periods better 2/2, passed no; trades 1128->691, losers fixed 263, winners broken 174
Holdout: not run (did not pass dev)
Note: Positive in both periods but below the bar (+0.018R) and the interval spans zero. It skips 437 trades: 263 losers (+278R avoided) and 174 winners (-258R lost), so the gain is a small net of two large numbers.

## 2026-12-03 legs-front-loaded (bddc6984541b)
Hypothesis: see candidates/legs-front-loaded.json
Dev: -0.009 R per trade [-0.025, +0.008], periods better 0/2, passed no; trades 1128->1080, losers fixed 160, winners broken 348
Holdout: not run (did not pass dev)
Note: Slightly negative: banking more early does not help; the runner and TP3 legs carry the profit on winners.

## 2026-12-03 stop-be-after-tp1 (0a89840ffd74)
Hypothesis: see candidates/stop-be-after-tp1.json
Dev: -0.024 R per trade [-0.060, +0.011], periods better 0/2, passed no; trades 1128->1128, losers fixed 143, winners broken 118
Holdout: not run (did not pass dev)
Note: Hurts: more winners broken than losers fixed; Nested's wide TP1 means price often comes back through entry after TP1 and the fee-padded break-even stops it. Avoid break-even rules tied to TP1 on Nested.

## 2026-12-03 stop-be-at-1r (68b9e220cc5e)
Hypothesis: see candidates/stop-be-at-1r.json
Dev: -0.041 R per trade [-0.086, +0.004], periods better 0/2, passed no; trades 1128->1128, losers fixed 139, winners broken 114
Holdout: not run (did not pass dev)
Note: Worst of the six: stopping at break-even after +1R cuts more winners than it saves. Do not try nearby x values (that would be a sweep).

## 2026-12-03 tp-swing-1h-bounded (51d3284f235c)
Hypothesis: see candidates/tp-swing-1h-bounded.json
Dev: +0.010 R per trade [-0.054, +0.075], periods better 1/2, passed no; trades 1128->866, losers fixed 214, winners broken 252
Holdout: not run (did not pass dev)
Note: Small positive, interval spans zero, better in only 1 of 2 periods. 262 trades are refused by the live checks when targets move closer (1128 to 866: 147 losers, 115 winners), so part of the gain is trade selection, not exits.

(Entries above are the six seed candidates, run by the maintainer to start the leaderboard. Holdout trials so far: 0.)

## 2026-12-03 stop-struct-swing-trade (434877d9e505) - S1, PREREG_structure_stops.md
Hypothesis: see candidates/stop-struct-swing-trade.json (break-even after TP1, then stop to the last trigger-timeframe swing formed during the trade, 0.1 ATR buffer, after each target; Nested only)
Dev: -0.024 R per trade [-0.060, +0.011], periods better 0/2, passed no; trades 1128->1128, losers fixed 143, winners broken 119
Holdout: not run (did not pass dev)
Note: Identical to break-even after TP1 (vs live trial -0.000 R/trade). A swing exists at only 26 of 427 TP1 fills (median 5.5 candles after entry) and 62 of 171 TP2 fills; by then 35% is left and the 5-candle trail takes over.

## 2026-12-03 stop-struct-swing-htf (5e80be129058) - S2
Hypothesis: as S1 on the chart 4x up
Dev: -0.024 R per trade [-0.060, +0.011], periods better 0/2, passed no; trades 1128->1128, losers fixed 143, winners broken 118
Holdout: not run (did not pass dev)
Note: Even rarer than S1 (1 of 427 TP1 fills, 15 of 172 TP2 fills): no effect vs the live trial (+0.000).

## 2026-12-03 stop-struct-step-lock (f1b81ea48562) - S3
Hypothesis: break-even after TP1, stop to TP1 after TP2 and to TP2 after TP3
Dev: -0.028 R per trade [-0.065, +0.008], periods better 0/2, passed no; trades 1128->1128, losers fixed 143, winners broken 147
Holdout: not run (did not pass dev)
Note: The only structure rule that acts on almost every TP2 (171/172), and it hurts: vs live trial -0.006 R/trade Nested, 29 winners cut (-15.6R), no loser saved. Lowest give-back on winners (1.14R vs 1.32R) but less kept in total.

## 2026-12-03 stop-struct-range (34e5b9febc16) - S4
Hypothesis: break-even after TP1, stop beyond the last 6+ candle range under 1.5 ATR, else S1
Dev: -0.023 R per trade [-0.058, +0.012], periods better 0/2, passed no; trades 1128->1128, losers fixed 143, winners broken 118
Holdout: not run (did not pass dev)
Note: vs live trial +0.002 R/trade Nested [+0.001, +0.003]: a real but negligible gain (+1.5R over 749 trades).

## 2026-12-03 stop-struct-no-be-swing-from-tp2 (fc7429c4bd1e) - S5, control for the break-even trial
Hypothesis: no break-even after TP1, S1 swing stop from TP2 on
Dev: +0.001 R per trade [-0.004, +0.005], periods better 1/2, passed no; trades 1128->1128, losers fixed 0, winners broken 7
Holdout: not run (did not pass dev)
Note: Same as the harness baseline (the structure part does almost nothing). Vs the live trial (break-even after TP1): +0.038 R per Nested trade [-0.015, +0.090], better in both periods, +28.3R; the break-even trial is the lever, not structure. Unproven (interval spans zero), consistent with stop-be-after-tp1.

(Holdout trials so far: 0. Dev trials: 11 distinct candidates.)

## 2026-12-03 runner-swing-x4 (84acc7d4b98e) - R1
Hypothesis: see candidates/runner-swing-x4.json (no break-even; after the last target the 15% runner trails the last confirmed swing on the chart 4x up, 0.1 ATR buffer; Nested only)
Dev: -0.001 R per trade [-0.010, +0.008], periods better 0/2, passed no; trades 1128->1128, losers fixed 0, winners broken 162
Holdout: not run (did not pass dev)
Note: Runners stay open longer and see bigger peaks (TP2 trades: best 4.62R vs 3.33R) but give it back (kept 1.49R vs 1.50R). The runner is only 15%, so the trail choice barely moves R per trade.

## 2026-12-03 runner-swing-x4-be (17d131f9ddee) - R1-BE
Hypothesis: R1 plus break-even after TP1 (as the live trial)
Dev: -0.025 R per trade [-0.061, +0.011], periods better 0/2, passed no; trades 1128->1128, losers fixed 143, winners broken 217
Holdout: not run (did not pass dev)
Note: Same as the live trial (vs live -0.001 R per Nested trade). The break-even sets the result, not the runner trail.

## 2026-12-03 runner-swing-from-tp2 (2ddf88602b84) - R2
Hypothesis: see candidates/runner-swing-from-tp2.json (no break-even; from TP2 the open TP3 leg and runner trail the last confirmed trigger-chart swing)
Dev: +0.002 R per trade [-0.010, +0.013], periods better 1/2, passed no; trades 1128->1128, losers fixed 0, winners broken 196
Holdout: not run (did not pass dev)
Note: Noise: worse in 2023-11..2024-10 (-0.024 per Nested trade), better in 2024-11..2025-10 (+0.021). TP2 give-back unchanged (1.85R vs 1.83R).

## 2026-12-03 runner-swing-from-tp2-be (320a2892c97e) - R2-BE
Hypothesis: R2 plus break-even after TP1
Dev: -0.023 R per trade [-0.059, +0.013], periods better 0/2, passed no; trades 1128->1128, losers fixed 143, winners broken 228
Holdout: not run (did not pass dev)
Note: vs live trial +0.002 R per Nested trade [-0.008, +0.011]: no real difference.

## 2026-12-03 runner-giveback-lock (6944c2bac534) - R3
Hypothesis: see candidates/runner-giveback-lock.json (no break-even; once best open profit reaches +2R the stop keeps 50% of it)
Dev: -0.009 R per trade [-0.026, +0.008], periods better 0/2, passed no; trades 1128->1128, losers fixed 7, winners broken 55
Holdout: not run (did not pass dev)
Note: Lowest give-back on TP2 trades (1.48R vs 1.83R) but keeps less (1.44R vs 1.50R): 55 winners cut (-43.7R) to save 7 losers (+12.4R); 15 fewer trades reach TP2. Avoid tighter-lock variants: the cost is cut winners.

## 2026-12-03 runner-giveback-lock-be (355e6435565c) - R3-BE
Hypothesis: R3 plus break-even after TP1
Dev: -0.029 R per trade [-0.065, +0.007], periods better 0/2, passed no; trades 1128->1128, losers fixed 143, winners broken 145
Holdout: not run (did not pass dev)
Note: The worst of the six; vs live trial -0.007 R per Nested trade. Third independent dev reading that break-even after TP1 costs about -0.035 R per Nested trade (unproven: intervals span zero).

(Holdout trials so far: 0. Dev trials: 17 distinct candidates.)

## 2026-12-03 runner-legs-bigger (10f88234172c) - A (PREREG_exit_ideas_2026-12-03.md)
Hypothesis: Nested legs 15/35/20 with a 30% runner keep more of the rare big moves than the 15% less banked at TP2 costs
Dev: +0.026 R per trade [-0.012, +0.064], periods better 2/2, passed no; trades 1128->790, losers fixed 202, winners broken 227
Holdout: not run (did not pass dev)
Note: Not a runner effect. The live pre-trade checks count the unpriced runner as zero reward, so they refuse 338 of 749 Nested trades with a 30% runner; those averaged -0.091 R in the baseline (+30.8 R avoided). On the 411 trades still taken the bigger runner changes R by -0.003 per trade [-0.021, +0.015]. Positive only in 2023-11..2024-10 (+0.094 per Nested trade), zero in 2024-11..2025-10. Avoid reading this as "bigger runner helps".

## 2026-12-03 runner-atr-trail (adf6f95a23cd) - B
Hypothesis: a 3 x ATR(14) trail from the best price since entry keeps runners in trends better than the 5-candle trail
Dev: +0.002 R per trade [-0.002, +0.006], periods better 2/2, passed no; trades 1128->1128, losers fixed 0, winners broken 150
Holdout: not run (did not pass dev)
Note: Acts on all 251 runners, but the runner is 15%: +2.4 R over 749 Nested trades. Runners see higher peaks (TP2 trades best 3.57 vs 3.33 R) and give it back (kept 1.50 vs 1.50).

## 2026-12-03 runner-ext-half (502d93187eba) - C
Hypothesis: banking half the runner at the 1.618 extension of the Nested impulse keeps profit the trail gives back
Dev: +0.001 R per trade [-0.001, +0.002], periods better 2/2, passed no; trades 1128->1128, losers fixed 0, winners broken 19
Holdout: not run (did not pass dev)
Note: Extension reproduced for all 749 Nested trades (file sha 48b0b23bb365); beyond the last target on 172 runners, filled on 64. 7.5% of the position: +0.9 R in total.

## 2026-12-03 runner-time-stop (a45187900081) - D
Hypothesis: a runner with no new best for 12 closed trigger candles is stalling, so closing it gives back less than the 5-candle trail
Dev: +0.000 R per trade [+0.000, +0.001], periods better 2/2, passed no; trades 1128->1128, losers fixed 0, winners broken 2
Holdout: not run (did not pass dev)
Note: Almost never acts (13 runners): the 5-candle trail nearly always closes a stalled runner before 12 candles pass. Fourth and fifth dev readings that the runner rule barely moves R per trade at a 15% runner; stop testing runner trails.

(Holdout trials so far: 0. Dev trials: 21 distinct candidates.)

## 2026-12-04 stop-after-TP1 V1-V5: NOT RUN (no data in this session)
Pre-registered in `PREREG_stop_after_tp1_2026-12-04.md` (pushed before any change). Harness extension
committed separately with unit tests. No dev or holdout run: the data folder (`klines/`, `klines1m/`,
`funding/`, `trades/` with the dev set `ef7c37ad19a1`) is not in this container, and tonight's rule
allows no network except git, so the set could not be rebuilt from `data.binance.vision`. No
leaderboard row was written. The candidates below are ready to run unchanged in a session that has
the data (`run.py --set dev`, then `stop_after_tp1_report.py`).
- V1 stop-minus-half-after-tp1 (18708def3f27): Dev not run; Holdout not run.
- V2 stop-be-on-close-beyond-tp1 (daba30bbfd27): Dev not run; Holdout not run.
- V3 stop-be-after-tp2 (7304a45b2eae): Dev not run; Holdout not run.
- V4 tp1-30-minus-half (de16af02ff50): Dev not run; Holdout not run.
- V5 tp2-time-exit-12 (387827137337): Dev not run; Holdout not run.
Note: no result tonight. The closest earlier dev reading (stop-be-after-tp1, 0a89840ffd74: -0.024 R
per trade [-0.060, +0.011], 0/2 periods better) suggests, unproven, that break-even right after TP1
costs R; V1-V5 test softer versions of that. D-line's harness baseline already has break-even after TP1 (not
OFF as the owner's brief assumes); V1-V4 replace it, V5 keeps it.

(Holdout trials so far: 0. Dev trials: 21 distinct candidates; 5 more pre-registered, not run.)

## 2026-12-04 stop-after-TP1 V1-V5: dev results (run 2026-12-05 by the parent session)
The candidates registered above were run unchanged on dev `ef7c37ad19a1` (1,128 slots) at 3 bps.
- V1 stop-minus-half-after-tp1 (18708def3f27): Dev +0.004 R per trade, FAIL; Holdout not run.
- V2 stop-be-on-close-beyond-tp1 (daba30bbfd27): Dev -0.016, 0/2 periods, FAIL; Holdout not run.
- V3 stop-be-after-tp2 (7304a45b2eae): Dev +0.014, FAIL; Holdout not run.
- V4 tp1-30-minus-half (de16af02ff50): Dev +0.024, FAIL; Holdout not run.
- V5 tp2-time-exit-12 (387827137337): Dev -0.049, 0/2 periods, FAIL; Holdout not run.
Note: protecting the trade after TP1 trades losers-after-TP1 for winners cut short; none beats the
live exits by the bar. Nested TP1-then-negative: 143 of 434 at baseline; V2 56 (but 81 TP2/TP3
trades cut, -116R). D-line baseline in the harness has break-even ON while live has it OFF:
D-line comparisons are against a non-live baseline (owner decision needed to change config).

(Holdout trials so far: 0. Dev trials: 26 distinct candidates.)

## 2026-12-05 D-line baseline corrected to live (config version 2), stop-after-TP1 V1-V5 re-run
Owner-approved harness change (Sofien, 5 Dec), pre-registered in
`PREREG_dline_baseline_retest_2026-12-05.md` before the change and before any run. `config.json`
version 1 -> 2 (`841c1e7f54cd` -> `21aa7b93c4b2`): the D-line baseline no longer moves the stop to
break-even after TP1, as live (`GOVERNED_DEMO_LADDER_BREAKEVEN=false` applies to every demo
ladder). Trade set unchanged (`ef7c37ad19a1`), candidate hashes unchanged, earlier rows and result
files untouched (new result files are named by candidate and config). With the old config the
changed code reproduces the stored 4 Dec V1 result exactly.
Baseline, new vs old, D-line 379 trades at 3 bps: -0.008 -> +0.050 R per trade, paired +0.059
[-0.032, +0.149], +22.3R; TP1 trades ending net negative 0 -> 53 of 159. Nested identical. All
trades: -0.034 -> -0.014 R per trade.
The same five candidates, unchanged, against the new baseline (dev, 3 bps):
- V1 stop-minus-half-after-tp1 (18708def3f27): Dev -0.015 R per trade [-0.047, +0.016], periods better 0/2, passed no; Holdout not run.
- V2 stop-be-on-close-beyond-tp1 (daba30bbfd27): Dev -0.036 [-0.073, +0.001], 0/2, passed no; Holdout not run.
- V3 stop-be-after-tp2 (7304a45b2eae): Dev -0.005 [-0.017, +0.007], 0/2, passed no; Holdout not run.
- V4 tp1-30-minus-half (de16af02ff50): Dev +0.004 [-0.037, +0.044], 1/2, passed no; Holdout not run.
- V5 tp2-time-exit-12 (387827137337): Dev -0.061 [-0.102, -0.021], 0/2, passed no; Holdout not run.
Note: the D-line gains of 4 Dec (V1 +0.047, V3 +0.043, V4 +0.037 per D-line trade) came from
replacing a break-even that live does not have. Against the live exits every variant is negative
on D-line (V1 -0.012, V2 -0.045, V3 -0.016, V4 -0.022, V5 -0.063). Protecting after TP1 still
costs more in winners cut short than it saves; stop testing stop-after-TP1 rules on this set.
Found while reading the live code, not fixed because they are in the trade set: live refuses
D-line stops closer than 1.5% (179 of 379 dev D-line trades), takes Nested 15m only with the 4h
trend (175 of 416 are not), and reads Nested higher-timeframe swings from about 64 candles, not
120 (about 181 of 749 ladders would differ). Owner decision needed on rebuilding the set.
Details: `docs/strategies/dline_baseline_retest_2026-12-05.md`.

(Holdout trials so far: 0. Dev trials: 26 distinct candidates; these five have now been run on dev
under two baselines.)

## 2026-12-05 Trade sets v2 (live entry rules, config version 3), fourteen candidates re-run on dev v2
Owner-approved harness change (Sofien, 5 Dec), pre-registered in `PREREG_trade_set_v2_2026-12-05.md`
before any set was built and before any run. `config.json` version 2 -> 3 (`21aa7b93c4b2` ->
`6865e4e3e92f`): the sets are now `dev_v2.json` (`deda70d865ee`, 795 slots: 651 Nested, 144 D-line)
and `holdout_v2.json` (`5e48eeb3d089`, 985 trades: 772 Nested, 213 D-line; locked, counts only,
never run or read). New entry rules, as live: D-line stop at least 1.5% away, Nested 15m only with
the 4h trend, Nested TP2/TP3 swings from the 256 trigger candles, one position per coin across
both families with the live exits. The v1 set `ef7c37ad19a1`, its 31 rows and its result files are
untouched (`results/V1_RECORD.sha256`); fingerprints are registered in `trade_sets.json`.
Baseline (live exits, 3 bps), v1 -> v2: all -0.014 [-0.103, +0.075] -> +0.010 [-0.089, +0.109];
Nested -0.047 -> -0.018 [-0.121, +0.084]; D-line +0.050 -> +0.139 [-0.150, +0.429]. Intervals
overlap: not distinguishable.
The same candidates, unchanged, on dev v2 (795 slots, 3 bps):
- stop-be-after-tp1 (0a89840ffd74): Dev -0.057 R per trade [-0.111, -0.004], periods better 0/2, passed no; Holdout not run.
- V1 stop-minus-half-after-tp1 (18708def3f27): Dev -0.033 [-0.071, +0.005], 0/2, passed no; Holdout not run.
- V2 stop-be-on-close-beyond-tp1 (daba30bbfd27): Dev -0.032 [-0.076, +0.012], 0/2, passed no; Holdout not run.
- V3 stop-be-after-tp2 (7304a45b2eae): Dev -0.007 [-0.019, +0.005], 0/2, passed no; Holdout not run.
- V4 tp1-30-minus-half (de16af02ff50): Dev +0.005 [-0.043, +0.054], 1/2, passed no; Holdout not run.
- V5 tp2-time-exit-12 (387827137337): Dev -0.058 [-0.105, -0.011], 0/2, passed no; Holdout not run.
- R1 runner-swing-x4 (84acc7d4b98e): Dev +0.006 [-0.008, +0.020], 1/2, passed no; Holdout not run.
- R2 runner-swing-from-tp2 (2ddf88602b84): Dev -0.004 [-0.022, +0.013], 0/2, passed no; Holdout not run.
- R3 runner-giveback-lock (6944c2bac534): Dev -0.025 [-0.048, -0.001], 0/2, passed no; Holdout not run.
- S1 stop-struct-swing-trade (434877d9e505): Dev -0.043 [-0.090, +0.005], 0/2, passed no; Holdout not run.
- S2 stop-struct-swing-htf (5e80be129058): Dev -0.042 [-0.090, +0.005], 0/2, passed no; Holdout not run.
- S3 stop-struct-step-lock (f1b81ea48562): Dev -0.049 [-0.097, +0.000], 0/2, passed no; Holdout not run.
- S4 stop-struct-range (34e5b9febc16): Dev -0.040 [-0.088, +0.007], 0/2, passed no; Holdout not run.
- S5 stop-struct-no-be-swing-from-tp2 (fc7429c4bd1e): Dev -0.001 [-0.006, +0.004], 1/2, passed no; Holdout not run.
Note: the earlier "none passed" holds on live-matching trades. Break-even after TP1 is now clearly
negative in both families (Nested -0.051, D-line -0.085), which supports the live setting. Avoid
further stop-after-TP1, structure-stop and give-back variants. Not modelled (reasons in the
pre-registration): liquidation buffer, grade gate, account-state and order-book gates. From now
on runs use the v2 sets; an idea tried only on v1 may be tried again and counts as a trial.
Details: `docs/strategies/trade_set_v2_2026-12-05.md`, `results/trade_set_v2_dev.md`.

(Holdout trials so far: 0. Dev trials: 26 distinct candidates; fourteen of them now also on dev v2.)

## 2026-12-05 Trade sets v2 corrected after review (4h trend needs 150 closed candles); fourteen candidates re-run
The entry above was written on the first build of set version 2. An independent review found that
it allowed Nested 15m with 51 to 149 closed 4h candles; live needs 150. Corrected before merge and
before any holdout use (`PREREG_trade_set_v2_2026-12-05.md`, Amendment 1). The sets are now
`dev_v2.json` `ceb1939b66e6` (791 slots: 647 Nested, 144 D-line) and `holdout_v2.json`
`481647ac3bc4` (980 trades: 767 Nested, 213 D-line; locked, counts only, never run or read);
config `70c8b0e23495` (version 3). The first build (dev `deda70d865ee`, holdout `5e48eeb3d089`,
config `6865e4e3e92f`) is superseded: its 14 dev rows were only on the branch and were replaced;
the numbers in the entry above are superseded by the ones below (they differ in the third decimal).
Baseline (live exits, 3 bps), v1 -> v2: all -0.014 [-0.103, +0.075] -> +0.005 [-0.094, +0.105];
Nested -0.047 -> -0.024 [-0.127, +0.078]; D-line +0.050 -> +0.139 [-0.150, +0.429].
The same candidates, unchanged, on dev v2 `ceb1939b66e6` (791 slots, 3 bps):
- stop-be-after-tp1 (0a89840ffd74): Dev -0.057 R per trade [-0.111, -0.003], periods better 0/2, passed no; Holdout not run.
- V1 stop-minus-half-after-tp1 (18708def3f27): Dev -0.034 [-0.071, +0.004], 0/2, passed no; Holdout not run.
- V2 stop-be-on-close-beyond-tp1 (daba30bbfd27): Dev -0.033 [-0.077, +0.011], 0/2, passed no; Holdout not run.
- V3 stop-be-after-tp2 (7304a45b2eae): Dev -0.007 [-0.020, +0.005], 0/2, passed no; Holdout not run.
- V4 tp1-30-minus-half (de16af02ff50): Dev +0.007 [-0.042, +0.056], 1/2, passed no; Holdout not run.
- V5 tp2-time-exit-12 (387827137337): Dev -0.057 [-0.104, -0.010], 0/2, passed no; Holdout not run.
- R1 runner-swing-x4 (84acc7d4b98e): Dev +0.007 [-0.007, +0.020], 1/2, passed no; Holdout not run.
- R2 runner-swing-from-tp2 (2ddf88602b84): Dev -0.004 [-0.021, +0.013], 0/2, passed no; Holdout not run.
- R3 runner-giveback-lock (6944c2bac534): Dev -0.025 [-0.049, -0.001], 0/2, passed no; Holdout not run.
- S1 stop-struct-swing-trade (434877d9e505): Dev -0.042 [-0.090, +0.005], 0/2, passed no; Holdout not run.
- S2 stop-struct-swing-htf (5e80be129058): Dev -0.042 [-0.089, +0.006], 0/2, passed no; Holdout not run.
- S3 stop-struct-step-lock (f1b81ea48562): Dev -0.047 [-0.096, +0.001], 0/2, passed no; Holdout not run.
- S4 stop-struct-range (34e5b9febc16): Dev -0.040 [-0.088, +0.007], 0/2, passed no; Holdout not run.
- S5 stop-struct-no-be-swing-from-tp2 (fc7429c4bd1e): Dev -0.001 [-0.006, +0.004], 1/2, passed no; Holdout not run.
Note: no pass or fail changed; the conclusions of the entry above stand. Also from the review:
`run.py` runs only the registered current config and opens a locked set only with the lab's own
leaderboard; a re-run on another trade set now counts as another dev trial.

(Holdout trials so far: 0. Dev trials: 40 = 26 distinct candidates, 14 of them also on dev v2;
the superseded first build of v2 was a further look at these 14.)

## 2026-12-05 Nightly loop: entries and target placement on dev v2 (`ceb1939b66e6`, config `70c8b0e23495`)
Pre-registered and pushed before any run (`docs/strategies/research_loop_2026-12-05.md`, commit
008b58d). The brief's three ideas cannot be expressed in the frozen schema, so none was run as an
approximation: a minimum TP1-TP2 gap (no rule spaces targets), an entry-distance cap past the
break level or a retest entry (no break-level field, no entry rule), and the trades the 1:1
planned reward check refused (they are not in the fixed set). Owner ideas: none tonight. N = 3.

## 2026-12-05 filter-opposing-level-1r (e94b33edfcc4), re-run on dev v2
Hypothesis: see candidates/filter-opposing-level-1r.json (unchanged v1 file; skip when the nearest 4h swing ahead is closer than 1R)
Dev: +0.028 R per trade [-0.042, +0.097], periods better 1/2, passed no; trades 791->365, losers skipped 273 (+279.3R), winners skipped 153 (-257.6R)
Holdout: not run (did not pass dev)
Note: v1 +0.023 in both periods; v2 +0.081 in the first year and -0.010 in the second. Skips 54% of trades for a small net of two large numbers; ZEC and HYPE carry the gain (+36R), TAO and BTC give some back. Not a lead on its own.

## 2026-12-05 tp-swing-1h-bounded (51d3284f235c), re-run on dev v2
Hypothesis: see candidates/tp-swing-1h-bounded.json (unchanged v1 file; targets at successive 1h swings, 0.75R-3R)
Dev: -0.015 R per trade [-0.089, +0.060], periods better 0/2, passed no; trades 791->622 (169 fail the live checks), losers fixed 152, winners broken 148 (-257.5R)
Holdout: not run (did not pass dev)
Note: Nearest-1h-swing targets fail the 1:1 planned reward check on 21% of trades (91 of 144 D-line) and cost D-line -0.120R per trade. Avoid nearer, swing-based targets.

## 2026-12-05 tp-fixed-075-15-3 (cedda95ecee3)
Hypothesis: see candidates/tp-fixed-075-15-3.json (fixed TP1 0.75R / TP2 1.5R / TP3 3R, legs 15/50/20)
Dev: -0.036 R per trade [-0.076, +0.003], periods better 0/2, passed no; trades 791->791, losers fixed 109 (+55.2R), winners broken 161 (-124.7R)
Holdout: not run (did not pass dev)
Note: Win rate rises 37.2% -> 41.7% but net R falls 28.5R; capping TP2 at 1.5R cuts winners more than it saves losers, worst on D-line (-0.114) and BTC. The level-based targets earn their place; avoid tighter fixed ladders.

(Holdout trials so far: 0. Dev trials: 43 = 27 distinct candidates; 17 on dev v2.)
Harness note (not fixed; agents do not edit tests): after these runs `research/lab/tests/test_export_web_runs.py::test_an_older_run_of_a_rerun_candidate_gets_no_file` fails (187 of 188 lab and export tests pass). It copies the real `leaderboard.csv` and assumes the candidate in its first row, `filter-opposing-level-1r`, has exactly one earlier run. Tonight's legitimate v2 re-run gives it a second stored run (`[True, False, False]` against `[True, False]`). The test passes on `main`. The owner or maintainer should decide whether the test should pin its own fixture row.

## 2026-12-06 entry and target-placement ideas on dev v2 (pre-registered: PREREG_entry_targets_2026-12-06.md)
Owner brief (Sofien, 6 Dec): extend the lab so it can test entry and target-placement ideas, then test the three ideas the 5 Dec loop could not express. Harness extension (maintainer work, owner-approved): a registered side file with the break level, confirmation close and ladder levels of every trade (`0482c9fc6b34`), and a registered companion set of the 1,251 dev signals the live 1:1 planned-reward check refused (`6f09cac1c2ff`). Dev v2 `ceb1939b66e6`, holdout v2 `481647ac3bc4` and config `70c8b0e23495` are unchanged; the 17 stored dev v2 results were reproduced exactly before any run. Four candidates, fixed numbers, one run each. Owner ideas from the app: none (these came by brief, so no idea links).

## 2026-12-06 tp2-gap-03r (41c766095b07)
Hypothesis: see candidates/tp2-gap-03r.json (a level less than 0.3R beyond TP1 is not used as TP2; applied before the 1:1 check, so refused signals whose new ladder passes are taken)
Dev: -0.008 R per trade [-0.048, +0.032] over 1,202 slots, periods better 0/2, passed no; trades 791->944 (411 refused signals admitted: 245 taken, 166 blocked by an open position; 92 set trades displaced)
Holdout: not run (did not pass dev)
Note: Only 10 of the 791 set trades have a TP2 under 0.3R beyond TP1 (the 1:1 check already refuses the others); moving their TP2 gave +5.7R on those 10 (3 winners better, 3 worse), too few to read. The 245 admitted trades lost 19.7R (-0.08R each) and max drawdown rose from 37.5R to 65.6R. The close-TP2 signals are not good trades with a bad ladder; avoid admitting them.

## 2026-12-06 entry-far-skip-05r (2f973a6a867c)
Hypothesis: see candidates/entry-far-skip-05r.json (skip a trade whose confirmation candle closed more than 0.5R past the break level)
Dev: -0.012 R per trade [-0.034, +0.011], periods better 1/2, passed no; trades 791->745, losers skipped 24 (+24.9R), winners skipped 22 (-34.2R)
Holdout: not run (did not pass dev)
Note: The 46 stretched entries are better than the average trade, not worse (net +9.3R, about +0.20R each against +0.005R for all). Nested pays (-11.7R on 38 trades); D-line gains a little (+2.4R on 8). An entry-distance cap at 0.5R points the wrong way; avoid.

## 2026-12-06 entry-far-retest-05r-n4 (f84c0327a98f)
Hypothesis: see candidates/entry-far-retest-05r-n4.json (for the same trades, a limit at the break level that fills only on a retest within 4 candles)
Dev: -0.013 R per trade [-0.035, +0.009], periods better 1/2, passed no; trades 791->748 (of 46: 36 never retested, 7 failed the entry rules at the tighter stop, 3 traded)
Holdout: not run (did not pass dev)
Note: In practice the same as skipping: strong breaks rarely come back within 4 candles, and when they do the stop is usually too close to the level (4 failed the live pre-trade checks, 3 the D-line 1.5% stop rule). The 3 retest trades changed nothing measurable. Avoid.

## 2026-12-06 planned-reward-next-level (53fc45819ede)
Hypothesis: see candidates/planned-reward-next-level.json (take a refused signal when the 1:1 check passes on the next level; TP2 stays at the first level)
Dev: -0.028 R per trade [-0.060, +0.004] over 1,155 slots, periods better 0/2, passed no; trades 791->937 (364 admitted: 214 taken, 150 blocked; 68 set trades displaced)
Holdout: not run (did not pass dev)
Note: The 214 admitted trades lost 31.3R (-0.15R each; admitted slots -0.086 [-0.168, -0.004]); the set trades barely moved (-1.1R). Worse than the gap rule because TP2 stays at the close level. The 1:1 check is refusing trades that lose: keep it as it is.

(Holdout trials so far: 0. Dev trials: 47 = 31 distinct candidates; 21 on dev v2.)

## 2026-12-06 Nightly loop: which setups to take, on dev v2 (`ceb1939b66e6`, config `70c8b0e23495`)
Pre-registered and pushed before any run (`docs/strategies/research_loop_2026-12-06.md`, commit on
`claude/research-loop-2026-12-06`). Dev v2 rebuilt from the public archive; the build printed the
registered fingerprint. Owner ideas: none tonight, so N = 3. No entry/target option used, so the
companion files were not built. All three are skip filters, so each can gain at most the net R of
the trades it removes; the bar needs about 40R.

## 2026-12-06 skip-stage-n3-plus (84ceed00fc03)
Hypothesis: see candidates/skip-stage-n3-plus.json (skip Nested stage N3 and later)
Dev: +0.018 R per trade [-0.014, +0.050], periods better 2/2, passed no; trades 791->684, losers skipped 70 (+71.6R), winners skipped 37 (-57.3R)
Holdout: not run (did not pass dev)
Note: The cleanest of the three (losers fixed outnumber winners broken almost 2:1, max drawdown 37.5R -> 26.4R), but +14.3R in total is far below the bar and the second year gains only +1.6R. Late-stage Nested setups are weak, not a source of 40R. Do not narrow it to N3 alone after the fact.

## 2026-12-06 skip-tf-30m (59a9ecaf1e9e)
Hypothesis: see candidates/skip-tf-30m.json (skip the 30m timeframe; Nested only)
Dev: +0.024 R per trade [-0.026, +0.075], periods better 2/2, passed no; trades 791->548, losers skipped 154 (+157.5R), winners skipped 89 (-138.2R)
Holdout: not run (did not pass dev)
Note: Better in both years (+11.1R / +8.2R) and max drawdown 37.5R -> 22.8R, but it removes 31% of trades for +19.3R; ZEC and HYPE carry the gain (+30.7R) while BTC and ETH lose 13.0R. A weak lead, not a pass.

## 2026-12-06 filter-vol-max-67 (e168457d49bd)
Hypothesis: see candidates/filter-vol-max-67.json (skip when 1h ATR% is above its 67th percentile of 720 hours, or unknown)
Dev: +0.018 R per trade [-0.043, +0.079], periods better 1/2, passed no; trades 791->451, losers skipped 217 (+216.0R), winners skipped 123 (-201.7R)
Holdout: not run (did not pass dev)
Note: First year +23.0R, second year -8.7R; it also costs D-line -6.8R. It removes 43% of trades for a small net of two large numbers. Avoid volatility caps.

(Holdout trials so far: 0. Dev trials: 50 = 34 distinct candidates; 24 on dev v2.)
Harness note (not fixed; agents do not edit tests or harness files): `research/lab/tests/test_entry_extension.py::test_the_planned_reward_check_is_the_live_one_at_the_lines_the_build_cites` fails, on `main` too, before tonight's files: `services/governed_blofin_demo.py:1688` no longer holds `planned_reward_risk(revised)`, so the live line `build_entry.py` cites has moved. It does not affect tonight's runs (no entry option used). The maintainer should update the citation.

## 2026-12-07 Nightly loop: coins, on dev v2 (`ceb1939b66e6`, config `70c8b0e23495`)
Pre-registered and pushed before any run (`docs/strategies/research_loop_2026-12-07.md`, branch
`claude/research-loop-2026-12-07`). Dev v2 rebuilt from the public archive; the build printed the
registered fingerprint. Owner ideas: none tonight (0 in the export), so N = 3; one candidate
used, `skip-coins-zec-hype` (skip ZECUSDT and HYPEUSDT), expected about +0.039R per trade,
below the bar. Slots 2 and 3 left unused: no other group the harness can filter lost more than
about 20R on dev v2, and a skip filter's result is that arithmetic (reasons in the doc).

## 2026-12-07 skip-coins-zec-hype (7609d57d2ac9)
Hypothesis: see candidates/skip-coins-zec-hype.json (skip every trade on ZECUSDT and HYPEUSDT)
Dev: +0.039 R per trade [-0.018, +0.096], periods better 2/2, passed no; trades 791->517, losers skipped 185 (+187.7R), winners skipped 89 (-156.6R)
Holdout: not run (did not pass dev)
Note: Exactly the pre-registered arithmetic (+31.1R: HYPE +18.6, ZEC +12.5); better in both years (+15.8 / +15.2) and max drawdown 37.5R -> 24.3R, but it drops 35% of the trades and stays under the bar. The gain sits in Nested 30m (+30.7R). The strongest setup-selection result on v2 so far and still not a pass; with HYPE only in year 2 it is not a lead for a rule, at most an owner decision to watch on the demo.

(Holdout trials so far: 0. Dev trials: 51 = 35 distinct candidates; 25 on dev v2.)
Harness note (unchanged from 6 Dec, not fixed; agents do not edit tests): `test_entry_extension.py::test_the_planned_reward_check_is_the_live_one_at_the_lines_the_build_cites` still fails (201 passed, 1 skipped, 1 failed); the cited live line moved. Tonight's run uses no entry option.

## 2026-12-08 Nightly loop: owner exit study and entry ideas, on dev v2 (`ceb1939b66e6`, config `70c8b0e23495`)
Owner-confirmed one-off (Sofien, 7 and 8 Dec), pre-registered and pushed before any run
(`PREREG_exit_study_2026-12-08.md`, commit `c708bef` on `claude/research-loop-2026-12-08`). Dev v2
rebuilt from the public archive (the build printed `ceb1939b66e6`); companions rebuilt
(`0482c9fc6b34`, `6f09cac1c2ff`). Owner ideas from the app: none (export: 0), so no idea links or
outcomes. Harness extended for the study in its own commit (`343323e`: `tp3_cap_r`,
`filters.max_stop_pct`, scoped `filters.trend_4h`, `limit_entry`), unit-tested; every stored dev v2
result reproduced exactly before the runs. N = 11: ten slots used (b answered by an existing row,
nine new candidates), slot 11 left unused. Item d) is a descriptive report
(`results/excursion_dev_v2.md`); the c) splits were read from it before any run.

## 2026-12-08 tp3-cap-3r (bd187b0b5db8)
Hypothesis: see candidates/tp3-cap-3r.json (TP3 at the nearer of its level and 3R, never before TP2)
Dev: -0.012 R per trade [-0.027, +0.003], periods better 0/2, passed no; trades 791->791, losers fixed 0, winners broken 40 (-18.0R)
Holdout: not run (did not pass dev)
Note: Banking TP3 earlier helps no loser (none of them reach TP2) and cuts winners whose TP3 level was further; worse in both years and both families. Keep TP3 at its level.

## 2026-12-08 stop-be-after-tp2 (7304a45b2eae), owner item b: not re-run
Already on the leaderboard on dev v2 under the current config (2026-12-05, `results/97327b8e1609_dev.json`): -0.007 R per trade [-0.020, +0.005], -5.9R, year 1 -5.4R, year 2 -0.4R, failed dev. Same hash on the same set: re-running adds a trial and cannot change it. It is not a stop-after-TP1 variant (the stop moves only once TP2 filled), but it is this rule exactly (break-even = entry plus the round-trip fee).

## 2026-12-08 legs-15-35-35-15 (a80ece5352f7)
Hypothesis: see candidates/legs-15-35-35-15.json (15 points from TP2 to TP3)
Dev: +0.011 R per trade [+0.001, +0.020], periods better 2/2, passed no; trades 791->791, winners broken 41 (-11.4R)
Holdout: not run (did not pass dev)
Note: Small and steady (+3.3 / +5.0R, both families); the leg split alone moves little because losers never reach TP2.

## 2026-12-08 legs-15-40-20-25 (ace11bb74c3f)
Hypothesis: see candidates/legs-15-40-20-25.json (10 points from TP2 to the runner)
Dev: +0.048 R per trade [+0.009, +0.086], periods better 2/2, passed no; trades 791->611, losers fixed 116 (+118.8R), winners broken 201 (-97.4R)
Holdout: not run (did not pass dev)
Note: Just under the bar, and the gain is not the split: the live 1:1 planned-reward check (an unpriced runner counts zero) refuses 180 trades under this ladder, and those trades lost 36.4R; on the 611 trades still taken the split changes about +1R. A lead for a planned-reward filter, to be pre-registered on its own, not for a bigger runner.

## 2026-12-08 legs-10-40-30-20 (12afe2e45067)
Hypothesis: see candidates/legs-10-40-30-20.json (weight from TP1/TP2 to TP3 and the runner)
Dev: +0.018 R per trade [+0.001, +0.035], periods better 2/2, passed no; trades 791->767 (24 refused by the planned-reward check, +4.5R), 242 winners improved (+32.8R), 136 losers worse (-12.7R)
Holdout: not run (did not pass dev)
Note: The only split whose gain comes from the legs themselves (+9.5R on the taken trades), but far from the bar; year 1 only +1.6R.

## 2026-12-08 skip-stop-over-3pct (debb462680a1)
Hypothesis: see candidates/skip-stop-over-3pct.json (skip stops more than 3% from the entry)
Dev: +0.005 R per trade [-0.038, +0.048], periods better 2/2, passed no; trades 791->602, losers skipped 118 (+113.5R), winners skipped 71 (-109.3R)
Holdout: not run (did not pass dev)
Note: On dev v2 the 189 far-stop trades are about break-even (-4.2R), unlike the 3-year screen where they lost 356R; D-line gains +6.8R, Nested loses -2.7R. The screen finding does not carry over to the trade set the live entry rules produce (v2 already requires a D-line stop of at least 1.5%, and the 1:1 check). Avoid.

## 2026-12-08 legs-tp1-33 (762ce8bb3c45)
Hypothesis: see candidates/legs-tp1-33.json (TP1 33%, TP2/TP3/runner 50:20:15 of the rest)
Dev: +0.029 R per trade [-0.005, +0.063], periods better 2/2, passed no; trades 791->664 (127 refused by the planned-reward check), losers fixed 201 (+128.1R), winners broken 272 (-106.0R)
Holdout: not run (did not pass dev)
Note: The refused trades account for +40.1R; on the 664 trades taken the bigger TP1 costs about -17R. A bigger TP1 share does not help by itself.

## 2026-12-08 legs-tp1-50 (1afdef9cfaf5)
Hypothesis: see candidates/legs-tp1-50.json (TP1 50%, TP2/TP3/runner 50:20:15 of the rest)
Dev: +0.005 R per trade [-0.050, +0.060], periods better 1/2, passed no; trades 791->511 (280 refused by the planned-reward check), losers fixed 260 (+236.3R), winners broken 275 (-233.9R)
Holdout: not run (did not pass dev)
Note: Same pattern, stronger: the refusals give +32.5R, the 50% TP1 costs about -28R on the trades taken; year 2 -4.3R. Avoid.

## 2026-12-08 trend-4h-n30-n1h-dline (09639b83dcb3)
Hypothesis: see candidates/trend-4h-n30-n1h-dline.json (4h trend on Nested 30m, 1h and D-line)
Dev: -0.010 R per trade [-0.065, +0.044], periods better 1/2, passed no; trades 791->598, losers skipped 121 (+124.0R), winners skipped 72 (-132.3R)
Holdout: not run (did not pass dev)
Note: Costs D-line -19.2R (63 counter-trend D-line trades were good), helps Nested +10.8R; year 2 -12.8R. Counter-trend trades are not worse on this set (as `losers_dev_v2.md` showed). Avoid for D-line; Nested alone would be a different, post-hoc candidate.

## 2026-12-08 nested-limit-signal-close (dcc72ca1ef14)
Hypothesis: see candidates/nested-limit-signal-close.json (Nested limit at the signal close until the signal expires, maker fee)
Dev: +0.022 R per trade [+0.008, +0.036], periods better 2/2, passed no; trades 791->783 (5 never filled, 3 failed the live checks after the rebuild), 399 losers lose less (+19.0R), winners broken 6 (-12.0R), 241 winners improved (+10.7R)
Holdout: not run (did not pass dev)
Note: The cleanest result tonight: interval above zero, better in both years and on every coin and Nested timeframe, max drawdown 37.5R -> 30.5R; it is about the fee and slippage saving and stays below the bar. 642 of 647 Nested trades fill (most dip through the signal close); the 8 trades not taken include 6 winners (-12.0R), the expected adverse selection of a limit. It assumes every touch-through fills (no queue); a demo check of real limit fills would be the next step, not a rule change.

(Holdout trials so far: 0. Dev trials: 60 = 44 distinct candidates; 34 on dev v2.)

## 2026-12-09 Nightly loop: owner TP placement, planned-reward floor and re-entry, on dev v2 (`ceb1939b66e6`, config `70c8b0e23495`)
Owner-confirmed one-off (chat, 9 Dec, as relayed by the nightly brief), pre-registered and pushed before any run
(`PREREG_tp_placement_2026-12-09.md`, commit `67efc0d` on `claude/research-loop-2026-12-09`). Dev v2
rebuilt from the public archive (the build printed `ceb1939b66e6`); companions rebuilt (`0482c9fc6b34`,
`6f09cac1c2ff`). Owner ideas from the app: none (export: 0), so no idea links or outcomes. Harness
extended in its own commit (`44bc5d1`: `tp_place`, `planned_reward_floor`), unit-tested; all 65
earlier hashes unchanged and every stored dev v2 result reproduced exactly before the runs. N = 9:
seven owner items (six candidates + R1, not runnable), slots 8 and 9 left unused (reasons in the
pre-registration). P1/P2 name SFP too; the sets hold no SFP trades, so only the Nested half is tested.

## 2026-12-09 planned-reward-floor-125 (0d02cce897d1), owner F1
Hypothesis: see candidates/planned-reward-floor-125.json (refuse trades whose live-style planned reward is under 1.25R)
Dev: +0.036 R per trade [-0.015, +0.087], periods better 2/2, passed no; trades 791->488, losers skipped 185 (+189.0R), winners skipped 118 (-160.5R)
Holdout: not run (did not pass dev)
Note: The best result tonight and better in both years (+12.5 / +16.0R), max drawdown 37.5R -> 25.6R, but +28.5R is under the bar and it drops 38% of trades. All Nested (D-line plans are far above 1.25R); the gain is ZEC +17.2R and HYPE +7.4R, BTC -1.0R and ETH +5.8R. Confirms the 8 Dec lead without passing.

## 2026-12-09 planned-reward-floor-150 (75d9659d6168), owner F2
Hypothesis: see candidates/planned-reward-floor-150.json (the same floor at 1.5R)
Dev: +0.029 R per trade [-0.040, +0.097], periods better 1/2, passed no; trades 791->300, losers skipped 296 (+303.2R), winners skipped 195 (-280.6R)
Holdout: not run (did not pass dev)
Note: Removes 62% of trades; year 2 -3.2R. Too strict: it cuts winners almost as fast as losers. Avoid.

## 2026-12-09 tp1-1r-rebuild (0c48069ebebb), owner P1
Hypothesis: see candidates/tp1-1r-rebuild.json (Nested TP1 1.0R, TP2/TP3 rebuilt as live, refused signals admitted when the new plan passes 1:1)
Dev: -0.003 R per trade [-0.043, +0.038] over 1,221 slots, periods better 1/2, passed no; trades 791->941 (430 admitted: 247 taken, 183 blocked; 97 set trades displaced)
Holdout: not run (did not pass dev)
Note: Set slots +17.4R (+0.022 each), admitted slots -20.6R. The further TP1 helps the trades the bot takes today, but live would then also take refused signals it lifts over 1:1, and those lose. Max drawdown 37.5R -> 62.8R. BTC -5.7R, ETH -7.1R.

## 2026-12-09 tp1-15r-rebuild (be49baed9c0c), owner P2
Hypothesis: see candidates/tp1-15r-rebuild.json (the same with TP1 at 1.5R)
Dev: -0.011 R per trade [-0.053, +0.031] over 1,870 slots, periods better 0/2, passed no; trades 791->1113 (1,079 admitted: 513 taken; 191 set trades displaced)
Holdout: not run (did not pass dev)
Note: Set slots +22.4R, admitted -43.4R; at 1.5R almost every refused signal passes 1:1, so the check stops filtering. BTC +2.5R, ETH -17.1R. Avoid.

## 2026-12-09 tp2-second-level (ad4d61a23d39), owner P3
Hypothesis: see candidates/tp2-second-level.json (TP2 at the second qualifying level, TP3 the next, all families, refused signals admitted when they pass)
Dev: -0.013 R per trade [-0.055, +0.029] over 1,154 slots, periods better 1/2, passed no; trades 791->924 (363 admitted: 201 taken; 68 set trades displaced)
Holdout: not run (did not pass dev)
Note: Set slots +19.3R (D-line +8.5R), admitted -33.8R; year 2 -17.2R. BTC -3.6R, ETH -14.6R.

## 2026-12-09 tp1-1r-tp2-second (c95968432e20), owner P4
Hypothesis: see candidates/tp1-1r-tp2-second.json (P1 and P3 together)
Dev: -0.006 R per trade [-0.051, +0.038] over 1,467 slots, periods better 0/2, passed no; trades 791->1017 (676 admitted: 351 taken; 125 set trades displaced)
Holdout: not run (did not pass dev)
Note: Set slots +23.5R, the largest set-side gain tonight; admitted -32.8R. BTC +5.0R, ETH -18.8R.
Pattern across P1-P4: placing targets further out is worth about +17 to +24R on the trades the bot takes today (+0.02 to +0.03R each, includes displaced trades), but it also lifts losing signals over the live 1:1 check. A placement rule that keeps today's 1:1 check on the first-level plan would be a new candidate, found after tonight's results, so it must be pre-registered on another night.

## 2026-12-09 R1 re-entry while only the runner is left: not run
Needs a set built without one-position-per-coin for runner-only trades (a set version 3: owner decision); none built or registered. Count from existing files (read-only rebuild of the v2 loop, which reproduced 791 trades and 454 blocked signals): 63 of the 454 blocked dev signals arrived while the blocking trade had only its runner left (all Nested: 15m 34, 30m 18, 1h 11; BTC 9, ETH 14, TAO 26, ZEC 12, HYPE 2), first order only. Not in `idea_outcomes.json`: it came from chat and has no app idea id (the file takes only app UUIDs).

(Holdout trials so far: 0. Dev trials: 66 = 50 distinct candidates; 40 on dev v2.)
Harness note (unchanged from 6 Dec, not fixed; agents do not edit tests): `test_entry_extension.py::test_the_planned_reward_check_is_the_live_one_at_the_lines_the_build_cites` still fails (219 passed, 1 failed with LAB_DATA set); the cited live line moved (now `governed_blofin_demo.py:1695`).

## 2026-12-12 Nightly loop: setup filters on top of the Nested limit entry, on dev v2 (`ceb1939b66e6`, config `70c8b0e23495`)
Pre-registered and pushed before any run (`PREREG_setups_on_limit_2026-12-12.md`, commit `d322edb` on
`claude/research-loop-2026-12-12`). Dev v2 rebuilt from the public archive (the build printed
`ceb1939b66e6`); companions rebuilt (`0482c9fc6b34`, `6f09cac1c2ff`). Owner ideas from the app: none
(export: 0), so no idea links or outcomes. No harness change. N = 3: two candidates, slot 3 left
unused (reasons in the pre-registration). The baseline breakdown again showed no filterable group
losing the ~40R a skip needs alone, so both candidates pair a setup filter with the 8 Dec Nested
limit entry, now being built for the demo (`9b16526`, flag off).

## 2026-12-12 limit-skip-zec-hype (b752ab954d01)
Hypothesis: see candidates/limit-skip-zec-hype.json (Nested resting limit at the signal close + no trades on ZEC or HYPE)
Dev: +0.056 R per trade [-0.001, +0.114], periods better 2/2, passed yes; trades 791->514, +44.4R (year 1 +23.4, year 2 +21.0), max drawdown 37.5R -> 19.4R; BTC +4.2R, ETH +6.7R, TAO +2.4R (limit only), ZEC +12.5R, HYPE +18.6R (skipped)
Holdout: +0.061 R per trade [+0.012, +0.110], periods better 4/4 (2020 +36.1R, 2021 +0.6R, 2022 +3.2R, 2023-01..10 +20.0R), passed yes; trades 980->638, net -173.4R -> -113.5R, max drawdown 174.2R -> 119.0R; BTC +7.9R, ETH +9.0R, ZEC +42.9R (skipped). Holdout data rebuilt tonight in a new folder (set `481647ac3bc4`, entry detail `86271704a271`, refused `9471904bc3e1`, counts and fingerprints only).
Note: First candidate to pass both bars. It is a lead for the demo, not proof: 1 holdout trial so far, about 0.03 false passes expected by luck; the combination was chosen after seeing both parts on dev. Two limits: (1) on the holdout the baseline loses 0.177R per trade and the candidate still loses 0.116R per trade, so it improves a losing strategy, it does not make it profitable in 2020-2023; (2) 72% of the holdout gain is skipping ZEC (ZEC also lost there), and 2021 and 2022 gained almost nothing. The limit part repeated on BTC and ETH (+0.024 to +0.030R per trade, from fees). HYPE has no holdout trades, so its skip is untested out of sample.

## 2026-12-12 limit-quiet-hours-22-06 (2e6c3977d927)
Hypothesis: see candidates/limit-quiet-hours-22-06.json (Nested resting limit + no signals 22:00-06:59 UTC)
Dev: +0.044 R per trade [-0.017, +0.104], periods better 2/2, passed no; trades 791->494, +34.6R (year 1 +23.5, year 2 +11.1), max drawdown 37.5R -> 16.0R; BTC -2.0R, ETH +12.2R
Holdout: not run (did not pass dev)
Note: Close to the estimate (+36R) and under the bar. The window was read from the dev hour table, so even a pass would have been weak. Costs BTC and TAO; no reason to try other windows (that would be a sweep).

(Holdout trials so far: 1, passed 1. Dev trials: 68 = 52 distinct candidates; 42 on dev v2.)

## 2026-12-13 Nightly loop: two-part setup filters on top of the Nested limit entry, on dev v2 (`ceb1939b66e6`, config `70c8b0e23495`)
Pre-registered and pushed before any run (`PREREG_setups_on_limit_2026-12-13.md`, commit `b9d4868b` on
`claude/research-loop-2026-12-13`). Dev v2 rebuilt from the public archive (the build printed
`ceb1939b66e6`); companions rebuilt (`0482c9fc6b34`, `6f09cac1c2ff`). Owner ideas from the app: none
(export: 0), so no idea links or outcomes. No harness change. N = 3, all used. The holdout was opened
once on 12 Dec for `limit-skip-zec-hype`, so no coin filter or refinement of it was pre-registered.
Selection, stated before the runs: no single setup group without a coin name loses the 22.2R a skip
must remove on top of the limit entry, so 12 setup filters and their 66 pairs were scored on dev
(exact for skip filters) and three pairs with a setup reason were chosen. Their dev passes were
expected by construction; the holdout was the test.

## 2026-12-13 limit-skip-n3-vol-top-quartile (010769fc052b)
Hypothesis: see candidates/limit-skip-n3-vol-top-quartile.json (Nested resting limit + skip Nested N3 + skip 1h volatility above the 75th percentile or unknown)
Dev: +0.058 R per trade [-0.003, +0.118], periods better 2/2, passed yes; trades 791->449, +45.6R (year 1 +28.8, year 2 +16.9), max drawdown 37.5R -> 18.7R; BTC +12.6R, ETH -1.1R, TAO -4.7R, ZEC +26.6R, HYPE +12.3R
Holdout: +0.065 R per trade [+0.013, +0.116], periods better 4/4 (2020 +7.1R, 2021 +21.1R, 2022 +24.0R, 2023-01..10 +11.1R), passed yes; trades 980->592, net -173.4R -> -110.1R, max drawdown 174.2R -> 123.7R; BTC +22.9R, ETH +19.4R, ZEC +21.0R. Holdout data rebuilt tonight in a new folder (set `481647ac3bc4`, entry detail `86271704a271`, refused `9471904bc3e1`, counts and fingerprints only).
Note: Passes both bars, spread evenly over the three holdout coins, so not a hidden ZEC skip. It removes 40% of the trades (the volatility filter alone 299 of 980), and the holdout candidate still loses 0.112R per trade. 2 holdout trials at the time of this run.

## 2026-12-13 limit-skip-n3-stop-over-4pct (36851d8da85e)
Hypothesis: see candidates/limit-skip-n3-stop-over-4pct.json (Nested resting limit + skip Nested N3 + skip stops more than 4% away)
Dev: +0.055 R per trade [+0.012, +0.097], periods better 2/2, passed yes; trades 791->612, +43.4R (year 1 +16.4, year 2 +27.0), max drawdown 37.5R -> 22.8R; BTC +13.9R, ETH +1.0R, TAO -0.8R, ZEC +17.0R, HYPE +12.3R
Holdout: +0.035 R per trade [-0.005, +0.074], periods better 2/4 (2020 -7.4R, 2021 +20.9R, 2022 +20.5R, 2023-01..10 -0.1R), passed no; trades 980->757, net -173.4R -> -139.6R; BTC +24.3R, ETH +6.8R, ZEC +2.7R; D-line -8.5R.
Note: Failed the holdout. The 4% threshold was read from the dev stop bands (the weakest reason of the three, said so before the run); out of sample the far-stop skip cost D-line and gained nothing in 2020 or 2023. It stays failed; no other threshold should be tried for it.

## 2026-12-13 limit-skip-30m-n1h-trend (9e8ac66d6751)
Hypothesis: see candidates/limit-skip-30m-n1h-trend.json (Nested resting limit + skip Nested 30m + Nested 1h only with the 4h trend)
Dev: +0.050 R per trade [-0.005, +0.106], periods better 2/2, passed yes (on the bar); trades 791->503, +39.8R (year 1 +17.4, year 2 +22.5), max drawdown 37.5R -> 22.3R; BTC -3.2R, ETH +0.9R, TAO +9.5R, ZEC +20.5R, HYPE +12.1R
Holdout: +0.064 R per trade [+0.018, +0.111], periods better 4/4 (2020 +21.6R, 2021 +17.3R, 2022 +16.0R, 2023-01..10 +8.3R), passed yes; trades 980->637, net -173.4R -> -110.2R, max drawdown 174.2R -> 118.0R; BTC +29.1R, ETH +31.1R, ZEC +2.9R; Nested 30m +40.5R (skipped), Nested 1h +10.2R, Nested 15m +12.4R (limit only).
Note: The strongest lead so far for BTC and ETH: on the holdout almost all of its gain is on those two coins, and every year improved by a similar amount. On dev it cost BTC 3.2R, so the two data sets disagree on BTC. The holdout candidate still loses 0.112R per trade. 4 holdout trials at the time of this run, about 0.10 false passes expected by luck; the pairs were chosen from 78 combinations on dev, which flatters dev but not the holdout.

(Holdout trials so far: 4, passed 3. Dev trials: 71 = 55 distinct candidates; 45 on dev v2.)

## 2026-12-14 Nightly loop: a 1h level in the way, on top of the Nested limit entry, on dev v2 (`ceb1939b66e6`, config `70c8b0e23495`)
Pre-registered and pushed before any run (`PREREG_opposing_level_on_limit_2026-12-14.md`, commit `4927c54`
on `claude/research-loop-2026-12-14`). Dev v2 rebuilt from the public archive (the build printed
`ceb1939b66e6`); companions rebuilt (`0482c9fc6b34`, `6f09cac1c2ff`). Owner ideas from the app: none
(export: 0), so no idea links or outcomes. No harness change. N = 3, one slot used, two left unused: four
pre-declared baseline tables (16 groups, no candidate scored, no threshold varied) showed only one setup
group without an opened filter that lost in both years. No refinement of the four holdout-opened candidates.

## 2026-12-14 limit-opposing-1h-level-2r (b12cac70ec1c)
Hypothesis: see candidates/limit-opposing-1h-level-2r.json (Nested resting limit + skip when the nearest confirmed 1h swing level ahead is closer than 2R)
Dev: +0.031 R per trade [-0.051, +0.112], periods better 1/2, passed no; trades 791->260, +24.4R (year 1 +28.1, year 2 -3.7), max drawdown 37.5R -> 15.9R; BTC +3.6R, ETH +10.3R, TAO -15.4R, ZEC +17.5R, HYPE +8.3R; Nested +37.9R, D-line -13.6R (142 of 144 skipped)
Holdout: not run (did not pass dev)
Note: The risk written before the run happened: the filter cannot be scoped to Nested, and almost every D-line trade has a 1h level within 2R, so it removed D-line, the profitable family. On Nested it gained +37.9R; overall year 2 lost 3.7R, and only a third of the trades are kept. Do not retry with another threshold or timeframe (a sweep). A Nested-only version would need a `families` field on this filter (a harness change for the owner to decide).

(Holdout trials so far: 4, passed 3. Dev trials: 72 = 56 distinct candidates; 46 on dev v2.)

## 2026-12-15 Nightly loop: no candidate registered, on dev v2 (`ceb1939b66e6`, config `70c8b0e23495`)
Pre-registration pushed before anything else (`PREREG_setups_on_limit_2026-12-15.md`, commit `b40d62d5` on
`claude/research-loop-2026-12-15`). Dev v2 rebuilt from the public archive (the build printed
`ceb1939b66e6`); companions rebuilt (`0482c9fc6b34`, `6f09cac1c2ff`). Owner ideas from the app: none
(export: 0), so no idea links or outcomes. No harness change. N = 3, all three slots unused.
Looked at: five tables declared before any number was read (26 groups, dev only, on the Nested limit-entry
base of +21.7R; no candidate scored, no threshold varied, no pairs scored). A skip on that base must remove
22.1R and keep both years. Only Nested N3 15m and N3 30m lost in both years (stage N3 is opened on the
holdout); the largest unopened losing group, Nested 18-23h UTC, loses 11.3R and made money in year 2.
Dev: not run. Holdout: not run.
Note: The dev v2 filter space on top of the limit entry is used up for single setup filters that avoid the
holdout-opened ones; a fair next test needs fresh locked data (report: research_loop_2026-12-15.md, v3 sketch).

(Holdout trials so far: 4, passed 3. Dev trials: 72 = 56 distinct candidates; 46 on dev v2.)

## 2026-12-16 Nightly loop: no candidate registered, on dev v2 (`ceb1939b66e6`, config `70c8b0e23495`)
Pre-registration pushed before any number was read (`PREREG_setups_on_limit_2026-12-16.md`, commit `3a25d031` on
`claude/research-loop-2026-12-16`). Dev v2 rebuilt from the public archive (the build printed
`ceb1939b66e6`); companions rebuilt (`0482c9fc6b34`, `6f09cac1c2ff`). Owner ideas from the app: none
(export: 0), so no idea links or outcomes. No harness change. N = 3, all three slots unused.
Looked at: four tables declared before any number was read (13 groups: direction, timeframe, stage and 6h UTC
block, each across all families, i.e. exactly what a `skip` or `hours_utc` rule would remove), dev only, on the
Nested limit-entry base of +21.7R. A first print ran on the plain baseline by mistake (companion file not
attached); same tables, same conclusion, disclosed in the pre-registration. Only Nested 30m (-11.9R) and stage
N3 (-16.8R) lose in both years; both are already judged on the holdout and neither reaches the 22.1R needed.
Dev: not run. Holdout: not run.
Note: Confirms 15 Dec: no expressible setup skip outside the holdout-opened filters is left on dev v2. A fair
next test needs fresh locked data (v3 sketch in research_loop_2026-12-15.md).

(Holdout trials so far: 4, passed 3. Dev trials: 72 = 56 distinct candidates; 46 on dev v2.)

## 2026-12-17 Nightly loop: no candidate registered, on dev v2 (`ceb1939b66e6`, config `70c8b0e23495`)
Pre-registration pushed before the data was built or any number read (`PREREG_setups_on_limit_2026-12-17.md`,
commit `154cc02d` on `claude/research-loop-2026-12-17`). Dev v2 rebuilt from the public archive (the build
printed `ceb1939b66e6`); companions rebuilt (`0482c9fc6b34`, `6f09cac1c2ff`). Owner ideas from the app: none
(export: 0), so no idea links or outcomes. No harness change. N = 3, all three slots unused.
Looked at: five tables on angles 15-16 Dec did not tabulate (D-line by stop % and by 4h trend strength in ATR,
Nested 15m by 8h session and by daily trend, trades within 24h of a loss on the same coin), 14 groups, dev only,
on the Nested limit-entry base of +21.7R, printed once. Only D-line stop >= 3% (-6.8R) and D-line mildly
against the 4h trend (-9.4R) lose in both years; both are far below 22.1R and neither can be skipped alone with
the current schema.
Dev: not run. Holdout: not run.
Note: Fourth night without a fair candidate on dev v2. The remaining angles are small and mostly need new
schema keys; a fair next test needs fresh locked data (v3 sketch in research_loop_2026-12-15.md).

(Holdout trials so far: 4, passed 3. Dev trials: 72 = 56 distinct candidates; 46 on dev v2.)
