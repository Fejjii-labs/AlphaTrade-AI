# Plan: owner "Close now" for open bot BloFin demo ladder trades

Status: implemented in PR #623 (`claude/demo-close-now`). Written after the fact at the
coordinator's request (AGENTS.md "Plans"); the coordinator's task brief of 3 Dec 2026 was the
working plan. Deviations from that brief are listed at the end.

## What

An owner-only "Close now" (one trade) and "Close all bot trades" on the Bot page for the bot's
open BloFin **demo** ladder trades. The bot closes the position with its own reduce-only market
order on its next ladder step, so the step, the exit proof and the journal reconcile.

## Why

Requested by Sofien on 3 Dec 2026 (relayed by the coordinator). Closing a bot ladder position by
hand on BloFin leaves a closing order without the bot's client id: the ladder step holds on
`unexplained_order`, the kill switch arms and the journal exit stays held.

## Safety rules

- BloFin demo only. The request is refused unless demo partial exits are on, which require the
  demo exchange mode and real trading off. `exchange_safety`, `blofin_readonly_access`, the live
  client and `blofin_client.py` are not changed. Entries are not changed.
- Owner only, never a guest sandbox (router dependency plus the guest gate), pinned to the
  configured governed demo organization, user and account.
- Reduce-only, closing side, never more than the recorded remainder, only when BloFin's position
  equals the record. One close at a time: a live or ambiguous close is read back by client id and
  never doubled.
- Protection never stops: a request that sends nothing falls through to the normal step (crossed
  stop, targets, backup stop placement and tightening; never loosened).
- Runs under the kill switch, worker pause and loss lock (risk reduction). Refused under the
  operator holds, position lineage, an unreadable entry and an unmanageable ladder; refused when
  attempts run out or a mismatch lasts 5 minutes. Every refusal is recorded and pages once.
  The 5 minutes are counted from a stored audit event (`demo_close_stuck`, recorded once when
  the close first cannot be sent and once when it can again), not from worker memory, so a
  worker restart neither resets nor shortens them (follow-up of 4 Dec 2026). A spell ends only
  when a close is sent again, and a request may start 3 spells; the next one refuses it.
- Durable and auditable: request, accepted send, failed sends and refusal are audit events on the
  execution command. No migration (one open migration PR at a time).
- The exit reason "closed by the owner" comes from recorded fills of our own `cn` orders, never
  from the request alone.
- The only backup-stop cancel: after the owner close's fills closed the ladder and the position is
  flat (BloFin normally cancels it itself).

## Deviations from the brief

- No `demo_close_requests` table: audit events instead (the one-migration rule; #601 holds it).
- Owner-close fills use the existing `stop` kind with `owner_close` evidence, because the
  `position_exit_events` CHECK constraint lists the kinds and widening it is a destructive change.
