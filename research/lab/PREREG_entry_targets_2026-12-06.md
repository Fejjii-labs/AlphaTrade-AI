# Pre-registration: entry and target-placement ideas, and the harness extension they need (2026-12-06)

Written, committed and pushed **before any of the four candidates below is run**. Nothing below
changes after a result is seen; a deviation is reported as a deviation in
`docs/strategies/entry_targets_2026-12-06.md`.

Owner decision (Sofien, 6 Dec 2026): extend the lab so that it can test entry and target-placement
ideas, then test three ideas. The nightly loop of 5 Dec could not express them
(`docs/strategies/research_loop_2026-12-05.md`, section 4). Research only: no production code,
setting or env value changes; no BloFin, Render or Telegram call. Network: `git` only (the data
folder already holds the candles).

## What does not change

- `config.json` (version 3, `70c8b0e23495`), the pass rule, the baseline, the periods, the costs.
- The trade sets: dev v2 `ceb1939b66e6` (791 trades) and holdout v2 `481647ac3bc4` (980 trades,
  locked, never run or read). No new set version.
- Every candidate file and hash, every leaderboard row and every result file. Tests pin all three:
  the 27 earlier candidate hashes, the first 48 leaderboard rows, and the 163 files in `results/`
  (`results/RESULTS_BEFORE_ENTRY_EXTENSION.sha256`).
- What an earlier candidate scores. The new code acts only when a candidate carries one of the new
  keys. Before this file was written the extended harness replayed all 17 stored dev v2 results
  and gave the stored numbers exactly (`tests/test_entry_extension.py`, with `LAB_DATA` set); a
  second test compares synthetic runs with numbers computed by the harness as it was on `main`.

## What is added

**1. Entry detail per trade, in a side file** (`<set>_entry.json`, kind `entry_detail`). The set
files are not touched, so their fingerprints stay. Per trade id:

| Field | Nested | D-line |
|---|---|---|
| `break` | the impulse extreme the candle had to close beyond (`strategy_brain/detector.py:151`, tested at line 197) | the trendline's price on the trigger candle, frozen and rounded toward the entry (`strategy_brain/dline/live.py:504` and `:365`; also the live retest limit, `:391`) |
| `close` | the confirmation candle's close (`detector.py:214`) | the body close beyond the line (`dline/live.py:331`) |
| ladder levels | `levels`: the measured move (`detector.py:217`), then the swings of the chart 4x up, oldest first: the candidates the first-level ladder is built from, before the 1:1 check | `extreme`: the structure extreme, where TP2 sits (`dline/live.py:505`) |

The values come from the bot's own detectors (`entry_detail.py` calls them as `signals.py` does
and stops if a signal differs from the stored one). `build_entry.py` then repeats the set build
and writes nothing unless the trades it rebuilt give the registered fingerprint, and unless the
stored levels rebuild the ladder of every trade exactly.

