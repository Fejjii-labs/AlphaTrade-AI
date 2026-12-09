# Pre-registration: owner TP placement, planned-reward floor and re-entry, 9 Dec 2026 (dev v2)

Written and pushed **before any candidate run**. Owner-confirmed one-off for the 9 Dec nightly loop:
the nightly brief says Sofien approved these items in chat on 9 Dec. Research only: nothing changes
on the bot; the morning report asks him.

His question: "where to put the TPs, not only how much to take. If TP1 is too close to the entry we
lose upside." Already answered and not repeated: the 3 Dec chart-level study (L1-L4,
`docs/strategies/tp_levels_check_2026-12-03.md`) and the 8 Dec items (TP3 cap, TP1 share, leg
splits, `docs/strategies/research_loop_2026-12-08.md`).

- Set: dev v2 `ceb1939b66e6` (791 trades), rebuilt tonight from the public archive (the build must
  print the registered fingerprint), with its companion files (entry detail `0482c9fc6b34`, refused
  `6f09cac1c2ff`). Config `70c8b0e23495`, unchanged. Holdout v2 `481647ac3bc4` stays locked: it is
  run only for a candidate that passes dev, once.
- Pass rule (fixed, `config.json`): at 3 bps, at least +0.05R per trade over all slots and better in
  both dev years. Holdout: +0.05R per trade, paired 95% interval above zero, better in 3 of 4 periods.
- App ideas: none in tonight's export (0 ideas, 0 skipped after a changed confirmation), so nothing
  from the app is linked in `idea_links.json` or recorded in `idea_outcomes.json`.
- N tonight: up to 9 (owner one-off). The seven owner items P1-P4, F1, F2 and R1 take 7 slots (R1
  cannot be run, see below, and still counts). Slots 8 and 9: left unused (section "Slots 8 and 9").
- Harness: the owner allowed extending `schema.py` / `replay.py` for these items. The extension is
  its own commit (`44bc5d1`, "owner-confirmed harness extension for the 9 Dec TP placement study"),
  with unit tests in `tests/test_tp_placement_2026_12_09.py`. Two new keys, `tp_place` and
  `planned_reward_floor`, exist in a candidate only when used, so all 65 earlier leaderboard rows
  keep their hashes (the test checks every one). Before the runs, every stored dev v2 result is
  replayed with the extended harness and must reproduce exactly
  (`test_entry_extension.py::test_every_stored_dev_result_on_the_current_set_is_reproduced_exactly`).

## Common to every candidate

- **Leg sizes and stop stay live**: TP1 15%, TP2 50%, TP3 20% (TP2 70% without a TP3), runner 15%
  trailing 5 candles after the last target; the stop never moves (live `baseline_rules`).
- **"Qualifying level"** is the live ladder's own meaning (`bt3y_simulate.ladder_for`, as
  `build_trades.py` builds every Nested ladder): a stored chart level (the measured move and the
  4x-chart swings of the 256 trigger candles, entry-detail `levels`) more than one tick beyond TP1,
  rounded to the tick; levels that round to the same price are one level.
- **SFP.** The trade sets hold Nested and D-line trades only (the lab has no SFP trades). The SFP
  half of P1/P2 cannot be tested and is not approximated; P1/P2 are tested on the Nested trades, which
  is the confirmed rule exactly for every trade the set holds. The report says so.
- **The live 1:1 planned-reward check runs on every changed ladder** (`enforce_live_checks`, as
  every earlier ladder candidate): a set trade whose new ladder fails it is not taken and counted.
- **Refused signals (P1-P4 only).** Moving TP1 or TP2 further out raises the planned reward, so live
  would now take some signals the 1:1 check refused. To follow live, P1-P4 carry
  `"admit_refused": true`: each of the 1,251 Nested signals in the registered companion set
  (`dev_v2_refused_rr.json`, refused only by the 1:1 check) is taken when its rebuilt ladder passes
  the live checks, under one position per coin (`run.admit_refused`, as the 6 Dec gap rule). Each
  admitted signal is a slot with 0 R on the baseline side, so the +0.05R bar is over all slots. The
  report splits the set trades from the admitted ones (`Slot` table). F1/F2 only refuse more trades,
  so they admit nothing.
- Known limit (README): the sets are fixed, so a change in exit timing does not change which later
  set signals the one-position rule would have blocked.
- **Per coin**: every candidate's report gives the result per coin, BTC and ETH first (the owner is
  considering two coins), from the stored result's `by_symbol`.

## Candidates (fixed numbers)

