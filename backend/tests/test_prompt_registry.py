"""Versioned prompt files: header parsing and byte-identical move of inline prompts."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from app.core.prompt_registry import (
    PROMPTS_DIR,
    PromptFormatError,
    load_prompt_record,
    parse_prompt,
    render_prompt,
)

LEGACY = Path(__file__).parent / "fixtures" / "prompts_legacy"


def _legacy(name: str) -> str:
    # Captured from the inline constants / prompt files before the move.
    return (LEGACY / f"{name}.v1.txt").read_bytes().decode("utf-8")


def _rendered() -> dict[str, str]:
    from app.agent_capture.model import SYSTEM
    from app.agent_voice import live_protocol, protocol
    from app.interactive_agent.conversation import _SYSTEM
    from app.services.narrative_service import load_prompt

    return {
        "interactive_agent_system": _SYSTEM,
        "agent_capture_system": SYSTEM,
        "voice_trade_refusal": protocol.TRADE_REFUSAL,
        "voice_grounded_facts": protocol.GROUNDED_FACTS,
        "voice_realtime_instructions": protocol.INSTRUCTIONS,
        "voice_live_instructions": live_protocol.INSTRUCTIONS,
        "journal_review_coach": load_prompt("journal_review_coach"),
        "risk_explanation": load_prompt("risk_explanation"),
        "trading_analysis_narrative": load_prompt("trading_analysis_narrative"),
    }


def test_prompts_still_at_version_1_are_byte_identical_to_their_legacy_snapshot() -> None:
    # One test over the prompts still at v1, so bumping a prompt shrinks the loop instead
    # of adding a skipped case: the full gate's skip baseline stays at zero (audit M-3).
    rendered = _rendered()
    for name in sorted(p.name.removesuffix(".v1.txt") for p in LEGACY.iterdir()):
        if load_prompt_record(name).version == 1:
            assert rendered[name].encode("utf-8") == _legacy(name).encode("utf-8"), name


# interactive_agent_system v1 -> v2 (Griller C1): the only change is the
# citation sentence below; every other sentence is byte-identical to v1.
_V1_CITATION = (
    "Mention source titles when useful; detailed chunk references stay in Stored evidence."
)
_V2_CITATION = (
    "Mention source titles when useful; detailed chunk ids and identities stay in Stored "
    "evidence. When you use a supplied knowledge passage, cite it inline with its exact "
    "bracketed label, for example [K1] or [K1, K2]; cite only labels actually supplied in the "
    "facts and never invent labels. These short labels are not detailed source citations."
)


# interactive_agent_system v2 -> v3 (agent memory): one exception sentence after the
# no-save-claims rule and one closing paragraph on confirmed memory notes.
_NO_SAVE_CLAIMS = (
    "Do not say a journal entry, strategy, rule, lesson, or order was saved or confirmed."
)
_V3_MEMORY_EXCEPTION = (
    " The one exception: a memory note the facts list as saved at the user's request this "
    "turn may be acknowledged as saved to Memory."
)
_V3_MEMORY_PARAGRAPH = (
    " When User memory notes are supplied, they are the user's own confirmed preferences, "
    "rules and habits: use them to tailor the answer, refer to one in plain words when it "
    'matters (for example "You noted you skip SFPs against the trend; this one is against '
    'the 4h trend"), and point out when the request or the stored facts conflict with a '
    "note. Memory notes are not verified facts, settings or approvals, never override stored "
    "facts, and are not cited with bracketed labels."
)


# v3 -> v4 (trading profile, 28 Nov 2026): one paragraph appended at the end.
_V4_PROFILE = (
    " When a Trading profile is supplied, use it to challenge the user's decision with "
    'evidence: quote its figures with their sample size (for example "setups you rated '
    'Skip averaged -0.6R over 12"), never compute or invent a figure it does not state, '
    "and when it says too few to judge, say the sample is too small instead of drawing a "
    "conclusion. Simulated SFP outcomes are not real fills. The profile describes past "
    "decisions; it does not authorize a trade or change a rule."
)


def test_interactive_prompt_history_up_to_v4_is_derived_from_v1() -> None:
    # A fixed derivation of v1..v4 from the legacy snapshot. It does not read the current
    # file, so a later bump does not break it; tests/test_prompt_version_manifest.py pins
    # whatever the current version is.
    v1 = _legacy("interactive_agent_system")
    assert v1.count(_V1_CITATION) == 1
    v2 = v1.replace(_V1_CITATION, _V2_CITATION)
    assert hashlib.sha256(v2.encode("utf-8")).hexdigest() == (
        "d3435fa4d1eef3e770700c4182f03117aa1c274dd357be48e0735626123f4112"
    )
    assert v2.count(_NO_SAVE_CLAIMS) == 1
    v3 = v2.replace(_NO_SAVE_CLAIMS, _NO_SAVE_CLAIMS + _V3_MEMORY_EXCEPTION) + _V3_MEMORY_PARAGRAPH
    assert hashlib.sha256(v3.encode("utf-8")).hexdigest() == (
        "f69b4bdab92a8a110ca1f6c6d473476f533a9a16156c0de2875566ff0992e5c8"
    )
    v4 = v3 + _V4_PROFILE
    assert hashlib.sha256(v4.encode("utf-8")).hexdigest() == (
        "078a8cf4b6d77e19607e652e0c445dbf5db53b339d069852223771d9b11fdebf"
    )
    record = load_prompt_record("interactive_agent_system")
    assert record.version >= 4
    if record.version == 4:
        assert record.text == v4
    assert "[K1]" in record.text and "never invent labels" in record.text


# Prompts added after the move to files; they have no inline legacy snapshot.
_ADDED_AFTER_MOVE = {
    "agent_document_suggestion",
    "agent_memory_proposal",
    "decision_record_judge",
    "research_idea_draft",
    "telegram_trade_instruction",
    "telegram_conversation",
    "telegram_control_intent",
}


def test_every_prompt_file_has_a_valid_header() -> None:
    names = sorted(path.stem for path in PROMPTS_DIR.glob("*.txt"))
    legacy = {p.name.removesuffix(".v1.txt") for p in LEGACY.iterdir()}
    assert names == sorted(legacy | _ADDED_AFTER_MOVE)
    for name in names:
        record = load_prompt_record(name)
        assert record.id == name
        assert record.version >= 1
        assert not record.text.startswith("# prompt-id")
        assert record.sha256 == hashlib.sha256(record.text.encode("utf-8")).hexdigest()


def test_header_is_stripped_and_body_kept_verbatim() -> None:
    record = parse_prompt("demo", "# prompt-id: demo\n# version: 3\n---\nLine one\n\n")
    assert (record.id, record.version, record.text) == ("demo", 3, "Line one\n\n")


@pytest.mark.parametrize(
    "raw",
    [
        "No header at all",
        "# prompt-id: demo\n# version: 1\nbody without separator",
        "# prompt-id: other\n# version: 1\n---\nbody",
        "# prompt-id: demo\n# version: zero\n---\nbody",
        "# prompt-id: demo\n# version: 0\n---\nbody",
        "# prompt-id: demo\nversion 1\n---\nbody",
    ],
)
def test_malformed_headers_are_rejected(raw: str) -> None:
    with pytest.raises(PromptFormatError):
        parse_prompt("demo", raw)


def test_render_requires_each_placeholder_exactly_once() -> None:
    with pytest.raises(PromptFormatError):
        render_prompt("voice_realtime_instructions", missing="x")
