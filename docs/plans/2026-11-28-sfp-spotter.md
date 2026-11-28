# SFP spotter plan (28 Nov 2026)

Owner approval: Sofien, 28 Nov 2026, relayed in the orchestrator's task for this
session (not Sofien's own message in this session). Two PRs, not merged by the agent.

## PR 1 `claude/sfp-spotter`: spotter on Telegram

1. Alert: one Telegram question per confirmed SFP setup with a plan
   (safety-alert path, default code `sfp_spotter_setup`, inline Take/Skip).
2. Inbound: callbacks and note replies through `TelegramPaperActivation`
   (bound owner chat only, idempotent), answer + edit the message.
3. Store: table `sfp_spotter_decisions` (migration `a35sfpspotter001` on
   `a34twofactorauth001`; single head), KEEP in `fresh_start_purge.py`.
4. Outcome: simulate every alerted setup from public BloFin candles
   (fill within 3 bars, stop first on a shared candle, 48-bar horizon, MFE/MAE).
5. Scanning: nothing enabled by the agent; the PR body names what the owner enables.

## PR 2 `claude/journal-sfp-form`: Journal "SFP details"

Optional section on the Journal trade page for trades tagged `sfp`, stored as
JSON on the trade, readable by the in-app agent.

## Deviations

- The plan was not opened as a separate draft PR: the owner had already approved
  the build; this file records it on the PR 1 branch instead.
- Level timeframe (daily/weekly) is not shown in the alert: the detector records
  swing/range/equal/HTF kinds, not a daily/weekly label.
