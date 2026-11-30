"""Keyword-based topic tagger (Req 3.1, 3.3, 3.4, 3.5, 3.6, 3.9)."""

from __future__ import annotations

import re

from .topic_config import TopicConfig

OUT_OF_SCOPE = "out_of_scope"

_LEFT = r"(?<![0-9A-Za-z])"
_RIGHT = r"(?![0-9A-Za-z])"


def build_keyword_regex(keyword: str) -> re.Pattern[str]:
    """Compile one keyword: case-insensitive, whitespace runs between words,
    optional ``s``/``es`` after the last word, alphanumeric-free boundaries."""
    words = keyword.split()
    body = r"\s+".join(re.escape(w) for w in words)
    return re.compile(f"{_LEFT}{body}(?:es|s)?{_RIGHT}", re.IGNORECASE)


class TopicTagger:
    def __init__(self, config: TopicConfig) -> None:
        self._compiled: tuple[tuple[str, tuple[re.Pattern[str], ...]], ...] = tuple(
            (name, tuple(build_keyword_regex(kw) for kw in keywords if kw.split()))
            for name, keywords in config.topics
        )

    def tag(self, claim_text: str) -> str:
        """First in-scope topic (config order) with a matching keyword, else ``out_of_scope``."""
        for name, patterns in self._compiled:
            if any(p.search(claim_text) for p in patterns):
                return name
        return OUT_OF_SCOPE
