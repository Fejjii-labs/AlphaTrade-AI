"""PREREG_stop_after_tp1_2026-12-04.md: the five pre-registered candidate files load as registered."""

from __future__ import annotations

import schema


def test_prereg_candidates_load_with_the_registered_rules():
    import os

    from conftest import LAB
    want = {
        "stop-minus-half-after-tp1": ({"mode": "minus_half_r_after_tp1"}, None),
        "stop-be-on-close-beyond-tp1": ({"mode": "be_on_close_beyond_tp1"}, None),
        "stop-be-after-tp2": ({"mode": "be_after_tp2"}, None),
        "tp1-30-minus-half": ({"mode": "minus_half_r_after_tp1"}, 0.15),
        "tp2-time-exit-12": ({"mode": "tp2_time_exit"}, None),
    }
    hashes = set()
    for cid, (stop, shift) in want.items():
        c = schema.load_candidate(os.path.join(LAB, "candidates", f"{cid}.json"))
        assert c["id"] == cid and c["stop"] == stop and c.get("tp1_shift") == shift
        assert c["tp"] == {"mode": "baseline"} and c["legs"] is None and c["filters"] == {}
        assert c["skip"] == {} and c["enforce_live_checks"] is True
        hashes.add(schema.candidate_hash(c))
    assert len(hashes) == 5
