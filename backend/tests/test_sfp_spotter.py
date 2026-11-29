"""SFP spotter: Take/Skip question, callbacks, notes and simulated outcomes (28 Nov 2026)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.db import models
from app.db.sfp_spotter import SfpSpotterDecisionRow
from app.db.strategy_brain import BrainSetupEventRow, BrainSetupRow
from app.providers.alert_delivery.base import AlertDeliveryResult
from app.providers.alert_delivery.telegram import TelegramAlertDeliveryProvider
from app.schemas import common
from app.services import sfp_spotter as spotter
from app.services.safety_alerts import reset_safety_alert_dedup, safety_alert_telegram_allowed
from app.services.sfp_spotter_outcome import (
    FILL_WINDOW_BARS,
    HOLD_BARS,
    review_spotter_outcomes,
    simulate_outcome,
)
from app.services.trade_review import Bar

D = Decimal
T0 = datetime(2026, 11, 28, 10, tzinfo=UTC)
H = timedelta(hours=1)
SAMPLE = (
    "🔎 SFP setup · BTC long · 1h\n"
    "Swept: swing low 61,200 (tested 2×, 6 days old)\n"  # noqa: RUF001
    "Plan: entry 61,250 · stop 60,780 · TP 62,600 (2.9R)\n"
    "Bot is taking it (0.25% risk).\n"
    "Would you have taken it?"
)
# A row written before the SFP forward test (no bot line).
LEGACY_SAMPLE = SAMPLE.replace("Bot is taking it (0.25% risk).\n", "")


def _row(**values: Any) -> SfpSpotterDecisionRow:
    base: dict[str, Any] = {
        "id": uuid4(),
        "organization_id": uuid4(),
        "setup_id": uuid4(),
        "symbol": "BTCUSDT",
        "direction": "long",
        "timeframe": "1h",
        "level": {
            "kind": "swing_low",
            "price": "61200",
            "touches": 2,
            "established_at": (T0 - timedelta(days=6)).isoformat(),
        },
        "entry_price": D("61250"),
        "stop_price": D("60780"),
        "target_price": D("62600"),
        "planned_r": spotter.planned_r("long", D("61250"), D("60780"), D("62600")),
        "confirmed_at": T0,
        "alerted_at": T0,
        "decision": "none",
        "reasons": [],
        "bot_action": "taking",
        "bot_risk_percent": D("0.25"),
    }
    base.update(values)
    return SfpSpotterDecisionRow(**base)


# ------------------------------------------------------------------------- text


def test_message_is_plain_and_matches_the_approved_shape() -> None:
    row = _row()
    assert spotter.format_with_choice(row) == SAMPLE
    keyboard = spotter.spotter_keyboard(row)["inline_keyboard"]
    assert [b["text"] for b in keyboard[0]] == ["Take", "Skip"]  # type: ignore[index]
    data = keyboard[0][0]["callback_data"]  # type: ignore[index]
    assert len(data.encode()) <= 64 and spotter.parse_callback(data) == (row.id, "t")


def test_level_details_are_left_out_when_the_data_lacks_them() -> None:
    row = _row(level={"kind": "equal_highs", "price": "0.123456789"}, direction="short")
    text = spotter.format_spotter_text(row)
    assert "Swept: equal highs 0.123457\n" in text + "\n"
    assert "tested" not in text and "old" not in text
    assert spotter.format_spotter_text(_row(level={})).count("Swept") == 0


def test_skip_is_a_one_tap_rating_without_reason_buttons() -> None:
    row = _row(decision="skip")
    text = spotter.format_with_choice(row)
    assert "Your call: ❌ Skip" in text
    assert "Reply to this message" not in text and "Why:" not in text
    assert "Your rating does not change the bot's trade." in text
    rows = spotter.spotter_keyboard(row)["inline_keyboard"]
    labels = [b["text"] for line in rows for b in line]  # type: ignore[attr-defined]
    assert labels == ["Take", "✓ Skip"]


def test_rows_from_before_the_forward_test_stay_readable() -> None:
    row = _row(bot_action=None, bot_risk_percent=None)
    assert spotter.format_with_choice(row) == LEGACY_SAMPLE.replace(
        "Would you have taken it?", "Would you have taken it?"
    )
    old = _row(
        bot_action=None, bot_risk_percent=None, decision="skip", reasons=["no_volume"], note="thin"
    )
    text = spotter.format_with_choice(old)
    assert "Why: No volume" in text and "Note: thin" in text
    assert "Paper research only. No order is placed." in text


@pytest.mark.parametrize(
    ("reason", "words"),
    [
        ("sfp_forward_test_stopped", "Bot is not taking it: the SFP forward test has stopped."),
        ("insufficient_daily_loss_allocation", "the daily loss limit is reached."),
        ("sfp_execution_plan_not_authorized", "Bot is not taking it: SFP trading is off."),
        ("demo_quote_stale", "Bot is not taking it: a risk or safety check refused it."),
    ],
)
def test_refused_setup_says_so_in_plain_words(reason: str, words: str) -> None:
    text = spotter.format_with_choice(
        _row(bot_action="not_taking", bot_reason=reason, bot_risk_percent=None)
    )
    assert words in text and "taking it (" not in text
    assert reason not in text  # never the code


def test_scan_outcome_maps_onto_setups() -> None:
    candidate = uuid4()
    setup = SimpleNamespace(candidate_id=candidate)
    other = SimpleNamespace(candidate_id=uuid4())

    def outcome(stage: str, reason: str = "", enabled: bool = True) -> Any:
        return spotter.bot_outcome_from_scan(
            stage=stage,
            reason=reason,
            candidate_ids=(candidate,),
            demo_sfp_enabled=enabled,
            risk_percent=D("0.25"),
        )

    assert outcome("filled")(setup) == spotter.BotOutcome("taking", risk_percent=D("0.25"))
    assert outcome("dispatched")(setup).action == "taking"
    refused = outcome("skipped", "sfp_forward_test_stopped")(setup)
    assert (refused.action, refused.reason) == ("not_taking", "sfp_forward_test_stopped")
    assert outcome("filled")(other) == spotter.BotOutcome("not_taking", "not_run")
    assert outcome("not_applicable")(setup).reason == "not_run"
    assert outcome("filled", enabled=False)(setup).reason == "internal_paper"


def test_bad_callback_data_is_refused() -> None:
    assert spotter.parse_callback("sfp1:nothex:t") is None
    assert spotter.parse_callback(f"sfp1:{uuid4().hex}:zz") is None
    # The retired skip-reason buttons on old messages are no longer valid.
    assert spotter.parse_callback(f"sfp1:{uuid4().hex}:rv") is None
    assert spotter.parse_callback("other") is None


def test_spotter_page_is_a_default_safety_code() -> None:
    settings = Settings(environment="local")
    assert safety_alert_telegram_allowed(settings, spotter.SFP_SPOTTER_CODE)


# --------------------------------------------------------------------- outcome


def _bars(path: list[tuple[str, str, str]]) -> list[Bar]:
    return [Bar(T0 + i * H, D(hi), D(lo), D(close)) for i, (hi, lo, close) in enumerate(path)]


def _sim(path: list[tuple[str, str, str]], *, direction: str = "long", now: datetime | None = None):  # type: ignore[no-untyped-def]
    long = direction == "long"
    return simulate_outcome(
        direction=direction,
        entry=D(100),
        stop=D(98) if long else D(102),
        target=D(104) if long else D(96),
        bars=_bars(path),
        start=T0,
        step=H,
        now=now or T0 + (len(path) + 1) * H,
    )


QUIET = ("101", "100.5", "101")


def test_no_fill_when_price_never_reaches_the_entry_within_the_window() -> None:
    out = _sim([QUIET] * FILL_WINDOW_BARS + [("100.2", "99", "99.5")])
    assert out is not None and (out.filled, out.code, out.result_r) == (False, "no_fill", None)
    assert _sim([QUIET], now=T0 + 2 * H) is None  # window not over yet


def test_target_stop_and_same_candle_rules() -> None:
    target = _sim([("100.5", "99.5", "100"), ("104.2", "99.8", "104")])
    assert target is not None and target.code == "target_hit"
    assert (target.result_r, target.mfe_r, target.mae_r, target.fill_bars) == (
        D("2.00"),
        D("2.00"),
        D("-0.25"),
        1,
    )
    stop = _sim([("100.5", "99.5", "100"), ("103", "97.5", "98")])
    assert stop is not None and (stop.code, stop.result_r, stop.mfe_r) == (
        "stop_hit",
        D("-1.00"),
        D("1.50"),
    )
    both = _sim([("100.5", "99.5", "100"), ("105", "97", "101")])
    assert both is not None and both.code == "stop_hit"  # same candle counts as a stop


def test_timed_out_uses_the_last_close_and_short_mirrors() -> None:
    path = [("100.5", "99.5", "100")] + [("101", "99", "100.5")] * HOLD_BARS
    out = _sim(path)
    assert out is not None and (out.code, out.result_r) == ("timed_out", D("0.25"))
    assert _sim(path[:-1]) is None  # still open
    short = _sim([("100.5", "99.5", "100"), ("100.5", "95.5", "96")], direction="short")
    assert short is not None and (short.code, short.result_r) == ("target_hit", D("2.00"))


# -------------------------------------------------------------------- Postgres


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    url = os.getenv("PHASE1_POSTGRES_URL") or os.getenv("AT028_POSTGRES_URL")
    if not url:
        pytest.skip("Requires a disposable PHASE1_POSTGRES_URL or AT028_POSTGRES_URL")
    from tests.support.postgres_template import clone_database, drop_clone

    engine = clone_database(url)
    w = SimpleNamespace(factory=sessionmaker(bind=engine), org=uuid4(), user=uuid4(), sent=[])
    with w.factory() as session:
        session.add(models.Organization(id=w.org, name="Synthetic org"))
        session.add(models.User(id=w.user, email=f"{w.user.hex}@example.com", hashed_password="x"))
        strategy = models.UserStrategy(
            organization_id=w.org,
            user_id=w.user,
            name="SFP 1h",
            setup_type=common.StrategyId.HTF_TREND_PULLBACK,
        )
        session.add(strategy)
        session.flush()
        version = models.UserStrategyVersion(strategy_id=strategy.id, version=1, card={})
        version.content_hash = "a" * 64
        session.add(version)
        session.commit()
        w.strategy, w.version = strategy.id, version.id

    def _deliver(_self: Any, payload: Any, **_kwargs: Any) -> AlertDeliveryResult:
        w.sent.append(payload)
        return AlertDeliveryResult(success=True, channel=common.AlertDeliveryChannel.TELEGRAM)

    monkeypatch.setattr(TelegramAlertDeliveryProvider, "deliver", _deliver)
    reset_safety_alert_dedup()
    yield w
    reset_safety_alert_dedup()
    drop_clone(engine)


def _confirmed(w: SimpleNamespace, *, at: datetime = T0, state: str = "CONFIRMED") -> Any:
    setup_id = uuid4()
    payload = {
        "family": "sfp",
        "state": state,
        "timeframe": "1h",
        "direction": "long",
        "required_evidence_max_age_bars": 1,
        "evidence_at": at.isoformat(),
        "evidence_close_at": at.isoformat(),
        "sweep": {
            "reference_level": {
                "kind": "swing_low",
                "price": "61200",
                "established_at": (at - timedelta(days=6)).isoformat(),
                "significance": {"touches": 2, "higher_timeframe_reference": False},
            }
        },
        "trade_plan": {"entry": "61250", "stop": "60780", "take_profit": "62600"},
    }
    with w.factory() as session:
        session.add(
            BrainSetupRow(
                id=setup_id,
                organization_id=w.org,
                strategy_id=w.strategy,
                strategy_version_id=w.version,
                symbol="BTCUSDT",
                state=state,
                observed_at=at,
                expires_at=at + 6 * H,
                payload=payload,
            )
        )
        session.flush()
        session.add(
            BrainSetupEventRow(
                id=uuid4(),
                organization_id=w.org,
                setup_id=setup_id,
                kind="system_observation",
                occurred_at=at,
                payload=payload,
            )
        )
        session.commit()
    return setup_id


def _settings() -> Settings:
    return Settings(environment="local", telegram_bot_token="123:abc", telegram_chat_id="42")


def _queue(w: SimpleNamespace, now: datetime) -> int:
    with w.factory() as session:
        written = spotter.queue_spotter_alerts(
            session,
            _settings(),
            organization_id=w.org,
            strategy_version_id=w.version,
            symbol="BTCUSDT",
            timeframe="1h",
            now=now,
            bot_outcome=lambda _setup: spotter.BotOutcome("taking", risk_percent=D("0.25")),
        )
        session.commit()
    return written


def _wait_sent(w: SimpleNamespace, count: int) -> None:
    import time

    for _ in range(100):
        if len(w.sent) >= count:
            return
        time.sleep(0.05)
    raise AssertionError("not sent")


def test_one_alert_per_confirmed_setup_with_buttons(world: SimpleNamespace) -> None:
    _confirmed(world)
    _confirmed(world, state="FORMING")
    _confirmed(world, at=T0 - 5 * H)  # stale: a restart must not page it
    assert _queue(world, T0 + timedelta(minutes=1)) == 1
    _wait_sent(world, 1)
    payload = world.sent[0]
    assert payload.message == SAMPLE
    assert payload.reply_markup["inline_keyboard"][0][1]["text"] == "Skip"
    assert _queue(world, T0 + timedelta(minutes=2)) == 0  # idempotent across scans
    with world.factory() as session:
        row = session.scalars(select(SfpSpotterDecisionRow)).one()
        assert (row.decision, row.telegram_queued, row.planned_r) == ("none", True, D("2.8700"))


def _press(w: SimpleNamespace, row_id: Any, code: str, org: Any = None) -> spotter.SpotterReply:
    with w.factory() as session:
        reply = spotter.apply_callback(
            session,
            organization_id=org or w.org,
            chat_id="42",
            message_id="900",
            data=f"sfp1:{row_id.hex}:{code}",
            now=T0 + H,
        )
        session.commit()
    return reply


def test_callbacks_are_idempotent_and_scoped_to_the_owner(world: SimpleNamespace) -> None:
    _confirmed(world)
    _queue(world, T0 + timedelta(minutes=1))
    with world.factory() as session:
        row_id = session.scalars(select(SfpSpotterDecisionRow.id)).one()
    assert _press(world, row_id, "t", org=uuid4()).toast == "This setup is no longer available."
    assert "✅ Take" in (_press(world, row_id, "t").text or "")
    for _ in range(2):  # a replayed press changes nothing
        reply = _press(world, row_id, "s")
    assert reply.toast == "Recorded: Skip"
    assert "Bot is taking it (0.25% risk)." in (reply.text or "")
    assert reply.keyboard == {
        "inline_keyboard": [
            [
                {"text": "Take", "callback_data": f"sfp1:{row_id.hex}:t"},
                {"text": "✓ Skip", "callback_data": f"sfp1:{row_id.hex}:s"},
            ]
        ]
    }
    assert _press(world, row_id, "rv").toast == "This button is no longer valid."
    with world.factory() as session:
        row = session.get(SfpSpotterDecisionRow, row_id)
        assert row is not None
        assert (row.decision, row.reasons, row.telegram_message_id) == ("skip", [], "900")
        assert (row.bot_action, row.bot_risk_percent) == ("taking", D("0.2500"))
        assert row.decided_at is not None


def test_outcome_review_fills_taken_and_skipped_rows(world: SimpleNamespace) -> None:
    _confirmed(world)
    _queue(world, T0 + timedelta(minutes=1))
    calls: list[tuple[str, str]] = []

    def fetch(symbol: str, bar: str, limit: int) -> list[list[str]]:
        calls.append((symbol, bar))
        rows = [("61300", "61240", "61280"), ("62700", "61200", "62650")]
        return [
            [str(int((T0 + i * H).timestamp() * 1000)), "0", hi, lo, close]
            for i, (hi, lo, close) in enumerate(rows)
        ]

    with world.factory() as session:
        assert review_spotter_outcomes(session, fetch_rows=fetch, now=T0 + 3 * H) == 1
        session.commit()
        row = session.scalars(select(SfpSpotterDecisionRow)).one()
        assert (row.filled, row.outcome_code, row.fill_bars) == (True, "target_hit", 1)
        assert row.result_r == D("2.8700") and row.reviewed_at is not None
        assert review_spotter_outcomes(session, fetch_rows=fetch, now=T0 + 4 * H) == 0
    assert calls == [("BTC-USDT", "1H")]


def test_switching_sfp_setup_messages_off_records_the_setup_but_sends_nothing(
    world: SimpleNamespace,
) -> None:
    from app.schemas.notifications import NotificationPreferencesUpdate, TelegramMessageSwitches
    from app.services.audit_service import AuditService
    from app.services.notifications.preferences_service import NotificationPreferencesService

    with world.factory() as session:
        NotificationPreferencesService(session, AuditService(session)).update(
            NotificationPreferencesUpdate(
                message_switches=TelegramMessageSwitches(sfp_setup=False)
            ),
            organization_id=world.org,
            user_id=world.user,
        )
        session.commit()
    _confirmed(world)
    assert _queue(world, T0 + timedelta(minutes=1)) == 1
    import time

    time.sleep(0.3)
    assert world.sent == []
    with world.factory() as session:
        row = session.scalars(select(SfpSpotterDecisionRow)).one()
        assert row.telegram_queued is False
