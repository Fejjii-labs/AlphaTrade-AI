"""Switch the bot's strategies per coin from the bound owner Telegram chat.

Off unless ``TELEGRAM_STRATEGY_CONTROL_ENABLED``. No confirmation step: the owner's
message is the confirmation, and every change replies before -> after with an Undo
button (callback signed with a key derived from the bot token).

What "runs on a coin" means is what the bot's guard checks at decision time
(``services/autonomous_trading_guard.py``): a strategy authored for that coin that is
enabled, approved, and selected on the Bot page (ticked, or "every approved and
enabled strategy"). Changes go through the same services as the app:
``AutonomousTradingSettingsService.update`` (the Bot page's strategy selection, with its
validation and audit) and ``StrategyLibraryService.update`` (the Strategies page's
enable switch). Never a table write, never a risk number. Open trades are untouched:
exits are managed per trade and never consult the strategy selection.
"""

from __future__ import annotations

import hashlib
import hmac
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

import structlog
from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.models import AuditLog, Membership, UserStrategy
from app.repositories.watcher_watchlist import WatcherWatchlistRepository
from app.schemas.audit import AuditRecordCreate
from app.schemas.autonomous_trading_settings import (
    AutonomousTradingSettingsUpdate,
    AutonomousTradingSettingsView,
)
from app.schemas.common import (
    ActorType,
    AuditEventType,
    AuditResult,
    AuditSeverity,
    MembershipRole,
)
from app.schemas.strategy_library import UserStrategyUpdate
from app.services.audit_service import AuditService
from app.services.autonomous_trading_settings_service import (
    APPROVED_LIFECYCLE_STATES,
    AutonomousSettingsValidationError,
    AutonomousTradingSettingsService,
)
from app.services.strategy_library_service import StrategyLibraryService
from app.services.strategy_versioning import StrategyVersioningService
from app.telegram_trade_instructions.strategy_intent import (
    FAMILIES,
    FAMILY_LABEL,
    StrategyChange,
    StrategyIntent,
    StrategyRefusal,
    StrategyStatus,
    might_claim,
    parse,
)

logger = structlog.get_logger(__name__)

CALLBACK_PREFIX = "sc1:"
RESOURCE_TYPE = "telegram_strategy_control"
_KIND_FAMILY = (
    ("d_line/", "d_line"),
    ("operational_nested_continuation/", "nested"),
    ("swing_failure_pattern/", "sfp"),
)
_ROW_LIMIT = 200
OPEN_TRADES_LINE = (
    "Open trades are not affected: they keep their stop and targets. "
    "This only changes which setups the bot may enter next."
)
WATCHLIST_PAGE = "Settings → Watcher"
REFUSALS = {
    "risk_setting": (
        "Risk numbers (risk per trade, daily budget, kill switch, leverage) can't be changed "
        "from Telegram. Change them on the Bot page."
    ),
    "env_setting": (
        "Timeframes aren't stored per coin. Which timeframes D-line and Nested trade, and "
        "whether SFP trades, are server settings (GOVERNED_DEMO_DLINE_TIMEFRAMES, "
        "GOVERNED_DEMO_NESTED_TIMEFRAMES, GOVERNED_DEMO_SFP_ENABLED on Render), so they "
        "can't be changed from Telegram. Per coin you can switch a strategy on or off, "
        "e.g. “turn off Nested on HYPE”."
    ),
    "direction": (
        "Long and short can't be switched separately from Telegram: each direction is its "
        "own strategy on the Strategies page. Here you switch a strategy on or off per coin."
    ),
    "needs_coin": "Which coin? e.g. “turn off Nested on HYPE” or “pause the bot on ZEC”.",
}


def strategy_family(kind: object) -> str | None:
    text = str(kind or "")
    return next((family for prefix, family in _KIND_FAMILY if text.startswith(prefix)), None)


def base_coin(symbol: str) -> str:
    upper = symbol.strip().upper().replace("-", "").replace("/", "")
    return upper[:-4] if upper.endswith("USDT") and len(upper) > 4 else upper


@dataclass(frozen=True, slots=True)
class StrategyRow:
    strategy_id: uuid.UUID
    family: str
    coin: str
    enabled: bool
    approved: bool


