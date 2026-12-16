# Nightly research loop, 9 Dec 2026: where to put the TPs, a stricter 1:1 check, and re-entry

Research only. No production code, setting or env value changed; nothing changes on the bot. No
BloFin, Render or Telegram call. Network: `git` and the public candle archive
(`data.binance.vision`) only. Lab runs were offline.

## Short answer

**None of the six candidates passed dev, so the holdout was not run. It stays locked and unread.**
Re-entry (R1) could not be run on the current trade set.

1. **Moving the TPs further out helps the trades the bot takes today, but loses money overall.**
   - With TP1 at 1.0R or 1.5R, or TP2 at the second level, the trades in today's set make about
     +17R to +24R more over two years (+0.02 to +0.03R each).
   - But a further-out ladder also has a bigger "planned reward". So the live 1:1 check would now
     let through many signals it refuses today, and those signals lose money: -21R to -43R.
   - Net result: -3R to -21R for the four placement rules, and drawdowns get worse (37.5R becomes
     49R to 63R).
2. **The stricter 1:1 check at 1.25R (F1) is the best result tonight, but it is not a pass.**
   - +28.5R (+0.036R per trade), better in both years, worst drawdown 37.5R becomes 25.6R.
   - It removes 38% of the trades, and the interval still includes zero.
   - At 1.5R (F2) it removes 62% of the trades and loses in year 2.
3. **Re-entry while only the runner is left (R1)** would have added about 63 signals over two
   years (BTC 9, ETH 14). Testing it needs a new trade set built with that rule. That is your
   decision, so it was not built.

## What was run

The pre-registration was committed and pushed before any run:
`research/lab/PREREG_tp_placement_2026-12-09.md`, commit `67efc0d` on
`claude/research-loop-2026-12-09`.

- **Data.** Dev v2 `ceb1939b66e6` (791 trades) was rebuilt from the public archive, and the build
  printed the registered fingerprint. The companion files were rebuilt too (entry detail
  `0482c9fc6b34`, refused signals `6f09cac1c2ff`). Config `70c8b0e23495` is unchanged.
- **Ideas from the app.** None tonight (the export held 0). Nothing went into `idea_links.json` or
  `idea_outcomes.json`.
- **Harness.** Extended in its own commit (`44bc5d1`), as you allowed, with two new options:
  `tp_place` (TP1 distance and TP2 level) and `planned_reward_floor`. Unit tests are in
  `research/lab/tests/test_tp_placement_2026_12_09.py`.
  - All 65 earlier candidates keep their hashes.
  - Every stored dev v2 result was reproduced exactly before the runs.
  - One lab test fails, and it already failed before tonight: a line in the live code that the build
    cites has moved (journal, 6 Dec). Nothing else fails.
- **Slots.** N = 9. Your seven items took seven slots (six candidates, plus R1, which could not
  run). Slots 8 and 9 were left unused; the reasons are in the pre-registration. In short: no
  setup group in the losing-trade diagnostics loses enough to reach the bar, the strongest ones are
  already on the leaderboard, and the loss review and Day review findings are in the database,
  which the lab does not read.
- **Common to every candidate.** The live leg sizes (15/50/20/15) and the live stop are used
  everywhere.
- **SFP.** P1 and P2 name Nested and SFP, but the lab's trade sets hold no SFP trades. Only the
  Nested half was tested. Nothing was approximated for SFP.
- **Pass rule (fixed).** At 3 bps: at least +0.05R per trade over all slots, and better in both
  dev years.

## Results (dev v2, 3 bps)

Difference = candidate minus baseline, in R per trade over all slots, with the 95% interval.
Baseline: 791 trades, +4.2R net, worst drawdown 37.5R.

| Item | Candidate | Difference | Net change | Year 1 / Year 2 | Slots (trades taken) | Worst drawdown | Dev bar |
|---|---|---|---|---|---|---|---|
| P1 TP1 1.0R | `tp1-1r-rebuild` | -0.003 [-0.043, +0.038] | -3.1R | +3.8 / -6.9 | 1,221 (941) | 62.8R | fail |
| P2 TP1 1.5R | `tp1-15r-rebuild` | -0.011 [-0.053, +0.031] | -21.0R | -16.4 / -4.6 | 1,870 (1,113) | 54.3R | fail |
| P3 TP2 at second level | `tp2-second-level` | -0.013 [-0.055, +0.029] | -14.5R | +2.7 / -17.2 | 1,154 (924) | 49.0R | fail |
| P4 P1 + P3 | `tp1-1r-tp2-second` | -0.006 [-0.051, +0.038] | -9.2R | -3.0 / -6.2 | 1,467 (1,017) | 53.5R | fail |
| F1 floor 1.25R | `planned-reward-floor-125` | +0.036 [-0.015, +0.087] | +28.5R | +12.5 / +16.0 | 791 (488) | 25.6R | fail |
| F2 floor 1.5R | `planned-reward-floor-150` | +0.029 [-0.040, +0.097] | +22.5R | +25.7 / -3.2 | 791 (300) | 22.9R | fail |
| R1 re-entry | not run | - | - | - | - | - | needs a set v3 |

Full reports: `research/lab/results/<key>_dev.md`. Journal: `research/lab/JOURNAL.md`.

## The TP placement items (P1-P4), in plain words

The rules, as pre-registered:

- **P1 / P2.** Nested TP1 at 1.0R / 1.5R instead of 0.75R. TP2 and TP3 are then rebuilt exactly as
  live builds them: the first chart level beyond the new TP1, then the next. D-line is unchanged.
- **P3.** Every strategy: TP2 at the second level beyond TP1 (the nearest is skipped), TP3 at the
  level after.
  - With fewer than two levels, the live ladder stays as it is.
  - D-line has only two levels (the structure extreme and one higher-timeframe swing). Its TP2
    moves to the swing with 70% of the position, which is what live does when there is no TP3.
