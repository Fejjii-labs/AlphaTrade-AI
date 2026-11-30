# Security audit, 1 December 2026

Scope: `main` at `62a82fe7`. Read-only review of the backend, the frontend and the Render blueprint.
No code was changed. No service was called. No secret value was read or printed.
No tests were run, so every result below comes from reading the code.

## One-page summary

The security posture is strong. I found no critical and no high issue.

What is solid:

- Every route that is not a health check, a signed webhook or a sign-in step needs a bearer token. I checked all 401 routes by walking the live route table, not by reading source.
- Every user-owned lookup I traced is scoped to the organization and, where needed, the user. This includes knowledge documents, memory notes, chat attachments, saved entries, strategies and journal trades.
- The agent cannot act on its own. The model never calls tools. A message is routed by fixed rules to a closed list of actions. Anything that writes needs a separate, human confirm call. The only trade path ends in a paper-only account.
- No path reaches a live BloFin host. Settings, the client and several callers each refuse it.
- Telegram accepts one private chat bound to one organization. Take/Skip presses are checked against that binding.
- The frontend renders everything as plain text. It has no `dangerouslySetInnerHTML` and a strict content security policy.

What needs attention (all medium or low):

1. Registration is open, and every new user owns their own organization. Several routes use shared keys or shared paid services but have no per-organization pin or rate limit. A stranger can spend the shared BloFin demo quota and the shared embedding budget.
2. If billing is switched on without a Stripe key, the webhook accepts a fixed public string as a valid signature.
3. A journal upload is read fully into memory before its size is checked.
4. Ten wrong passwords for an email lock that email out for 15 minutes, for the real owner too. Someone who knows the owner's email can keep the owner out of the app, including the kill switch.

Counts: critical 0, high 0, medium 5, low 9.

## Findings

### Critical

None.

### High

None.

### Medium

#### M-1. The shared BloFin demo key is used by any organization owner, with no pin and no rate limit

- Where: `backend/src/app/api/routes/exchange.py:140-160` (`/exchange/diagnostics/summary`), `:193` (`/exchange/status`), `:215-235` (`/exchange/instruments`). The summary builder is `services/exchange_diagnostics_service.py:196-300`.
- What goes wrong: balances, positions, orders and cancel in the same router call `ensure_demo_account_organization` (`core/exchange_demo_access.py:38`), so only the pinned organization may use the shared demo account. These three routes skip it. They need only `OwnerDep`. Anyone who registers is the owner of a new organization.
- Scenario: a stranger registers (10 per hour per IP), then loops on `/exchange/diagnostics/summary`. Each call makes up to five calls to BloFin with the bot's demo key (instruments, leverage, position mode, positions). The response also shows `venue_positions_count` of the shared account. Heavy use can exhaust the bot's BloFin rate budget or get the IP banned, which would degrade the autonomous demo trading.
- Likelihood: medium. It needs only a free account. No money is at risk; the effect is on the bot's availability and on information about the demo account.
- Fix: call `ensure_demo_account_organization` in the diagnostics builder route before any venue call. Add a `tenant_rate_limit_dependency` to all three routes. `status` and `instruments` can then stay as they are.

#### M-2. A mock billing provider accepts a fixed string as a valid webhook signature

- Where: `backend/src/app/providers/billing/mock.py:101` (`return signature_header == "mock-signature-valid"`). Chosen by `providers/billing/factory.py:16-23` whenever `BILLING_ENABLED=true` and `STRIPE_SECRET_KEY` is empty. Nothing in `core/deployment_safety.py` forbids that pair.
- What goes wrong: `POST /billing/webhook` is public. With that pair of settings, anyone can send `Stripe-Signature: mock-signature-valid` and a body naming any organization id. `_process_webhook_event` (`services/billing_service.py:423-455`) then upgrades that organization's plan and quota, or cancels its subscription.
- Scenario: an operator turns billing on in staging before the Stripe key is added. A stranger gives a free plan to their own organization, or cancels another's.
- Likelihood: low today (billing is off by default and the blueprint does not enable it), but one environment variable away.
- Fix: in staging and production, refuse `billing_enabled=true` without a Stripe key and a webhook secret. Better, make the mock provider unavailable outside `local`.

