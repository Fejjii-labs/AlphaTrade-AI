# Agent trading profile

Approved by Sofien on 28 Nov 2026. The in-app agent learns how Sofien actually
trades and decides, and uses it to challenge him with evidence.

**Read-only.** The profile reads recorded data. It places, changes or cancels no
order and changes no strategy, rule or setting. No model call produces a figure.

## What it reads

`services/trading_profile.py` (`load_profile`), newest 2,000 rows of each:

- SFP spotter calls (`sfp_spotter_decisions`, organization): Take/Skip, skip
  reasons, whether a note was left, and the simulated `result_r`
  (`docs/sfp_spotter.md`). Note text is not shown to the model.
- Closed hand Journal trades (user): sources `manual`, `blofin_demo_manual`,
  `manual_demo_test`, `imported`. R is computed from entry, exit and the planned
  stop; a trade without a stop has no R. A trade is SFP when a tag is `sfp` or
  its strategy label names SFP; the level type comes from the optional
  `sfp_details` column when it exists (Journal SFP details, PR #564), otherwise
  it is left out.
- Closed bot demo trades (`paper_execution`) with an automatic review tag
  `review:<code>` (`services/trade_review.py`).
- Accepted Lessons (`lesson_candidates.status = accepted`, user).

## What it computes

Computed on every read, so it is current after each new decision or trade (no
table, no migration). The minimum sample is `MIN_SAMPLE = 10`: below it, an
average or a rate is null and the text says "too few to judge (need 10)".

- SFP: setups alerted, taken, skipped, unanswered, with a note; the outcome of
  taken and of skipped setups in R (average and share above 0R, with n); taken
  minus skipped when both have enough; per skip reason, the outcome and a plain
  verdict (at or below -0.1R "that filter helps", at or above +0.1R "that filter
  may cost you", otherwise break-even); Take/Skip counts per coin, direction
  and level type.
- Hand trades: closed count, win rate, average R, review codes, SFP trades and
  their level types.
- Bot demo trade reviews: counts per review code.
- Accepted lessons: count and the three most recent (160 characters each).

## Where it is used

- **Chat.** When a message is about trading decisions (SFP, setups, take/skip,
  trades, journal, lessons, win rate, profile, "should I"), the agent service
  appends the profile to the turn's stored facts, at most 2,000 characters
  (about 500 tokens) of complete lines. The system prompt
  (`interactive_agent_system` v3) tells the model to quote figures with their
  sample size, never invent a figure, and say when the sample is too small.
- **Agent → Trading profile tab** (`/agent?tab=profile`): the same lines,
  grouped, from `GET /api/v1/agent/trading-profile`.
- **Month in review.** The first-of-month daily summary appends up to three
  lines: SFP calls and taken/skipped outcomes this month, and hand trades
  against last month (`demo_monthly_lessons.profile_change_lines`).
