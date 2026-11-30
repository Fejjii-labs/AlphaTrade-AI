"""Nested on the BloFin demo: only the configured timeframes and stages trade.

From the Nov 2026 one-year history study: N1 lost on every timeframe and 15m lost
overall; 30m/1h from stage N2 were positive.
"""

from types import SimpleNamespace

import pytest

from app.core.config import Settings
from app.market_contracts.errors import FormingCandleError
from app.schemas.common import Timeframe, TradeDirection
from app.schemas.nested_continuation import NestedContinuationSpec
from app.services.governed_blofin_demo import GovernedBloFinDemoLoop


def _loop(**settings: object) -> GovernedBloFinDemoLoop:
    return GovernedBloFinDemoLoop(None, Settings(_env_file=None, **settings), SimpleNamespace())


def _policy(timeframe: Timeframe) -> SimpleNamespace:
    return SimpleNamespace(
        authored_spec=NestedContinuationSpec(
            symbol="BTCUSDT", trigger_timeframe=timeframe, direction=TradeDirection.LONG
        )
    )


def _confirmed(monkeypatch: pytest.MonkeyPatch, stage: str, state: str = "CONFIRMED") -> object:
    event = SimpleNamespace(stage=stage, state=SimpleNamespace(value=state))
    monkeypatch.setattr("app.strategy_brain.detector.detect_nested", lambda *_a, **_k: (event,))
    return SimpleNamespace(bundle=SimpleNamespace(bars_15m=()), evaluated_at=None)


def test_defaults_are_30m_1h_from_stage_n2() -> None:
    settings = Settings(_env_file=None)
    assert settings.governed_demo_nested_timeframes == ["30m", "1h"]
    assert settings.governed_demo_nested_min_stage == "N2"
    parsed = Settings(_env_file=None, governed_demo_nested_timeframes="1H, 30m")
    assert parsed.governed_demo_nested_timeframes == ["1h", "30m"]


def test_15m_nested_is_refused_before_any_detection() -> None:
    loop = _loop()
    assert loop._nested_refusal(_policy(Timeframe.M15)) == "nested_timeframe_disabled_on_demo"
    assert loop._nested_refusal(_policy(Timeframe.M30)) is None
    assert loop._nested_refusal(_policy(Timeframe.H1)) is None


@pytest.mark.parametrize(
    "stage,refused",
    [("N1", True), ("N2", False), ("N3", False), ("N4_PLUS", False)],
)
def test_stage_below_the_minimum_is_refused(monkeypatch, stage, refused) -> None:
    assembled = _confirmed(monkeypatch, stage)
    result = _loop()._nested_refusal(_policy(Timeframe.H1), assembled)
    assert result == ("nested_stage_below_minimum_on_demo" if refused else None)


def test_settings_can_reopen_15m_and_n1(monkeypatch) -> None:
    loop = _loop(governed_demo_nested_timeframes=["15m"], governed_demo_nested_min_stage="N1")
    assert loop._nested_refusal(_policy(Timeframe.M15), _confirmed(monkeypatch, "N1")) is None


def test_other_families_and_unconfirmed_setups_are_left_to_the_plan_path(monkeypatch) -> None:
    loop = _loop()
    assert loop._nested_refusal(SimpleNamespace(authored_spec=None)) is None
    assembled = _confirmed(monkeypatch, "N1", state="FORMING")
    assert loop._nested_refusal(_policy(Timeframe.H1), assembled) is None


# --- 4h-trend filter (GOVERNED_DEMO_NESTED_HTF_TREND_TIMEFRAMES) -------------------------


class _Source:
    """Market source stub: one 4h read, returning the given closes (oldest first)."""

    def __init__(self, closes: list[float] | None, error: Exception | None = None) -> None:
        self.closes = closes
        self.error = error
        self.calls: list[dict[str, object]] = []

    def fetch_closed_ohlcv(self, **kwargs: object) -> SimpleNamespace:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        assert self.closes is not None
        return SimpleNamespace(bars=[SimpleNamespace(close=c) for c in self.closes])


def _trend_loop(source: object | None, timeframes: object = "30m,1h") -> GovernedBloFinDemoLoop:
    return GovernedBloFinDemoLoop(
        None,
        Settings(_env_file=None, governed_demo_nested_htf_trend_timeframes=timeframes),
        SimpleNamespace(),
        market_source=source,
    )


