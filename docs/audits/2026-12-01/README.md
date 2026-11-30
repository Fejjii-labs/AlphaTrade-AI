# Audit, 1 December 2026

Read-and-report audit of main at `62a82fe7` (30 Nov 2026). It ran as four parallel sessions, one per area. A separate strategy refinement plan was written at the same time. No code was changed by the audit itself.

| Report | Critical | High | Medium | Low |
| --- | --- | --- | --- | --- |
| [Security](security.md) | 0 | 0 | 5 | 9 |
| [Trading logic, risk and money figures](trading.md) | 0 | 5 | 14 | 6 |
| [Product and UI](ui.md) | 0 | 4 | 13 | 10 |
| [AI agent, evals, tests and docs](agent-quality.md) | 0 | 4 | 9 | 8 |

Strategy refinement plan: [`../../strategies/refinement_plan_2026-12-01.md`](../../strategies/refinement_plan_2026-12-01.md).

## Combined priorities

These were checked by the reviewing session before the fixes were started.

1. **A stepped-exit entry that cannot be split gets no stop** (trading H-3). Confirmed in the code. Fix in progress.
2. **Unresolvable commands can still fill the 20-command reconciliation window** (trading H-4). Fix in progress.
3. **The agent's "Live bot settings" block can be wrong** (agent H-1). Confirmed on staging: the API service has none of the worker's bot settings. Fix in progress.
4. **Figures disagree between screens** (UI H-1, trading H-5).
5. **Targets fill on the last price per cycle; the backtest fills on touch** (trading H-2).
6. **Live D-line uses market entry, not the backtested retest entry** (trading H-1). A strategy decision.
7. **Nested 15m/30m: decide on data no choice has seen yet** (trading M-1, refinement plan N1).
8. **The agent's tests do not run on pull requests** (agent H-3, H-4).
9. **Trading limits are not visible in the app** (UI H-2), and abandoned uploads fill the upload quota (UI H-4).
10. **Security mediums:** login lockout of the real owner, shared paid services without per-organization limits, and upload size checked after the read.

Correction to the 30 Nov research note: the "−39.7R" for Nested 15m is the blind-year figure, not three years. Three years is about −38.7R. With ETH, ZEC and TAO and the 4h-trend filter, the blind year is still −5.7R. Most of the +11.9R three-year total comes from the second year. The coins and the filter were chosen after seeing the blind year, so this is a lead, not a result.
