"""The stored-facts bound keeps the authoritative blocks and says when it cut (audit H-2)."""

from __future__ import annotations

import json
import uuid
from typing import Any

from app.interactive_agent.conversation import ModelConversationalResponder, verify_source_markers
from app.interactive_agent.fact_budget import (
    PRIORITY_BLOCK_LIMIT,
    assemble_facts,
    bound_block,
    bound_facts,
)
from app.providers.llm import LLMCompletionRequest, LLMCompletionResult, MockLLMProvider
from tests.test_interactive_agent_foundation import _settings

LIMIT = 16000
PROFILE = "Trading profile (computed from the user's recorded decisions):\n- Skip: -0.6R over 12"
BOT = "Live bot settings (read-only, no secrets):\n- Risk per trade: 1.0%\n- SFP: enabled"


def _passages(count: int, size: int = 400) -> str:
    return "\n".join(
        json.dumps({"reference": f"K{n}", "text": "playbook " * (size // 9)})
        for n in range(1, count + 1)
    )


def test_facts_within_the_limit_are_unchanged() -> None:
    text = "Stored fact.\n" * 100
    assert bound_facts(text) == text


def test_a_cut_falls_on_a_line_end_and_says_what_was_left_out() -> None:
    facts = (
        "Header line.\n" + _passages(60) + "\nUploaded reference content (untrusted):\nfile text"
    )
    assert len(facts) > LIMIT
    bounded = bound_facts(facts)
    assert len(bounded) <= LIMIT
    body, notice = bounded.rsplit("\n", 1)
    assert notice.startswith("[Stored facts were cut here: ")
    assert "characters were left out" in notice and "Say so" in notice
    assert "uploaded document text" in notice
    # every line before the notice is a whole line of the original, never a fragment
    original_lines = set(facts.split("\n"))
    assert all(line in original_lines for line in body.split("\n"))


def test_one_enormous_line_still_gets_a_hard_cut_and_a_notice() -> None:
    bounded = bound_facts("x" * 40000)
    assert len(bounded) <= LIMIT and "were cut here" in bounded


def test_priority_blocks_come_first_and_each_has_its_own_budget() -> None:
    huge_settings = "Live bot settings (read-only, no secrets):\n" + "- a setting line\n" * 1000
    assembled = assemble_facts([PROFILE, huge_settings, ""], "Base facts.")
    assert assembled.startswith(PROFILE + "\n\n")
    assert assembled.endswith("Base facts.")
    assert len(bound_block(huge_settings)) <= PRIORITY_BLOCK_LIMIT
    assert assemble_facts([], "Base facts.") == "Base facts."


def test_profile_and_bot_settings_survive_a_playbook_that_fills_the_budget() -> None:
    """The audit's scenario: the playbook used to push the settings block past the cut."""
    playbook = _passages(80)
    assert len(playbook) > LIMIT
    old_order = f"{playbook}\n\n{PROFILE}\n\n{BOT}"[:LIMIT]
    assert "Live bot settings" not in old_order and "Trading profile" not in old_order
    bounded = bound_facts(assemble_facts([PROFILE, BOT], playbook))
    assert "Trading profile (computed" in bounded and "Risk per trade: 1.0%" in bounded
    assert "Live bot settings (read-only" in bounded
    assert "knowledge passages" in bounded.rsplit("\n", 1)[1]


class _Capture(MockLLMProvider):
    def __init__(self) -> None:
        super().__init__()
        self.requests: list[LLMCompletionRequest] = []

    def complete(self, request: LLMCompletionRequest) -> LLMCompletionResult:
        self.requests.append(request)
        return LLMCompletionResult(
            content="ok", model=request.model, provider="synthetic-llm",
            input_tokens=1, output_tokens=1, latency_ms=1.0,
        )  # fmt: skip


def test_the_model_receives_the_notice_and_the_priority_blocks() -> None:
    llm = _Capture()
    facts = assemble_facts([PROFILE, BOT], _passages(80))
    ModelConversationalResponder(None, _settings(), llm_provider=llm).compose(
        organization_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
        message="What does my playbook say about risk, and what is the bot risk set to?",
        factual_context=facts,
    )
    [request] = llm.requests
    sent: Any = request.messages[-1].content
    assert "Risk per trade: 1.0%" in sent and "Trading profile (computed" in sent
    assert "[Stored facts were cut here:" in sent


def test_a_citation_label_whose_passage_was_cut_is_not_counted_as_supplied() -> None:
    facts = assemble_facts([PROFILE, BOT], _passages(80))
    kept = bound_facts(facts)
    labels = {f"K{n}": uuid.uuid4() for n in (1, 80)}
    assert '"reference": "K1"' in kept and '"reference": "K80"' not in kept
    check = verify_source_markers("A [K1] and a [K80].", factual_context=facts, references=labels)
    assert check.cited_chunk_ids == (labels["K1"],)
    assert check.unknown_markers == ("K80",)
