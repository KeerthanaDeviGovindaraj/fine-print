"""Loader for ``config/topics.yaml`` (Req 3.2, 3.7)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import yaml

IN_SCOPE_TOPICS: tuple[str, ...] = ("supplements", "nutrition", "sleep", "exercise")
MAX_KEYWORDS = 200
MAX_KEYWORD_LEN = 100


class TopicConfigError(Exception):
    """Raised when the topic file is missing or violates a validation rule."""


@dataclass(frozen=True)
class TopicConfig:
    """Ordered ``(topic, keywords)`` pairs in file order (first match wins)."""

    topics: tuple[tuple[str, tuple[str, ...]], ...]


def load_topic_config(path: str | Path) -> TopicConfig:
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise TopicConfigError(f"{p}: topic config file not found") from None
    except (OSError, UnicodeDecodeError) as exc:
        raise TopicConfigError(f"{p}: cannot read topic config: {exc}") from exc
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise TopicConfigError(f"{p}: cannot parse topic config: {exc}") from exc

    if not isinstance(data, Mapping) or not isinstance(data.get("topics"), list):
        raise TopicConfigError(f"{p}: top level must have a 'topics' list")

    result: list[tuple[str, tuple[str, ...]]] = []
    seen: set[str] = set()
    for i, item in enumerate(data["topics"]):
        if not isinstance(item, Mapping):
            raise TopicConfigError(f"{p}: topics[{i}] must be a mapping with 'name' and 'keywords'")
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            raise TopicConfigError(f"{p}: topics[{i}] needs a non-empty string 'name'")
        name = name.strip()
        if name not in IN_SCOPE_TOPICS:
            raise TopicConfigError(
                f"{p}: unknown topic '{name}' (allowed: {', '.join(IN_SCOPE_TOPICS)})"
            )
        if name in seen:
            raise TopicConfigError(f"{p}: topic '{name}' appears more than once")
        seen.add(name)
        kws = item.get("keywords")
        if not isinstance(kws, list):
            raise TopicConfigError(f"{p}: topic '{name}' needs a 'keywords' list")
        if not 1 <= len(kws) <= MAX_KEYWORDS:
            raise TopicConfigError(
                f"{p}: topic '{name}' has {len(kws)} keywords; must be 1 to {MAX_KEYWORDS}"
            )
        cleaned: list[str] = []
        for kw in kws:
            if not isinstance(kw, str):
                raise TopicConfigError(f"{p}: topic '{name}' has a non-string keyword: {kw!r}")
            kw = kw.strip()
            if not 1 <= len(kw) <= MAX_KEYWORD_LEN:
                raise TopicConfigError(
                    f"{p}: topic '{name}' has a keyword of length {len(kw)} after trim; "
                    f"must be 1 to {MAX_KEYWORD_LEN}"
                )
            cleaned.append(kw)
        result.append((name, tuple(cleaned)))

    missing = [t for t in IN_SCOPE_TOPICS if t not in seen]
    if missing:
        raise TopicConfigError(f"{p}: missing topic(s): {', '.join(missing)}")
    return TopicConfig(topics=tuple(result))