#### M-3. `/knowledge/search` has no rate limit and no quota, and it calls the paid embedding API

- Where: `backend/src/app/api/routes/knowledge.py:231-243`; `services/rag_service.py:409-430`.
- What goes wrong: every call embeds the query with the shared OpenAI key and queries Qdrant. Ingest routes in the same file have a rate limit and a quota. Search has neither. Any member, including a viewer, can call it.
- Scenario: a free account loops on the route for hours. The shared embedding spend and the vector store load grow with no cap.
- Likelihood: medium. It is cheap per call, but there is no ceiling.
- Fix: add a `tenant_rate_limit_dependency` and a quota check. I did not review every other route that reaches a model or an embedding call. Please check that each has a limit (**UNVERIFIED** outside the routes named here; `/agent/turns` and `/chat/message` do have one).

#### M-4. A journal attachment upload is read fully into memory before the size check

- Where: `backend/src/app/api/routes/journal.py:636` (`content = await file.read()`), then the 5 MiB check inside `services/journal_attachment_service.py:211`.
- What goes wrong: the agent and Knowledge uploads are bounded by `api/knowledge_file_route.py`. This route is not. Starlette writes a large multipart file to disk and `read()` loads all of it into RAM. No global body-size limit exists (I searched for one).
- Scenario: a trader account posts a multi-gigabyte file. The API process runs out of memory and restarts, which also stops the bot's API surface.
- Likelihood: medium. It needs a login, which anyone can get.
- Fix: use the same bounded route class, or read in chunks and stop at the limit. Add a proxy-level body limit as a second layer.

#### M-5. Failed logins lock the email out for everyone, including the real owner

- Where: `backend/src/app/security/rate_limit.py:390-431`; used at `api/routes/auth.py:132`. Defaults: 10 failures, 15 minutes (`core/config.py:880-881`).
- What goes wrong: `enforce_login_email_limit` runs before the password check and is keyed on the email only. A correct password is refused while the counter is full.
- Scenario: an attacker who knows the owner's email sends 10 bad logins every 15 minutes, from a few IPs. The owner cannot sign in. During an incident the owner cannot reach the kill switch in the app.
- Likelihood: medium for a targeted attacker; the email of the single real operator is easy to learn.
- Fix: key the failure counter on email and IP together, or let a request with a valid remembered-device token or a recent session through. Keep a global per-email ceiling that is much higher. Make sure there is an out-of-band way to arm the kill switch (the `GLOBAL_KILL_SWITCH_ACTIVE` setting is one).

### Low

#### L-1. Public webhooks and uploads read the whole body before any check

- `api/routes/tradingview.py` (`await request.body()`) and `api/routes/billing.py:123` read the full body before the signature check. `KnowledgeFileRoute` buffers up to 5 MiB before auth runs (`api/knowledge_file_route.py:26-45`). A stranger can hold memory with large or slow bodies; the per-IP limit counts requests, not bytes.
- Fix: add a body-size cap at the proxy and in an ASGI middleware, and read the signature headers first.

#### L-2. Sign-in and registration reveal which emails have accounts

- `services/auth_service.py:98`: an unknown email returns before any bcrypt work, so response time differs from a known email with a wrong password. `:71`: registration says "An account with this email already exists."
- Fix: verify against a fixed dummy hash for unknown emails. Registration enumeration is a common trade-off; at least rate-limit it, which is already done.

#### L-3. Most secret settings are not hidden from `repr`

- `core/config.py:228` (`telegram_bot_token`), `:224` (`telegram_webhook_secret`), `:559` (`alert_webhook_secret`), `:653` (`database_url`, includes a password), `:669` (`redis_url`), `:671` (`qdrant_api_key`), `:675` (`openai_api_key`), `:782` (`langsmith_api_key`), `:787` (`metrics_scrape_token`), `:790` (`jwt_secret`), `:899-907` (SMTP, Resend, SendGrid, Stripe). Only the BloFin, TradingView and two-factor keys use `repr=False`.
- I found no place that prints the whole settings object, so there is no leak today. A future `logger.info(settings)` or a validation error would expose them.
- Fix: `Field(repr=False)` or `SecretStr` for all of them.

