"""A second line of defence behind the writing rules: generated (or edited) content is
scanned for the kinds of medical claims the rules forbid, and each asset carries the flags so
the doctor sees them while reviewing. Nothing is blocked or rewritten; review stays the gate.
"""

import re
from collections.abc import Iterable
from typing import Any

_CHECKS: list[tuple[str, re.Pattern[str]]] = [
    (
        "dosage",
        re.compile(r"\b\d+(?:[.,]\d+)?\s?(?:mg|mcg|µg|g|ml|mL|iu|IU|units?|tablets?|capsules?|drops?|puffs?)\b"
                   r"(?:\s?(?:a|per|/)\s?(?:day|daily|dose|kg|hour|week))?", re.IGNORECASE),
    ),
    (
        "cure_claim",
        re.compile(r"\b(?:cures?|cured|curing|guarantee[sd]?|guaranteed|miracle|100\s?%\s?(?:safe|effective|cure)|"
                   r"permanent(?:ly)?\s+(?:cure|fix|reverse)|reverses?\s+(?:diabetes|cancer|ageing|aging)|"
                   r"no side[- ]effects)\b", re.IGNORECASE),
    ),
    (
        "statistic",
        re.compile(r"\b\d+(?:[.,]\d+)?\s?%|\b\d+\s+(?:in|out of)\s+\d+\b|\b\d+(?:[.,]\d+)?\s?(?:times|x)\s+(?:more|less|higher|lower)\b",
                   re.IGNORECASE),
    ),
    (
        "individual_advice",
        re.compile(r"\b(?:stop taking|start taking|increase your dose|reduce your dose|you (?:have|definitely have))\b",
                   re.IGNORECASE),
    ),
]

FLAG_MESSAGES = {
    "dosage": "Mentions a dose or amount: check it isn't individual medical advice.",
    "cure_claim": "Makes a cure or guarantee claim: check it is accurate and not overstated.",
    "statistic": "Quotes a statistic: check it is accurate and has a source.",
    "individual_advice": "Tells the reader to change their treatment: check it isn't individual advice.",
}


def _texts(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            if "url" not in str(key).lower():
                yield from _texts(item)
    elif isinstance(value, list):
        for item in value:
            yield from _texts(item)


def safety_flags(content: Any) -> list[str]:
    """The checks this content trips, in a fixed order, each once."""
    text = "\n".join(_texts(content))
    return [name for name, pattern in _CHECKS if pattern.search(text)]
