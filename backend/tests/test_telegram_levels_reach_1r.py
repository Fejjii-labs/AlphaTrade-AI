"""Telegram take-profits at chart levels skip levels too close for the 1:1 rule
(owner decision 7 Dec 2026, option b); the rule itself is unchanged."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.telegram_trade_instructions.levels import StructureLevels, weighted_reward_r

ENTRY = Decimal("100")
STOP = Decimal("99")  # 1R = 1
TP1_R = Decimal("0.75")


def _ladder(monkeypatch: pytest.MonkeyPatch, levels: list[Decimal]):  # type: ignore[no-untyped-def]
    import app.services.automated_paper_loop as loop

    monkeypatch.setattr(loop, "htf_swing_levels", lambda bars, *, is_long: levels)
    return StructureLevels(fetch=lambda *_: []).ladder(
        instrument="BTC-USDT", is_long=True, entry=ENTRY, stop=STOP, tp1_r=TP1_R
    )


def _r(ladder) -> Decimal:  # type: ignore[no-untyped-def]
    return weighted_reward_r(list(ladder.targets), entry=ENTRY, stop=STOP)


def test_levels_that_already_reach_1r_are_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    ladder = _ladder(monkeypatch, [Decimal("101.5"), Decimal("102.5")])
    assert ladder is not None and ladder.source == "structure"
    assert [p for p, _f in ladder.targets] == [
        Decimal("100.75"),
        Decimal("101.5"),
        Decimal("102.5"),
    ]
    assert _r(ladder) >= 1


def test_too_close_levels_are_skipped_until_1r(monkeypatch: pytest.MonkeyPatch) -> None:
    # 100.9 and 101.1 are too close for a 1-point stop: TP2/TP3 move to 101.6 and 102.4.
    ladder = _ladder(
        monkeypatch, [Decimal("100.9"), Decimal("101.1"), Decimal("101.6"), Decimal("102.4")]
    )
    assert ladder is not None and ladder.source == "structure"
    prices = [p for p, _f in ladder.targets]
    assert prices[1:] == [Decimal("101.6"), Decimal("102.4")]
    assert _r(ladder) >= 1


def test_no_level_far_enough_falls_back_to_the_standard_ladder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ladder = _ladder(monkeypatch, [Decimal("100.8"), Decimal("100.9")])
    assert ladder is not None and ladder.source == "standard"
    assert _r(ladder) >= 1


def test_weighted_reward_counts_the_runner_as_nothing() -> None:
    targets = [(Decimal("101"), Decimal("0.5")), (Decimal("102"), Decimal("0.35"))]
    assert weighted_reward_r(targets, entry=ENTRY, stop=STOP) == Decimal("1.2")
