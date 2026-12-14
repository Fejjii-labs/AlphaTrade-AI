"""Every system prompt: a body change needs a ``# version`` bump (audit M-2).

``tests/fixtures/prompt_manifest.json`` records, per prompt, the version and two
hashes: the body of the prompt file, and the exact text the model receives after
fragments are composed into it (voice prompts embed ``voice_grounded_facts`` and
``voice_trade_refusal``). Editing a prompt or a fragment without bumping the version
of the prompt that is sent fails here, for every prompt and not just one.

To change a prompt on purpose: bump ``# version`` in the file, then replace that
prompt's entry in the manifest with the values this test prints.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.prompt_registry import PROMPTS_DIR, load_prompt_record, prompt_sha256

MANIFEST = Path(__file__).parent / "fixtures" / "prompt_manifest.json"


def _sent_texts() -> dict[str, str]:
    """The system text each prompt id puts on the wire, as the code composes it."""
    from app.agent_capture.model import SYSTEM
    from app.agent_voice import live_protocol, protocol
    from app.decision_judge.judge import JUDGE_PROMPT_NAME as JUDGE_PROMPT
    from app.decision_judge.judge import judge_prompt
    from app.interactive_agent.conversation import _SYSTEM
    from app.interactive_agent.document_suggestion import SUGGESTION_PROMPT
    from app.interactive_agent.memory import PROPOSAL_PROMPT
    from app.services.narrative_service import load_prompt
    from app.services.research_idea_draft import DRAFT_PROMPT
    from app.telegram_conversation.brain import PROMPT_NAME as CONVERSATION_PROMPT
    from app.telegram_conversation.brain import render_prompt as render_conversation_prompt
    from app.telegram_conversation.intents import default_registry
    from app.telegram_conversation.registry import ConversationFeatures
    from app.telegram_trade_instructions.control import PROMPT_NAME as CONTROL_PROMPT
    from app.telegram_trade_instructions.llm_fallback import PROMPT_NAME as TELEGRAM_PROMPT

    return {
        "interactive_agent_system": _SYSTEM,
        "agent_capture_system": SYSTEM,
        "agent_memory_proposal": PROPOSAL_PROMPT.text,
        "agent_document_suggestion": SUGGESTION_PROMPT.text,
        "research_idea_draft": DRAFT_PROMPT.text,
        "voice_trade_refusal": protocol.TRADE_REFUSAL,
        "voice_grounded_facts": protocol.GROUNDED_FACTS,
        "voice_realtime_instructions": protocol.INSTRUCTIONS,
        "voice_live_instructions": live_protocol.INSTRUCTIONS,
        "journal_review_coach": load_prompt("journal_review_coach"),
        "risk_explanation": load_prompt("risk_explanation"),
        "trading_analysis_narrative": load_prompt("trading_analysis_narrative"),
        # Sent verbatim as the system message (llm_fallback.router_completer).
        TELEGRAM_PROMPT: load_prompt_record(TELEGRAM_PROMPT).text,
        # The intent list is rendered into the text (ConversationBrain), so a fragment
        # (an intent description) moves the sent hash without touching the body. Pinned with
        # every feature's intents registered (each is flag-gated in production).
        CONVERSATION_PROMPT: render_conversation_prompt(
            default_registry(ConversationFeatures.all_on())
        ).text,
        CONTROL_PROMPT: load_prompt_record(CONTROL_PROMPT).text,
        # Sent verbatim as the system message (DecisionJudge.judge).
        JUDGE_PROMPT: judge_prompt().text,
    }


def _current() -> dict[str, dict[str, object]]:
    sent = _sent_texts()
    return {
        name: {
            "version": load_prompt_record(name).version,
            "body_sha256": load_prompt_record(name).sha256,
            "sent_sha256": prompt_sha256(sent[name]),
        }
        for name in sorted(sent)
    }


def _manifest() -> dict[str, dict[str, object]]:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def test_manifest_lists_exactly_the_prompt_files() -> None:
    files = sorted(path.stem for path in PROMPTS_DIR.glob("*.txt"))
    assert sorted(_manifest()) == files
    assert sorted(_sent_texts()) == files, "a new prompt needs a line in _sent_texts()"


def mismatch(name: str, current: dict[str, object], recorded: dict[str, object]) -> str | None:
    """Why ``current`` does not match the manifest entry, or None when it does."""
    if current == recorded:
        return None
    entry = f"set its entry in {MANIFEST.name} to: {json.dumps(current, sort_keys=True)}"
    if current["version"] == recorded["version"]:
        cause = (
            "the prompt file"
            if current["body_sha256"] != recorded["body_sha256"]
            else "a fragment composed into it"
        )
        return (
            f"{name}: {cause} changed but '# version' is still {recorded['version']}. "
            f"Bump the version, then {entry}"
        )
    if current["version"] < recorded["version"]:  # type: ignore[operator]
        return f"{name}: version went backwards from {recorded['version']}"
    return (
        f"{name} is at version {current['version']} but the manifest records an older entry; "
        f"{entry}"
    )


@pytest.mark.parametrize("name", sorted(path.stem for path in PROMPTS_DIR.glob("*.txt")))
def test_prompt_text_matches_the_manifest_for_its_version(name: str) -> None:
    problem = mismatch(name, _current()[name], _manifest()[name])
    assert problem is None, problem


def test_a_body_or_fragment_change_without_a_bump_is_reported() -> None:
    recorded = {"version": 2, "body_sha256": "a", "sent_sha256": "a"}
    assert mismatch("p", recorded, recorded) is None
    body = mismatch("p", {**recorded, "body_sha256": "b", "sent_sha256": "b"}, recorded)
    assert body is not None and "the prompt file changed" in body and "still 2" in body
    fragment = mismatch("p", {**recorded, "sent_sha256": "c"}, recorded)
    assert fragment is not None and "a fragment composed into it" in fragment
    bumped = mismatch("p", {"version": 3, "body_sha256": "b", "sent_sha256": "b"}, recorded)
    assert bumped is not None and "older entry" in bumped
    back = mismatch("p", {**recorded, "version": 1}, recorded)
    assert back is not None and "backwards" in back


def test_a_fragment_edit_moves_the_sent_hash_of_the_prompts_that_embed_it() -> None:
    """The two voice prompts embed fragments, so their sent text differs from their body."""
    current = _current()
    for name in ("voice_realtime_instructions", "voice_live_instructions"):
        assert current[name]["sent_sha256"] != current[name]["body_sha256"]
