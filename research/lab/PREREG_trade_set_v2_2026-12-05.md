# Pre-registration: trade sets v2, built with the live bot's current entry rules (2026-12-05)

Written, committed and pushed **before any v2 set is built and before any run**. Nothing below
changes after a result is seen; a deviation is reported as a deviation in
`docs/strategies/trade_set_v2_2026-12-05.md`.

Owner decision (Sofien, 5 Dec 2026): rebuild the lab's trade sets so that they hold the trades the
live demo bot would take today, then re-run the baseline and the most informative earlier
candidates on the new dev set. Research only: no production code, setting or env value changes.

## Why

The dev set `ef7c37ad19a1` (1,128 slots: 749 Nested, 379 D-line) was built on 3 Dec with looser
entry rules than live. `docs/strategies/dline_baseline_retest_2026-12-05.md` (PR #636) listed the
differences that sit in the set itself. Exits already match live (config version 2).

## The v2 entry rules (exact)

Settings are the staging values given by the owner on 5 Dec; code paths are under
`backend/src/app/`. Every number is fixed here and stored in `config.json` (`trade_set_rules`),
which `build_trades.py` reads.

**Both families**

1. Raw signals: the bot's own detectors through `signals.py`, unchanged (Nested: `detect_nested`
   on a rolling 256-candle window; D-line: `detect_dline_live`, 1h). The dev-period signal files
   of the v1 build are reused as they are (they are raw detector output and hold no entry rule);
   one chunk is regenerated to confirm the files are reproduced exactly. Holdout-period signals
   are generated new, the same way.
2. Market entry at the open of the candle after the trigger candle. Unchanged.
3. The live pre-trade checks `bt3y_common.live_checks` (stop and targets on the right side of the
   10 bps entry zone, size-weighted planned reward at least 1x risk, fee rule). Unchanged.