#### L-4. The document parser child process inherits the full environment

- `services/knowledge_file_import.py:70-77` calls `subprocess.run` with no `env=`. The child parses untrusted PDF and DOCX input with limits on memory and CPU, but it can read every environment secret if a parser bug is exploited.
- Fix: pass a minimal `env` (for example only `PATH` and `PYTHONPATH`). Also set `RLIMIT_NPROC` and `RLIMIT_FSIZE` in the child.

#### L-5. A password reset leaves other open access tokens valid for up to 15 minutes

- `services/account_service.py:206-212` revokes all refresh tokens and all remembered devices, but denylists only the access token sent with the confirm call. Access tokens live 15 minutes (`core/config.py:795`).
- Fix: store a per-user "tokens valid after" time and check it in `resolve_tenant`.

#### L-6. Journal attachments trust the client's type and filename

- `services/journal_attachment_service.py:201-206` checks the declared content type only; it never checks magic bytes. `api/routes/journal.py:681` builds the download header with `filename.replace('"', "")`. A filename with a line break or a non-Latin-1 character makes the header invalid and the download returns a 500. Download is always `attachment` with `nosniff`, so there is no script risk.
- Fix: sniff the bytes as the agent path already does (`interactive_agent/attachments.py:30`), and use an RFC 5987 `filename*` header.

#### L-7. The metrics token check can throw on non-ASCII input

- `api/routes/metrics.py:36`: `secrets.compare_digest` on two `str` values raises `TypeError` for non-ASCII text (I confirmed this in Python). The result is a 500 instead of a 401. Only matters when metrics are enabled.
- Fix: compare `.encode()` bytes.

#### L-8. Cookie-mode sign-in has no explicit CSRF defence

- Staging sets the refresh cookie to `SameSite=None` (`render.yaml:92`, `:221`). `/auth/refresh` and `/auth/logout` accept that cookie. They are protected today only because the body is required JSON, a cross-site JSON post needs a CORS preflight, and FastAPI 0.136 rejects a body with no `Content-Type` (`strict_content_type`, default on). That is a sound but indirect defence.
- Fix: also require a custom header or check `Origin` on the two cookie endpoints. Keep `SameSite=Lax` if the frontend and API can share a site.

#### L-9. The rate limiter sets the expiry in a second step

- `security/rate_limit.py:148-157`: `INCR` and `EXPIRE` are separate calls. If the process stops between them, the key never expires and that IP or email stays limited until Redis is cleared. Rare.
- Fix: use a Lua script or `SET key 0 EX n NX` before `INCR`.

## Checked and found sound

