"""export_web: owner-idea links (idea_links.json) and outcomes (idea_outcomes.json)."""

from __future__ import annotations

import json
import os
import shutil

import export_web
import pytest

LAB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
IDEA = "0b7e8f7c-1d2a-4c3b-9e8f-7a6b5c4d3e2f"
OTHER = "1c8f9a8d-2e3b-4d4c-8f9a-8b7c6d5e4f3a"


@pytest.fixture
def lab(tmp_path):
    """A copy of the lab inputs export_web reads (leaderboard, config, candidates)."""
    for name in ("leaderboard.csv", "config.json", "trade_sets.json"):
        shutil.copy(os.path.join(LAB, name), tmp_path / name)
    shutil.copytree(os.path.join(LAB, "candidates"), tmp_path / "candidates")
    return tmp_path


def _write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


def test_without_side_files_every_run_has_no_idea_and_there_are_no_outcomes(lab):
    data = export_web.build(str(lab))
    assert data["runs"] and all(run["ideaIds"] == [] for run in data["runs"])
    assert data["ideaOutcomes"] == []


def test_linked_candidates_carry_their_idea_id_and_outcomes_keep_file_order(lab):
    cid = export_web.runs(str(lab))[0]["key"].split(":")[1]
    _write(lab / "idea_links.json", {cid: IDEA})
    outcomes = [
        {"ideaId": OTHER, "date": "2026-12-04", "outcome": "not_expressible", "note": "needs a new filter"},
        {"ideaId": IDEA, "date": "2026-12-05", "outcome": "not_expressible"},
    ]
    _write(lab / "idea_outcomes.json", outcomes)
    data = export_web.build(str(lab))
    linked = [run for run in data["runs"] if run["ideaIds"]]
    assert linked and all(run["ideaIds"] == [IDEA] for run in linked)
    assert all(run["key"].split(":")[1] == cid for run in linked)
    assert [o["ideaId"] for o in data["ideaOutcomes"]] == [OTHER, IDEA]
    assert data["ideaOutcomes"][1]["note"] == ""
    # Deterministic: the same inputs give the same bytes.
    assert export_web.render(data) == export_web.render(export_web.build(str(lab)))


def test_a_duplicate_idea_shares_the_existing_candidate_result(lab):
    """An owner idea whose candidate hash is already on the leaderboard is linked, not re-run."""
    cid = export_web.runs(str(lab))[0]["key"].split(":")[1]
    _write(lab / "idea_links.json", {cid: [OTHER, IDEA]})
    linked = [run for run in export_web.build(str(lab))["runs"] if run["ideaIds"]]
    assert linked and all(run["ideaIds"] == sorted([OTHER, IDEA]) for run in linked)


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("idea_links.json", {"runner-time-stop": []}),
        ("idea_links.json", {"runner-time-stop": [IDEA, IDEA]}),
        ("idea_links.json", ["not", "an", "object"]),
        ("idea_links.json", {"runner-time-stop": "not-a-uuid"}),
        ("idea_links.json", {"runner-time-stop": IDEA.upper()}),
        ("idea_outcomes.json", {"ideaId": IDEA}),
        ("idea_outcomes.json", [{"ideaId": IDEA, "date": "2026-12-04", "outcome": "passed"}]),
        ("idea_outcomes.json", [{"ideaId": IDEA, "date": "4 Dec", "outcome": "not_expressible"}]),
        ("idea_outcomes.json", [{"ideaId": IDEA, "date": "2026-12-04", "outcome": "not_expressible", "x": 1}]),
    ],
)
def test_bad_side_files_are_refused(lab, name, content):
    _write(lab / name, content)
    with pytest.raises(ValueError):
        export_web.build(str(lab))


def test_linking_an_idea_does_not_change_candidate_files_or_hashes(lab):
    """The link lives in a side file: schema.py rejects unknown candidate keys."""
    import schema

    path = lab / "candidates" / "stop-be-at-1r.json"
    before = schema.candidate_hash(schema.load_candidate(str(path)))
    raw = json.loads(path.read_text(encoding="utf-8"))
    with pytest.raises(schema.CandidateError):
        schema.normalize({**raw, "idea_id": IDEA})
    _write(lab / "idea_links.json", {"stop-be-at-1r": IDEA})
    export_web.build(str(lab))
    assert schema.candidate_hash(schema.load_candidate(str(path))) == before


def test_committed_side_files_are_valid():
    assert isinstance(export_web.idea_links(LAB), dict)
    assert isinstance(export_web.idea_outcomes(LAB), list)
