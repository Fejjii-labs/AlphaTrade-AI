"""Bound the stored facts sent to the model, and say so when something is left out.

The facts are one string, cut at ``RECORDED_EVIDENCE_LIMIT``. A bare slice dropped the
tail silently, mid-line or mid-number, and the tail held the trading profile and the
live bot settings (audit H-2). Two rules now:

* the small authoritative blocks (profile, bot settings) go first, each within its own
  budget, so a long playbook or uploaded document can only squeeze what follows them;
* a cut falls on a line end and adds one line saying what was left out.
"""

from __future__ import annotations

from app.interactive_agent.contracts import RECORDED_EVIDENCE_LIMIT

#: Each authoritative block gets this much; the trading profile is already capped at 2000.
PRIORITY_BLOCK_LIMIT = 4000
_NOTICE_ROOM = 260
# (text that marks a section in the omitted tail, how the notice names it)
_SECTION_LABELS = (
    ('"reference": "K', "knowledge passages"),
    ("Saved user notes", "saved notes"),
    ("Uploaded reference content", "uploaded document text"),
    ("Memory note saved at the user's request", "the saved-memory line"),
    ("Trading profile (computed", "the trading profile"),
    ("Live bot settings (read-only", "the live bot settings"),
)


def _cut_at_line_end(text: str, limit: int) -> tuple[str, str]:
    """``text`` split into the part kept (whole lines, at most ``limit``) and the rest."""
    if len(text) <= limit:
        return text, ""
    head = text[:limit]
    # A cut that lands exactly on a line end keeps that line; otherwise drop the partial one.
    end = limit if text[limit] == "\n" else head.rfind("\n") + 1
    if end <= 0:
        end = limit  # one enormous line: nothing better than a hard cut
    return text[:end].rstrip("\n"), text[end:]


def _notice(omitted: str) -> str:
    named = [label for marker, label in _SECTION_LABELS if marker in omitted]
    what = f": {', '.join(named)}" if named else ""
    return (
        f"[Stored facts were cut here: {len(omitted.strip())} more characters were left "
        f"out{what}. Say so if the answer may depend on them.]"
    )


def bound_facts(text: str, limit: int = RECORDED_EVIDENCE_LIMIT) -> str:
    """``text`` within ``limit`` characters, cut on a line end with a visible notice."""
    if len(text) <= limit:
        return text
    kept, omitted = _cut_at_line_end(text, max(limit - _NOTICE_ROOM, 0))
    return f"{kept}\n{_notice(omitted)}"[:limit]


def bound_block(block: str, limit: int = PRIORITY_BLOCK_LIMIT) -> str:
    """One authoritative block within its own budget; same line-end cut and notice."""
    return bound_facts(block, limit)


def assemble_facts(priority_blocks: list[str], facts: str) -> str:
    """Priority blocks first (each bounded), then the rest of the stored facts."""
    blocks = [bound_block(block) for block in priority_blocks if block.strip()]
    return "\n\n".join([*blocks, facts]) if blocks else facts
