"""Frozen record types and JSONL (de)serialization helpers."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields, is_dataclass
from typing import Any


@dataclass(frozen=True)
class ClaimRecord:
    claim_id: str
    claim_text: str
    source_dataset: str  # scifact | pubhealth | healthver | fact_check_api
    source_url: str
    original_label: str
    label_source: str  # "verbatim" | "derived"


@dataclass(frozen=True)
class FactCheckRecord:
    claim_text: str
    verdict: str
    publisher: str
    url: str
    search_term: str


@dataclass(frozen=True)
class LabelIngredientRecord:
    product_id: str
    ingredient: str  # <= 255 chars, non-empty
    amount: float | None  # non-negative when present; null for NP or absent
    unit: str | None  # <= 50 chars when present; null for NP or absent
    unit_raw: str | None  # unit string as the API gave it ("NP" included); null if none
    amount_disclosed: bool  # False only when the API unit is "NP"


@dataclass(frozen=True)
class RedditPostRecord:
    post_id: str
    text: str
    subreddit: str
    created_date: str  # YYYY-MM-DD, UTC


@dataclass(frozen=True)
class LicenseManifestEntry:
    file: str
    source: str
    license: str
    redistributable: bool
    url: str | None = None
    sha256: str | None = None
    downloaded_at: str | None = None  # UTC ISO 8601


@dataclass(frozen=True)
class CandidateRecord:
    claim_id: str
    claim_text: str
    source_dataset: str
    source_url: str
    original_label: str
    label_source: str  # "verbatim" | "derived"
    topic: str  # supplements | nutrition | sleep | exercise
    license: str
    redistributable: bool


def to_json_line(record: object) -> str:
    """Serialize a record dataclass to one JSON object followed by a single newline."""
    if not is_dataclass(record) or isinstance(record, type):
        raise TypeError(f"not a record dataclass instance: {type(record).__name__}")
    text = json.dumps(asdict(record), ensure_ascii=False, separators=(",", ":"))
    # U+2028/U+2029 are valid in JSON but split lines in some readers; escape them.
    text = text.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return text + "\n"


def from_json_line[T](cls: type[T], line: str) -> T:
    """Parse one JSONL line into ``cls``. Raises ValueError on malformed input."""
    data: Any = json.loads(line)
    if not isinstance(data, dict):
        raise ValueError("JSON line is not an object")
    names = {f.name for f in fields(cls)}  # type: ignore[arg-type]
    unknown = set(data) - names
    if unknown:
        raise ValueError(f"unexpected fields: {sorted(unknown)}")
    try:
        return cls(**data)
    except TypeError as exc:
        raise ValueError(str(exc)) from exc