- **Route auth.** All 401 routes were listed from the running app. Only `/health*`, `/metrics` (token-gated, off by default), `/providers/status` (status only), the two signed webhooks and the sign-in steps lack a bearer token. Only two mutating routes accept any member without a role check (`/knowledge/search` and `/human-vs-system/{id}/analyze`); neither writes data.
- **Tenant isolation.** Traced and scoped: knowledge list, delete, retry and chunks (`services/rag_service.py:350-400`); vector search (post-filtered against the database, `:493-505`); agent context (`interactive_agent/knowledge_context.py:153-205`); memory notes (`services/agent_memory_service.py:134-315`); chat attachments (`interactive_agent/attachments.py:105-125`); saved entries; strategy versions in replay, backtest, paper validation and rollback (all check `strategy_id` against an owner-scoped strategy); manual levels; learning evidence; Take/Skip rows (`services/sfp_spotter.py:517`). Foreign ids look like missing ids.
- **Passwords and tokens.** bcrypt with a 72-byte guard. JWT requires `exp`, `iat`, `sub`, `org_id`, `type`. Weak or short signing keys are refused outside local. The role is re-read from the database on every request. Refresh tokens are hashed, rotated, and reuse revokes every session. A refresh token is revoked on 2FA enable and on password reset.
- **Two-factor.** Secrets are AES-256-GCM, bound to the user. Enrolment outside local needs its own key. Recovery codes are keyed HMAC digests. A TOTP step cannot be reused (`last_used_step`). Failures are counted in a committed transaction and lock after 5. The pending login token is single-use, recorded under a row lock. Disable needs the password plus a code. Remembered devices are revocable rows.
- **File parsing.** Size is bounded before parse. DOCX is checked for entry count, expanded size, ratio, encryption and XML entities (`defusedxml`). PDF has page and stream limits. Parsing runs in a child with memory and CPU limits, an 8 second timeout, and a two-slot cap. Images are never decoded by the server (magic-byte check only), so there is no image decompression risk. Chat attachment downloads use a sniffed type, `nosniff`, and are per-user.
- **Agent is advice-only.** No tool-calling in the model client. Routing is by fixed rules (`interactive_agent/action_registry.py:299-364`). A turn never confirms. Writes need `/agent/proposals/{id}/confirm` with a hash. Paper execution is limited to `PAPER` accounts (`services/agent_paper_execution.py:137`). Uploaded text is fenced and labelled untrusted (`attachments.py:211`, `:271`). Memory notes proposed by the model stay pending until the user confirms.
- **Telegram.** Webhook secret compared in constant time and empty never matches. Only private chats are parsed. The update's chat must equal the bound chat, and the binding must be verified, private, organization-matched and bot-matched. Callback nonces are looked up by hash and checked against organization, bot and chat. Spotter presses only write a rating and are scoped to the bound organization. Send errors are swallowed without the token URL.
- **Real-money guards.** `trade_live` is refused. Production hosts are refused in every mode. Only `demo-trading-openapi.blofin.com` over TLS is allowed, checked at settings load and on every client call (`core/exchange_safety.py`, `providers/exchange/blofin_client.py:112,198`). The client does not follow redirects. Demo account routes, risk bot settings and autonomous settings are pinned to one organization and user.
- **Secrets in logs.** A redaction processor and a traceback cap are installed (`core/logging.py`). Mock email logs only the template and domain. Query values are redacted in access logs. The Telegram and webhook paths log no secret.
- **Frontend.** No `dangerouslySetInnerHTML` or `innerHTML`. Agent answers, document summaries, notes and names are rendered as React text. Links are built from `encodeURIComponent` ids. Blob image URLs come from sniffed image types only. CSP sets `script-src-attr 'none'` and `frame-ancestors 'none'`. Only non-secret `NEXT_PUBLIC_*` values are bundled.
- **CORS.** Origins are an explicit HTTPS list; `*` and localhost are refused outside local.
- **Client IP.** `X-Forwarded-For` is trusted only for the configured hop count (one on Render).
- **Outbound requests.** No user-supplied URL is fetched. The alert webhook URL is a setting.

## What I could not check

- **Dependencies.** The lockfiles pin versions newer than my knowledge (for example `next 15.5.18`, `starlette 1.2.1`, `pypdf 6.19.0`, `cryptography 50.0.2`). I cannot say which have known advisories, so I report none. Please run `uv`/`pip-audit` and `npm audit` on a networked machine.
- **Runtime behaviour.** I did not start the app against a database, so nothing here is confirmed by a request. The M-3 and M-4 impact numbers depend on host limits I could not see (Render's body size cap and memory).
- **All 166 id-based routes.** I traced the high-risk ones (documents, memory, attachments, saved entries, strategies, levels, proposals, Take/Skip). I did not read every route in alerts, journal, positions, approvals, experiments, lessons and the risk-policy routes one by one. A test that calls each id route with a second organization's token would close this gap.
- **Other uncapped model calls.** Routes besides the ones named in M-3 that reach a model or embeddings may lack limits (**UNVERIFIED**).
- **Deployed configuration.** I read `render.yaml` only. Real environment values, the Render proxy body limits, Redis availability and the Vercel project settings were out of reach by rule.
- **Provider side.** Stripe, BloFin, Telegram and OpenAI behaviour and key scopes (for example whether the BloFin demo key has withdraw rights) cannot be seen from the code.
- **Database.** Row-level security and role grants, if any, live outside the repository files I read.