@dataclass(frozen=True, slots=True)
class Snapshot:
    rows: tuple[StrategyRow, ...]
    view: AutonomousTradingSettingsView
    watched: frozenset[str]

    @property
    def scope(self) -> str:
        return self.view.strategy_scope

    @property
    def selected(self) -> tuple[uuid.UUID, ...]:
        return tuple(self.view.strategy_ids)

    def runs(self, row: StrategyRow) -> bool:
        """The guard's own test (unsaved Bot settings apply no selection)."""

        chosen = (
            self.view.using_defaults
            or self.scope == "all_eligible"
            or row.strategy_id in self.selected
        )
        return row.enabled and row.approved and chosen

    def on_coin(self, coin: str) -> list[StrategyRow]:
        return [row for row in self.rows if row.coin == coin]

    def running(self, coin: str) -> list[str]:
        return sorted(str(row.strategy_id) for row in self.on_coin(coin) if self.runs(row))

    def coin_line(self, coin: str) -> str:
        rows = self.on_coin(coin)
        if not rows:
            return "no strategies"
        parts = []
        for family in FAMILIES:
            mine = [row for row in rows if row.family == family]
            if mine:
                state = "on" if any(self.runs(row) for row in mine) else "off"
                parts.append(f"{FAMILY_LABEL[family]} {state}")
        return " · ".join(parts)


def load_snapshot(session: Session, *, organization_id: uuid.UUID, user_id: uuid.UUID) -> Snapshot:
    versioning = StrategyVersioningService(session)
    rows: list[StrategyRow] = []
    query = (
        select(UserStrategy)
        .where(UserStrategy.organization_id == organization_id, UserStrategy.user_id == user_id)
        .order_by(UserStrategy.created_at, UserStrategy.id)
        .limit(_ROW_LIMIT)
    )
    for strategy in session.scalars(query):
        version = versioning.selected_version(strategy)
        spec = (version.pattern_spec or {}) if version is not None else {}
        family = strategy_family(spec.get("kind"))
        symbol = spec.get("symbol")
        if version is None or family is None or not isinstance(symbol, str):
            continue
        lifecycle = versioning.latest_lifecycle_event_for_version(version.id)
        rows.append(
            StrategyRow(
                strategy_id=strategy.id,
                family=family,
                coin=base_coin(symbol),
                enabled=bool(strategy.enabled),
                approved=lifecycle is not None and lifecycle.new_state in APPROVED_LIFECYCLE_STATES,
            )
        )
    view = _settings_service(session).get(organization_id=organization_id, user_id=user_id)
    watched = WatcherWatchlistRepository(session).load(organization_id).enabled_symbols()
    return Snapshot(rows=tuple(rows), view=view, watched=frozenset(base_coin(s) for s in watched))


def _settings_service(session: Session) -> AutonomousTradingSettingsService:
    return AutonomousTradingSettingsService(session, AuditService(session))


