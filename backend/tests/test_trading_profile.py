"""Trading profile: SFP calls, hand trades, reviews and lessons in plain words (28 Nov 2026)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.orm import sessionmaker

from app.db import models
from app.db.sfp_spotter import SfpSpotterDecisionRow
from app.interactive_agent.service import _with_trading_profile
from app.schemas import common
from app.services import trading_profile as tp
from app.services.demo_monthly_lessons import profile_change_lines

D = Decimal
T0 = datetime(2026, 11, 20, 10, tzinfo=UTC)


def _call(decision: str, r: str | None, *, reasons: tuple[str, ...] = (), **kw: str) -> tp.SfpCall:
    return tp.SfpCall(
        decision=decision,
        reasons=reasons,
        has_note=False,
        result_r=D(r) if r is not None else None,
        real=bool(kw.get("real")),
        coin=kw.get("coin", "BTC"),
        direction=kw.get("direction", "long"),
        level_kind=kw.get("level", "swing_low"),
    )


def _calls() -> list[tp.SfpCall]:
    taken = [  # avg +0.50R; four are real demo trade results
        _call("take", "1.5" if i % 2 else "-0.5", real="y" if i < 4 else "") for i in range(12)
    ]
    trend = [
        _call("skip", "-0.6", reasons=("against_trend",), direction="short") for _ in range(11)
    ]
    volume = [_call("skip", "1.0", reasons=("no_volume",), coin="ETH") for _ in range(3)]
    return [*taken, *trend, *volume, _call("none", None)]


def test_sfp_figures_carry_their_sample_and_hide_small_ones() -> None:
    sfp = tp.sfp_profile(_calls())
    assert (sfp.alerted, sfp.taken, sfp.skipped, sfp.unanswered) == (27, 12, 14, 1)
    assert sfp.real_outcomes == 4
    assert sfp.taken_outcome.model_dump() == {
        "count": 12,
        "enough": True,
        "average_r": 0.5,
        "win_rate": 0.5,
    }
    assert sfp.skipped_outcome.average_r == round((11 * -0.6 + 3 * 1.0) / 14, 2)
    trend, volume = sfp.skip_reasons
    assert (trend.reason, trend.skipped, trend.outcome.average_r) == ("against_trend", 11, -0.6)
    assert (volume.reason, volume.outcome.count, volume.outcome.average_r) == ("no_volume", 3, None)
    assert [(b.label, b.taken, b.skipped) for b in sfp.directions] == [
        ("long", 12, 3),
        ("short", 0, 11),
    ]
    assert sfp.levels[0].label == "swing low"


def test_lines_challenge_with_evidence_and_say_too_few() -> None:
    lines = tp.sfp_lines(tp.sfp_profile(_calls()))
    text = "\n".join(lines)
    assert lines[0] == (
        "SFP setups: 27 alerted; you rated 12 Take, 14 Skip, 1 not rated. "
        "Outcomes: 4 of 26 from real demo trades, the rest simulated."
    )
    assert "Rated Take: +0.50R average, 50% above 0R (n=12)." in text
    assert "Rated Take minus rated Skip: +0.76R per setup, so your rating adds value." in text
    assert (
        "Older data, Skip reason 'Against trend' (11×): -0.60R average, 0% above 0R (n=11), "  # noqa: RUF001
        "so that filter helps (those setups would have lost)." in text
    )
    assert "Skip reason 'No volume' (3×): 3 with an outcome, too few to judge (need 10)." in text  # noqa: RUF001
    assert "Rated Take by direction: long 12 of 15, short 0 of 11." in text
    assert tp.sfp_lines(tp.sfp_profile([])) == ["SFP spotter: no setups recorded yet."]
    few = tp.sfp_lines(tp.sfp_profile([_call("take", "1"), _call("skip", "-1")]))
    assert "Rated Take by coin: BTC 1 of 2 (too few calls to judge a preference)." in few


def _trade(**values: object) -> models.JournalTrade:
    base: dict[str, object] = {
        "source": common.JournalTradeSource.MANUAL,
        "direction": common.TradeDirection.LONG,
        "result": common.TradeResult.WIN,
        "entry_price": D("100"),
        "exit_price": D("110"),
        "planned_stop_price": D("95"),
        "tags": [],
    }
    return models.JournalTrade(**(base | values))


def test_hand_trades_r_win_rate_reviews_and_optional_sfp_details() -> None:
    sfp = _trade(tags=["SFP"], result=common.TradeResult.LOSS, exit_price=D("95"))
    sfp.sfp_details = {"level_type": "daily_low"}  # type: ignore[attr-defined]
    trades = [
        tp.closed_trade(t)
        for t in (
            _trade(),
            sfp,
            _trade(strategy_label="Swing Failure 1h", planned_stop_price=None),
            _trade(source=common.JournalTradeSource.PAPER_EXECUTION, tags=["review:stop_hunted"]),
        )
    ]
    assert [t.r for t in trades] == [D("2.00"), D("-1.00"), None, D("2.00")]
    assert [t.sfp_level for t in trades] == [None, "daily_low", None, None]
    hand = tp.hand_profile(trades)
    assert (hand.closed, hand.decided, hand.win_rate, hand.sfp_trades) == (3, 3, None, 2)
    assert (hand.outcome.count, hand.outcome.average_r) == (2, None)
    assert [(c.label, c.count) for c in hand.sfp_levels] == [("daily low", 1)]
    profile = tp.build_profile([], trades, ["Wait for the close."], now=T0)
    assert profile.bot_reviewed == 1 and profile.bot_review_codes[0].label == "stop hunted"
    assert (
        "Hand trades: 3 closed; win rate too few to judge (3 with a result, need 10); "
        "R: 2 with an outcome, too few to judge (need 10)" in profile.lines[1]
    )
    assert "Hand SFP trades: 2; levels: daily low 1." in profile.lines
    assert "Bot demo trade reviews (1 reviewed): stop hunted 1." in profile.lines


def test_win_rate_shows_from_the_minimum_sample() -> None:
    trades = [tp.closed_trade(_trade()) for _ in range(7)] + [
        tp.closed_trade(_trade(result=common.TradeResult.LOSS, exit_price=D("95")))
        for _ in range(3)
    ]
    hand = tp.hand_profile(trades)
    assert (hand.win_rate, hand.outcome.average_r, hand.outcome.win_rate) == (0.7, 1.1, 0.7)
    assert tp.hand_lines(hand)[0].startswith("Hand trades: 10 closed; win rate 70% (n=10)")


def test_context_is_bounded_and_quotes_lessons_as_the_users_words() -> None:
    profile = tp.build_profile(_calls(), [], ["Keep the no-volume rule. " * 20], now=T0)
    text = tp.profile_context(profile)
    assert len(text) <= tp.CONTEXT_CHARS
    assert text.startswith("Trading profile (computed from the user's recorded decisions")
    assert "too few to judge" in text and "not real fills" in text
    assert "Accepted lesson (user's own words)" in text
    assert profile.lessons[0].endswith("…") and len(profile.lessons[0]) == 160
    short = tp.profile_context(profile, limit=400)
    assert len(short) <= 400 + 60
    assert short.endswith("(more profile lines in the Trading profile view)")


def test_unrelated_messages_do_not_read_the_profile() -> None:
    class _NoSession:
        def __getattr__(self, name: str) -> object:
            raise AssertionError("no read expected")

    factual = "facts"
    assert (
        _with_trading_profile(
            _NoSession(),  # type: ignore[arg-type]
            factual,
            "What is the capital of France?",
            organization_id=uuid4(),
            user_id=uuid4(),
        )
        == factual
    )


# ------------------------------------------------------------- Postgres (reads)


@pytest.fixture
def world() -> Iterator[SimpleNamespace]:
    url = os.getenv("PHASE1_POSTGRES_URL") or os.getenv("AT028_POSTGRES_URL")
    if not url:
        pytest.skip("Requires a disposable PHASE1_POSTGRES_URL or AT028_POSTGRES_URL")
    from tests.support.postgres_template import clone_database, drop_clone

    engine = clone_database(url)
    w = SimpleNamespace(factory=sessionmaker(bind=engine), org=uuid4(), user=uuid4())
    with w.factory() as session:
        session.add(models.Organization(id=w.org, name="Synthetic org"))
        session.add(models.User(id=w.user, email=f"{w.user.hex}@example.com", hashed_password="x"))
        session.commit()
    yield w
    drop_clone(engine)


def _decision(
    w: SimpleNamespace, at: datetime, decision: str, r: str, **kw: object
) -> SfpSpotterDecisionRow:
    return SfpSpotterDecisionRow(
        organization_id=w.org, setup_id=uuid4(), symbol="BTC-USDT", direction="long",
        timeframe="1h", level={"kind": "swing_low", "price": "100"}, entry_price=D("100"),
        stop_price=D("95"), target_price=D("110"), confirmed_at=at, alerted_at=at,
        decision=decision, result_r=D(r), **kw,
    )  # fmt: skip


def _journal(w: SimpleNamespace, at: datetime, **kw: object) -> models.JournalTrade:
    values: dict[str, object] = {
        "source": common.JournalTradeSource.MANUAL, "status": common.JournalTradeStatus.CLOSED,
        "direction": common.TradeDirection.LONG, "result": common.TradeResult.WIN,
        "entry_price": D("100"), "exit_price": D("110"), "planned_stop_price": D("95"),
        "tags": [], "exit_time": at,
    } | kw  # fmt: skip
    return models.JournalTrade(organization_id=w.org, user_id=w.user, symbol="BTCUSDT",
                               timeframe="1h", **values)  # fmt: skip


def test_load_profile_reads_the_tenant_window_and_accepted_lessons(world: SimpleNamespace) -> None:
    other, candidate = uuid4(), uuid4()
    with world.factory() as session:
        session.add(models.Organization(id=other, name="Other org"))
        session.add_all(
            [
                _decision(world, T0, "take", "2", note="clean sweep", candidate_id=candidate),
                _decision(world, T0, "skip", "-1", reasons=["no_volume"]),
                _decision(world, T0 - timedelta(days=40), "take", "1"),
                _journal(world, T0),
                _journal(world, T0, status=common.JournalTradeStatus.OPEN),
                _journal(
                    world,
                    T0,
                    source=common.JournalTradeSource.PAPER_EXECUTION,
                    tags=["review:level_broke"],
                    candidate_id=candidate,
                    exit_price=D("90"),
                ),
            ]
        )
        session.flush()
        session.add(_decision(SimpleNamespace(org=other), T0, "take", "5"))
        for status in ("accepted", "pending_review"):
            session.add(
                models.LessonCandidate(
                    organization_id=world.org,
                    user_id=world.user,
                    lesson_text=f"{status} lesson",
                    mistake_type="x",
                    status=status,
                )
            )
        session.commit()
        profile = tp.load_profile(session, organization_id=world.org, user_id=world.user, now=T0)
        assert (profile.sfp.alerted, profile.sfp.taken, profile.sfp.notes) == (3, 2, 1)
        # The forward-test demo trade (-2R) replaces the simulated +2R for that rating.
        assert profile.sfp.real_outcomes == 1
        assert profile.sfp.taken_outcome.count == 2
        assert profile.sfp.skip_reasons[0].label == "No volume"
        assert profile.sfp.coins[0].label == "BTC"
        assert (profile.hand.closed, profile.bot_reviewed) == (1, 1)
        assert profile.lessons == ["accepted lesson"]
        windowed = tp.load_profile(
            session, organization_id=world.org, user_id=world.user, now=T0,
            since=T0 - timedelta(days=1), until=T0 + timedelta(days=1),
        )  # fmt: skip
        assert windowed.sfp.alerted == 2
        lines = profile_change_lines(
            session, organization_id=world.org, user_id=world.user,
            start=T0 - timedelta(days=19), end=T0 + timedelta(days=10),
            previous_start=T0 - timedelta(days=50),
        )  # fmt: skip
    assert lines == [
        "\U0001f9ed Profile: SFP ratings 1 Take, 1 Skip (last month: 1 Take, 0 Skip)",
        "\U0001f9ed Rated Take: 1 with an outcome, too few to judge (need 10); "
        "rated Skip: 1 with an outcome, too few to judge (need 10)",
        "\U0001f9ed Hand trades: 1 closed, win rate too few (n=1) "
        "(last month: 0 closed, win rate too few (n=0))",
    ]


def test_chat_context_includes_the_profile_for_trading_questions(world: SimpleNamespace) -> None:
    with world.factory() as session:
        session.add(_decision(world, T0, "skip", "-1", reasons=["against_trend"]))
        session.commit()
        text = _with_trading_profile(
            session, "facts", "Should I take this SFP?", organization_id=world.org,
            user_id=world.user,
        )  # fmt: skip
    assert text.startswith("facts\n\nTrading profile (computed")
    assert "Rated Skip: 1 with an outcome, too few to judge (need 10)." in text