**2. The "refused by planned reward" companion set** (`<set>_refused_rr.json`, kind
`refused_planned_reward`): every signal that passed all entry rules of the set and was refused
only by the live 1:1 planned-reward check (`services/planned_reward_risk.py:56`, `:81-96`, `:115`;
called at `services/governed_blofin_demo.py:1688` and `services/canonical_trade_plan.py:282`; the
lab's copy is `bt3y_common.live_checks`, compared with the live function in the tests). Each is
stored as a trade with its first-level ladder and its entry detail. It holds no result. The
baseline never takes these trades. They are scored only for a candidate that says it admits them.

Counts (no outcome was computed): dev 1,251 signals (15m 567, 30m 440, 1h 244), all Nested;
holdout 1,701. The live checks also refuse 63 dev signals for the fee rule; those stay out.
Of the 1,251 dev signals, 704 have a TP2 less than 0.3R beyond TP1, 309 between 0.3R and 0.5R,
233 between 0.5R and 1R, 5 at 1R or more.

**3. Both files are registered** in `trade_sets.json` under the set they were built for
(`sets.<name>.companions`), each with its own SHA-256. `store.load_companion` refuses a file that
is edited, not registered, or built for another set. It is called after the set is loaded, so the
holdout lock is checked first. The holdout files were built the same way; only counts and
fingerprints were printed.

| File | Fingerprint (12) |
|---|---|
| `dev_v2_entry.json` | `0482c9fc6b34` |
| `dev_v2_refused_rr.json` | `6f09cac1c2ff` |
| `holdout_v2_entry.json` | `86271704a271` |
| `holdout_v2_refused_rr.json` | `9471904bc3e1` |

**4. Four candidate options**, each absent unless used (so earlier hashes do not change), one per
candidate, all on the trade's own ladder:

| Key | Rule |
|---|---|
| `tp2_min_gap_r: X` | A ladder level less than X R beyond TP1 is not used as TP2; the next level is (TP3 is the one after; TP2 = TP1 + 1R when no level is left, as live). The live checks then run on the new ladder. D-line: if TP2 is closer than X to TP1 and a TP3 exists, TP3 takes TP2's place (never the case on dev: D-line needs TP2 at 2R). |
| `admit_refused: true` (with `tp2_min_gap_r` only) | The gap rule is applied as live would apply it, before the 1:1 check: a refused signal is taken when the rule changes its ladder and the new ladder passes the live checks. |
| `entry: {max_break_distance_r: D, beyond: "skip"}` | Skip a trade whose confirmation candle closed more than D R past the break level. Distance = (close - break) in the trade's direction, over the trade's risk (entry to stop). |
| `entry: {..., beyond: "retest", retest_bars: N}` | For such a trade the market entry is replaced by a limit at the break level, resting for N trigger candles from the market-entry time. It fills in the first 1-minute bar that trades back to the level, at the level (or at that minute's open if it opens through it, as `dline/live.py:555`). No fill = no trade. The stop stays. The ladder is rebuilt from the fill: Nested TP1 at 0.75R of the new risk and TP2/TP3 from the stored levels; D-line TP1 halfway to the structure extreme, TP2/TP3 unchanged, and the build's D-line rules again (TP2 at 2R, stop at least 1.5% away). The live checks run on the new plan. Costs: maker fee (0.02%) and no slippage on the limit entry; in the fill minute only the stop can fill. R is measured on the new risk (fill to stop), as a risk-sized position would be. |
| `planned_reward: {reference: "next_level"}` | For a refused signal, the 1:1 check is run on a reference ladder in which the level after the first-level TP2 takes its place (TP3 = the one after). If the reference passes the live checks, the trade is taken **with its first-level ladder unchanged**. No level beyond TP2 = not admitted. Trades of the set are not changed. |

**How admitted trades are scored.** Slots = the 791 trades of the set plus every refused signal
the candidate admits. The baseline scores 0 R on an admitted slot. One position per coin is
applied in entry order with the candidate's own exits: an admitted trade is not taken while any
position the candidate holds on the coin is open (0 R, still a slot); a trade of the set is not
taken while an admitted trade is open (the candidate loses that trade's baseline R). At the same
time on one coin the set trade goes first. R per trade is the mean over all slots, so admitting
more trades makes the +0.05R bar harder to reach, not easier.

## The four candidates (fixed numbers, one run each on dev)

| # | Candidate | Hash (12) | Rule | What it acts on (dev, counts only) |
|---|---|---|---|---|
| 1 | `tp2-gap-03r` | `41c766095b07` | `tp2_min_gap_r: 0.3`, `admit_refused: true` | 10 of the 791 set trades get another TP2 (all Nested). Of the 1,251 refused signals the rule changes 704 ladders and 411 then pass the live checks. |
| 2 | `entry-far-skip-05r` | `2f973a6a867c` | `entry: {max_break_distance_r: 0.5, beyond: "skip"}` | 46 of 791 trades closed more than 0.5R past the break level (38 Nested, 8 D-line). |
| 3 | `entry-far-retest-05r-n4` | `f84c0327a98f` | `entry: {max_break_distance_r: 0.5, beyond: "retest", retest_bars: 4}` | The same 46 trades. |
| 4 | `planned-reward-next-level` | `53fc45819ede` | `planned_reward: {reference: "next_level"}` | 364 of the 1,251 refused signals have a next level that lifts the plan to 1R (399 have no level beyond TP2; 488 still fail). |

Hypotheses, written before any run:

1. A TP2 a few ticks beyond TP1 banks half the position for almost no extra R, and it makes the
   1:1 check refuse the trade. Using the next level should give those trades a normal ladder.
   Risk: the next level may be far away, and the refused signals may simply be worse trades.
2. A candle that closes far past the break level leaves a late, stretched entry with a wide stop
   in R terms. Skipping it should remove more losers than winners. Expectation: it cannot reach
   the bar on its own. It touches 46 trades, and +0.05R per trade over 791 slots needs +39.6R.
3. Entering those stretched trades at the break level instead should keep the ones that come back
   and give them a tighter risk. Risk: strong breaks never come back, so winners are lost; and a
   retest that keeps falling is a loser entered on purpose. Same size limit as candidate 2.
4. If the first level is close and the next one is far enough, the plan has room; the 1:1 check
   refuses it only because of how the first level is counted. Risk: TP2 stays at the close
   first level, so these trades bank little.

Not tested: other thresholds (no sweep), other N, other reference levels, combinations.

## Pass rule (fixed, unchanged)

`config.json` at 3 bps. **Dev**: at least +0.05R per trade over all slots and better in both
periods. **Holdout**: only for a candidate that passes dev, once, through `run.py`; at least
+0.05R per trade, paired 95% interval above zero, better in at least 3 of 4 periods. With four
more dev trials on a set that has already been looked at 17 times, a dev pass is a lead, not proof.

## What the report gives

Per candidate, at 3 bps: difference in R per trade with its 95% interval for all trades, Nested
and D-line; by period and by coin; how many trades were removed, changed or admitted (and for
admissions: taken, blocked by an open position, set trades displaced); losers saved against
winners broken, in counts and R; and for candidates 1 and 4 the admitted trades on their own.

## Limits (decided before the runs)

- The sets are fixed. An admitted trade can displace a later set trade, but a displaced trade
  does not bring back a signal the build dropped because that trade was open.
- Signals dropped by the one-position rule at build time are in neither file. The retest entry
  enters later than the market entry and may exit later; it does not change which later signals
  were blocked.
- Live D-line uses a split entry: half at the breakout, half as a limit at the line for 6 candles
  (`DlineLiveParameters.entry_mode = "split"`); on the demo only the breakout half is sent
  (`governed_blofin_demo.py:1511`). The lab's baseline is one market entry, as before.
- A limit fill is assumed whenever a 1-minute bar touches the level (no queue). Binance candles
  stand in for BloFin. The rest is as in `README.md`, "Limits".