def is_owner(session: Session, *, organization_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    role = session.scalar(
        select(Membership.role).where(
            Membership.organization_id == organization_id, Membership.user_id == user_id
        )
    )
    return role == MembershipRole.OWNER


@dataclass(slots=True)
class Reply:
    text: str
    audit_id: uuid.UUID | None = None


class StrategyControl:
    """Apply, undo and report per-coin strategy selection for one owner."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        organization_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> None:
        self._factory = session_factory
        self._org = organization_id
        self._user = user_id

    def known_coins(self) -> frozenset[str]:
        """Watched coins plus coins the owner has strategies on (no settings read)."""

        with self._factory() as session:
            watched = WatcherWatchlistRepository(session).load(self._org).enabled_symbols()
            versioning = StrategyVersioningService(session)
            coins = {base_coin(symbol) for symbol in watched}
            query = select(UserStrategy).where(
                UserStrategy.organization_id == self._org, UserStrategy.user_id == self._user
            )
            for strategy in session.scalars(query.limit(_ROW_LIMIT)):
                version = versioning.selected_version(strategy)
                symbol = (version.pattern_spec or {}).get("symbol") if version else None
                if isinstance(symbol, str):
                    coins.add(base_coin(symbol))
            return frozenset(coins)

    def run(
        self, intent: StrategyIntent, *, message: str, update_id: int | None = None
    ) -> Reply | None:
        """The reply for one intent; None when this update was already applied (replay)."""

        if isinstance(intent, StrategyRefusal):
            if intent.reason == "unknown_strategy":
                return Reply(
                    f"I don't know a strategy called “{intent.detail}”. "
                    "Strategies: D-line, Nested, SFP."
                )
            return Reply(REFUSALS[intent.reason])
        with self._factory() as session:
            snap = load_snapshot(session, organization_id=self._org, user_id=self._user)
            if isinstance(intent, StrategyStatus):
                return Reply(_status_text(snap, intent.coins))
            if not is_owner(session, organization_id=self._org, user_id=self._user):
                return Reply("Only the organization owner can change strategies.")
            request_id = None if update_id is None else f"tgsc:{update_id}"
            if request_id is not None:
                self._lock_request(session, request_id)
            if request_id is not None and self._audit_by_request(session, request_id):
                return None
            return self._apply(session, snap, intent, message=message, request_id=request_id)

    # -- apply ---------------------------------------------------------------------

    def _apply(
        self,
        session: Session,
        snap: Snapshot,
        change: StrategyChange,
        *,
        message: str,
        request_id: str | None,
    ) -> Reply:
        if snap.view.using_defaults:
            return Reply(
                "Save your bot settings on the Bot page once first; then Telegram can switch "
                "strategies per coin."
            )
        notes: list[str] = []
        turn_on: list[StrategyRow] = []
        turn_off: list[StrategyRow] = []
        coins: list[str] = []
        for coin in change.coins:
            rows = snap.on_coin(coin)
            wants_on = change.action in {"on", "only", "resume"}
            if coin not in snap.watched and not rows:
                notes.append(
                    f"{coin}: not on your watchlist and no strategies. Add {coin} to the "
                    f"watchlist first ({WATCHLIST_PAGE})."
                )
                continue
            if wants_on and coin not in snap.watched:
                notes.append(
                    f"{coin}: not on your watchlist, so the bot doesn't scan it. Add {coin} "
                    f"to the watchlist first ({WATCHLIST_PAGE}), then send this again."
                )
                continue
            on, off, coin_notes = self._plan(session, snap, change, coin, rows)
            notes.extend(coin_notes)
            if on or off:
                coins.append(coin)
                turn_on.extend(on)
                turn_off.extend(off)
        if not coins:
            return Reply("\n".join(notes) or "Nothing to change.")
        before = {coin: snap.running(coin) for coin in coins}
        before_lines = {coin: snap.coin_line(coin) for coin in coins}
        state_before = _selection_state(snap, turn_on + turn_off)
        try:
            self._write(session, snap, turn_on, turn_off)
        except AutonomousSettingsValidationError as exc:
            session.rollback()
            return Reply(f"Not changed: {exc}")
        after_snap = load_snapshot(session, organization_id=self._org, user_id=self._user)
        state_after = _selection_state(after_snap, turn_on + turn_off)
        audit = self._audit(
            session,
            request_id=request_id or f"tgsc:{uuid.uuid4().hex}",
            metadata={
                "kind": "apply",
                "source": "telegram",
                "message": message[:300],
                "action": change.action,
                "coins": coins,
                "families": list(change.families),
                "running_before": before,
                "running_after": {coin: after_snap.running(coin) for coin in coins},
                "state_before": state_before,
                "state_after": state_after,
            },
        )
        session.commit()
        lines = ["✅ Strategies changed"]
        lines += [f"{c}: {before_lines[c]} → {after_snap.coin_line(c)}" for c in coins]
        lines += notes
        if snap.scope == "all_eligible" and turn_off:
            names = ", ".join(
                f"{row.coin} {FAMILY_LABEL[row.family]}" for row in turn_off if snap.runs(row)
            )
            lines.append(
                "Switched from “every approved strategy” to a ticked list so "
                f"{names} can be off; new strategies won't auto-run until you choose."
            )
        lines.append(OPEN_TRADES_LINE)
        return Reply("\n".join(lines), audit_id=audit)

    def _plan(
        self,
        session: Session,
        snap: Snapshot,
        change: StrategyChange,
        coin: str,
        rows: list[StrategyRow],
    ) -> tuple[list[StrategyRow], list[StrategyRow], list[str]]:
        notes: list[str] = []
        named = set(change.families)
        for family in change.families:
            if not any(row.family == family for row in rows):
                notes.append(
                    f"{coin}: no {FAMILY_LABEL[family]} strategy yet (create one under Strategies)."
                )
        wanted_on: list[StrategyRow]
        wanted_off: list[StrategyRow]
        if change.action == "pause":
            wanted_on, wanted_off = [], rows
        elif change.action == "off":
            wanted_on, wanted_off = [], [row for row in rows if row.family in named]
        elif change.action == "on":
            wanted_on, wanted_off = [row for row in rows if row.family in named], []
        elif change.action == "only":
            wanted_on = [row for row in rows if row.family in named]
            wanted_off = [row for row in rows if row.family not in named]
        else:  # resume: what ran before the last Telegram pause, else every approved one
            previous = self._paused_running(session, coin)
            wanted_on = [
                row for row in rows if previous is None or str(row.strategy_id) in previous
            ]
            wanted_off = []
        unapproved = [row for row in wanted_on if not row.approved]
        if unapproved and change.action != "resume":
            labels = sorted({FAMILY_LABEL[row.family] for row in unapproved})
            notes.append(
                f"{coin}: {', '.join(labels)} not approved, so the bot can't trade it "
                "(approve it on the Strategies page)."
            )
        on = [row for row in wanted_on if row.approved and not snap.runs(row)]
        off = [row for row in wanted_off if snap.runs(row)]
        if not on and not off and (wanted_on or wanted_off):
            notes.append(f"{coin}: already {snap.coin_line(coin)}.")
        return on, off, notes

    def _write(
        self,
        session: Session,
        snap: Snapshot,
        turn_on: list[StrategyRow],
        turn_off: list[StrategyRow],
    ) -> None:
        library = StrategyLibraryService(session)
        enabled = self._enabled_ids(session)
        for row in turn_on:
            if not row.enabled:
                library.update(
                    row.strategy_id,
                    UserStrategyUpdate(enabled=True),
                    organization_id=self._org,
                    user_id=self._user,
                )
                enabled.add(row.strategy_id)
        off_ids = {row.strategy_id for row in turn_off}
        on_ids = [row.strategy_id for row in turn_on]
        if snap.scope == "all_eligible":
            if not off_ids:
                return  # enabled and approved already run in this mode
            # Untick needs a list: keep everything that runs now, minus the coins' off.
            current = [row.strategy_id for row in snap.rows if snap.runs(row)]
        else:
            current = list(snap.selected)
        wanted = [sid for sid in dict.fromkeys([*current, *on_ids]) if sid not in off_ids]
        # The Bot page's own validation: every selected strategy must be enabled.
        self._bound_select(session)([sid for sid in wanted if sid in enabled], scope="selected")

    # -- undo ----------------------------------------------------------------------

    def undo(self, audit_id: uuid.UUID) -> str:
        with self._factory() as session:
            record = session.get(AuditLog, audit_id)
            if (
                record is None
                or record.organization_id != self._org
                or record.resource_type != RESOURCE_TYPE
                or (record.redacted_metadata or {}).get("kind") != "apply"
            ):
                return "Not found."
            if not is_owner(session, organization_id=self._org, user_id=self._user):
                return "Only the organization owner can change strategies."
            undo_request = f"tgsc-undo:{audit_id.hex}"
            self._lock_request(session, undo_request)
            if self._audit_by_request(session, undo_request):
                return "Already undone."
            meta: dict[str, Any] = dict(record.redacted_metadata)
            snap = load_snapshot(session, organization_id=self._org, user_id=self._user)
            ids = [uuid.UUID(value) for value in meta["state_after"]["enabled"]]
            rows = [row for row in snap.rows if row.strategy_id in set(ids)]
            if len(rows) != len(ids) or _selection_state(snap, rows) != meta["state_after"]:
                return "Not undone: these strategies changed since. " + "; ".join(
                    f"{coin} now {snap.coin_line(coin)}" for coin in meta["coins"]
                )
            blocked = [
                coin
                for coin in meta["coins"]
                if coin not in snap.watched
                and set(meta.get("running_before", {}).get(coin, []))
                - set(meta.get("running_after", {}).get(coin, []))
            ]
            if blocked:
                return (
                    "Not undone: "
                    + ", ".join(blocked)
                    + " is no longer on your watchlist, so the bot doesn't scan it. Add it "
                    f"to the watchlist first ({WATCHLIST_PAGE}), then press Undo again."
                )
            before = meta["state_before"]
            lines = {coin: snap.coin_line(coin) for coin in meta["coins"]}
            library = StrategyLibraryService(session)
            for value, was in before["enabled"].items():
                if was is False:
                    library.update(
                        uuid.UUID(value),
                        UserStrategyUpdate(enabled=False),
                        organization_id=self._org,
                        user_id=self._user,
                    )
            restored = load_snapshot(session, organization_id=self._org, user_id=self._user)
            enabled = self._enabled_ids(session)
            if before["scope"] == "all_eligible":
                wanted = [uuid.UUID(value) for value in before["selected"]]
            else:
                chosen = {uuid.UUID(value) for value in before["chosen"]}
                wanted = [sid for sid in restored.selected if sid not in set(ids)]
                wanted += [sid for sid in ids if sid in chosen]
            try:
                self._bound_select(session)(
                    [sid for sid in wanted if sid in enabled], scope=before["scope"]
                )
            except AutonomousSettingsValidationError as exc:
                session.rollback()
                return f"Not undone: {exc}"
            final = load_snapshot(session, organization_id=self._org, user_id=self._user)
            self._audit(
                session,
                request_id=undo_request,
                metadata={"kind": "undo", "source": "telegram", "undoes": str(audit_id)},
            )
            session.commit()
            text = ["↩️ Undone"]
            text += [f"{coin}: {lines[coin]} → {final.coin_line(coin)}" for coin in meta["coins"]]
            return "\n".join(text)

    # -- helpers -------------------------------------------------------------------

    def _bound_select(self, session: Session) -> Callable[..., None]:
        def select_ids(ids: list[uuid.UUID], *, scope: str) -> None:
            _settings_service(session).update(
                AutonomousTradingSettingsUpdate(strategy_ids=ids, strategy_scope=scope),
                organization_id=self._org,
                user_id=self._user,
            )

        return select_ids

    def _enabled_ids(self, session: Session) -> set[uuid.UUID]:
        return set(
            session.scalars(
                select(UserStrategy.id).where(
                    UserStrategy.organization_id == self._org,
                    UserStrategy.user_id == self._user,
                    UserStrategy.enabled.is_(True),
                )
            )
        )

    def _lock_request(self, session: Session, request_id: str) -> None:
        """Serialize check-then-insert on one update identity (audit_logs.request_id has no
        unique key): a transaction-scoped advisory lock, released at commit/rollback, so a
        concurrent replay waits, then finds the committed audit row and replies nothing."""

        bind = session.get_bind()
        if bind.dialect.name == "postgresql":
            key = f"{self._org}:{request_id}"
            session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key}
            )

    def _audit_by_request(self, session: Session, request_id: str) -> bool:
        return (
            session.scalar(
                select(AuditLog.id)
                .where(
                    AuditLog.organization_id == self._org,
                    AuditLog.resource_type == RESOURCE_TYPE,
                    AuditLog.request_id == request_id,
                )
                .limit(1)
            )
            is not None
        )

    def _paused_running(self, session: Session, coin: str) -> set[str] | None:
        """What ran on the coin before its latest Telegram pause, if that pause stands.

        Looks up the coin's most recent pause audit directly (not a window of recent org
        rows). A later apply that touched the coin (say "turn off Nested") does not hide
        the pause: resume still restores the pause's ``running_before`` for the coin. Only
        an Undo of that pause (which already restored it) ends the memory.
        """

        records = session.scalars(
            select(AuditLog)
            .where(
                AuditLog.organization_id == self._org,
                AuditLog.resource_type == RESOURCE_TYPE,
                AuditLog.resource_id.contains(coin),
                AuditLog.request_id.is_not(None),
            )
            .order_by(AuditLog.event_at.desc())
        )
        for record in records:
            meta = record.redacted_metadata or {}
            if (
                meta.get("kind") == "apply"
                and meta.get("action") == "pause"
                and coin in meta.get("coins", [])
            ):
                if self._audit_by_request(session, f"tgsc-undo:{record.id.hex}"):
                    return None
                return set(meta.get("running_before", {}).get(coin, []))
        return None

    def _audit(self, session: Session, *, request_id: str, metadata: dict[str, Any]) -> uuid.UUID:
        record = AuditService(session).record(
            AuditRecordCreate(
                request_id=request_id[:64],
                trace_id=str(uuid.uuid4()),
                event_type=AuditEventType.AUTONOMOUS_TRADING_SETTINGS_UPDATED,
                organization_id=self._org,
                user_id=self._user,
                actor_type=ActorType.USER,
                action="telegram_strategy_control",
                resource_type=RESOURCE_TYPE,
                resource_id=",".join(metadata.get("coins", []))[:128] or None,
                result=AuditResult.SUCCESS,
                severity=AuditSeverity.INFO,
                metadata=metadata,
            )
        )
        assert record is not None
        return record.event_id


def _selection_state(snap: Snapshot, rows: Iterable[StrategyRow]) -> dict[str, Any]:
    """Enabled flag and selection of the touched rows, plus the scope (Undo compares it)."""

    touched = {row.strategy_id: row for row in rows}
    current = {row.strategy_id: row for row in snap.rows if row.strategy_id in touched}
    return {
        "scope": snap.scope,
        "selected": [str(sid) for sid in snap.selected],
        "enabled": {str(sid): current[sid].enabled for sid in touched if sid in current},
        "chosen": sorted(str(sid) for sid in touched if sid in set(snap.selected)),
    }


def _status_text(snap: Snapshot, coins: tuple[str, ...]) -> str:
    shown = coins or tuple(sorted(snap.watched)) or tuple(sorted({r.coin for r in snap.rows}))
    if not shown:
        return "No strategies yet and no watched coins."
    lines = ["Strategies the bot trades per coin:"]
    for coin in shown:
        suffix = "" if coin in snap.watched else " (not watched)"
        lines.append(f"{coin}: {snap.coin_line(coin)}{suffix}")
    if snap.view.using_defaults:
        lines.append("Bot settings not saved yet: every enabled, approved strategy may trade.")
    scope = snap.view.worker_trading_scope
    if scope is None:
        lines.append("Server timeframes: not reported by the bot recently.")
    else:
        parts = []
        for family in scope.families:
            label = FAMILY_LABEL.get(family.family, family.family)
            if not family.trading:
                parts.append(f"{label} off")
            else:
                parts.append(f"{label} {', '.join(family.timeframes or ['any timeframe'])}")
        lines.append(
            "Server timeframes (set on the server, not from Telegram): " + " · ".join(parts)
        )
    return "\n".join(lines)


# -- signed Undo button ---------------------------------------------------------------


def _signing_key(bot_token: str) -> bytes:
    return hashlib.sha256(f"alphatrade-strategy-undo|{bot_token}".encode()).digest()


def undo_callback_data(audit_id: uuid.UUID, *, organization_id: uuid.UUID, bot_token: str) -> str:
    mac = hmac.new(
        _signing_key(bot_token), f"{organization_id}:{audit_id}".encode(), hashlib.sha256
    ).hexdigest()[:16]
    return f"{CALLBACK_PREFIX}u:{audit_id.hex}:{mac}"


def parse_undo_callback(
    data: str | None, *, organization_id: uuid.UUID, bot_token: str
) -> uuid.UUID | None:
    """The audit id of a correctly signed Undo press for this organization, else None."""

    if not data or not data.startswith(CALLBACK_PREFIX):
        return None
    parts = data[len(CALLBACK_PREFIX) :].split(":")
    if len(parts) != 3 or parts[0] != "u":
        return None
    try:
        audit_id = uuid.UUID(hex=parts[1])
    except ValueError:
        return None
    expected = undo_callback_data(audit_id, organization_id=organization_id, bot_token=bot_token)
    return audit_id if hmac.compare_digest(expected, data) else None


# -- Telegram hook -----------------------------------------------------------------------


class StrategyControlInbound:
    """The controller's hook: claim exact strategy commands and Undo presses."""

    def __init__(
        self,
        settings: Settings,
        control: StrategyControl,
        replier: Any,
        *,
        organization_id: uuid.UUID,
        chat_id: str = "",
    ) -> None:
        self._token = settings.telegram_bot_token.strip()
        self._control = control
        self._replier = replier
        self._org = organization_id
        self._pending: dict[str, StrategyIntent] = {}
        self._chat_id = chat_id
        self._listed = frozenset(coin.upper() for coin in settings.telegram_trade_coins)

    def claims_message(
        self, text: str, *, chat_id: object = None, sender_id: object = None
    ) -> bool:
        """Claim an exact command. The bound sender is checked first, before any DB work:
        the update must come from the bound private chat (its chat id is the owner's
        Telegram user id) and from that user."""

        if self._chat_id and (str(chat_id) != self._chat_id or str(sender_id) != self._chat_id):
            return False
        if not might_claim(text):
            return False
        intent = parse(text, self._control.known_coins() | self._listed)
        if intent is None:
            return False
        self._pending = {text: intent}
        return True

    @staticmethod
    def is_callback(data: str | None) -> bool:
        return bool(data) and str(data).startswith(CALLBACK_PREFIX)

    def handle_message(self, *, update_id: int, text: str) -> None:
        intent = self._pending.pop(text, None) or parse(
            text, self._control.known_coins() | self._listed
        )
        if intent is None:
            return
        self.run_intent(intent, message=text, update_id=update_id)

    def run_intent(self, intent: StrategyIntent, *, message: str, update_id: int) -> str | None:
        """Run a typed intent (an exact command, or the conversation's ``strategy_control``
        and ``strategy_status``) and send the reply with its Undo button. Returns the reply
        text; None for a replayed update."""

        reply = self._control.run(intent, message=message, update_id=update_id)
        if reply is None:
            logger.info("telegram_strategy_control_replayed", update_id=update_id)
            return None
        keyboard = None
        if reply.audit_id is not None:
            data = undo_callback_data(
                reply.audit_id, organization_id=self._org, bot_token=self._token
            )
            keyboard = {"inline_keyboard": [[{"text": "Undo", "callback_data": data}]]}
        self._replier.send(text=reply.text, keyboard=keyboard)
        return reply.text

    def known_coins(self) -> frozenset[str]:
        return self._control.known_coins() | self._listed

    def handle_callback(self, *, message_id: str | None, callback_query_id: str, data: str) -> None:
        audit_id = parse_undo_callback(data, organization_id=self._org, bot_token=self._token)
        if audit_id is None:
            self._replier.answer_callback(callback_query_id=callback_query_id, text="Not found.")
            return
        text = self._control.undo(audit_id)
        done = text.startswith("↩️")
        self._replier.answer_callback(
            callback_query_id=callback_query_id, text="Undone." if done else text[:180]
        )
        if done:
            self._replier.send(text=text)


