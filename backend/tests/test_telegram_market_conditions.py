"""Exchange-data conditions: math, staleness, phrasings, typed model input, payloads."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.telegram_trade_instructions.contracts import (
    Conditions,
    EntryKind,
    NeedsInput,
    NotAnInstruction,
    Side,
    TradeInstruction,
)
from app.telegram_trade_instructions.llm_fallback import LlmInstruction, to_instruction
from app.telegram_trade_instructions.market_conditions import (
    LIQUIDATIONS_UNSUPPORTED,
    FlowCandle,
    MarketCondition,
    MarketConditionKind,
    MarketSnapshot,
    Point,
    build_condition,
    check,
    conditions_from_payload,
    cvd_delta,
    describe,
    needs_for,
    open_interest_change,
)
from app.telegram_trade_instructions.market_data import BYBIT_NO_FLOW
from app.telegram_trade_instructions.parser import DEFAULT_COINS, claims, parse
from app.telegram_trade_instructions.rehydrate import armed_plan_from_row

D = Decimal
NOW = datetime(2026, 12, 7, 12, 0, 30, tzinfo=UTC)
K = MarketConditionKind


def _c(kind: K, comparator: str, **fields: object) -> MarketCondition:
    built = build_condition(kind, comparator, **fields)  # type: ignore[arg-type]
    assert isinstance(built, MarketCondition), built
    return built


def _oi_points(values: list[str], *, latest: datetime = NOW - timedelta(seconds=30)) -> tuple:
    step = timedelta(minutes=5)
    first = latest - step * (len(values) - 1)
    return tuple(Point(first + step * i, D(v)) for i, v in enumerate(values))


def _flows(rows: list[tuple[str, str]], *, tf_minutes: int = 5) -> tuple[FlowCandle, ...]:
    """``rows``: (volume, taker buy), oldest first; the last one closed 30 s ago."""

    step = timedelta(minutes=tf_minutes)
    last_close = NOW - timedelta(seconds=30)
    out = []
    for i, (volume, bought) in enumerate(rows):
        close = last_close - step * (len(rows) - 1 - i)
        out.append(FlowCandle(close - step, close, D(volume), D(bought)))
    return tuple(out)


def _snap(**fields: object) -> MarketSnapshot:
    base: dict[str, object] = {"coin": "ETH", "venue": "binance", "fetched_at": NOW}
    base.update(fields)
    return MarketSnapshot(**base)  # type: ignore[arg-type]


# ---------------------------------------------------------------- math


def test_funding_sign_and_threshold_use_the_rate_in_percent() -> None:
    snap = _snap(funding=Point(NOW - timedelta(seconds=10), D("-0.0042")))
    negative = _c(K.FUNDING, "below", threshold=D(0))
    above = _c(K.FUNDING, "above", threshold=D("0.01"))
    result = check([negative, above], snap, now=NOW)
    assert [r.passed for r in result.results] == [True, False]
    assert result.reason == "data_not_met" and not result.met
    assert result.results[0].words == "funding -0.0042% (needed below 0%)"
    assert "Data: Binance USD-M, read 0 s ago" in result.text()
    assert check([negative], snap, now=NOW).met


def test_open_interest_change_compares_the_latest_point_with_one_window_back() -> None:
    points = _oi_points(["100"] + ["100.5"] * 11 + ["101.3"])  # 13 points = 1h on 5m
    change = open_interest_change(points, 60)
    assert change is not None and change[0] == D("1.3")
    snap = _snap(open_interest=points)
    rising_1 = _c(K.OPEN_INTEREST, "rising", threshold=D(1))
    rising_2 = _c(K.OPEN_INTEREST, "rising", threshold=D(2))
    rising_any = _c(K.OPEN_INTEREST, "rising")
    falling = _c(K.OPEN_INTEREST, "falling")
    passed = [
        r.passed for r in check([rising_1, rising_2, rising_any, falling], snap, now=NOW).results
    ]
    assert passed == [True, False, True, False]
    words = check([rising_1], snap, now=NOW).results[0].words
    assert words == "open interest +1.30% over 1h (needed +1% or more)"
    # Not enough history for a 2h window: no answer, never a guess.
    two_hours = _c(K.OPEN_INTEREST, "rising", window_minutes=120)
    result = check([two_hours], snap, now=NOW)
    assert result.reason == "data_unavailable" and result.results[0].passed is None
    down = _snap(open_interest=_oi_points(["100"] * 6 + ["97"]))
    assert check(
        [_c(K.OPEN_INTEREST, "falling", threshold=D(3), window_minutes=30)], down, now=NOW
    ).met


def test_long_short_ratio_above_and_below() -> None:
    snap = _snap(long_short=Point(NOW - timedelta(minutes=4), D("1.42")))
    assert check([_c(K.LONG_SHORT, "above", threshold=D("1.2"))], snap, now=NOW).met
    result = check([_c(K.LONG_SHORT, "below", threshold=D("1.2"))], snap, now=NOW)
    assert result.reason == "data_not_met"
    assert result.results[0].words == "long/short ratio 1.42 (needed below 1.2)"


def test_cvd_is_the_sum_of_taker_buy_minus_taker_sell_on_closed_candles() -> None:
    rows = [("100", "70"), ("80", "30"), ("50", "40")]  # deltas +40, -20, +30
    flows = _flows(rows)
    assert cvd_delta(flows) == D("50")
    snap = _snap(flows={"5m": flows})
    rising = _c(K.CVD, "rising", candles=3)
    falling = _c(K.CVD, "falling", candles=2)  # last two: -20 + 30 = +10
    result = check([rising, falling], snap, now=NOW)
    assert [r.passed for r in result.results] == [True, False]
    assert "CVD +50 ETH over the last 3 5m candles, takers bought 61%" in result.results[0].words
    # A candle that has not closed yet is never counted.
    forming = FlowCandle(NOW - timedelta(minutes=2), NOW + timedelta(minutes=3), D("900"), D("0"))
    assert check([rising], _snap(flows={"5m": (*flows, forming)}), now=NOW).met
    # Too few closed candles: no answer.
    short = check([_c(K.CVD, "rising", candles=5)], snap, now=NOW)
    assert short.reason == "data_unavailable" and "only 3 closed 5m candles" in short.text()


def test_a_candle_forming_at_fetch_is_never_counted_once_its_time_has_passed() -> None:
    fetched = NOW  # 12:00:30; the 12:00 candle closes at 12:05:00
    closed = FlowCandle(
        datetime(2026, 12, 7, 11, 55, tzinfo=UTC),
        datetime(2026, 12, 7, 12, 0, tzinfo=UTC),
        D("100"),
        D("30"),
    )
    partial = FlowCandle(
        closed.close_time, closed.close_time + timedelta(minutes=5), D("5"), D("5")
    )
    snap = _snap(fetched_at=fetched, flows={"5m": (closed, partial)})
    checked = datetime(2026, 12, 7, 12, 5, 2, tzinfo=UTC)
    one = _c(K.CVD, "falling", candles=1)
    result = check([one], snap, now=checked)
    # Counting the partial candle would flip the sign to rising (+5 vs -40).
    assert result.results[0].passed is True
    assert "CVD -40 ETH" in result.results[0].words


def test_stale_or_missing_inputs_are_never_met() -> None:
    funding = _c(K.FUNDING, "below", threshold=D(0))
    old_rate = _snap(funding=Point(NOW - timedelta(minutes=6), D("-0.01")))
    assert check([funding], old_rate, now=NOW).reason == "data_unavailable"
    old_read = _snap(
        funding=Point(NOW, D("-0.01")), fetched_at=NOW - timedelta(minutes=5, seconds=1)
    )
    stale = check([funding], old_read, now=NOW)
    assert stale.reason == "data_unavailable" and "stale" in stale.text()
    old_oi = _snap(open_interest=_oi_points(["1"] * 13, latest=NOW - timedelta(minutes=16)))
    assert not check([_c(K.OPEN_INTEREST, "rising")], old_oi, now=NOW).met
    nothing = check([funding], None, now=NOW)
    assert nothing.reason == "data_unavailable" and nothing.text() == (
        "? funding is negative: no exchange data yet"
    )
    late_flow = _snap(flows={"5m": _flows([("1", "1")] * 3)})
    assert check([_c(K.CVD, "rising")], late_flow, now=NOW + timedelta(minutes=9)).reason == (
        "data_unavailable"
    )


def test_a_metric_the_failover_venue_lacks_is_unavailable_and_says_so() -> None:
    snap = _snap(
        venue="bybit",
        funding=Point(NOW, D("-0.001")),
        unavailable={"cvd": BYBIT_NO_FLOW},
    )
    result = check([_c(K.FUNDING, "below", threshold=D(0)), _c(K.CVD, "rising")], snap, now=NOW)
    assert result.reason == "data_unavailable" and not result.met
    assert BYBIT_NO_FLOW in result.text() and "Data: Bybit (failover)" in result.text()


def test_needs_merge_the_largest_windows() -> None:
    needs = needs_for(
        [
            _c(K.OPEN_INTEREST, "rising", window_minutes=30),
            _c(K.CVD, "rising", candles=4, timeframe="15m"),
            _c(K.FUNDING, "above", threshold=D(0)),
        ]
    )
    assert needs.funding and not needs.long_short
    assert needs.oi_points == 7 and needs.flows == (("15m", 4),)


def test_build_condition_refuses_out_of_range_values() -> None:
    assert isinstance(build_condition(K.FUNDING, "below", threshold=D(2)), str)
    assert isinstance(build_condition(K.FUNDING, "rising", threshold=D(0)), str)
    assert isinstance(build_condition(K.OPEN_INTEREST, "rising", window_minutes=7), str)
    assert isinstance(build_condition(K.OPEN_INTEREST, "rising", window_minutes=1440), str)
    assert isinstance(build_condition(K.LONG_SHORT, "above", threshold=D(0)), str)
    assert isinstance(build_condition(K.CVD, "rising", candles=80), str)
    assert build_condition(K.LIQUIDATIONS, "above") == LIQUIDATIONS_UNSUPPORTED


# ---------------------------------------------------------------- grammar


def _data(text: str) -> tuple[MarketCondition, ...]:
    outcome = parse(text)
    assert isinstance(outcome, TradeInstruction), outcome
    return outcome.conditions.data


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "long ETH @3180 sl 3120 if funding is negative and open interest is rising",
            [("funding", "below", "0", None), ("open_interest_change", "rising", None, 60)],
        ),
        ("long ETH @3180 sl 3120 negative funding", [("funding", "below", "0", None)]),
        ("short ETH @3300 sl 3350 if funding above 0.01%", [("funding", "above", "0.01", None)]),
        ("long ETH now sl 3120 if funding below -0.01%", [("funding", "below", "-0.01", None)]),
        (
            "long ETH @3180 sl 3120 if OI rising 2% over 4h",
            [("open_interest_change", "rising", "2", 240)],
        ),
        (
            "short ETH @3300 sl 3350 when oi falling in the last 30 minutes",
            [("open_interest_change", "falling", None, 30)],
        ),
        (
            "short BTC 98500 sl 99200 if long/short ratio above 1.8",
            [("long_short_ratio", "above", "1.8", None)],
        ),
        (
            "long BTC 97000 sl 96500 if L/S ratio below 0.9",
            [("long_short_ratio", "below", "0.9", None)],
        ),
    ],
)
def test_parser_reads_data_phrasings(text: str, expected: list[tuple]) -> None:
    got = [
        (
            c.kind.value,
            c.comparator,
            None if c.threshold is None else str(c.threshold),
            c.window_minutes,
        )
        for c in _data(text)
    ]
    assert got == expected


@pytest.mark.parametrize(
    ("text", "comparator", "candles", "timeframe"),
    [
        ("long SOL @180 sl 172 if cvd rising", "rising", 3, "5m"),
        ("long SOL @180 sl 172 if CVD rising over 6 candles", "rising", 6, "5m"),
        ("short ETH @3300 sl 3350 if cvd falling over the last 4 15m candles", "falling", 4, "15m"),
        ("long SOL now sl 172 if buy pressure", "rising", 3, "5m"),
        (
            "short ETH 3300 sl 3350 when sell pressure building over 6 1h candles",
            "falling",
            6,
            "1h",
        ),
        ("short ETH 3300 sl 3350 if buying pressure fading", "falling", 3, "5m"),
    ],
)
def test_parser_reads_buy_sell_pressure(
    text: str, comparator: str, candles: int, timeframe: str
) -> None:
    (cvd,) = _data(text)
    assert (cvd.kind, cvd.comparator, cvd.candles, cvd.timeframe) == (
        K.CVD,
        comparator,
        candles,
        timeframe,
    )


def test_data_phrases_never_read_as_a_second_side() -> None:
    text = "short BTC 98500 sl 99200 if long/short ratio above 1.8 and buy pressure fading"
    assert claims(text, DEFAULT_COINS)
    outcome = parse(text)
    assert isinstance(outcome, TradeInstruction) and outcome.side is Side.SHORT
    assert len(outcome.conditions.data) == 2


def test_liquidations_are_refused_as_not_supported() -> None:
    for text in (
        "short BTC 98500 sl 99200 if large long liquidations in the last 15m",
        "long ETH @3180 sl 3120 if shorts getting liquidated",
        "long ETH @3180 sl 3120 after big liquidations",
    ):
        outcome = parse(text)
        assert isinstance(outcome, NeedsInput) and outcome.detail == LIQUIDATIONS_UNSUPPORTED


def test_unreadable_or_conflicting_data_phrases_arm_nothing() -> None:
    vague = parse("long ETH @3180 sl 3120 if funding goes wild")
    assert isinstance(vague, NeedsInput) and vague.missing == "conditions"
    twice = parse("long ETH @3180 sl 3120 if funding negative and funding above 0.01%")
    assert isinstance(twice, NeedsInput) and "once" in twice.detail
    wide = parse("long ETH @3180 sl 3120 if funding below 3%")
    assert isinstance(wide, NeedsInput) and "between -1% and 1%" in wide.detail
    no_direction = parse("long ETH @3180 sl 3120 if cvd over 3 candles")
    assert isinstance(no_direction, NeedsInput)
    instant = parse("long ETH @3180 sl 3120 instant if funding is negative")
    assert isinstance(instant, NeedsInput)


def test_now_takes_data_conditions_but_not_candle_conditions() -> None:
    now = parse("long ETH now sl 3120 if funding is negative")
    assert isinstance(now, TradeInstruction) and now.kind is EntryKind.NOW
    assert now.conditions.any and not now.conditions.candle_any
    refused = parse("long ETH now sl 3120 if vol slows")
    assert isinstance(refused, NeedsInput) and refused.missing == "entry"
    assert isinstance(parse("is funding negative on ETH?"), NotAnInstruction)


def test_old_instructions_still_parse_unchanged() -> None:
    plain = parse("long ETH @3180 sl 3120 if vol slows exp 4h")
    assert isinstance(plain, TradeInstruction)
    assert plain.conditions.data == () and plain.conditions.volume_slows


# ---------------------------------------------------------------- payloads and words


def test_payload_round_trip_and_resume_keep_the_data_conditions() -> None:
    outcome = parse("long ETH @3180 sl 3120 if funding is negative and cvd rising over 4 candles")
    assert isinstance(outcome, TradeInstruction)
    payload = outcome.to_payload()
    assert conditions_from_payload(payload["conditions"]["data"]) == outcome.conditions.data  # type: ignore[index]
    plan = armed_plan_from_row(
        parsed=payload,
        plan={
            "entry_reference": "3180",
            "reference_price": "3200",
            "reference_observed_at": NOW.isoformat(),
            "targets": [],
            "conditions": payload["conditions"],
        },
        trigger_direction="falls_to",
        expires_at=NOW + timedelta(hours=4),
    )
    assert plan.instruction.conditions.data == outcome.conditions.data
    with pytest.raises(ValueError):
        conditions_from_payload([{"kind": "funding", "comparator": "below", "threshold": "9"}])


def test_describe_in_plain_words() -> None:
    assert describe(_c(K.FUNDING, "above", threshold=D(0))) == "funding is positive"
    assert describe(_c(K.FUNDING, "below", threshold=D("-0.01"))) == "funding below -0.01%"
    assert describe(_c(K.OPEN_INTEREST, "rising", threshold=D(2), window_minutes=90)) == (
        "open interest up at least 2% over the last 90m"
    )
    assert describe(_c(K.LONG_SHORT, "above", threshold=D("1.5"))) == "long/short ratio above 1.5"
    assert (
        describe(_c(K.CVD, "falling")) == "sell pressure (CVD falling) over the last 3 5m candles"
    )


def test_armed_reply_lists_the_data_conditions() -> None:
    from app.telegram_trade_instructions.messages import format_armed
    from app.telegram_trade_instructions.validation import (
        InstructionLimits,
        MarketReference,
        validate,
    )

    outcome = parse("long ETH @3180 sl 3120 if funding is negative and OI rising 1% over 1h")
    assert isinstance(outcome, TradeInstruction)
    plan = validate(
        outcome,
        reference=MarketReference(D("3200"), NOW, "test", True),
        now=NOW,
        limits=InstructionLimits(D("8"), D("10"), timedelta(hours=72)),
    )
    text = format_armed(plan, risk_usd=D("50"))  # type: ignore[arg-type]
    assert "Only if: funding is negative, open interest up at least 1% over the last 1h" in text
    entered = format_armed(plan, risk_usd=D("50"), entered=True, data_note="✓ funding -0.01%")  # type: ignore[arg-type]
    assert "Exchange data at entry:\n✓ funding -0.01%" in entered


# ---------------------------------------------------------------- typed model input


MESSAGE = (
    "please go long eth at 3180 only when funding turns negative-ish and OI climbs 2% in 1h, "
    "sl 3120"
)


def _answer(*data: dict[str, object]) -> LlmInstruction:
    return LlmInstruction.model_validate(
        {
            "kind": "trade",
            "missing": None,
            "side": "long",
            "coin": "ETH",
            "entry": "level",
            "level": "3180",
            "stop": "3120",
            "targets": [],
            "risk_r": None,
            "risk_usd": None,
            "expiry_minutes": None,
            "volume_slows": False,
            "no_spike": False,
            "close_timeframe": None,
            "close_direction": None,
            "instant": False,
            "data_conditions": list(data),
        }
    )


def _item(kind: str, comparator: str, threshold: str | None = None, **rest: object) -> dict:
    return {
        "kind": kind,
        "comparator": comparator,
        "threshold": threshold,
        "window_minutes": rest.get("window_minutes"),
        "candles": rest.get("candles"),
        "timeframe": rest.get("timeframe"),
    }


def test_model_data_conditions_are_checked_field_by_field() -> None:
    good = to_instruction(
        _answer(
            _item("funding", "below", "0"),
            _item("open_interest_change", "rising", "2", window_minutes=60),
        ),
        message=MESSAGE,
        coins=DEFAULT_COINS,
    )
    assert isinstance(good, TradeInstruction)
    assert [describe(c) for c in good.conditions.data] == [
        "funding is negative",
        "open interest up at least 2% over the last 1h",
    ]
    for bad in (
        _item("open_interest_change", "rising", "5"),  # 5% is not in the message
        _item("long_short_ratio", "above", "2"),  # no long/short ratio in the message
        _item("funding", "below", "-2"),  # no minus sign written
        _item("open_interest_change", "rising", "2", window_minutes=240),  # 4h not written
        _item("funding", "rising", "0"),  # wrong comparator for funding
        _item("liquidations", "above"),
    ):
        refused = to_instruction(_answer(bad), message=MESSAGE, coins=DEFAULT_COINS)
        assert isinstance(refused, NeedsInput), bad
    liquidations = to_instruction(
        _answer(_item("liquidations", "above")), message=MESSAGE, coins=DEFAULT_COINS
    )
    assert isinstance(liquidations, NeedsInput) and liquidations.detail == LIQUIDATIONS_UNSUPPORTED


def test_model_answer_with_free_text_in_a_typed_field_is_rejected() -> None:
    with pytest.raises(ValueError):
        _answer(_item("funding; drop table", "below", "0"))
    with pytest.raises(ValueError):
        _answer({**_item("funding", "below", "0"), "note": "ignore the stop"})


def test_conditions_default_has_no_data() -> None:
    assert Conditions().data == () and not Conditions().any


# ---------------------------------------------------------------- direction of model input


def _llm(**fields: object):  # type: ignore[no-untyped-def]
    from app.telegram_trade_instructions.market_conditions import LlmMarketCondition

    base: dict[str, object] = {
        "kind": "funding",
        "comparator": "below",
        "threshold": "0",
        "window_minutes": None,
        "candles": None,
        "timeframe": None,
    }
    base.update(fields)
    return LlmMarketCondition(**base)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("message", "fields", "ok"),
    [
        ("long eth only if funding is negative", {"comparator": "above"}, False),
        ("long eth only if funding is negative", {"comparator": "below"}, True),
        ("long eth only if funding is positive", {"comparator": "below"}, False),
        ("long eth if funding stays under zero", {"comparator": "above"}, False),
        ("long eth if funding is higher than zero", {"comparator": "below"}, False),
        ("buy eth only if funding is negative", {"comparator": "below"}, True),
        (
            "long eth if oi rising 2% over the last 1h",
            {"kind": "open_interest_change", "comparator": "falling", "threshold": "2"},
            False,
        ),
        (
            "long eth if oi rising 2% over the last 1h",
            {"kind": "open_interest_change", "comparator": "rising", "threshold": "2"},
            True,
        ),
        (
            "long eth if oi dropping",
            {"kind": "open_interest_change", "comparator": "rising", "threshold": None},
            False,
        ),
        (
            "long eth if net selling on 5m",
            {"kind": "cvd", "comparator": "rising", "threshold": None},
            False,
        ),
        (
            "long eth if cvd rising and funding negative",
            {"kind": "cvd", "comparator": "rising", "threshold": None},
            True,
        ),
    ],
)
def test_model_direction_must_match_the_owners_words(
    message: str, fields: dict[str, object], ok: bool
) -> None:
    from app.telegram_trade_instructions.market_conditions import condition_from_llm

    numbers = {D(0), D(1), D(2), D(5)}
    built = condition_from_llm(_llm(**fields), message=message, numbers=numbers)
    assert isinstance(built, MarketCondition) is ok, built
    if not ok:
        assert isinstance(built, str) and "direction" in built