4. **One open position per coin, across both families** (live:
   `services/autonomous_trading_guard.open_symbol_position_refusal`, "whichever strategy or
   direction"). v1 allowed one per coin *and family*. A signal that arrives while a position on
   the coin is open is dropped. "Open" = from the entry until the baseline exit at 0 bps, with the
   config version 2 baseline exits (no break-even after TP1 in either family). Signals are taken
   in time order; signals with the same time are ordered by timeframe text, direction, family
   (the v1 order, now written down; the live order inside one scan cycle is UNKNOWN).

**Nested**

5. Trigger timeframes 15m, 30m, 1h (`GOVERNED_DEMO_NESTED_TIMEFRAMES`). Unchanged.
6. Stage N2 or later (`GOVERNED_DEMO_NESTED_MIN_STAGE=N2`). Unchanged.
7. **New: 15m only with the 4h trend** (`GOVERNED_DEMO_NESTED_HTF_TREND_TIMEFRAMES=15m`). The
   trend is computed as live does (`services/nested_htf_trend.htf_trend`): the last 150 4h candles
   closed at the signal time, EMA-50 seeded with the first close; a long needs the last close
   above the EMA, a short below; fewer than 51 candles = unknown = no trade.
8. **New: TP2 / TP3 swings from the 256 trigger candles**, as live
   (`strategy_brain/assembly.py:92-103`, `services/automated_paper_loop.htf_swing_levels`): the
   256 trigger candles ending with the trigger candle are grouped four at a time into candles of
   the chart 4x up (UTC-aligned, incomplete groups dropped); a swing needs two such candles on
   each side. v1 read the last 120 candles of the higher chart instead. The ladder rule itself is
   unchanged: TP1 15% at 0.75R; TP2 50% at the first of the measured move and these swings beyond
   TP1 (TP1 + 1R when there is none); TP3 20% at the next one (TP2 70% when there is none); 15%
   runner on the 5-candle trail.

**D-line**

9. 1h only (`GOVERNED_DEMO_DLINE_TIMEFRAMES=1h`). Unchanged (v1 held only 1h).
10. Reward to TP2 at least 2x risk at the entry. Unchanged.
11. **New: stop at least 1.5% of the entry price away**
    (`GOVERNED_DEMO_DLINE_MIN_STOP_DISTANCE_PERCENT=1.5`;
    `services/governed_blofin_demo.py`, `dline_stop_too_close_for_fees`: refused when
    `risk * 100 < entry * 1.5`).
12. The detector's own ladder. Unchanged.

SFP is watch-only live and stays out of the sets.

## Live entry gates that are NOT modelled (decided before the build)

| Gate | Why not |
|---|---|
| Liquidation buffer (liquidation at least 2 stop distances from the entry, `demo_leverage_config.demo_liquidation_refusal`) | Needs the leverage per coin stored in the staging database and BloFin's maintenance tiers read at trade time. Neither is in the repository, and this work makes no BloFin or database call. The report only counts how many v2 trades have a stop wider than 4.5% of the entry (roughly where the rule would bite at the code default of 10x). |
| Grade gate (`demo_risk_v2.demo_grade_risk`: grade C refused when `grades_gate_entries` is on) | The switch is a database setting; its staging value is UNKNOWN from the repository. |
| Daily stop, equity stop, kill switch, breaker | Depend on the account's equity and the day's realised result. |
| Size, margin, order-book depth, venue minimum size | Depend on account size and the live order book. |
| Quote freshness, Binance/BloFin price difference (20 bps), plan validity window, unresolved earlier entry on the coin | Operational; not visible in candles. |
| Entry price | Live fills at the BloFin book a few seconds after the candle closes; the lab uses the Binance next-candle open with 0 / 3 / 5 bps slippage. |
| Small differences in the Nested ladder arithmetic | The lab keeps `bt3y_simulate.ladder_for` (a level counts when it is more than one tick beyond; prices rounded to the nearest tick); live counts any level beyond and rounds toward the entry. |
| D-line scan window | The lab scans continuous history with 45 days of warm-up; live scans the last 256 trigger candles (the detector's own look-back is 120). Not changed; a report-only check re-runs the detector on the live window at each dev v2 D-line trade and counts how many signals are reproduced. |

## What stays the same

- Periods: dev 2023-11 to 2025-10 (two scored periods), holdout 2020-01 to 2023-10 (four scored
  periods). Coins: BTC, ETH, ZEC, TAO, HYPE on dev; BTC, ETH, ZEC on the holdout.
- Baseline exits (config version 2 `baseline_rules`), slippage levels 0 / 3 / 5 bps, costs, the
  pass rule, the candidate schema, every candidate file and hash.
- The v1 dev set `ef7c37ad19a1`, its data folder, every existing leaderboard row and every
  existing result file: untouched, kept as the v1 record. A v1 holdout was never built.
- Data: Binance USD-M candles and funding from `data.binance.vision` only. The archive starts
  on 2020-01-01 (ZEC in 2020-02), so the first days of 2020 have no signals until the warm-up
  windows are full (256 trigger candles; 51 4h candles for the trend).

## Versioning

- `config.json` version 2 -> 3: `sets.dev.file` = `dev_v2.json`, `sets.holdout.file` =
  `holdout_v2.json`, `set_version` 2, and the new `trade_set_rules` block. `build_trades.py`
  without that block builds as v1 did.
- A tracked register `research/lab/trade_sets.json` holds, per set version, the fingerprint and
  the trade counts of each set. From config version 3 the runner refuses a set whose fingerprint
  is not the registered one, so a rebuilt data folder must reproduce the set exactly.
- New rows carry the new config SHA and the new set SHA; result files are named by candidate and
  config as before, so nothing is overwritten. `export_web.py` adds the set version and the
  baseline version to every run, and the Results tab shows them as a small label.

## Holdout

Building `holdout_v2.json` is allowed. Its outcomes are never looked at: no candidate and no
baseline report is run on it, its trade results are not printed, and only its fingerprint and its
trade counts (by family, timeframe, coin and period) are recorded. It stays locked: `run.py`
opens it once per candidate, only for a candidate with a passing dev row under the new config.

## Runs (dev v2, this order, candidates unchanged)

The baseline is the reference inside every run. Then:

| Group | Candidates |
|---|---|
| Break-even after TP1 | `stop-be-after-tp1` |
| Stop after TP1, V1-V5 | `stop-minus-half-after-tp1`, `stop-be-on-close-beyond-tp1`, `stop-be-after-tp2`, `tp1-30-minus-half`, `tp2-time-exit-12` |
| Runner rules R1-R3 | `runner-swing-x4`, `runner-swing-from-tp2`, `runner-giveback-lock` |
| Structure stops S1-S5 (only if a run takes minutes, not hours) | `stop-struct-swing-trade`, `stop-struct-swing-htf`, `stop-struct-step-lock`, `stop-struct-range`, `stop-struct-no-be-swing-from-tp2` |

No new candidate, no changed number, no second variant.

## Pass rule (fixed, unchanged)

`config.json` at 3 bps. **Dev**: at least +0.05R per trade over all slots and better in both
periods. **Holdout** (dev passers only, once each, through `run.py`): at least +0.05R per trade,
paired 95% interval above zero, better in at least 3 of 4 periods. These candidates have already
been looked at on dev v1 (up to twice); dev v2 shares most of its price history with dev v1, so a
pass is a lead for the live demo, not proof.

## How results are compared

- **Counts**: trades per family, timeframe and coin, v1 against v2 (dev), and which rule removed
  how many signals. Holdout v2: counts only.
- **Baseline, v1 against v2** (dev, 3 bps, config version 2 exits on both): R per trade with a 95%
  interval (mean +/- 1.96 standard errors) for all, Nested and D-line. The two sets hold different
  trades, so this is two separate readings, not a paired test. Report-only.
- **Re-test table**: per candidate, the paired difference against the baseline on dev v2 (with
  interval, periods better, pass or fail) next to its last dev v1 number.
- **Conclusions**: what the v2 numbers change in the earlier notes. A change of sign inside
  overlapping intervals is reported as "not distinguishable", not as a finding.

## Limits

Binance candles stand in for BloFin; funding is an estimate; the gates in the table above are not
modelled; one-minute bars decide the order inside a minute (stop first). The trade sets are fixed:
a candidate that changes exit timing does not change which later signals the one-position rule
would have blocked.

## Amendment 1 (5 Dec 2026, after independent review; before any holdout use)

The text above is unchanged. One rule was built wrongly and is corrected here.

- **Rule 7, 4h trend.** The first build treated the trend as unknown only with fewer than 51 closed
  4h candles. Live asks its market source for at least 150 (`services/governed_blofin_demo.py`,
  `_nested_trend_refusal`, `min_final_bars=TREND_READ_BARS`) and treats a failed read as unknown,
  so with 51 to 149 closed candles live does not trade Nested 15m. The corrected rule: **fewer
  than 150 closed 4h candles = unknown = no trade** (`config.json`
  `trend_4h_unknown_below_read_bars`). It only matters in the first 25 days of a coin's candles
  (TAO and HYPE after listing on dev; the start of 2020 on the holdout).
- **Consequence.** Both sets were rebuilt: dev `deda70d865ee` (795) -> `ceb1939b66e6` (791);
  holdout `5e48eeb3d089` (985) -> `481647ac3bc4` (980). The config SHA changed
  (`6865e4e3e92f` -> `70c8b0e23495`, still version 3, never merged in its first form). The first
  build is recorded in `trade_sets.json` `superseded`.
- **The holdout was not involved.** No candidate and no report had run on either holdout build,
  and nothing of either was read: only fingerprints and counts.
- **Dev had been seen.** The baseline and the fourteen candidates had already been run on the
  first dev build (all failed). They were re-run unchanged on the corrected set, in the same
  order; the 14 rows of the first build existed only on this branch and were removed from it
  (commit `36a4834a` keeps them). The corrected numbers differ in the third decimal; no pass or
  fail changed. The correction was not chosen by looking at results: it came from the review of
  the live code.
- **Also from the review.** `run.py` now refuses any config that is not the registered current
  one and opens a locked set only with the lab's own leaderboard; a re-run on another trade set
  counts as another dev trial.
