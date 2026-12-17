# Outside monitoring

`GET /health` only proves the API process answers. `GET /health/deep` (no auth) also checks
that the paper worker is alive and still reaching its database, BloFin demo and Telegram.

## What `/health/deep` checks

| Check | Source | Failing when | Default limit |
|---|---|---|---|
| `database` | The API reads `controlled_runtime_status` | the read fails | |
| `worker_heartbeat` | `paper_worker` row, written by the worker every loop | older than the limit, or missing | `DEEP_HEALTH_WORKER_MAX_AGE_SECONDS=300` |
| `blofin_demo` | `blofin_demo_ok` row: last BloFin demo snapshot read that answered | older than the limit, or missing | `DEEP_HEALTH_BLOFIN_MAX_AGE_SECONDS=1800` |
| `telegram_poll` | `telegram_poll_ok` row: last `getUpdates` call that answered | older than the limit, or missing | `DEEP_HEALTH_TELEGRAM_MAX_AGE_SECONDS=600` |

`blofin_demo` is checked when `BLOFIN_DEMO_SNAPSHOT_SYNC_ENABLED=true` on the API or the
worker has written the row. `telegram_poll` is checked when `TELEGRAM_INBOUND_MODE=polling`
on the API or the worker has written the row. At boot, the worker deletes the row of a part
it does not run, so a part that is turned off stops being checked. Otherwise the check shows
`disabled`.

Responses: `200` with `{"status": "ok", "failing": [], ...}`, or `503` with
`{"status": "failing", "failing": ["worker_heartbeat_stale"], ...}`. Failing names are
`database_down` and `<check>_stale` / `<check>_missing`. When the database is down, the other
checks show `unknown`. The body holds only check names, states and a timestamp: no ids,
ages, hosts or errors. The response is not cached (`Cache-Control: no-store`).

## Telegram alerts

Alerts go only to the existing safety-alert chat (`TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID`).
Each incident sends one message when it starts and one "Back to normal" message when it ends.

- **API, worker heartbeat**: every `DEEP_HEALTH_ALERT_INTERVAL_SECONDS` (default 60, `0` = off;
  staging and production only), the API checks the worker heartbeat against
  `DEEP_HEALTH_WORKER_MAX_AGE_SECONDS`. The incident state is kept in the
  `incident:worker_heartbeat` row, so several API instances send it once. While the API
  cannot read its own database, it does not alert (the external checker covers that).
- **Worker, database**: the end-of-loop heartbeat write is the database probe. After
  `PAPER_WORKER_DB_FAILURE_ALERT_LOOPS` (default 5) failed writes in a row the worker alerts,
  and it sends the recovery message after the next write that succeeds.
- **Worker, BloFin demo**: after `PAPER_WORKER_BLOFIN_FAILURE_ALERT_LOOPS` (default 3) failed
  demo snapshot reads in a row (backoff cycles do not count) it alerts. The recovery message
  follows the next read that answers.

Without a bot token and chat id nothing is sent and only the log line
`outside_monitoring_incident` is written.

## Pointing a free uptime checker at it

Any free HTTP checker works. With UptimeRobot (free plan, 5-minute interval):

1. Add a new monitor. Type: **HTTP(s)**.
2. URL: `https://<api host>/health/deep` (the staging API URL from the Render dashboard).
3. Interval: 5 minutes. Keep the default "up" condition: any 2xx is up, so a 503 is down.
4. Alert contact: Sofien's email (UptimeRobot's own notification; no app credential is involved).
5. Optional: a second monitor on `/health` tells "API down" apart from "worker down".

When it fires, call `/health/deep` and read `failing`, then check the worker logs on Render
(`paper_worker_component_failed`, `paper_worker_heartbeat_unpublished`,
`blofin_demo_snapshot_cycle_failed`, `telegram_inbound_lane_error`).

Do not point the checker at `/health/paper-worker`: while the heartbeat is stale, that route
sends a Telegram alert again every 15 minutes it is polled.