def build_strategy_control_inbound(
    settings: Settings,
    session_factory: sessionmaker[Session],
    *,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    chat_id: str,
) -> StrategyControlInbound | None:
    if not settings.telegram_strategy_control_enabled:
        return None
    if not settings.telegram_bot_token.strip():
        logger.warning("telegram_strategy_control_no_bot_token")
        return None
    from app.telegram_trade_instructions.inbound import BotApiReplier

    control = StrategyControl(session_factory, organization_id=organization_id, user_id=user_id)
    return StrategyControlInbound(
        settings,
        control,
        BotApiReplier(settings, chat_id=chat_id),
        organization_id=organization_id,
        chat_id=chat_id,
    )


def sample_exchange() -> list[tuple[str, str, str | None]]:
    """(speaker, text, button) lines for the Bot page card's simulation."""

    return [
        ("owner", "turn off Nested on HYPE", None),
        (
            "bot",
            "✅ Strategies changed\nHYPE: D-line on · Nested on → D-line on · Nested off\n"
            + OPEN_TRADES_LINE,
            "Undo",
        ),
        ("owner", "which strategies run on ETH?", None),
        (
            "bot",
            "Strategies the bot trades per coin:\nETH: D-line on · Nested off · SFP on\n"
            "Server timeframes (set on the server, not from Telegram): "
            "D-line 30m, 1h · Nested 30m, 1h · SFP any timeframe",
            None,
        ),
    ]