- **P4.** P1 and P3 together.
- **Refused signals.** Every new ladder goes through the live 1:1 planned-reward check, exactly as
  live would run it. A further-out ladder raises the planned reward, so some signals that the check
  refuses today would pass. Those signals are taken too, one position per coin, and each one is an
  extra slot.

Split of each result into the trades the bot takes today ("set") and the signals the new ladder
lets through ("admitted"):

| Candidate | Set trades (791): change | Admitted signals: taken / change | Set trades pushed out by an admitted one |
|---|---|---|---|
| P1 TP1 1.0R | +17.4R (+0.022 each) | 247 / -20.6R | 97 |
| P2 TP1 1.5R | +22.4R (+0.028 each) | 513 / -43.4R | 191 |
| P3 TP2 at second level | +19.3R (+0.024 each) | 201 / -33.8R | 68 |
| P4 P1 + P3 | +23.5R (+0.030 each) | 351 / -32.8R | 125 |

- **On today's trades, your instinct is right in direction.** A further TP1 or TP2 adds about
  +17R to +24R over two years. It is still under half of the +40R the bar needs. The set-trade
  numbers also include the trades that were pushed out by an admitted signal, so they are not a
  clean test of the ladder alone.
- **The cost comes through the 1:1 check, not through the ladder itself.** The check is what keeps
  weak setups out. With TP1 at 1.5R, almost every refused signal passes: 513 extra trades, -43R.
  The same thing happened on 6 Dec with the gap rule.
- **A next step, not run tonight.** Place the TPs further out, but run the 1:1 check on today's
  first-level ladder, so it refuses exactly what it refuses today. That idea comes from tonight's
  results, so it has to be pre-registered and run on another night, if you want it.

## The stricter 1:1 check (F1, F2)

- **F1 (1.25R)** refuses 303 more trades. They lost +189R worth of losers against -160R of
  winners, a net gain of +28.5R.
  - Better in both years, and the drawdown drops by a third.
  - All of the effect is on Nested. D-line plans sit well above 1.25R.
  - Most of the gain is on ZEC (+17.2R) and HYPE (+7.4R). BTC is -1.0R, ETH is +5.8R.
  - It is under the bar, and it trades 38% less.
- **F2 (1.5R)** refuses 491 trades. It cuts winners almost as fast as losers, and loses in year 2.
  Avoid.

## Re-entry while only the runner is left (R1)

Trade set v2 was built with one open position per coin. A signal that arrived while a position was
open never became a trade, so it is not in any registered file.

- Testing R1 needs a new set (version 3), with its own fingerprints and config version. That is your
  decision, so nothing was built or registered.
- What the lab could count from existing files: a read-only repeat of the v2 build reproduced
  exactly the 791 trades and the 454 signals blocked by an open position.
  - Of those 454, **63 arrived while the earlier trade had filled every target and only its runner
    was left.**
  - All 63 are Nested: 15m 34, 30m 18, 1h 11.
  - By coin: BTC 9, ETH 14, TAO 26, ZEC 12, HYPE 2.
- That is about 8% more trades over two years. It counts only the first step: an extra trade would
  itself block later signals. No result was computed for them.
- R1 is not in `idea_outcomes.json`. That file takes only ideas from the app, by their app ID, and
  R1 came from chat. It is recorded in the journal and here.

## Per coin, BTC and ETH first

Net R change against the baseline per coin (3 bps). The admitting candidates (P1-P4) have more
slots per coin than the baseline, because the admitted signals count too.

| Coin | Baseline net R (trades) | P1 | P2 | P3 | P4 | F1 | F2 |
|---|---|---|---|---|---|---|---|
| **BTC** | +12.2 (130) | -5.7 | +2.5 | -3.6 | +5.0 | -1.0 | +0.9 |
| **ETH** | +4.8 (169) | -7.1 | -17.1 | -14.6 | -18.8 | +5.8 | -4.8 |
| **BTC + ETH** | +17.0 (299) | -12.8 | -14.6 | -18.2 | -13.8 | +4.8 | -3.9 |
| TAO | +18.2 (218) | +6.8 | -9.2 | +8.6 | +5.4 | -1.0 | -2.6 |
| ZEC | -12.5 (218) | +3.7 | -5.7 | -6.6 | -6.9 | +17.2 | +17.2 |
| HYPE | -18.6 (56) | -0.7 | +8.4 | +1.6 | +6.0 | +7.4 | +11.9 |

For your two-coin question:

- **On BTC and ETH alone, the baseline already makes money**: +17.0R on 299 trades over two years
  (+0.057R per trade). All five coins together make +4.2R on 791 trades.
- **None of tonight's rules improves BTC + ETH by much.** F1 is the only one that helps: +4.8R. The
  four TP placement rules cost 13R to 18R there, mostly on ETH.
- This was found after looking at the results, and BTC + ETH is only 299 trades. A two-coin rule
  would need its own pre-registration. The 7 Dec ZEC/HYPE skip (+31.1R, not a pass) is the closest
  test already done.

## What to decide (questions for you)

1. Do you want the "further TPs, 1:1 check on today's ladder" variant pre-registered for another
   night? It is the one way left to test your TP question without the refused-signal effect.
2. Do you want a trade set version 3 built with re-entry when only the runner is left, so that R1
   can be tested? It adds about 63 signals on dev.
3. F1 (a 1.25R floor) is a weak lead, not a pass. Watch it, or drop it?

## Multiple testing

Six new dev trials tonight: 66 dev trials so far (50 distinct candidates, 40 on dev v2), and 0 on
the holdout. A pass would be a lead for the demo, not proof.
