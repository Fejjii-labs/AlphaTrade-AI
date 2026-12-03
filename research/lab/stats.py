"""Metrics for a candidate versus the baseline on one trade set (numpy only)."""

from __future__ import annotations

import math

import numpy as np


def mean_ci(values) -> tuple[float, float, float]:
    """Mean and the 95% interval (mean +/- 1.96 standard errors). (0, 0, 0) when empty."""
    v = np.asarray(values, dtype=float)
    if len(v) == 0:
        return 0.0, 0.0, 0.0
    m = float(v.mean())
    if len(v) < 2:
        return m, m, m
    half = 1.96 * float(v.std(ddof=1)) / math.sqrt(len(v))
    return m, m - half, m + half


def max_drawdown(r_values, exit_ms) -> float:
    """Largest peak-to-trough fall of cumulative R, trades ordered by exit time (>= 0)."""
    if len(r_values) == 0:
        return 0.0
    order = np.argsort(np.asarray(exit_ms), kind="stable")
    curve = np.cumsum(np.asarray(r_values, dtype=float)[order])
    peak = np.maximum.accumulate(np.concatenate(([0.0], curve)))[1:]
    return float((peak - curve).max())


def side_stats(r, taken, exit_ms) -> dict:
    """One side (baseline or candidate). R per trade averages over ALL slots (skipped = 0 R)."""
    r, taken, exit_ms = np.asarray(r, float), np.asarray(taken, bool), np.asarray(exit_ms)
    t = r[taken]
    return {
        "slots": int(len(r)), "trades": int(taken.sum()), "net_r": float(r.sum()),
        "r_per_slot": float(r.mean()) if len(r) else 0.0,
        "r_per_trade": float(t.mean()) if len(t) else 0.0,
        "win_rate": float((t > 0).mean()) if len(t) else 0.0,
        "max_drawdown_r": max_drawdown(t, exit_ms[taken]),
    }


def compare(base_r, cand_r, base_taken, cand_taken, base_exit, cand_exit, groups: dict) -> dict:
    """Candidate versus baseline over the same slots. ``groups`` = {name: list of labels}."""
    base_r, cand_r = np.asarray(base_r, float), np.asarray(cand_r, float)
    diff = cand_r - base_r
    m, lo, hi = mean_ci(diff)
    loser, winner = base_r < 0, base_r > 0
    fixed = loser & (cand_r > base_r)
    broken = winner & (cand_r < base_r)

    def block(mask):
        return {"count": int(mask.sum()), "delta_r": float(diff[mask].sum())}

    out = {
        "baseline": side_stats(base_r, base_taken, base_exit),
        "candidate": side_stats(cand_r, cand_taken, cand_exit),
        "diff_per_trade": m, "diff_ci_low": lo, "diff_ci_high": hi, "diff_net_r": float(diff.sum()),
        "trade_count_change": int(np.sum(cand_taken) - np.sum(base_taken)),
        "losers": int(loser.sum()), "winners": int(winner.sum()),
        "losers_fixed": block(fixed),
        "losers_flipped_to_nonloss": block(loser & (cand_r >= 0)),
        "losers_worse": block(loser & (cand_r < base_r)),
        "winners_broken": block(broken),
        "winners_improved": block(winner & (cand_r > base_r)),
        "skipped_losers": block(loser & ~np.asarray(cand_taken, bool)),
        "skipped_winners": block(winner & ~np.asarray(cand_taken, bool)),
    }
    for name, labels in groups.items():
        labels = np.asarray(labels)
        rows = {}
        for lab in sorted(set(labels.tolist())):
            mask = labels == lab
            gm, glo, ghi = mean_ci(diff[mask])
            rows[lab] = {
                "slots": int(mask.sum()), "base_r_per_slot": float(base_r[mask].mean()),
                "cand_r_per_slot": float(cand_r[mask].mean()),
                "diff_per_trade": gm, "diff_ci_low": glo, "diff_ci_high": ghi,
                "diff_net_r": float(diff[mask].sum()),
                "base_net_r": float(base_r[mask].sum()), "cand_net_r": float(cand_r[mask].sum()),
                "trade_count_change": int(np.sum(np.asarray(cand_taken)[mask])
                                          - np.sum(np.asarray(base_taken)[mask])),
            }
        out[f"by_{name}"] = rows
    return out
