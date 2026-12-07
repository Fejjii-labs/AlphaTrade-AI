"""Word checks on the owner's own message: is it an order, an answer, a retreat?

The brain only proposes. These checks are plain code on the owner's text, so a
model that misreads a question as an order, or an "ok thanks" as approval, still
cannot place or cancel anything. All of them read the CURRENT message.
"""

from __future__ import annotations

import re
from decimal import Decimal

from app.telegram_trade_instructions.llm_fallback import message_numbers

_I = re.IGNORECASE

# "no", "not now", "don't": the owner is holding back.
_NEGATED = re.compile(
    r"(?<![\w'])(?:not|never|nope|dont|don't|do\s+not|wont|won't|cant|can't|cannot|no\s+way)"
    r"(?![\w'])|^\W*no\b",
    _I,
)
# A condition clause inside an order ("go long SOL if volume does not spike"): its words
# describe the market, not the owner's intent, so they are left out of the negation check.
_CONDITION_CLAUSE = re.compile(
    r"(?<!\w)(?:if|when|whenever|once|unless|as\s+long\s+as|only\s+if)\s+[^,.;!?]*", _I
)
# Questions and opinions about a trade are chat, not orders.
_QUESTION = re.compile(
    r"\?"
    r"|(?<!\w)(?:should|would|could|can|shall|might)\s+(?:i|we|you|it|this)(?!\w)"
    r"|(?<!\w)what\s+(?:do\s+you|about|if|would|are\s+your)(?!\w)"
    r"|(?<!\w)do(?:es)?\s+(?:you|it)\s+(?:think|make\s+sense|look)(?!\w)"
    r"|(?<!\w)is\s+it\s+(?:a\s+)?(?:good|bad|wise|smart|worth|safe|ok|okay)(?!\w)"
    r"|(?<!\w)(?:good|bad)\s+idea(?!\w)|(?<!\w)worth\s+it(?!\w)"
    r"|(?<!\w)(?:your|any)\s+(?:opinion|view|thoughts?)(?!\w)|(?<!\w)thoughts(?!\w)"
    # A leading "when"/"if" starts a conditional order ("when BTC hits 98k, short it"), not a
    # question; a real "when ...?" question is caught by the "?" above.
    r"|^\W*(?:is|are|do(?!\s+it(?!\w))|does|did|why|what|how|where|which|who)(?!\w)",
    _I,
)
_MUSING = re.compile(
    r"(?<!\w)(?:thinking|considering|wondering|wonder|maybe|perhaps|might|tempted|"
    r"hypothetically|planning\s+to|what\s+if|wait|later|hold(?:\s+(?:off|on))?|hang\s+on|"
    r"let\s+me|not\s+yet|your\s+call|up\s+to\s+you|"
    # Only hesitant "if"/"but" clauses; a conditional order ("if ETH dips to 3180 and volume
    # dries up, go long") is an order, not a musing.
    r"if\s+(?:it|that|this|you|u)\s+(?:looks?|seems?|think|agree|want|like|feel|prefer)|"
    r"if\s+you\s+(?:can|could)|but\s+(?:not|later|wait|hold|maybe|let)|"
    # A dangling "if"/"but" with no condition after it ("ok if", "yes but").
    r"(?:if|but)\W*$)(?!\w)",
    _I,
)
_NOT_ALL = re.compile(
    r"(?<!\w)not\s+(?:all|everything|every\s+one|them\s+all)(?:\s+of\s+(?:them|it))?(?!\w)", _I
)
_AFFIRM_PHRASE = (
    r"(?:yes|yep|yeah|yup|ok|okay|sure|fine|go(?:\s+ahead)?|do\s+it|please|confirm(?:ed)?|"
    r"place\s+it|send\s+it|use\s+(?:it|that)|that\s+one|that\s+works|(?:the\s+)?"
    r"(?:first|second|third)(?:\s+one)?|(?:the\s+)?(?:swing|percent|percentage)(?:\s+(?:low|high|one))*|"
    r"thanks|thank\s+you|now|\d[\d,]*(?:\.\d+)?)"
)
# The WHOLE message must be affirmative phrases (optionally the offered number).
_AFFIRM = re.compile(rf"\W*{_AFFIRM_PHRASE}(?:[\s,.!]+{_AFFIRM_PHRASE})*\W*", re.IGNORECASE)
_HOLD = re.compile(
    r"(?<!\w)(?:wait|later|hold|hang|let\s+me|not\s+yet|think|maybe|if|but)(?!\w)",
    re.IGNORECASE,
)
# "forget it", "never mind": drop the question in progress, nothing else.
ABANDON = re.compile(
    r"(?<!\w)(?:forget\s+(?:it|that|this|about\s+(?:it|that))|never\s*mind|nvm|"
    r"scrap\s+(?:it|that)|ignore\s+(?:it|that)|skip\s+(?:it|that)|leave\s+it)(?!\w)",
    _I,
)
STRUCTURE_WORDS = re.compile(
    r"(?<!\w)(?:swing|structure|lows?|highs?|support|resistance)(?!\w)", _I
)
HALF_RISK = re.compile(r"(?<!\w)half\s+(?:the\s+)?(?:normal\s+)?risk(?!\w)", _I)
_PERCENT = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(?:%|percent(?!\w)|per\s*cent(?!\w)|pct(?!\w))", _I)
_MAX_APPROVAL_WORDS = 8


def _plain(text: str) -> str:
    return text.translate({0x2019: "'", 0x2018: "'"})


def order_refusal(text: str, *, ignore_not_all: bool = False) -> str | None:
    """Why this message is not an order ("question", "musing", "negated"), else None."""

    text = _plain(text)
    if ignore_not_all:
        text = _NOT_ALL.sub(" ", text)
    if _QUESTION.search(text):
        return "question"
    if _MUSING.search(text):
        return "musing"
    if _NEGATED.search(_CONDITION_CLAUSE.sub(" ", text)):
        return "negated"
    return None


def is_affirmative(text: str) -> bool:
    """A short, un-negated yes: "yes", "ok", "do it", "the first one"."""

    text = _plain(text).strip()
    if not text or len(text.split()) > _MAX_APPROVAL_WORDS:
        return False
    if _NEGATED.search(text) or _QUESTION.search(text) or _HOLD.search(text):
        return False
    return _AFFIRM.fullmatch(text) is not None


def negates_all(text: str) -> bool:
    return _NOT_ALL.search(_plain(text)) is not None


def percent_numbers(text: str) -> set[Decimal]:
    """Numbers written right next to ``%`` or "percent"."""

    return message_numbers(" ".join(m.group(1) for m in _PERCENT.finditer(text)))


def without_percents(text: str) -> str:
    """The text with the percent figures taken out (what is left can hold prices)."""

    return _PERCENT.sub(" ", text)
