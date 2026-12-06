"""When a lookup may start, and when its result may be spoken.

No model calls. The voice server classifies and searches. This only
decides whether a finished sentence is still the question that was started.
"""

from __future__ import annotations

import re

_CHECK = re.compile(r"<check>(.*?)</check>", re.I | re.S)
_STOP = {
    "the", "and", "that", "this", "with", "you", "your", "our", "for", "from",
    "what", "when", "where", "who", "why", "how", "about", "just", "have",
    "please", "could", "would", "should", "there", "them", "they", "into",
}


def parse_check(text: str) -> tuple[str, str]:
    """Spoken words, and the check question if she asked for one."""
    raw = text or ""
    found = _CHECK.search(raw)
    if not found:
        return raw.strip(), ""
    question = re.sub(r"\s+", " ", found.group(1)).strip()
    spoken = _CHECK.sub(" ", raw)
    spoken = re.sub(r"\s+", " ", spoken).strip()
    return spoken, question


def words(text: str) -> set[str]:
    tokens = re.findall(r"[a-z0-9']+", (text or "").lower())
    return {token for token in tokens if token not in _STOP and len(token) > 2}


def same_question(query: str, final: str) -> bool:
    """True when the finished sentence is still the lookup that was started."""
    query = (query or "").strip()
    final = (final or "").strip()
    if not query or query.lower() == "none":
        return False
    if query.lower() in final.lower():
        return True
    overlap = words(query) & words(final)
    return len(overlap) >= 2