| # | Item | Candidate | Rule | Hash (12) |
|---|---|---|---|---|
| 1 | P1 | `tp1-1r-rebuild` | `tp_place: {tp1_r: 1.0}`, `admit_refused: true`. Nested TP1 at entry + 1.0R (live 0.75R); TP2 at the first qualifying level beyond the new TP1, TP3 at the next (TP2 70% without one; TP2 = TP1 + 1R when no level is left), exactly the live construction. D-line unchanged. | `0c48069ebebb` |
| 2 | P2 | `tp1-15r-rebuild` | The same with TP1 at 1.5R. | `be49baed9c0c` |
| 3 | P3 | `tp2-second-level` | `tp_place: {tp2: second}`, `admit_refused: true`. All families. TP1 unchanged. Nested: the nearest qualifying level is skipped, so TP2 sits at the second and TP3 at the third (TP2 70% at the second when there is no third). D-line: its levels beyond TP1 are the structure extreme (TP2) and the one higher-timeframe swing (TP3); TP2 moves to the swing and takes 70% (the live D-line ladder without a TP3); live D-line defines no level after the swing. | `ad4d61a23d39` |
| 4 | P4 | `tp1-1r-tp2-second` | P1 and P3 together: Nested TP1 at 1.0R, then TP2 at the second qualifying level beyond it and TP3 at the third; D-line as in P3. | `c95968432e20` |
| 5 | F1 | `planned-reward-floor-125` | `planned_reward_floor: 1.25`. All families. Refuse a trade whose planned reward is under 1.25R, with the live 1:1 check's arithmetic: allocation-weighted distance of the targets from the worst edge of the 10 bps entry zone, the runner counted as zero, against the risk from that edge (`bt3y_common.live_checks`; at 1.0 it is that check, which the unit test pins). | `0d02cce897d1` |
| 6 | F2 | `planned-reward-floor-150` | The same with a floor of 1.5R. | `75d9659d6168` |
| 7 | R1 | none | Not run: needs a registered set version 3 (below). | - |

**"Fewer levels" (P3/P4), fixed here.** With fewer than two qualifying levels beyond TP1 there is no
second level to move to, so the live ladder stands (TP2 at the one level, or TP1 + 1R without any).
With exactly two, TP2 goes to the second at 70% (no third level: the live fallback without a TP3).
A two-target D-line ladder has one level beyond TP1 and is unchanged.

None repeats a candidate on the leaderboard: the six hashes are new. Related earlier rows, all on dev
v2 and all failed: `tp2-gap-03r` (TP2 at least 0.3R beyond TP1), `planned-reward-next-level`
(admit refused signals checked against the next level, TP2 kept at the first), `tp-fixed-075-15-3`
(fixed R targets), `tp-swing-1h-bounded` (swing targets). P3 moves TP2 itself to the next level
whatever the gap; F1/F2 refuse trades the live check takes.

## R1: re-entry while only the runner is left

"Allow a new entry on a coin while that coin's earlier trade has only its runner left (TP2 filled
and, where it exists, TP3 filled)." Trade set v2 was built with one open position per coin
(`config.json` `trade_set_rules.one_position_per = coin`): a signal that arrived while any position
on the coin was open was never made a trade, so it is in no registered file of the set. Testing R1
needs a set built with the new rule, that is a set version 3 with its own fingerprints and config
version: an owner decision the agent does not take (AGENT_LOOP rule 1). So R1 is **not run** and no
set is built or registered.

What the lab can count from existing files: the signals the v2 build dropped as
`position_open_on_coin` (454 in dev: D-line 1h 67, Nested 15m 135, 30m 167, 1h 85;
`results/trade_set_v2_dev.md`), and of those, how many arrived while the blocking trade had only its
runner left. That count is made after the build with a read-only script outside the repository (it
repeats the build's loop and the blocking trade's baseline replay at 0 bps, edits nothing, writes
nothing into `DATA`), first order only (an extra trade would itself block later signals), and
reported as a count, with no result.

`idea_outcomes.json` takes only ideas from the app, keyed by the app's idea UUID (`export_web.py`
refuses any other id). R1 came from chat and has no idea id, so it is recorded in `JOURNAL.md` and
the report, not in `idea_outcomes.json`; inventing an id would put a phantom idea on the app.

## Slots 8 and 9

Left unused. The sources point to no new setup-selection rule that the diagnostics support and that
is not already on the leaderboard:

- `losers_dev_v2.md`: no group the harness can filter loses more than about 20R net (worst: Nested
  30m -19.3R, HYPE -18.6R, ZEC -12.5R, 18-23h UTC -10.6R, next 1h level under 1R -13.3R). A skip
  filter gains at most the net R it removes; the bar needs about +40R. The strongest groups were
  already tried on v2 (30m skip +19.3R, ZEC/HYPE skip +31.1R, stage N3+ +14.3R, volatility cap,
  4h trend, opposing level 1R).
- The 8 Dec anatomy (`coins_batch2_and_trade_anatomy_2026-12-08.md`, section 6) ranks fees, far stops,
  SFP, TP1 share and 4h trend; on dev v2 far stops, TP1 share and the 4h trend were tested on 8 Dec
  and failed; the fee idea (a stricter live fee rule) is not expressible without a harness change the
  owner has not confirmed, and the limit entry it suggests was tested (+0.022R). Its long/short split
  comes from a falling-market window and is not a reason for a direction filter on a set whose first
  year rose.
- The weekly loss review (`docs/loss_review.md`) and the Day review findings are stored in the
  staging database; the lab reads no database, and no export of them is committed. The 3 Dec loss
  review plan holds no finding the lab can turn into a rule.
- Tonight already adds six new dev trials.

## Multiple testing

Six new dev trials tonight. With `T` holdout trials, about `0.025 * T` false passes are expected by
luck; a pass is a lead for the demo, not proof.