def _assembled(monkeypatch: pytest.MonkeyPatch) -> object:
    assembled = _confirmed(monkeypatch, "N2")
    assembled.identity = SimpleNamespace(  # type: ignore[attr-defined]
        timeframe=Timeframe.M15,
        instrument="BTCUSDT-instrument",
        model_copy=lambda update: SimpleNamespace(**update),
    )
    return assembled


_UP = [100.0 + i for i in range(80)]  # last close well above its EMA-50
_DOWN = [200.0 - i for i in range(80)]  # last close well below its EMA-50


def test_trend_filter_is_off_by_default(monkeypatch) -> None:
    assert Settings(_env_file=None).governed_demo_nested_htf_trend_timeframes == []
    source = _Source(_DOWN)
    loop = GovernedBloFinDemoLoop(
        None, Settings(_env_file=None), SimpleNamespace(), market_source=source
    )
    result = loop._nested_refusal(
        _policy(Timeframe.H1), _assembled(monkeypatch), TradeDirection.LONG
    )
    assert result is None and source.calls == []  # no read at all


def test_setting_parses_a_comma_list() -> None:
    parsed = Settings(_env_file=None, governed_demo_nested_htf_trend_timeframes="1H, 30m")
    assert parsed.governed_demo_nested_htf_trend_timeframes == ["1h", "30m"]


@pytest.mark.parametrize(
    "closes,direction,refused",
    [
        (_UP, TradeDirection.LONG, False),  # with the trend
        (_DOWN, TradeDirection.SHORT, False),
        (_DOWN, TradeDirection.LONG, True),  # against the trend
        (_UP, TradeDirection.SHORT, True),
        (_UP[:50], TradeDirection.LONG, True),  # fewer than 51 candles: unknown, skip
        (_UP[:50], TradeDirection.SHORT, True),
    ],
)
def test_trade_only_with_the_4h_trend(monkeypatch, closes, direction, refused) -> None:
    source = _Source(closes)
    result = _trend_loop(source)._nested_refusal(
        _policy(Timeframe.H1), _assembled(monkeypatch), direction
    )
    assert result == ("nested_against_4h_trend" if refused else None)
    assert len(source.calls) == 1 and source.calls[0]["timeframe"] == Timeframe.H4
    assert source.calls[0]["identity"].timeframe == Timeframe.H4  # type: ignore[attr-defined]
    assert source.calls[0]["min_final_bars"] == 150


@pytest.mark.parametrize("source", [None, _Source(None, FormingCandleError("short history"))])
def test_unknown_trend_skips(monkeypatch, source) -> None:
    result = _trend_loop(source)._nested_refusal(
        _policy(Timeframe.H1), _assembled(monkeypatch), TradeDirection.LONG
    )
    assert result == "nested_against_4h_trend"


def test_other_timeframes_and_families_are_unaffected(monkeypatch) -> None:
    source = _Source(_DOWN)
    loop = _trend_loop(source, timeframes="1h")
    # 30m is not listed: a long against the trend still passes, with no 4h read.
    assert (
        loop._nested_refusal(_policy(Timeframe.M30), _assembled(monkeypatch), TradeDirection.LONG)
        is None
    )
    # Not Nested: left alone.
    assert loop._nested_refusal(SimpleNamespace(authored_spec=None)) is None
    assert source.calls == []


def test_trend_is_checked_after_timeframe_and_stage_gates(monkeypatch) -> None:
    source = _Source(_DOWN)
    loop = _trend_loop(source, timeframes="15m,1h")
    assert (
        loop._nested_refusal(_policy(Timeframe.M15), _assembled(monkeypatch), TradeDirection.LONG)
        == "nested_timeframe_disabled_on_demo"
    )
    assembled = _confirmed(monkeypatch, "N1")
    assert (
        loop._nested_refusal(_policy(Timeframe.H1), assembled, TradeDirection.LONG)
        == "nested_stage_below_minimum_on_demo"
    )
    assert source.calls == []


def test_htf_trend_matches_the_backtest_definition() -> None:
    import numpy as np

    from app.services.nested_htf_trend import htf_trend

    # bt3y_common.ema(): seeded with the first value, k = 2 / (period + 1).
    rng = np.random.default_rng(7)
    closes = list(100 + np.cumsum(rng.normal(0, 1, 200)))
    ema = np.empty(len(closes))
    acc = closes[0]
    for i, v in enumerate(closes):
        acc = acc + (2.0 / 51) * (v - acc)
        ema[i] = acc
    for end in (51, 80, 140, 200):
        k = end - 1
        expected = 1 if closes[k] > ema[k] else -1
        assert htf_trend(closes[:end]) == expected
    assert htf_trend(closes[:50]) == 0 and htf_trend([]) == 0
