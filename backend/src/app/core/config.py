"""Application settings loaded from environment variables.

Settings are the single source of truth for runtime configuration. They are
validated at startup so the service fails fast on misconfiguration rather than
silently running with unsafe defaults.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from functools import lru_cache
from ipaddress import IPv6Address, ip_address
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import Field, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


def _invalid_langfuse_setting(field: str, message: str) -> ValidationError:
    # Model validators otherwise attach the complete settings input, including credentials.
    return ValidationError.from_exception_data(
        "Settings",
        [
            {
                "type": "value_error",
                "loc": (field,),
                "input": None,
                "ctx": {"error": ValueError(message)},
            }
        ],
        hide_input=True,
    )


class Environment(StrEnum):
    """Deployment environment."""

    LOCAL = "local"
    STAGING = "staging"
    PRODUCTION = "production"


class DeploymentProfile(StrEnum):
    """Which safety profile a deployed environment runs under.

    ``standard`` keeps the historical posture: staging may run the paper/demo
    stack, production runs the API only. ``production_demo`` lets
    ``ENVIRONMENT=production`` mirror staging (paper/demo trading, Watcher,
    Telegram, live public market data) while every real-money block stays.
    It is refused outside ``ENVIRONMENT=production``.
    """

    STANDARD = "standard"
    PRODUCTION_DEMO = "production_demo"


class ExecutionMode(StrEnum):
    """Trading execution mode.

    ``paper`` is the only valid trading mode. ``trade`` is a tombstone: selecting
    it refuses Settings construction in every environment. ``read_only`` may be
    constructed for a future read-only process but cannot be combined with an
    execution-capable composition root (API, worker, AgentRuntime, ExecutionService).
    """

    PAPER = "paper"
    READ_ONLY = "read_only"
    TRADE = "trade"


class TelegramInboundMode(StrEnum):
    """How paper Telegram receives updates. Off is the only default."""

    OFF = "off"
    POLLING = "polling"
    WEBHOOK = "webhook"


class ExchangeMode(StrEnum):
    """Exchange connectivity for paper flows.

    This axis is INDEPENDENT from ``execution_mode``/``enable_real_trading``.
    It controls only whether paper trading talks to an external demo exchange.

    * ``paper_internal`` (default): pure in-database simulation, no exchange calls.
    * ``paper_exchange_demo``: routes paper orders to an allowlisted BloFin *demo*
      account. Still not real money; requires ``execution_mode=paper`` and
      ``enable_real_trading=false`` (enforced in :mod:`app.core.exchange_safety`).
    * ``trade_live``: an explicit tombstone. Selecting it refuses startup. Real
      exchange execution is intentionally never implemented.
    """

    PAPER_INTERNAL = "paper_internal"
    PAPER_EXCHANGE_DEMO = "paper_exchange_demo"
    TRADE_LIVE = "trade_live"


# Projected Watcher scopes may use these. Each is a whole number of 15m bars.
# Local-only development signing key. Outside local it is accepted solely by a
# disarmed worker (no HTTP surface, never signs or verifies tokens); the API and
# armed workers refuse it in ``deployment_safety`` and ``security.tokens``.
DEFAULT_LOCAL_JWT_SECRET = "dev-only-change-me-before-production"
WEAK_JWT_SECRETS = frozenset(
    {
        DEFAULT_LOCAL_JWT_SECRET,
        "change-me-in-production-use-long-random-value",
        "changeme",
        "secret",
    }
)
_JWT_PLACEHOLDER_MARKERS = ("replace", "placeholder", "change-me", "change_me", "changeme")
JWT_ALGORITHM = "HS256"


def jwt_secret_is_weak(secret: str) -> bool:
    """True for known weak values and template placeholders (e.g. ``REPLACE_WITH_...``)."""
    normalized = secret.strip().lower()
    if normalized in WEAK_JWT_SECRETS:
        return True
    return any(marker in normalized for marker in _JWT_PLACEHOLDER_MARKERS)


WATCHER_SCAN_TIMEFRAME_CHOICES = ("15m", "30m", "1h", "2h", "4h", "6h", "12h", "1d")


class Settings(BaseSettings):
    """Validated application configuration.

    Values are read from environment variables (and an optional ``.env`` file),
    case-insensitively. Unknown variables are ignored so the same ``.env`` can be
    shared across services.
    """

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- Application ---
    app_name: str = "AlphaTrade AI"
    environment: Environment = Environment.LOCAL
    deployment_profile: DeploymentProfile = DeploymentProfile.STANDARD
    debug: bool = True
    log_level: str = "INFO"
    log_json: bool = True

    # --- API ---
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    cors_origins: Annotated[
        list[str],
        NoDecode,
    ] = Field(default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"])
    request_id_header: str = "X-Request-ID"
    # Number of reverse proxies in front of the app whose appended
    # X-Forwarded-For entries are trusted (AT-018). 0 ignores the header
    # entirely, so a client can never choose its own IP identity. Render
    # deployments sit behind exactly one proxy and must set this to 1
    # (enforced in deployment_safety for staging/production).
    trusted_proxy_hops: int = Field(default=0, ge=0, le=10)

    # --- Trading safety ---
    execution_mode: ExecutionMode = ExecutionMode.PAPER
    enable_real_trading: bool = False
    # Ops emergency gate (AT-014). Independent of org DB kill switch; fail-closed
    # when true. No UI — set via GLOBAL_KILL_SWITCH_ACTIVE env for incident response.
    global_kill_switch_active: bool = False

    # --- Exchange connectivity (Slice 56A — demo only, disabled by default) ---
    # Independent from execution_mode; see ``ExchangeMode``. Defaults keep the
    # platform on pure internal simulation with no external exchange calls.
    exchange_mode: ExchangeMode = ExchangeMode.PAPER_INTERNAL
    blofin_demo_enabled: bool = False
    # Explicit staging API capability. The Watcher remains internal paper until
    # its canonical venue dispatch and fill reconciliation are implemented.
    blofin_live_evidence_demo_enabled: bool = False
    # Stored secrets. ``repr=False`` so Settings logs and exceptions do not
    # print them. Loading for an authenticated client goes through
    # ``app.core.execution_credentials``, not these fields.
    blofin_api_key: str = Field(default="", repr=False)
    blofin_api_secret: str = Field(default="", repr=False)
    blofin_api_passphrase: str = Field(default="", repr=False)
    # Dedicated read-only demo sync credentials never open the execution gate.
    # When this set is absent, snapshot and read sync may use the main demo
    # key for GET requests only. A partial set does not fall back.
    blofin_readonly_sync_enabled: bool = False
    blofin_readonly_api_key: str = Field(default="", repr=False)
    blofin_readonly_api_secret: str = Field(default="", repr=False)
    blofin_readonly_api_passphrase: str = Field(default="", repr=False)
    blofin_demo_rest_base_url: str = ""
    blofin_demo_ws_url: str = ""
    blofin_request_timeout_seconds: float = Field(default=10.0, ge=1.0, le=30.0)
    blofin_max_retries: int = Field(default=2, ge=0, le=5)
    blofin_rate_limit_requests_per_second: int = Field(default=5, ge=1, le=50)

    # --- Background worker (Slice 59 — disabled by default) ---
    worker_enabled: bool = False
    knowledge_indexing_enabled: bool = False
    worker_mode: str = "process"  # process | in_process
    worker_name: str = "alphatrade-worker"
    # Immutable user UUIDs; empty denies all shared-worker control requests.
    platform_operator_user_ids: Annotated[list[UUID], NoDecode] = Field(default_factory=list)
    worker_scan_interval_seconds: int = Field(default=60, ge=5, le=86400)
    worker_lock_ttl_seconds: int = Field(default=120, ge=5, le=3600)
    worker_heartbeat_interval_seconds: int = Field(default=30, ge=5, le=3600)

    # --- Worker system alerts (Slice 60 — outbound only, disabled by default) ---
    worker_alerts_enabled: bool = False
    worker_alert_min_severity: str = "info"  # info | warning | critical
    worker_quiet_hours_start: str = ""  # "HH:MM" UTC; empty disables quiet hours
    worker_quiet_hours_end: str = ""

    # --- Paper validation scheduler (Slice 40 — disabled by default) ---
    enable_paper_scheduler: bool = False
    paper_scheduler_interval_seconds: int = Field(default=300, ge=60, le=86400)
    paper_scheduler_max_runs_per_cycle: int = Field(default=5, ge=1, le=50)
    paper_scheduler_max_scans_per_minute: int = Field(default=10, ge=1, le=120)
    paper_scheduler_stale_data_max_age_minutes: int = Field(default=60, ge=5, le=1440)

    # --- Alert delivery (Slice 41 — disabled by default) ---
    alert_delivery_enabled: bool = False
    alert_webhook_enabled: bool = False
    alert_webhook_url: str = ""
    alert_webhook_timeout_seconds: float = Field(default=5.0, ge=1.0, le=30.0)
    alert_webhook_max_retries: int = Field(default=2, ge=0, le=5)
    telegram_alerts_enabled: bool = False
    automatic_telegram_delivery_enabled: bool = False
    # Isolated inbound interaction protocol (AT-043). Not wired to HTTP or execution.
    telegram_interaction_enabled: bool = False
    # Controlled paper activation. Default disarmed. Production rejects every
    # arming flag. Staging accepts the arm only as the full paper package
    # (Watcher arm + binance_usdm + verified bot/chat + inbound). Network
    # delivery stays off unless that package explicitly permits it.
    telegram_paper_activation_armed: bool = False
    telegram_inbound_mode: TelegramInboundMode = TelegramInboundMode.OFF
    telegram_webhook_secret: str = ""
    telegram_network_permitted: bool = False
    telegram_outbound_per_chat: int = Field(default=20, ge=1, le=100)
    telegram_outbound_window_seconds: int = Field(default=60, ge=1, le=3600)
    telegram_bot_token: str = ""
    telegram_bot_id: str = Field(default="", max_length=64)
    telegram_chat_id: str = ""
    # Send paths clamp this to 5 seconds. The stored maximum stays 30 so an
    # older environment value still boots.
    telegram_timeout_seconds: float = Field(default=5.0, ge=1.0, le=30.0)
    telegram_max_retries: int = Field(default=2, ge=0, le=5)
    # Extra safety-alert codes added to the built-in Telegram set (add-only).
    # Mandatory kill-switch and loss codes, heartbeats, and stop/tp hits are
    # always included. ``degraded_repeat``, clock skew, and ``arming_refused``
    # stay logs-only and cannot be listed here.
    telegram_safety_alert_allowlist: Annotated[list[str], NoDecode] = Field(default_factory=list)
    # Owner control commands from the bound chat (app.telegram_trade_instructions.control).
    # Watchlist: "watch SOL instead of TAO", "add SOL", "stop watching TAO"; applied at
    # once through the Settings > Watchlist store, with an Undo button. Off by default.
    telegram_watchlist_commands_enabled: bool = False
    # Status: "what's open?", "P&L today?", "status", "what are you watching?". Read-only.
    telegram_status_commands_enabled: bool = False
    # Status questions the fast grammar does not read go to the tier B model to pick one
    # of the status replies (one call each); anything else still goes to the agent chat.
    telegram_status_llm_fallback_enabled: bool = False
    # Telegram trade instructions (docs/plans/2026-12-06-telegram-trade-instructions.md).
    # Off by default. When on, instruction-shaped messages from the bound owner chat
    # are parsed and answered by app.telegram_trade_instructions instead of the agent.
    # BloFin DEMO only; nothing here can reach a live order path.
    telegram_trade_instructions_enabled: bool = False
    # Phase 3: when the grammar cannot read an instruction-shaped message, ask the
    # tier B model (LLM_TIER_B_MODEL) to fill the same structured instruction.
    # Off by default (each fallback is one model call).
    telegram_trade_llm_fallback_enabled: bool = False
    # Conversational Telegram (docs/telegram_conversation.md): every message from the
    # bound owner chat goes to a tiny exact-command fast path, then to an LLM brain
    # (LLM_TIER_B_MODEL) that acts, asks or answers. Replaces the paper-agent chat
    # reply for the owner chat. Needs TELEGRAM_TRADE_INSTRUCTIONS_ENABLED. Off by default.
    telegram_conversation_enabled: bool = False
    # Coins an instruction may name (base coin, USDT perpetual on BloFin demo).
    telegram_trade_coins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["BTC", "ZEC", "ETH", "SOL", "XRP"]
    )
    # A1 (docs/plans/2026-12-07-telegram-control-gate.md): also accept every live USDT
    # perpetual BloFin lists (public instruments read on the demo host, cached for
    # telegram_trade_coin_catalog_ttl_seconds). Off by default: TELEGRAM_TRADE_COINS only.
    telegram_trade_any_coin_enabled: bool = False
    telegram_trade_coin_catalog_ttl_seconds: int = Field(default=600, ge=60, le=86400)
    # With any-coin on, a catalog coin counts when written in lower case only if it is
    # listed here (everyday coin names); any other ticker needs capitals or a pair suffix
    # (``NOT``, ``ONEUSDT``), so "not now" never becomes an order. Everyday words that are
    # also coins ("near", "dot", "ton", "etc") are left out: write NEAR / DOT / TON / ETC in
    # capitals or as a pair (``nearusdt``).
    telegram_trade_lowercase_coins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [
            "btc", "eth", "sol", "xrp", "bnb", "doge", "ada", "link", "avax", "ltc",
            "zec", "tao", "hype", "sui", "apt", "arb", "op", "pepe", "trx", "atom",
            "uni", "aave", "inj", "shib", "bch", "fil", "wif", "bonk",
        ]
    )  # fmt: skip
    # A3: close, close at a level and move the stop of open bot demo ladder trades from
    # the bound owner chat (owner close request, close-at-level, owner stop move; tighten
    # only). Off by default. BloFin DEMO ladder trades only; manual trades stay read-only.
    telegram_trade_control_enabled: bool = False
    # Entry or trigger must sit within this percent of the current price.
    telegram_trade_max_distance_percent: Decimal = Field(default=Decimal("8"), gt=0, le=25)
    # Stop distance from the entry, at most this percent.
    telegram_trade_max_stop_percent: Decimal = Field(default=Decimal("10"), gt=0, le=25)
    # Longest expiry a message may set (hours). The default expiry is end of UTC day.
    telegram_trade_max_expiry_hours: int = Field(default=72, ge=1, le=168)
    # Per-coin strategy control from the bound owner chat ("turn off Nested on HYPE",
    # "pause the bot on ZEC"), applied through the Bot page's strategy selection with an
    # Undo button. Never changes risk numbers or server timeframes. Off by default.
    telegram_strategy_control_enabled: bool = False
    # Seconds a getUpdates long poll is held open on the dedicated inbound thread.
    # 0 keeps the existing per-cycle poll (no extra thread).
    telegram_long_poll_seconds: int = Field(default=0, ge=0, le=50)
    # Audit TG4-01: an order message (open, close, partial close, move stop, cancel)
    # older than this many seconds (Telegram ``message.date`` vs server UTC now) is
    # refused, never executed. A message with no date is refused too.
    telegram_order_max_age_seconds: int = Field(default=120, ge=5, le=3600)
    # Fast path for "now" trades: keep the governed demo reads warm on a background
    # thread and take the book from the demo WebSocket, so a message costs one POST.
    # Off by default. While on it reads the demo account (4 GETs) every
    # telegram_trade_warm_account_seconds, plus settings every 15 s and contract
    # terms every 120 s; stale reads fall back to the full read path.
    telegram_trade_fast_path_enabled: bool = False
    telegram_trade_warm_account_seconds: float = Field(default=1.5, ge=0.5, le=10)
    # Option 2 (owner decision, 7 Dec 2026): a level instruction with no conditions
    # (or marked instant) rests on BloFin DEMO as a trigger order with its stop
    # attached, claimed at arming; BloFin fills it when touched. Off by default:
    # every level is then watched by the bot (Option 1). docs/blofin_trigger_orders.md.
    telegram_trade_venue_triggers_enabled: bool = False
    # Exchange-data conditions in Telegram instructions (funding, open interest change,
    # long/short ratio, CVD; owner request 7 Dec 2026). Off by default. Read from the
    # perpetual evidence venues (Binance USD-M, Bybit failover) through the shared
    # Binance budget and REST gate, only for coins with a tracked condition, every
    # telegram_market_conditions_refresh_seconds. docs/telegram_market_conditions.md.
    telegram_market_conditions_enabled: bool = False
    telegram_market_conditions_refresh_seconds: int = Field(default=60, ge=30, le=300)
    # Telegram market alerts (owner request, 7 Dec 2026): "tell me when SOL hits 145",
    # "notify me when volume spikes on HYPE", "alert me when BTC reaches support".
    # Notify only, never trades. Off by default. Separate from TELEGRAM_ALERTS_ENABLED,
    # which gates outbound alert delivery and is already on where delivery runs.
    telegram_market_alerts_enabled: bool = False
    # Repeating ("every time") alerts send at most one message per cooldown.
    telegram_alert_cooldown_minutes: int = Field(default=30, ge=1, le=1440)
    # Volume spike / dry-up: a closed candle's volume against its prior N-candle mean.
    telegram_alert_volume_timeframe: Literal["1m", "5m"] = "5m"
    telegram_alert_volume_lookback: int = Field(default=20, ge=5, le=25)
    telegram_alert_volume_spike_ratio: Decimal = Field(default=Decimal("3"), gt=1, le=20)
    telegram_alert_volume_dry_ratio: Decimal = Field(default=Decimal("0.5"), gt=0, lt=1)
    # Support/resistance: price within this percent of the nearest structure level.
    telegram_alert_level_timeframe: Literal["1h", "2h", "4h"] = "1h"
    telegram_alert_level_proximity_percent: Decimal = Field(default=Decimal("0.3"), gt=0, le=2)
    email_alerts_enabled: bool = False

    # Interactive provider voice stays unavailable without a verified finite
    # budget/pricing receipt. These defaults never activate an operator's provider.
    agent_realtime_enabled: bool = False
    agent_realtime_limits_file: str = ""
    # GPT Live is a separate disabled transport. It does not enable realtime.
    agent_live_enabled: bool = False
    agent_live_limits_file: str = ""
    # Delegated voice turns per session. A receipt's explicit maximum_turns stays an
    # upper bound, and the session reservation must still fit its verified ceiling.
    agent_voice_maximum_turns: int = Field(default=20, ge=1, le=24)

    # --- Market watcher (Slice 41 — read-only, disabled by default) ---
    market_watcher_enabled: bool = False
    market_watcher_stale_data_max_age_minutes: int = Field(default=60, ge=5, le=1440)
    market_watcher_default_symbols: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["BTCUSDT"]
    )

    # --- Watcher orchestration foundation (Phase 7 worker; disabled by default) ---
    # Isolated from the legacy scanner. Production must stay false. Staging
    # must stay false unless ``watcher_paper_staging_activation`` is armed and
    # the paper preflight passes. Local paper Watcher
    # (``python -m app.workers.watcher_paper``) may set this true only when
    # ENVIRONMENT=local and EXECUTION_MODE=paper. Fusion wiring may persist a
    # canonical candidate only when this flag is on and evaluate_setup returns
    # CONFIRMED_SETUP. Does not enable Telegram or live trading. A
    # CONFIRMED_SETUP Candidate continues through existing ActionEligibility,
    # the canonical TradePlan, and the internal paper fill only when
    # EXECUTION_MODE=paper, ENABLE_REAL_TRADING=false, and
    # EXCHANGE_MODE=paper_internal. WATCH and NO_SETUP create nothing.
    watcher_orchestration_enabled: bool = False
    # Staging paper-monitoring arm. Default false. Does not start the worker,
    # does not change Telegram, and is rejected in production. Leave unset.
    watcher_paper_staging_activation: bool = False
    # Governed demo dispatch is a separate staging worker capability. One key
    # is pinned to one tenant/user/account; defaults never construct a client.
    manual_blofin_demo_enabled: bool = False
    governed_blofin_demo_enabled: bool = False
    governed_demo_sfp_enabled: bool = False
    # SFP forward test (approved by Sofien on 28 Nov 2026, demo only). SFP demo
    # trades risk this percent of demo equity, never more than the normal risk per
    # trade (the smaller of the two applies). D-line and Nested are unchanged.
    governed_demo_sfp_risk_percent: Decimal = Field(default=Decimal("0.25"), gt=0, le=5)
    # First UTC day counted by the SFP forward-test stop rules
    # (services/sfp_forward_test.py). Unset refuses every SFP demo entry
    # (sfp_forward_test_start_missing); changing it restarts the count.
    governed_demo_sfp_forward_test_start: date | None = None
    # D-line half size on BloFin DEMO (approved by Sofien on 29 Dec 2026, demo only).
    # Unset: D-line trades at the normal risk per trade (no change). When set, D-line
    # demo plans are sized at this percent of demo equity, never more than the normal
    # risk per trade (the smaller of the two applies). Nested and SFP are unchanged.
    governed_demo_dline_risk_percent: Decimal | None = Field(default=None, gt=0, le=5)
    # Demo data mode (BloFin DEMO only, default off; needs RISK_MODEL_V2_ENABLED and
    # never applies with real trading). Takes every valid setup on every scanned coin:
    # the autonomous single-coin setting and the one-open-demo-position-per-account
    # rule are lifted. One position per coin, the kill switch and the v2 daily stop
    # stay (services/demo_data_mode.py).
    governed_demo_data_mode_enabled: bool = False
    # Per-trade stop-loss band as a percent of total portfolio equity. A demo
    # plan is sized so its stop-distance loss lands inside [min, max]; a plan
    # that cannot fit is refused. Adjustable, not a fixed rule.
    governed_demo_stop_loss_min_percent: Decimal = Decimal("1")
    governed_demo_stop_loss_max_percent: Decimal = Decimal("5")
    # How long a governed demo plan stays submittable. Submit re-reads the
    # live quote and re-checks slippage, so this only bounds staleness.
    governed_demo_plan_valid_seconds: int = 60
    # Upper bound for governed_demo_plan_valid_seconds; larger values clamp.
    governed_demo_plan_valid_max_seconds: int = 300
    risk_model_v2_enabled: bool = False
    # Ceiling on the demo account's existing leverage; above it a plan is refused.
    governed_demo_max_leverage: Decimal = Decimal("10")
    governed_blofin_demo_organization_id: str = ""
    governed_blofin_demo_user_id: str = ""
    governed_blofin_demo_account_id: str = ""
    # Automatic leverage / margin-mode writes on the BloFin DEMO host. Default
    # off, and honoured only when ``environment`` is staging or local: a
    # production environment (including a production demo profile) never
    # writes leverage until the owner approves extending it. With this off the
    # loop only reads leverage and blocks unless it already matches the setting.
    governed_demo_auto_leverage_write_enabled: bool = False
    # Autonomous continuation (AT-ADR-106). Both default off. Neither flag
    # authorizes real-money trading. Setting both fails closed.
    autonomous_internal_paper_enabled: bool = False
    autonomous_blofin_demo_enabled: bool = False
    # Automatic stop/target exits for canonical internal paper only.
    # The enabled flag defaults off. Production refuses it. Dry-run evaluates
    # and logs without calling the paper close service. It defaults true so
    # removing PAPER_EXIT_MONITOR_DRY_RUN cannot close a trade. Live internal
    # paper closes require an explicit false. The deploy blueprint declares
    # both keys with sync: false and sets no value (Fable audit I5).
    paper_exit_monitor_enabled: bool = False
    paper_exit_monitor_dry_run: bool = True
    # Partial exits (TP1..TPn plus an optional trailing runner), one switch per
    # venue, both off. Off keeps the single full-size target path; a plan with
    # several targets or a runner stays out of the monitor and the demo loop.
    # Only an explicit true/false parses; anything else refuses to load. Never
    # enables a real-money venue (services/partial_exits/flags.py).
    paper_partial_exits_enabled: bool = False
    # BloFin DEMO only (EXCHANGE_MODE=paper_exchange_demo, real trading off):
    # a ladder is entered without attached TP/SL and every exit is a
    # bot-managed market reduceOnly close (services/partial_exits/demo.py).
    governed_demo_partial_exits_enabled: bool = False
    # D-line on BloFin DEMO (from the Nov 2026 one-year history study, net of fees):
    # a stop closer than this percent of the live entry price is refused, because
    # fees then eat most of each 1R; and only these trigger timeframes trade
    # (15m lost even with the stop rule; 30m and 1h were profitable).
    governed_demo_dline_min_stop_distance_percent: Decimal = Field(
        default=Decimal("1"), ge=0, le=50
    )
    governed_demo_dline_timeframes: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["30m", "1h"]
    )
    # Nested on BloFin DEMO (Nov 2026 one-year history study, net of fees): N1, the
    # first continuation, lost on every timeframe and 15m lost overall; 30m/1h at
    # stage N2 and later were positive in both halves of the year.
    governed_demo_nested_timeframes: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["30m", "1h"]
    )
    governed_demo_nested_min_stage: Literal["N1", "N2", "N3", "N4_PLUS"] = "N2"
    # Nested trades only with the 4h trend on these trigger timeframes (comma list; empty =
    # off). Trend = last closed 4h candle's close vs the EMA-50 of 4h closes, as in
    # research/backtests/bt3y_common.py: a long needs close above, a short below; an
    # unknown trend (too few candles or no read) skips. Reason: nested_against_4h_trend.
    governed_demo_nested_htf_trend_timeframes: Annotated[list[str], NoDecode] = Field(
        default_factory=list
    )
    # Nested enters with a resting BloFin limit at the signal price (the confirmation
    # candle's close), cancelled at the signal's own expiry; unfilled means no trade
    # (owner approval 9 Dec 2026, research loop 8 Dec item h; docs/blofin_limit_entries.md).
    # Demo data mode only (one entry per coin); D-line, SFP and Telegram trades unchanged.
    governed_demo_nested_limit_entry: bool = False
    # Stepped exits for Nested/SFP on the BloFin demo (strategy spec v1): families
    # listed here trade TP1 (~1R, 15%, then break-even) / TP2 50% at the structure
    # target / TP3 20% at the next structure / 15% runner. Off (empty) by default;
    # needs GOVERNED_DEMO_PARTIAL_EXITS_ENABLED. Values: nested, sfp.
    governed_demo_ladder_families: Annotated[list[str], NoDecode] = Field(default_factory=list)
    governed_demo_ladder_tp1_r: Decimal = Field(default=Decimal("1"), gt=0, le=5)
    # Stepped-exit trades also rest one whole-position stop order on BloFin (size -1)
    # at the bot's current stop, moved with it (break-even, trail): a safety net if the
    # bot is down. BloFin cancels it when the position closes. Off by default.
    governed_demo_ladder_backup_stop: bool = False
    # Audit H-2: each stepped-exit target also rests on BloFin as a reduce-only limit order,
    # so a wick that touches it fills it (as in the backtest) between worker cycles. Off by
    # default; a failed placement pages and that leg falls back to the cycle check.
    governed_demo_ladder_resting_targets: bool = False
    # Settings with ladder families and the backup stop off are refused at startup
    # (audit M-1), so a lost variable cannot leave stepped exits with no BloFin stop.
    # Only this clearly named override allows it (for example a test environment).
    governed_demo_ladder_allow_no_backup_stop: bool = False
    # Move the stop to break-even plus costs after TP1 (demo ladders). The three-year
    # backtest (26 Nov 2026) found it cut results for every strategy; false turns it off.
    governed_demo_ladder_breakeven: bool = True
    # Nested ladder targets: "measured_move" = TP2 at the measured move, TP3 at the
    # 1.618 extension (spec v1); "first_level" = TP2 at whichever comes first of the
    # measured move and the confirmed higher-timeframe (4x the chart) swings, TP3 at
    # the next one (the setting chosen by the three-year backtest).
    governed_demo_nested_ladder_targets: Literal["measured_move", "first_level"] = "measured_move"
    # Retention (H5 + the approved data policy). Kept forever: strategies,
    # conversations, journal, trades/orders/fills/plans, paper_decision and
    # paper_trade_* setup events, knowledge, accounts and settings. Candidates
    # and Telegram setup notifications go after 7 days (a summary row in
    # trade_candidate_summaries is written first and kept); audit logs after
    # 90 days; scan-stage noise after 24 hours; BloFin demo snapshots thin to
    # the newest per org plus one per UTC day for 30 days.
    # Off by default and dry-run by default: enabling deletion is an explicit
    # operator decision (RETENTION_ENABLED=true and RETENTION_DRY_RUN=false).
    # Hour windows have a 24-hour floor (one year ceiling).
    retention_enabled: bool = False
    # The Render database's disk in MB. When set, the paper worker checks the
    # database size every 10 minutes and pages Telegram at 80% and 90%.
    database_disk_limit_mb: int | None = Field(default=None, ge=100, le=10_000_000)
    retention_dry_run: bool = True
    # The paper worker runs one pass per UTC day, at or after this hour.
    retention_schedule_hour_utc: int = Field(default=2, ge=0, le=23)
    # Legacy key, still accepted; the worker now schedules by UTC day.
    retention_interval_seconds: int = Field(default=3600, ge=300, le=86400)
    retention_batch_size: int = Field(default=5000, ge=100, le=50000)
    retention_max_batches_per_table: int = Field(default=50, ge=1, le=1000)
    retention_watcher_events_hours: int = Field(default=24, ge=24, le=8760)
    retention_watcher_error_events_hours: int = Field(default=24, ge=24, le=8760)
    retention_watcher_attempts_hours: int = Field(default=24, ge=24, le=8760)
    # Terminal lineages and their scheduled-scan keys. Scheduled-scan keys are
    # bucketed by the closed bar, so a key can recur for one bar interval (up
    # to 1w); the default stays above that so a replay never re-runs a scan.
    retention_watcher_lineage_hours: int = Field(default=192, ge=192, le=8760)
    retention_paper_evaluation_hours: int = Field(default=24, ge=24, le=8760)
    retention_telegram_notifications_hours: int = Field(default=168, ge=24, le=8760)
    retention_candidate_days: int = Field(default=7, ge=7, le=365)
    retention_audit_log_days: int = Field(default=90, ge=30, le=3650)
    retention_brain_observation_hours: int = Field(default=24, ge=24, le=8760)
    retention_public_market_hours: int = Field(default=24, ge=24, le=8760)
    # BloFin demo snapshots: the newest row per UTC day is kept forever by
    # default (0 or unset) for the daily P&L calendar. A positive value (>= 7)
    # also drops daily rows older than that many days.
    retention_demo_snapshot_days: int = Field(default=0, ge=0, le=3650)
    # Run VACUUM (ANALYZE) on each table the pass deleted rows from.
    retention_vacuum_analyze: bool = False
    # Repeated degraded or refused exit-monitor cycles raise a structured
    # alert after this many seconds. Default 15 minutes, capped at 1 hour,
    # so the wait stays well under the 24-hour backfill horizon. At least
    # two cycles are required. This does not arm the monitor.
    paper_exit_monitor_degraded_alert_after_seconds: int = Field(default=900, ge=60, le=3600)
    # Worker wall clock versus database now(), and versus exchange server
    # time when that source is supplied. A larger gap refuses the cycle.
    # Default 15 seconds. This does not arm the monitor.
    paper_exit_monitor_max_clock_skew_seconds: int = Field(default=15, ge=1, le=120)
    # Account daily equity stop (AT-ADR-152). The org kill switch arms when
    # equity falls more than this percent below the start-of-day baseline.
    # The baseline is snapshotted at 00:00 UTC. A missing or stale baseline
    # past the grace window, or unreadable equity, arms it too. Only a human
    # deactivation clears it. This does not arm the monitor or real trading.
    account_equity_stop_threshold_percent: Decimal = Field(
        default=Decimal("10"), gt=Decimal("0"), le=Decimal("50")
    )
    account_equity_stop_baseline_grace_seconds: int = Field(default=900, ge=60, le=3600)
    # When the first check of a UTC day comes after the grace window, the last
    # equity reading before 00:00 UTC becomes that day's baseline if it is no
    # older than this, and the drawdown is judged against it. An older or
    # missing reading still arms the switch. 0 turns the carry-over off.
    # 3600: the reading is taken at most one Watcher cycle before midnight and the
    # late check at most one scan after it (the in-cycle rollover check), about 40
    # minutes with the 19-minute cycles seen on 2026-12-05 (that day's gap was 28).
    # Any equity gain between the reading and midnight is forgiven, so keep it short.
    account_equity_stop_baseline_carry_seconds: int = Field(default=3600, ge=0, le=21600)
    # Stop equity is balance + all-time realized + unrealized of open
    # positions. An open position whose row was last written longer ago than
    # this is a stale mark, and the stop fails closed (cause equity_stale).
    account_equity_stop_mark_max_age_seconds: int = Field(default=900, ge=60, le=86400)
    # The exit-monitor pass publishes a heartbeat after each successful sweep.
    # GET /health/paper-worker alerts when it is missing or older than this.
    account_equity_stop_sweep_stale_after_seconds: int = Field(default=900, ge=60, le=86400)
    # Adverse fraction applied when a paper quote has no bid and ask.
    # This is the non-major default (5bp). BTC and ETH use the major haircut.
    # Longs pay mid * (1 + haircut). Shorts receive mid * (1 - haircut).
    # Zero restores a mid fill. This does not arm the watcher or real trading.
    paper_fill_spread_haircut: Decimal = Field(
        default=Decimal("0.0005"),
        ge=Decimal("0"),
        le=Decimal("0.05"),
    )
    # BTC and ETH last-trade haircut. Lower than the non-major default.
    # This does not arm the watcher or real trading.
    paper_fill_major_spread_haircut: Decimal = Field(
        default=Decimal("0.0001"),
        ge=Decimal("0"),
        le=Decimal("0.05"),
    )
    # Floor under the authored SFP min_stop_atr_multiple. Internal paper and
    # the stored alert plan both apply it, so Telegram shows the same stop.
    # 0.5 ATR keeps the 0.1% buffer from being the whole stop on a volatile
    # name. Zero leaves the authored multiple, including the v1/v2 default of
    # zero. This does not arm the watcher or real trading.
    sfp_min_stop_atr_multiple: Decimal = Field(
        default=Decimal("0.5"),
        ge=Decimal("0"),
        lt=Decimal("100"),
    )
    # Apply is bound to this user id. Empty fails closed. An owner role is not enough.
    risk_policy_owner_user_id: str = ""
    # Paper live evidence raises this floor so one timeout plus backoff fits
    # between lease heartbeats. See paper_lease_ttl_seconds.
    watcher_lease_ttl_seconds: int = Field(default=30, ge=1, le=3600)
    watcher_heartbeat_stale_after_seconds: int = Field(default=90, ge=5, le=3600)
    watcher_paper_symbols: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["BTCUSDT"]
    )
    # Legacy local/test file helper. Production watchlists and runtime status
    # use organization-owned database rows, shared by API and dedicated worker.
    watcher_watchlist_path: str = ""
    # Hard cap on enabled watchlist symbols, applied when the stored watchlist
    # is read (API and worker alike). Slots beyond the cap are reported and
    # scanned as disabled; the stored rows are untouched. 5 (all slots) keeps
    # today's behaviour. Lower it to scan fewer coins on a small instance.
    watcher_watchlist_max_symbols: int = Field(default=5, ge=1, le=5)
    watcher_paper_poll_interval_seconds: float = Field(default=15.0, ge=1.0, le=3600.0)
    # Extra seconds to wait after each 15m close before a Watcher scan evaluates
    # evidence. Zero defers to the Binance REST settlement guard only. Non-zero
    # sleeps when the wall clock is still inside that post-close window.
    watcher_paper_bar_close_delay_seconds: float = Field(default=0.0, ge=0.0, le=30.0)
    # Optional tenant pin for controlled staging acceptance. Empty preserves
    # the normal round-robin tenant scheduler.
    watcher_paper_organization_id: str = ""
    paper_worker_memory_diagnostics_enabled: bool = False
    # Soft RSS watchdog: above the limit the worker stops cleanly and exits
    # nonzero so Render restarts it before the plan's hard OOM kill.
    paper_worker_memory_watchdog_enabled: bool = True
    paper_worker_memory_watchdog_limit_mb: int = Field(default=440, ge=64, le=65536)
    paper_worker_memory_watchdog_check_seconds: float = Field(default=30.0, ge=1.0, le=3600.0)
    # No check this long after start. Each early trip doubles it for the next
    # start, up to the max, so a baseline above the limit cannot exit-loop.
    paper_worker_memory_watchdog_startup_grace_seconds: float = Field(
        default=300.0, ge=0.0, le=3600.0
    )
    paper_worker_memory_watchdog_backoff_max_seconds: float = Field(
        default=3600.0, ge=0.0, le=86400.0
    )
    # A trip this soon after the grace ends continues the streak; a later trip
    # is a leak and resets it to one, so it does not lengthen the next grace.
    paper_worker_memory_watchdog_early_trip_window_seconds: float = Field(
        default=900.0, ge=0.0, le=86400.0
    )
    # Emergency ceiling checked even during the startup grace, on its own short
    # interval, so a spike toward the 512 MiB plan limit stops cleanly instead
    # of being OOM-killed. Never below the soft limit; 0 = off.
    paper_worker_memory_watchdog_ceiling_mb: int = Field(default=480, ge=0, le=65536)
    paper_worker_memory_watchdog_ceiling_check_seconds: float = Field(
        default=5.0, ge=1.0, le=3600.0
    )
    # Telegram ops alert once the watchdog trips this many times in a row; 0 = off.
    paper_worker_memory_watchdog_alert_after_trips: int = Field(default=2, ge=0, le=100)
    # Written at boot, removed after a clean stop. Left behind = the previous run
    # was OOM-killed, SIGKILLed or crashed: log + alert. Empty disables it.
    # Render's filesystem is ephemeral, so /tmp may not survive a restart there.
    paper_worker_run_marker_path: str = "/tmp/alphatrade-paper-worker.running"
    # Trip count and time only; nothing secret. Empty disables the backoff state.
    paper_worker_memory_watchdog_state_path: str = (
        "/tmp/alphatrade-paper-worker-memory-watchdog.json"
    )
    # Seconds between periodic paper_worker_health log lines while serving.
    paper_worker_health_log_seconds: float = Field(default=60.0, ge=1.0, le=3600.0)
    # Outage pages (Sofien, 18 Dec 2026): a Telegram page only after this many seconds
    # of continuous failure, measured on the wall clock from the first failure. One page
    # per incident, one "back to normal" when it recovers, nothing for a shorter blip.
    # Used by every outage page: worker database / BloFin demo / Telegram polling / any
    # failing worker part / Watcher not scanning, the paper worker and exit-monitor
    # heartbeats, and Binance reads starved. Trade alerts are not outage pages.
    outage_alert_min_seconds: int = Field(default=1800, ge=60, le=86400)
    # Deprecated (18 Dec 2026): still parsed so an old env var does not break boot, but
    # ignored. OUTAGE_ALERT_MIN_SECONDS decides when an outage pages.
    paper_worker_telegram_failure_page_minutes: float = Field(default=10.0, ge=1.0, le=1440.0)
    # Outside monitoring (GET /health/deep, docs/outside_monitoring.md). Ages in seconds.
    # These only decide what /health/deep reports as failing; no page goes out before
    # OUTAGE_ALERT_MIN_SECONDS.
    deep_health_worker_max_age_seconds: int = Field(default=600, ge=30, le=86400)
    deep_health_blofin_max_age_seconds: int = Field(default=1800, ge=60, le=86400)
    deep_health_telegram_max_age_seconds: int = Field(default=600, ge=60, le=86400)
    # API check of the worker heartbeat that pages once per incident; 0 turns it off.
    deep_health_alert_interval_seconds: int = Field(default=60, ge=0, le=3600)
    # Deprecated (18 Dec 2026): loop counts are not a time (BloFin reads back off up to
    # 8x). Still parsed, ignored; OUTAGE_ALERT_MIN_SECONDS decides when these page.
    paper_worker_db_failure_alert_loops: int = Field(default=40, ge=1, le=1000)
    paper_worker_blofin_failure_alert_loops: int = Field(default=4, ge=1, le=1000)
    watcher_paper_max_scopes_per_cycle: int = Field(default=20, ge=1, le=200)
    # Opt-in: evaluate approved SFP/Nested strategies on every enabled watchlist
    # symbol and on each WATCHER_SCAN_TIMEFRAMES entry, not only on the authored
    # symbol/timeframe. Projected scopes are observation-only: they record
    # evaluations, Candidates and alerts but never reach paper or demo orders.
    watcher_apply_strategies_to_watchlist: bool = False
    # Timeframes for projected scopes. Native strategies keep their authored
    # trigger timeframe. Only 15m multiples up to 1d (bar-close and kline cache
    # boundaries are 15m-aligned).
    watcher_scan_timeframes: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["15m", "1h"]
    )
    watcher_paper_worker_id: str = Field(default="watcher-paper-1", min_length=1, max_length=80)

    # --- Market watcher bridge (Slice 42 — disabled by default, paper scan only) ---
    market_watcher_bridge_enabled: bool = False
    market_watcher_bridge_auto_tick: bool = False
    market_watcher_bridge_interval_seconds: int = Field(default=300, ge=60, le=86400)
    market_watcher_bridge_max_observations_per_cycle: int = Field(default=10, ge=1, le=100)
    market_watcher_bridge_max_scans_per_cycle: int = Field(default=5, ge=1, le=50)
    alert_webhook_secret: str = ""

    # --- TradingView signal intake (AT-037 — disabled by default; paper-only) ---
    tradingview_webhook_enabled: bool = False
    tradingview_webhook_secret: str = Field(default="", repr=False)
    tradingview_webhook_max_skew_seconds: int = Field(default=300, ge=30, le=3600)
    tradingview_webhook_rate_limit: int = Field(default=60, ge=1, le=600)
    tradingview_webhook_rate_window_seconds: int = Field(default=3600, ge=60, le=86400)
    # The webhook secret is global, so it is bound to one org. Required outside
    # local when intake is enabled; payloads for any other org are refused.
    tradingview_webhook_organization_id: str = ""
    tradingview_auto_create_candidate: bool = False

    # --- BloFin demo read-only sync (AT-037 — demo only; never places orders) ---
    blofin_sync_stale_after_seconds: int = Field(default=300, ge=30, le=86400)
    # Off until explicitly enabled. A disarmed worker never attaches the cycle.
    blofin_demo_snapshot_sync_enabled: bool = False
    # Paper-internal GET snapshot using the stored demo key. This is not
    # BLOFIN_DEMO_ENABLED: that flag is the execution axis and would fail the
    # live USD-M evidence check the Telegram staging projection requires.
    # Orders stay on the internal paper adapter. Default false.
    blofin_demo_snapshot_internal_read_enabled: bool = False
    # Worker read-only snapshot cadence. The browser polls the same interval.
    blofin_demo_snapshot_sync_seconds: int = Field(default=45, ge=30, le=60)
    # Read-only journal mirror for hand trades on the BloFin demo account.
    # Env name: BLOFIN_DEMO_MANUAL_MIRROR_ENABLED. Default off. No orders.
    blofin_demo_manual_mirror_enabled: bool = False
    # After one successful read, the next mirror read starts this many seconds
    # before the previous read's end instead of re-reading seven days.
    blofin_demo_manual_mirror_overlap_seconds: int = Field(default=600, ge=60, le=86400)
    # Mirror cadence. The snapshot tick stays at BLOFIN_DEMO_SNAPSHOT_SYNC_SECONDS;
    # the history mirror inside it runs at most once per this interval.
    blofin_demo_manual_mirror_interval_seconds: int = Field(default=300, ge=30, le=3600)
    # Full 7-day mirror read at least this often, so history published later
    # than the overlap is still mirrored. Incremental reads run in between.
    blofin_demo_manual_mirror_full_reread_seconds: int = Field(default=21600, ge=600, le=604800)
    # Minimum gap between mirror history pages. BloFin allows 30 "trading-related"
    # calls per 10 s per user id; 1 s keeps the mirror at 10 pages per 10 s or less.
    blofin_demo_manual_mirror_page_pause_seconds: float = Field(default=1.0, ge=0.0, le=10.0)
    # Retries per mirror read (not per page) after a 429 or a venue/transport
    # failure, on top of the client's own short retries. Backoff doubles from
    # the base and is capped at 60 s; an exhausted budget fails the read and
    # keeps the cursor. 0 fails on the first such error.
    # History pages per endpoint per mirror read (100 rows each). A read that
    # reaches it keeps its cursor, withholds verified economics and alerts.
    blofin_demo_manual_mirror_max_pages: int = Field(default=40, ge=1, le=200)
    blofin_demo_manual_mirror_page_retries: int = Field(default=3, ge=0, le=10)
    blofin_demo_manual_mirror_page_retry_backoff_seconds: float = Field(
        default=5.0, ge=0.0, le=60.0
    )
    # Env name: BLOFIN_DEMO_ALLOW_TRADE_CAPABLE_SYNC_KEY. Default off. Lets the
    # demo-only sync accept a read+trade demo key when the venue reports no
    # withdraw/transfer permission; requests stay GET-only.
    blofin_demo_allow_trade_capable_sync_key: bool = False
    # --- BloFin LIVE read-only manual journal (real money; GET-only, never trades) ---
    # Separate credentials from BLOFIN_READONLY_*. All default off/empty; nothing is
    # read or called while they are unset. Env names: BLOFIN_LIVE_READONLY_API_KEY,
    # BLOFIN_LIVE_READONLY_API_SECRET, BLOFIN_LIVE_READONLY_API_PASSPHRASE,
    # BLOFIN_LIVE_JOURNAL_ENABLED, BLOFIN_LIVE_JOURNAL_ORGANIZATION_ID.
    blofin_live_readonly_api_key: str = Field(default="", repr=False)
    blofin_live_readonly_api_secret: str = Field(default="", repr=False)
    blofin_live_readonly_api_passphrase: str = Field(default="", repr=False)
    blofin_live_journal_enabled: bool = False
    blofin_live_journal_organization_id: str = ""
    # Env name: BLOFIN_LIVE_ALLOW_UNBOUND_KEY. Default off: a live key with no IP bound is
    # refused. On (owner decision, 2026-12-01): an unbound Read-only key is accepted and every
    # check logs blofin_live_key_unbound. BloFin expires unbound keys after 90 days.
    blofin_live_allow_unbound_key: bool = False
    # Mirror cadence. Tuning (page cap, retries, overlap, pacing) reuses the
    # BLOFIN_DEMO_MANUAL_MIRROR_* values.
    blofin_live_journal_interval_seconds: int = Field(default=300, ge=60, le=3600)
    # First read after a worker start walks back this many days in 6-day windows.
    blofin_live_journal_backfill_days: int = Field(default=90, ge=7, le=365)
    blofin_sync_max_positions: int = Field(default=50, ge=1, le=200)
    blofin_sync_max_balances: int = Field(default=50, ge=1, le=200)
    # Env name: BLOFIN_IMPORT_START_AT (ISO 8601 with a UTC offset). Clean-start
    # floor for BloFin demo imports: the manual journal mirror skips positions
    # opened before it and native activity sync skips orders and fills before
    # it. Unset (default) imports the usual lookback window.
    blofin_import_start_at: datetime | None = None

    # --- Paper-signal orchestration (AT-038 — paper-only; disabled by default) ---
    paper_signal_orchestration_enabled: bool = False
    # observe_only | candidate_only | approval_required (no live/autonomous mode)
    paper_signal_orchestration_mode: str = "observe_only"
    paper_signal_max_age_seconds: int = Field(default=900, ge=60, le=86400)
    paper_signal_min_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    paper_signal_require_setup_when_named: bool = True
    paper_signal_require_strategy_when_provided: bool = True
    paper_signal_allowed_timeframes: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [
            "1m",
            "3m",
            "5m",
            "15m",
            "30m",
            "1h",
            "2h",
            "4h",
            "6h",
            "12h",
            "1d",
            "3d",
            "1w",
        ]
    )
    paper_signal_cooldown_after_loss_seconds: int = Field(default=3600, ge=0, le=86400)
    paper_signal_conflict_window_seconds: int = Field(default=3600, ge=60, le=86400)
    paper_signal_default_position_size: float = Field(default=0.001, gt=0, le=1_000_000)
    paper_signal_default_leverage: float = Field(default=1.0, gt=0, le=125)
    paper_signal_create_run_plan: bool = True

    # --- Data stores (placeholders; clients wired in later slices) ---
    database_url: str = "postgresql+psycopg://alphatrade:alphatrade@localhost:5432/alphatrade"
    # Explicit connection pool per process (Fable audit L9). The API and the
    # paper worker each hold at most size + overflow connections; the staging
    # Postgres plan allows ~100. Recycle drops connections the platform may
    # have closed while idle (pre-ping still checks each checkout).
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_max_overflow: int = Field(default=5, ge=0, le=50)
    db_pool_timeout_seconds: int = Field(default=30, ge=1, le=300)
    db_pool_recycle_seconds: int = Field(default=1800, ge=60, le=86400)
    # Server-side limits on every PostgreSQL connection (audit M-7), so a dropped
    # connection or a lock wait cannot block a worker thread for good. 0 = no limit.
    # VACUUM (retention) lifts the statement limit on its own connection.
    db_connect_timeout_seconds: int = Field(default=10, ge=1, le=120)
    db_statement_timeout_seconds: int = Field(default=300, ge=0, le=86400)
    db_lock_timeout_seconds: int = Field(default=60, ge=0, le=3600)
    db_idle_in_transaction_timeout_seconds: int = Field(default=600, ge=0, le=86400)
    # The API runs ``SELECT 1`` this often (seconds) so a free Supabase project is not
    # paused for inactivity while the worker is stopped. 0 (default) = off.
    database_keepalive_interval_seconds: int = Field(default=0, ge=0, le=7 * 86400)
    redis_url: str = "redis://localhost:6379/0"
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: str = ""

    # --- Providers (blank credentials -> mock/fallback providers) ---
    provider_mode: str = "mock"  # mock | fallback | live
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-6-luna"
    # Phase 2 model router — callers never supply free-form model names.
    agent_reasoning_model: str = Field(default="gpt-6-astra", min_length=1, max_length=80)
    agent_reasoning_effort: Literal["low", "medium", "high", "xhigh", "max"] = "high"
    # Voice delegation only. The text agent keeps agent_reasoning_model / effort.
    agent_voice_reasoning_model: str = Field(default="gpt-6.1-sol", min_length=1, max_length=80)
    agent_voice_reasoning_effort: Literal["low", "medium", "high", "xhigh", "max"] = "low"
    agent_max_output_tokens: int = Field(default=25000, ge=1024, le=65536)
    # Turns that carry images use this model; blank means agent_reasoning_model.
    # Set it when the reasoning model does not accept image input.
    agent_vision_model: str = Field(default="", max_length=80)
    # Agent chat attachments (images and documents). Bytes are DB-backed like journal ones.
    agent_attachment_image_max_bytes: int = Field(default=5_242_880, ge=1024, le=5_242_880)
    agent_attachment_max_per_turn: int = Field(default=4, ge=1, le=10)
    agent_attachment_text_max_chars: int = Field(default=40_000, ge=1000, le=200_000)
    # Raw image bytes one turn may send to the model (user images + journal screenshots).
    agent_turn_image_budget_bytes: int = Field(default=20_971_520, ge=1_048_576, le=41_943_040)
    # Upload bytes one user may hold that are not yet sent with a message.
    agent_attachment_unsent_max_bytes: int = Field(default=41_943_040, ge=1_048_576, le=209_715_200)
    # An upload never sent with a message is deleted after this many hours.
    agent_attachment_unsent_ttl_hours: int = Field(default=24, ge=1, le=720)
    # Journal trade screenshots the agent may add when a turn reads that trade.
    agent_journal_images_max: int = Field(default=3, ge=0, le=10)
    llm_tier_a_model: str = "gpt-6.1-sol"
    llm_tier_b_model: str = "gpt-6-luna"
    llm_tier_a_reasoning_effort: Literal["none", "low", "medium", "high", "xhigh", "max"] = "low"
    llm_tier_b_reasoning_effort: Literal["none", "low", "medium", "high", "xhigh", "max"] = "none"
    llm_tier_a_timeout_seconds: float = Field(default=60.0, ge=5.0, le=300.0)
    llm_max_completion_tokens: int = Field(default=4096, ge=64, le=65536)
    llm_daily_spend_warning_usd: Decimal = Field(default=Decimal("50.00"), ge=Decimal("0"))
    model_router_policy_version: str = "model-router/v1"
    model_router_fail_closed: bool = False
    # Offline decision-record judge (app.decision_judge); only the opt-in live eval calls it.
    judge_model: str = Field(default="gpt-6.1-sol", min_length=1, max_length=80)
    embeddings_model: str = "text-embedding-3-small"
    # None = auto (384 mock; OpenAI model native size when key configured).
    embeddings_dimensions: int | None = Field(default=None, ge=1)
    # Vectors carry the `embedding_model` that produced them. Search refuses hits
    # from a different model (no mixed-space results). Legacy points without the
    # field are allowed with a warning unless strict; reindex to backfill it.
    rag_embedding_model_strict: bool = False
    # Minimum relevance for a retrieved chunk, on the normalized cosine scale
    # [0, 1] (0.5 = orthogonal, raw cosine c maps to (c + 1) / 2). Hits below it
    # are dropped after vector search in RagService.search (every retrieval path).
    # 0.55 = raw cosine 0.10: OpenAI text-embedding-3 relevant passages usually
    # score raw ~0.25-0.6 (normalized ~0.62-0.8), unrelated text ~0.0-0.15
    # (~0.50-0.58). A floor above ~0.6 risks emptying staging retrieval; raise it
    # per environment only after checking `rag_relevance_filter` score logs.
    rag_min_relevance_score: float = Field(default=0.55, ge=0.0, le=1.0)

    # --- Market data (read-only; Binance public API, no key required) ---
    market_data_enabled: bool = True
    market_data_provider: str = "binance"  # binance | mock
    market_data_spot_base_url: str = "https://api.binance.com"
    market_data_futures_base_url: str = "https://fapi.binance.com"
    market_data_cache_use_redis: bool = True
    market_data_timeout_seconds: float = 10.0
    # Phase 5 perpetual evidence: replay fixtures by default; live USD-M is opt-in.
    # Never falls back to spot. Values: replay | binance_usdm | bybit_usdt_perpetual
    perpetual_evidence_source: str = "replay"
    # Separate on-demand research API; no scheduler, execution or automatic activation.
    trendpulse_screening_enabled: bool = False
    # Optional whole-source failover. none | bybit_usdt_perpetual. Not a price substitute.
    perpetual_evidence_secondary_source: str = "none"
    bybit_perpetual_base_url: str = "https://api.bybit.com"
    perpetual_evidence_timeout_seconds: float = Field(default=10.0, ge=1.0, le=30.0)
    # Agent chat only. The whole market quote stops at this wall clock.
    # Worker and Watcher scans keep the request retry settings below.
    agent_chat_market_retrieval_budget_seconds: float = Field(default=15.0, ge=1.0, le=60.0)
    # Public USD-M request-weight budget. 2400/min is the exchange IP cap, and
    # Render's outbound IPs are shared, so the cap is not ours alone. 1200 leaves
    # half of it free (was 1800 until the 2026-12-05 bans).
    binance_request_weight_per_minute: int = Field(default=1200, ge=20, le=2400)
    # Share of that budget the worker's shared clients may spend inside any 10 s.
    # Spreads the top-of-hour bar close and a restart catch-up. 0 = no smoothing.
    binance_request_weight_burst_share: float = Field(default=0.3, ge=0.0, le=1.0)
    # The API process (chat, status, chart reads) caps its shared budget here.
    # Worker 1200 + API 300 = 1500 of the 2400 IP cap.
    binance_api_request_weight_per_minute: int = Field(default=300, ge=20, le=2400)
    # One retry. Extra retries during HTTP 418/429 multiply request weight.
    # Retry-After is still honored inside that single retry.
    binance_request_max_retries: int = Field(default=1, ge=0, le=8)
    binance_request_max_backoff_seconds: float = Field(default=30.0, ge=0.0, le=120.0)
    binance_evidence_cache_entries: int = Field(default=8, ge=1, le=64)
    # Closed aggTrade windows are reused only until this TTL. A later payload
    # with a different fingerprint replaces the entry (exchange correction).
    binance_evidence_cache_ttl_seconds: float = Field(default=120.0, gt=0.0, le=3600.0)
    # Raw aggTrade rows above this count are not cached. Reduced snapshots are.
    binance_evidence_cache_max_rows: int = Field(default=4096, ge=1, le=100_000)
    # Log a WARNING when X-MBX-USED-WEIGHT-1M exceeds this (at most once per interval).
    # Every 418/429 is logged regardless.
    binance_used_weight_warn_threshold: int = Field(default=1500, ge=1, le=2400)
    binance_used_weight_warn_interval_seconds: float = Field(default=60.0, ge=1.0, le=3600.0)
    # Paper worker only: share the Binance ban/backoff deadline across instances
    # through PostgreSQL. Off keeps the in-process gate alone.
    binance_gate_persistence_enabled: bool = True
    # Paper worker only: a new instance holds Binance market reads until the
    # previous instance's lease is released or expires, at most max_wait.
    # Off starts market reads immediately (pre-2026-11-04 behaviour).
    # Startup standby only, not mutual exclusion: keep the paper worker at scale 1.
    # Both flags off logs binance_gate_coordination_disabled at boot.
    binance_market_lease_enabled: bool = True
    binance_market_lease_ttl_seconds: int = Field(default=90, ge=15, le=900)
    binance_market_lease_heartbeat_seconds: float = Field(default=20.0, ge=1.0, le=300.0)
    binance_market_lease_max_wait_seconds: float = Field(default=240.0, ge=0.0, le=1800.0)
    # AT-069 continuous read-only monitor. The paper worker ticks it; no Watcher start.
    perpetual_monitor_poll_seconds: float = Field(default=2.0, ge=0.25, le=60.0)
    perpetual_monitor_backoff_initial_seconds: float = Field(default=0.25, ge=0.05, le=10.0)
    perpetual_monitor_backoff_max_seconds: float = Field(default=30.0, ge=1.0, le=120.0)
    # API reads the worker-persisted monitor row. Older rows are reported stale.
    market_monitor_snapshot_stale_after_seconds: float = Field(default=30.0, ge=5.0, le=3600.0)
    # Paper worker re-publishes the monitor row on this cadence between scan cycles.
    market_monitor_publish_interval_seconds: float = Field(default=10.0, ge=5.0, le=60.0)
    # LOCAL only: let the API tick its own live monitor per request (upstream I/O).
    market_monitor_api_in_process_live: bool = False

    # --- Observability ---
    # LANGSMITH_API_KEY was retired (never wired); a leftover env var is ignored.
    observability_strict_mode: bool = False
    trace_id_header: str = "X-Trace-ID"
    # AT-016 RED metrics — disabled by default; scrape token required outside local.
    metrics_enabled: bool = False
    metrics_scrape_token: str = ""
    # LLM tracing to a self-hosted Langfuse over OTLP/HTTP (app/observability/tracing.py).
    # Off by default; needs `uv sync --extra tracing`. Langfuse Cloud hosts are refused.
    langfuse_enabled: bool = False
    langfuse_host: str = "http://localhost:3100"
    langfuse_public_key: str = Field(default="", repr=False)
    langfuse_secret_key: str = Field(default="", repr=False)
    # Local-only opt-in to exporting redacted prompt and completion text.
    langfuse_export_prompt_text: bool = False
    langfuse_shutdown_timeout_seconds: float = Field(default=3.0, gt=0, allow_inf_nan=False)

    # --- Authentication ---
    jwt_secret: str = Field(
        default=DEFAULT_LOCAL_JWT_SECRET,
        description="HS256 signing secret for access tokens (local default only).",
    )
    jwt_algorithm: str = JWT_ALGORITHM
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 7
    auth_refresh_cookie_enabled: bool = False
    auth_refresh_cookie_name: str = "alphatrade_refresh"
    auth_refresh_cookie_path: str = "/auth"
    auth_cookie_secure: bool | None = None
    auth_cookie_samesite: str = "lax"
    auth_omit_refresh_from_body: bool = True
    access_token_denylist_enabled: bool = True
    access_token_denylist_use_redis: bool = True
    access_token_denylist_fail_closed: bool = True
    password_min_length: int = 12
    password_max_length: int = 128
    bcrypt_max_password_bytes: int = 72
    # --- Two-factor authentication (TOTP) ---
    # Base64url 32-byte key for TOTP secrets at rest and recovery-code digests.
    # Empty: derived from JWT_SECRET (HKDF, two-factor label). Set it so that a
    # JWT_SECRET rotation does not invalidate enrolments. See docs/auth_two_factor.md.
    two_factor_encryption_key: str = Field(default="", repr=False)
    two_factor_issuer: str = Field(default="AlphaTrade AI", min_length=1, max_length=64)
    two_factor_pending_token_seconds: int = Field(default=300, ge=60, le=900)
    two_factor_max_failures: int = Field(default=5, ge=1, le=100)
    two_factor_failure_window_seconds: int = Field(default=900, ge=60, le=86_400)
    two_factor_lockout_seconds: int = Field(default=900, ge=60, le=86_400)
    two_factor_remember_device_days: int = Field(default=30, ge=1, le=90)

    # --- Journal → RAG (optional learning loop) ---
    journal_rag_sync_enabled: bool = True

    # --- Journal statistics (AT-031) — bounded aggregate scans ---
    journal_stats_max_rows: int = Field(default=5000, ge=100, le=50_000)

    # --- Journal performance dashboard — calendar/score read model ---
    # Default IANA timezone for daily buckets when the client sends none.
    journal_dashboard_default_timezone: str = "UTC"
    # Radar score normalization: a metric at (or beyond) its target scores 100.
    journal_dashboard_target_win_rate: float = Field(default=0.6, gt=0, le=1)
    journal_dashboard_target_profit_factor: float = Field(default=2.5, gt=0, le=100)
    journal_dashboard_target_win_loss_ratio: float = Field(default=2.5, gt=0, le=100)
    journal_dashboard_target_recovery_factor: float = Field(default=3.0, gt=0, le=100)
    # Max drawdown as a fraction of gross profit that scores 0 (no drawdown scores 100).
    journal_dashboard_drawdown_tolerance: float = Field(default=0.5, gt=0, le=10)

    # --- Journal excursion replay (AT-032) — bounded HistoricalCandle reads ---
    journal_replay_max_candles: int = Field(default=5000, ge=10, le=50_000)
    journal_replay_batch_max: int = Field(default=100, ge=1, le=1000)

    # --- Auto-journal hooks (AT-033) — opt-in, default off ---
    # When enabled, closing a paper position / paper-validation trade also
    # creates a canonical journal trade (entry_method=auto). Journaling
    # failures never block the close itself.
    journal_auto_from_position_close: bool = False
    journal_auto_from_paper_validation: bool = False

    # --- Journal attachments (AT-033) — DB-backed, size/MIME/quota capped ---
    journal_attachment_max_bytes: int = Field(default=5_242_880, ge=1024, le=26_214_400)
    journal_attachment_allowed_types: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["image/png", "image/jpeg", "image/webp", "application/pdf"]
    )
    journal_attachment_max_per_trade: int = Field(default=20, ge=1, le=100)

    # --- Backtest engine (AT-034) — bounded workload; truncate not allowed ---
    backtest_max_bars: int = Field(default=20_000, ge=100, le=100_000)
    # Sync path for small datasets (preserves Slice 35 UX); larger runs stay QUEUED.
    backtest_sync_max_bars: int = Field(default=6000, ge=10, le=100_000)
    backtest_max_active_runs_per_org: int = Field(default=2, ge=1, le=50)
    backtest_journal_bulk_max: int = Field(default=1000, ge=1, le=10_000)
    # Setup evidence tiers (AT-034) — advisory only; never feeds execution/risk.
    backtest_tier1_oos_min_trades: int = Field(default=30, ge=1, le=10_000)
    backtest_tier1_oos_min_profit_factor: float = Field(default=1.3, ge=0.0, le=100.0)
    backtest_tier1_min_confirm_trades: int = Field(default=20, ge=1, le=10_000)
    backtest_tier2_min_trades: int = Field(default=30, ge=1, le=10_000)
    backtest_tier2_oos_min_trades: int = Field(default=15, ge=1, le=10_000)
    backtest_tier2_oos_min_profit_factor: float = Field(default=1.1, ge=0.0, le=100.0)

    # --- LLM narrative polish (Slice 21 — explanation only, not decision authority) ---
    narrative_llm_enabled: bool = True

    # --- Guest demo sandbox ("Try the demo") ---
    # Off by default: a deliberate switch on staging. A guest gets its own organization with
    # synthetic data, no exchange, Telegram, billing or admin access (docs/guest_demo.md).
    guest_demo_enabled: bool = False
    # AI agent inside the sandbox: off (owner decision 2026-12-03, jailbreak risk and model
    # cost). Off refuses every guest route that calls a model (core/guest_sandbox.py).
    guest_demo_agent_enabled: bool = False
    guest_demo_ttl_hours: int = Field(default=24, ge=1, le=168)
    guest_demo_max_live_sandboxes: int = Field(default=50, ge=1, le=10_000)
    guest_demo_creations_per_ip_per_hour: int = Field(default=3, ge=1, le=1000)
    guest_demo_daily_message_limit: int = Field(default=30, ge=1, le=10_000)
    guest_demo_daily_token_cap: int = Field(default=60_000, ge=1_000, le=10_000_000)
    guest_demo_chat_per_minute: int = Field(default=6, ge=1, le=600)
    guest_demo_upload_per_hour: int = Field(default=6, ge=1, le=600)
    guest_demo_search_per_minute: int = Field(default=10, ge=1, le=600)
    guest_demo_upload_max_bytes: int = Field(default=262_144, ge=1_024, le=5_000_000)
    guest_demo_upload_max_count: int = Field(default=3, ge=0, le=50)

    # --- Rate limiting ---
    rate_limit_use_redis: bool = True
    rate_limit_allow_in_memory_fallback: bool = True
    # Production registration stays at 10/hour/IP. The disposable e2e server raises
    # this because one loopback worker legitimately registers for the whole smoke suite.
    auth_register_rate_limit: int = Field(default=10, ge=1, le=10_000)
    # L13/M-5: failed logins per (submitted email, client IP) pair. The email alone is never
    # locked, so a stranger cannot keep the real owner out from another IP.
    auth_login_email_failure_limit: int = Field(default=10, ge=1, le=10_000)
    # M-5: failed logins from one client IP across all emails.
    auth_login_ip_failure_limit: int = Field(default=30, ge=1, le=10_000)
    auth_login_email_window_seconds: int = Field(default=900, ge=60, le=86_400)
    # M-3: routes that call the shared paid embedding API (knowledge search, strategy library
    # sync, lesson accept, journal entry sync). Hourly limits per user and per IP, plus one
    # daily quota per organization across all of those routes.
    embedding_route_user_limit_per_hour: int = Field(default=120, ge=1, le=100_000)
    embedding_route_ip_limit_per_hour: int = Field(default=240, ge=1, le=100_000)
    embedding_daily_quota_per_org: int = Field(default=500, ge=1, le=1_000_000)
    # L-1/M-4: hard request-body caps, enforced before any handler reads the body.
    # The default covers every route; public webhooks get the much smaller cap.
    max_request_body_bytes: int = Field(default=10_485_760, ge=1024, le=104_857_600)
    webhook_max_body_bytes: int = Field(default=262_144, ge=1024, le=10_485_760)
    redis_connect_timeout_seconds: float = 1.0
    jwt_secret_min_length: int = 32

    # --- Email (Slice 25 — verification, reset, invitations) ---
    email_provider: str = "mock"  # mock | smtp | resend | sendgrid
    email_from_address: str = "noreply@alphatrade.local"
    email_base_url: str = "http://localhost:3000"
    email_send_enabled: bool = True
    email_verification_expire_hours: int = 48
    password_reset_expire_hours: int = 2
    invitation_expire_hours: int = 168
    require_email_verified: bool | None = None
    # Public self-registration (POST /auth/register creates a user and an organisation).
    # None = open only for ENVIRONMENT=local; deployed environments stay closed unless set.
    registration_enabled: bool | None = None
    demo_seed_enabled: bool = False
    email_auto_verify_local: bool = False
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_use_tls: bool = True
    resend_api_key: str = ""
    sendgrid_api_key: str = ""

    # --- Billing (Slice 26 — disabled by default; mock unless Stripe configured) ---
    billing_enabled: bool = False
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    stripe_publishable_key: str = ""
    billing_checkout_success_url: str = "http://localhost:3000/billing?checkout=success"
    billing_checkout_cancel_url: str = "http://localhost:3000/billing?checkout=cancel"
    billing_portal_return_url: str = "http://localhost:3000/billing"

    @field_validator("blofin_import_start_at")
    @classmethod
    def _blofin_import_start_aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.utcoffset() is None:
            raise ValueError("BLOFIN_IMPORT_START_AT needs a UTC offset (e.g. a trailing Z).")
        return value

    @field_validator("governed_demo_data_mode_enabled", mode="before")
    @classmethod
    def _governed_demo_data_mode_flag(cls, value: object) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lower() in {"", "true", "false"}:
            return value.strip().lower() == "true"
        raise ValueError("GOVERNED_DEMO_DATA_MODE_ENABLED must be true or false.")

    @field_validator("governed_demo_sfp_forward_test_start", mode="before")
    @classmethod
    def _sfp_forward_test_start_blank_is_unset(cls, value: object) -> object:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return value

    @field_validator("governed_demo_dline_risk_percent", mode="before")
    @classmethod
    def _dline_risk_percent_blank_is_unset(cls, value: object) -> object:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return value

    @field_validator("governed_demo_sfp_enabled", mode="before")
    @classmethod
    def _governed_demo_sfp_flag(cls, value: object) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            token = value.strip().lower()
            if token in {"", "false"}:
                return False
            if token == "true":
                return True
        raise ValueError("GOVERNED_DEMO_SFP_ENABLED must be true or false.")

    @field_validator("email_provider", mode="before")
    @classmethod
    def _normalize_email_provider(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator(
        "paper_partial_exits_enabled",
        "governed_demo_partial_exits_enabled",
        "governed_demo_ladder_backup_stop",
        "governed_demo_ladder_resting_targets",
        "governed_demo_ladder_allow_no_backup_stop",
        "governed_demo_nested_limit_entry",
        mode="before",
    )
    @classmethod
    def _strict_partial_exit_flag(cls, value: object) -> object:
        """Fail closed: only a boolean or the words true/false are accepted."""
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lower() in {"true", "false"}:
            return value.strip().lower() == "true"
        raise ValueError("Partial-exit flags accept only true or false.")

    @field_validator("auth_cookie_samesite", mode="before")
    @classmethod
    def _normalize_samesite(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("database_url", mode="before")
    @classmethod
    def _normalize_database_url(cls, value: object) -> object:
        """Accept Render/Heroku-style ``postgres://`` URLs for managed Postgres."""
        if not isinstance(value, str):
            return value
        url = value.strip()
        if url.startswith("postgres://"):
            return "postgresql+psycopg://" + url[len("postgres://") :]
        if url.startswith("postgresql://") and "+psycopg" not in url:
            return "postgresql+psycopg://" + url[len("postgresql://") :]
        return url

    @field_validator("platform_operator_user_ids", mode="before")
    @classmethod
    def _split_platform_operator_user_ids(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_cors_origins(cls, value: object) -> object:
        """Allow a comma-separated string for ``CORS_ORIGINS`` in env files."""
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @field_validator("journal_dashboard_default_timezone")
    @classmethod
    def _validate_journal_dashboard_timezone(cls, value: str) -> str:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown IANA timezone: {value!r}") from exc
        return value

    @field_validator("journal_attachment_allowed_types", mode="before")
    @classmethod
    def _split_attachment_types(cls, value: object) -> object:
        """Allow a comma-separated string for ``JOURNAL_ATTACHMENT_ALLOWED_TYPES``."""
        if isinstance(value, str):
            return [item.strip().lower() for item in value.split(",") if item.strip()]
        return value

    @field_validator(
        "governed_demo_dline_timeframes",
        "governed_demo_nested_timeframes",
        "governed_demo_nested_htf_trend_timeframes",
        "governed_demo_ladder_families",
        mode="before",
    )
    @classmethod
    def _split_governed_demo_dline_timeframes(cls, value: object) -> object:
        """Allow a comma-separated string for the GOVERNED_DEMO_*_TIMEFRAMES lists."""
        if isinstance(value, str):
            return [item.strip().lower() for item in value.split(",") if item.strip()]
        return value

    @field_validator("telegram_safety_alert_allowlist", mode="before")
    @classmethod
    def _split_telegram_safety_alert_allowlist(cls, value: object) -> object:
        """Allow a comma-separated string for ``TELEGRAM_SAFETY_ALERT_ALLOWLIST``."""
        if isinstance(value, str):
            return [item.strip().lower() for item in value.split(",") if item.strip()]
        if isinstance(value, list):
            return [str(item).strip().lower() for item in value if str(item).strip()]
        return value

    @model_validator(mode="after")
    def _validate_telegram_safety_alert_allowlist(self) -> Settings:
        from app.services.safety_alerts import validate_telegram_safety_extra_allowlist

        validate_telegram_safety_extra_allowlist(self.telegram_safety_alert_allowlist)
        return self

    @field_validator("provider_mode", mode="before")
    @classmethod
    def _normalize_provider_mode(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("worker_mode", mode="before")
    @classmethod
    def _normalize_worker_mode(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("exchange_mode", mode="before")
    @classmethod
    def _normalize_exchange_mode(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("paper_signal_orchestration_mode", mode="before")
    @classmethod
    def _normalize_paper_signal_orchestration_mode(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("paper_signal_allowed_timeframes", mode="before")
    @classmethod
    def _split_paper_signal_timeframes(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("watcher_paper_symbols", mode="before")
    @classmethod
    def _split_watcher_paper_symbols(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip().upper() for item in value.split(",") if item.strip()]
        if isinstance(value, list):
            return [str(item).strip().upper() for item in value if str(item).strip()]
        return value

    @field_validator("watcher_scan_timeframes", mode="before")
    @classmethod
    def _split_watcher_scan_timeframes(cls, value: object) -> object:
        raw = value.split(",") if isinstance(value, str) else value
        if not isinstance(raw, list):
            return value
        tokens = list(dict.fromkeys(str(item).strip().lower() for item in raw if str(item).strip()))
        unsupported = [token for token in tokens if token not in WATCHER_SCAN_TIMEFRAME_CHOICES]
        if unsupported:
            raise ValueError(
                f"WATCHER_SCAN_TIMEFRAMES has unsupported values {unsupported}; "
                f"choose from {', '.join(WATCHER_SCAN_TIMEFRAME_CHOICES)}."
            )
        return tokens

    @field_validator("watcher_paper_organization_id", mode="before")
    @classmethod
    def _validate_watcher_paper_organization_id(cls, value: object) -> str:
        if value is None:
            return ""
        token = str(value).strip()
        if not token:
            return ""
        try:
            UUID(token)
        except ValueError as exc:
            raise ValueError("watcher_paper_organization_id must be a UUID") from exc
        return token.lower()

    @field_validator("redis_url", mode="before")
    @classmethod
    def _normalize_redis_url(cls, value: object) -> object:
        """Accept bare URLs; recover redis:// from common redis-cli --tls -u mistakes."""
        if not isinstance(value, str):
            return value
        stripped = value.strip()
        if stripped.startswith("redis-cli"):
            for scheme in ("rediss://", "redis://"):
                idx = stripped.find(scheme)
                if idx >= 0:
                    remainder = stripped[idx:]
                    return remainder.split()[0].strip("'\"")
        return stripped

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalize_log_level(cls, value: object) -> object:
        if isinstance(value, str):
            return value.upper()
        return value

    @field_validator("telegram_trade_coins", mode="before")
    @classmethod
    def _split_telegram_trade_coins(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.split(",")
        if isinstance(value, list):
            coins = [str(item).strip().upper() for item in value if str(item).strip()]
            for coin in coins:
                if not coin.isalnum() or not 2 <= len(coin) <= 10:
                    raise ValueError(f"TELEGRAM_TRADE_COINS has an invalid coin: {coin!r}")
            return coins
        return value

    @field_validator("telegram_trade_lowercase_coins", mode="before")
    @classmethod
    def _split_telegram_trade_lowercase_coins(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.split(",")
        if isinstance(value, list):
            coins = [str(item).strip().lower() for item in value if str(item).strip()]
            for coin in coins:
                if not coin.isalnum() or not 2 <= len(coin) <= 12:
                    raise ValueError(
                        f"TELEGRAM_TRADE_LOWERCASE_COINS has an invalid coin: {coin!r}"
                    )
            return coins
        return value

    @field_validator("telegram_inbound_mode", mode="before")
    @classmethod
    def _normalize_telegram_inbound_mode(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("perpetual_evidence_source")
    @classmethod
    def _validate_perpetual_evidence_source(cls, value: str) -> str:
        from app.market_activation.profile import canonicalize_perpetual_evidence_source

        return canonicalize_perpetual_evidence_source(value)

    @field_validator("perpetual_evidence_secondary_source")
    @classmethod
    def _validate_perpetual_evidence_secondary(cls, value: str) -> str:
        from app.market_activation.profile import canonicalize_secondary_evidence_source

        return canonicalize_secondary_evidence_source(value)

    @model_validator(mode="after")
    def _enforce_trading_safety(self) -> Settings:
        """Refuse to start with any live/real trading configuration.

        Phase 1 permanent paper invariant: ENABLE_REAL_TRADING=true and
        execution_mode=trade fail closed in local, test, staging and production.
        ``trade`` cannot silently alias paper.
        """
        from app.core.paper_safety import validate_permanent_paper_settings

        validate_permanent_paper_settings(self)
        return self

    @model_validator(mode="after")
    def _validate_jwt_secret(self) -> Settings:
        """Require a strong JWT secret outside local development; pin HS256 everywhere.

        Template placeholders and known weak values are refused outside local
        regardless of the disarmed-worker deferral. The bare code default is
        left to ``deployment_safety`` (refused unless the process is a disarmed
        worker, which never signs or verifies tokens).
        """
        if self.jwt_algorithm != JWT_ALGORITHM:
            raise ValueError(f"jwt_algorithm must be {JWT_ALGORITHM}.")
        if self.environment is Environment.LOCAL:
            return self
        secret_length = len(self.jwt_secret.encode("utf-8"))
        if secret_length < self.jwt_secret_min_length:
            raise ValueError(
                f"jwt_secret must be at least {self.jwt_secret_min_length} bytes in "
                f"{self.environment.value} environments."
            )
        if self.jwt_secret != DEFAULT_LOCAL_JWT_SECRET and jwt_secret_is_weak(self.jwt_secret):
            raise ValueError(
                "jwt_secret is a known weak placeholder; use a long random value "
                f"in {self.environment.value} environments."
            )
        return self

    @model_validator(mode="after")
    def _validate_two_factor_key(self) -> Settings:
        """A configured two-factor key must be base64url for exactly 32 bytes."""
        from app.security.two_factor import validate_two_factor_key

        validate_two_factor_key(self)
        return self

    @model_validator(mode="after")
    def _validate_metrics_scrape_gate(self) -> Settings:
        """Refuse unrestricted public metrics outside local."""
        if (
            self.metrics_enabled
            and self.environment is not Environment.LOCAL
            and not self.metrics_scrape_token.strip()
        ):
            raise ValueError(
                "metrics_enabled=true outside local requires metrics_scrape_token "
                "(METRICS_SCRAPE_TOKEN). Unrestricted public scrape is not allowed."
            )
        return self

    @model_validator(mode="after")
    def _validate_langfuse_tracing(self) -> Settings:
        """Tracing exports only to a self-hosted Langfuse with both project keys set."""
        if self.langfuse_export_prompt_text and self.environment != Environment.LOCAL:
            raise _invalid_langfuse_setting(
                "langfuse_export_prompt_text",
                "LANGFUSE_EXPORT_PROMPT_TEXT requires ENVIRONMENT=local.",
            )
        if not self.langfuse_enabled:
            return self

        host_url = self.langfuse_host.strip()
        invalid_host = "LANGFUSE_HOST must be an HTTP(S) origin such as http://localhost:3100."
        try:
            url = urlsplit(host_url)
            host = url.hostname or ""
            port = url.port
        except ValueError:
            raise _invalid_langfuse_setting("langfuse_host", invalid_host) from None
        if (
            not host
            or not host.isascii()
            or any(character in host for character in "%\\")
            or any(character.isspace() or ord(character) < 32 for character in host_url)
            or url.scheme not in {"http", "https"}
            or url.username is not None
            or url.password is not None
            or url.path not in {"", "/"}
            or url.query
            or url.fragment
            or port == 0
        ):
            raise _invalid_langfuse_setting("langfuse_host", invalid_host)
        normalized_host = host.removesuffix(".")
        if normalized_host == "langfuse.com" or normalized_host.endswith(".langfuse.com"):
            raise _invalid_langfuse_setting(
                "langfuse_host", "LANGFUSE_HOST must be a self-hosted Langfuse."
            )
        if url.scheme == "http" and normalized_host != "localhost":
            try:
                address = ip_address(host)
                loopback = address == IPv6Address("::1") or (
                    address.version == 4 and address.is_loopback
                )
            except ValueError:
                loopback = False
            if not loopback:
                raise _invalid_langfuse_setting(
                    "langfuse_host", "LANGFUSE_HOST requires HTTPS outside loopback."
                )
        if not self.langfuse_public_key.strip() or not self.langfuse_secret_key.strip():
            raise _invalid_langfuse_setting(
                "langfuse_enabled",
                "langfuse_enabled=true requires LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY.",
            )
        return self

    @field_validator("retention_demo_snapshot_days", mode="before")
    @classmethod
    def _demo_snapshot_days_unset_is_unlimited(cls, value: object) -> object:
        if value is None or (isinstance(value, str) and not value.strip()):
            return 0
        return value

    @field_validator("database_keepalive_interval_seconds")
    @classmethod
    def _keepalive_is_off_or_at_least_a_minute(cls, value: int) -> int:
        if 0 < value < 60:
            raise ValueError("DATABASE_KEEPALIVE_INTERVAL_SECONDS must be 0 (off) or >= 60")
        return value

    @model_validator(mode="after")
    def _validate_retention_windows(self) -> Settings:
        """Error watcher events must outlive normal noise, never the reverse (C-B4)."""
        if self.retention_watcher_error_events_hours < self.retention_watcher_events_hours:
            raise ValueError(
                "RETENTION_WATCHER_ERROR_EVENTS_HOURS "
                f"({self.retention_watcher_error_events_hours}) must be >= "
                f"RETENTION_WATCHER_EVENTS_HOURS ({self.retention_watcher_events_hours}); "
                "error events would otherwise be pruned before normal events."
            )
        if 0 < self.retention_demo_snapshot_days < 7:
            raise ValueError(
                f"RETENTION_DEMO_SNAPSHOT_DAYS ({self.retention_demo_snapshot_days}) must be "
                "0 (keep one snapshot per UTC day forever) or at least 7."
            )
        if self.retention_telegram_notifications_hours < self.retention_candidate_days * 24:
            raise ValueError(
                "RETENTION_TELEGRAM_NOTIFICATIONS_HOURS "
                f"({self.retention_telegram_notifications_hours}) must be >= "
                f"RETENTION_CANDIDATE_DAYS * 24 ({self.retention_candidate_days * 24}); "
                "candidate summaries read the notification rows to record what was alerted."
            )
        return self

    @model_validator(mode="after")
    def _enforce_exchange_safety(self) -> Settings:
        """Refuse to start with unsafe/ambiguous exchange connectivity.

        Runs in every environment so demo mode can never be wired to a
        production venue and ``trade_live`` can never be selected.
        """
        from app.core.exchange_safety import validate_exchange_mode_settings

        validate_exchange_mode_settings(self)
        return self

    @model_validator(mode="after")
    def _validate_ladder_backup_stop(self) -> Settings:
        """Stepped exits need the BloFin backup stop unless explicitly overridden (M-1)."""
        if (
            self.governed_demo_ladder_families
            and not self.governed_demo_ladder_backup_stop
            and not self.governed_demo_ladder_allow_no_backup_stop
        ):
            raise ValueError(
                "GOVERNED_DEMO_LADDER_FAMILIES is set but GOVERNED_DEMO_LADDER_BACKUP_STOP is "
                "off: stepped-exit trades would have no stop on BloFin. Turn the backup stop "
                "on, or set GOVERNED_DEMO_LADDER_ALLOW_NO_BACKUP_STOP=true to accept that."
            )
        return self

    @model_validator(mode="after")
    def _validate_deployment_safety(self) -> Settings:
        """Enforce staging/production deployment invariants."""
        from app.core.deployment_safety import validate_deployment_settings

        validate_deployment_settings(self)
        return self

    @model_validator(mode="after")
    def _validate_live_market_activation(self) -> Settings:
        """Refuse an unsafe Binance USD-M evidence selection in every environment."""
        from app.market_activation.profile import validate_live_market_activation

        validate_live_market_activation(self)
        return self

    @property
    def blofin_import_start_ms(self) -> int | None:
        """BLOFIN_IMPORT_START_AT as epoch milliseconds, or None when unset."""
        start = self.blofin_import_start_at
        return None if start is None else int(start.timestamp() * 1000)

    @property
    def registration_open(self) -> bool:
        """Whether strangers may self-register (create a user and an organisation)."""
        if self.registration_enabled is not None:
            return self.registration_enabled
        return self.environment is Environment.LOCAL

    @property
    def must_verify_email(self) -> bool:
        """Whether login requires a verified email address."""
        if self.require_email_verified is not None:
            return self.require_email_verified
        return self.environment is not Environment.LOCAL

    @property
    def real_trading_enabled(self) -> bool:
        """Always false: live order execution cannot be constructed.

        Kept as a boolean derived from both flags so any latent combination
        remains fail-closed even if a future caller bypasses Settings validators.
        """
        return False

    @property
    def blofin_live_readonly_configured(self) -> bool:
        """All three live read-only credentials present (booleans only, never values)."""
        return bool(
            self.blofin_live_readonly_api_key.strip()
            and self.blofin_live_readonly_api_secret.strip()
            and self.blofin_live_readonly_api_passphrase.strip()
        )

    @property
    def blofin_readonly_configured(self) -> bool:
        """Presence of dedicated sync credentials; never execution authority."""
        return bool(
            self.blofin_readonly_api_key.strip()
            and self.blofin_readonly_api_secret.strip()
            and self.blofin_readonly_api_passphrase.strip()
        )

    @property
    def blofin_readonly_set_absent(self) -> bool:
        """True when none of the dedicated read-only credential fields is set."""
        return not (
            self.blofin_readonly_api_key.strip()
            or self.blofin_readonly_api_secret.strip()
            or self.blofin_readonly_api_passphrase.strip()
        )

    @property
    def blofin_read_sync_uses_dedicated_credentials(self) -> bool:
        """The complete read-only set is selected. The demo key is not."""
        return self.blofin_readonly_sync_enabled and self.blofin_readonly_configured

    @property
    def blofin_demo_read_fallback_ready(self) -> bool:
        """Main demo key may back GET reads only when the read-only set is absent.

        Paper demo mode, demo trading disabled for real money, and the
        allowlisted host are still required by the client. This property does
        not authorize orders. ``paper_internal`` uses
        :attr:`blofin_paper_internal_snapshot_read_ready` instead, so this
        property stays false there.
        """
        return (
            self.blofin_readonly_set_absent
            and self.execution_mode is ExecutionMode.PAPER
            and not self.enable_real_trading
            and self.exchange_mode is ExchangeMode.PAPER_EXCHANGE_DEMO
            and self.blofin_demo_enabled
            and self.blofin_demo_configured
        )

    def _paper_internal_demo_key_snapshot_gates(self) -> bool:
        """Shared paper_internal snapshot gates, before the demo-host allowlist.

        ``blofin_demo_enabled`` is intentionally not one of them. Turning that
        flag on clears paper credential isolation and fails live USD-M evidence,
        which the Telegram staging projection requires. This method does not
        authorize orders.
        """
        return (
            self.blofin_demo_snapshot_sync_enabled
            and self.blofin_demo_snapshot_internal_read_enabled
            and self.blofin_readonly_set_absent
            and self.execution_mode is ExecutionMode.PAPER
            and not self.enable_real_trading
            and not self.real_trading_enabled
            and self.exchange_mode is ExchangeMode.PAPER_INTERNAL
            and self.blofin_demo_configured
            and bool(self.blofin_demo_rest_base_url.strip())
        )

    @property
    def blofin_paper_internal_main_key_selected(self) -> bool:
        """True when the main ``BLOFIN_API_*`` key is the paper_internal GET credential.

        This is the selector for that key. It is not a user-facing request
        flag, and it is not proof that the host is allowlisted. A
        non-allowlisted host still selects the key so the client can refuse
        it. Readiness is :attr:`blofin_paper_internal_snapshot_read_ready`.
        """
        return self._paper_internal_demo_key_snapshot_gates()

    @property
    def blofin_paper_internal_snapshot_read_ready(self) -> bool:
        """Paper-internal GET snapshot may use the main demo key.

        Requires the snapshot flag, the internal-read flag, paper execution,
        real trading off, a complete demo key, and an allowlisted demo origin.
        A partial read-only set does not qualify. Orders stay internal.
        """
        from app.core.exchange_safety import is_allowlisted_demo_host

        return self.blofin_paper_internal_main_key_selected and is_allowlisted_demo_host(
            self.blofin_demo_rest_base_url
        )

    @property
    def blofin_worker_readonly_ready(self) -> bool:
        """Unattended snapshot sync may read with the dedicated key or the demo key.

        The demo key is used only when the read-only set is absent, and only
        through the GET-only client. ``paper_internal`` additionally requires
        the internal snapshot read gates.
        """
        return (
            self.blofin_read_sync_uses_dedicated_credentials
            or self.blofin_demo_read_fallback_ready
            or self.blofin_paper_internal_snapshot_read_ready
        )

    @property
    def blofin_demo_configured(self) -> bool:
        """True when all BloFin demo credentials are present (env-only)."""
        return bool(
            self.blofin_api_key.strip()
            and self.blofin_api_secret.strip()
            and self.blofin_api_passphrase.strip()
        )

    @property
    def production_demo_active(self) -> bool:
        """True for ``ENVIRONMENT=production`` + ``DEPLOYMENT_PROFILE=production_demo``.

        Never true while any real-money flag is set; those still refuse startup.
        """
        return (
            self.environment is Environment.PRODUCTION
            and self.deployment_profile is DeploymentProfile.PRODUCTION_DEMO
            and not self.enable_real_trading
            and not self.real_trading_enabled
            and self.execution_mode is ExecutionMode.PAPER
            and self.exchange_mode is not ExchangeMode.TRADE_LIVE
        )

    @property
    def paper_runtime_environment(self) -> bool:
        """Staging, or production under the ``production_demo`` profile.

        Gates that historically read ``environment is STAGING`` for the paper/demo
        runtime (Watcher, Telegram projection, autonomous demo, live evidence) use
        this so production can mirror staging without loosening real-money blocks.
        """
        return self.environment is Environment.STAGING or self.production_demo_active

    @property
    def exchange_demo_active(self) -> bool:
        """True when paper orders should route to the BloFin demo exchange."""
        return self.exchange_mode is ExchangeMode.PAPER_EXCHANGE_DEMO


@lru_cache
def get_settings() -> Settings:
    """Return a cached :class:`Settings` instance.

    Cached so configuration is parsed once per process. Tests can clear the
    cache via ``get_settings.cache_clear()``.
    """
    return Settings()
