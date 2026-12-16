"""Candidate schema and statistics."""

from __future__ import annotations

import glob
import os

import numpy as np
import pytest
import schema
import stats

HYP = "a plain words hypothesis for tests"


def cand(**kw):
    return schema.normalize({"id": "t", "hypothesis": HYP, **kw})


def test_empty_candidate_is_the_baseline_by_default():
    c = cand()
    assert c["tp"] == {"mode": "baseline"} and c["stop"] == {"mode": "baseline"}
    assert c["legs"] is None and c["filters"] == {} and c["skip"] == {} and c["enforce_live_checks"] is True


@pytest.mark.parametrize("bad", [
    {"bogus": 1}, {"tp": {"mode": "magic"}}, {"tp": {"mode": "fixed_r"}},
    {"tp": {"mode": "fixed_r", "r": [2, 1]}}, {"tp": {"mode": "swing", "min_r": 3, "max_r": 1}},
    {"tp": {"mode": "swing", "tf": "1d"}}, {"legs": [0.7, 0.5]}, {"legs": [0.5], "tp": {"mode": "fixed_r", "r": [1, 2]}},
    {"stop": {"mode": "be_at_r"}}, {"stop": {"mode": "none", "x": 1}}, {"stop": {"mode": "nope"}},
    {"filters": {"vol_pct": {"min": 80, "max": 20}}}, {"filters": {"hours_utc": {"allow": [1], "deny": [2]}}},
    {"filters": {"hours_utc": {"allow": [24]}}}, {"filters": {"nope": 1}}, {"skip": {"families": ["x"]}},
    {"enforce_live_checks": "yes"}, {"schema": 2},
])
def test_invalid_candidates_are_rejected(bad):
    with pytest.raises(schema.CandidateError):
        cand(**bad)


def test_id_and_hypothesis_rules():
    for raw in ({"id": "", "hypothesis": HYP}, {"id": "a b", "hypothesis": HYP}, {"id": "ok", "hypothesis": "short"}):
        with pytest.raises(schema.CandidateError):
            schema.normalize(raw)


def test_hash_covers_behaviour_not_names():
    a = cand(tp={"mode": "fixed_r", "r": [1, 2]})
    b = schema.normalize({"id": "other", "hypothesis": "different words, same rule here",
                          "tp": {"mode": "fixed_r", "r": [1.0, 2.0]}})
    c = cand(tp={"mode": "fixed_r", "r": [1, 2.5]})
    assert schema.candidate_hash(a) == schema.candidate_hash(b) != schema.candidate_hash(c)


def test_every_shipped_candidate_is_valid_and_unique():
    paths = sorted(glob.glob(os.path.join(os.path.dirname(__file__), "..", "candidates", "*.json")))
    hashes = [schema.candidate_hash(schema.load_candidate(p)) for p in paths]
    assert len(hashes) == len(set(hashes))


def test_max_drawdown():
    assert stats.max_drawdown([1, -2, 1, -1, 3], [1, 2, 3, 4, 5]) == pytest.approx(2.0)
    assert stats.max_drawdown([2, 1], [1, 2]) == 0.0
    assert stats.max_drawdown([-1, 2, -3], [3, 1, 2]) == pytest.approx(4.0)  # ordered by exit time
    assert stats.max_drawdown([], []) == 0.0


def test_mean_ci_matches_the_formula():
    v = np.array([1.0, 2.0, 3.0, 4.0])
    m, lo, hi = stats.mean_ci(v)
    half = 1.96 * v.std(ddof=1) / 2
    assert (m, lo, hi) == pytest.approx((2.5, 2.5 - half, 2.5 + half))


def test_compare_losers_fixed_and_winners_broken():
    base = [-1.0, -1.0, 2.0, 2.0, -1.0]
    new = [-0.2, -1.0, 1.0, 3.0, 0.0]  # idx4 skipped below
    taken = [True, True, True, True, False]
    out = stats.compare(base, new, [True] * 5, taken, [1, 2, 3, 4, 5], [1, 2, 3, 4, 5],
                        {"period": ["a", "a", "b", "b", "b"]})
    assert out["losers_fixed"] == {"count": 2, "delta_r": pytest.approx(0.8 + 1.0)}
    assert out["winners_broken"] == {"count": 1, "delta_r": pytest.approx(-1.0)}
    assert out["winners_improved"]["count"] == 1
    assert out["trade_count_change"] == -1
    assert out["diff_net_r"] == pytest.approx(sum(new) - sum(base))
    assert out["by_period"]["a"]["slots"] == 2 and out["by_period"]["b"]["trade_count_change"] == -1
    assert out["baseline"]["win_rate"] == pytest.approx(0.4)
