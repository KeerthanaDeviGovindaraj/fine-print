"""Offline stratified sampler for the benchmark candidate set (Req 3.7, 10.1-10.18).

The Sampler reads claim and fact-check JSONL from the raw directory, tags topics and
looks up licenses at run time from the config files, and writes ``candidate_set.jsonl``
plus ``candidate_set_summary.json``. It performs no network I/O.
"""

from __future__ import annotations

import argparse
import json
import logging
import random
import sys
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

from collect.common.ids import fact_check_key
from collect.common.license_config import LicenseConfig, LicenseConfigError, load_license_config
from collect.common.paths import DEFAULT_CONFIG_DIR, DEFAULT_OUTPUT_DIR
from collect.common.records import CandidateRecord, ClaimRecord, to_json_line
from collect.common.topic_config import IN_SCOPE_TOPICS, TopicConfigError, load_topic_config
from collect.common.topic_tagger import OUT_OF_SCOPE, TopicTagger
from collect.common.verdict_config import (
    Stratum,
    VerdictConfig,
    VerdictConfigError,
    load_verdict_config,
)

_LOG = logging.getLogger(__name__)

TARGET_SIZE = 160
DEFAULT_SEED = 42
CANDIDATE_FILE = "candidate_set.jsonl"
SUMMARY_FILE = "candidate_set_summary.json"
VERDICTS_FILE = "verdicts.yaml"
LABEL_SOURCES = frozenset({"verbatim", "derived"})

# Raw files that are not claim / fact-check outputs.
_SKIPPED_FILE_MARKERS: tuple[str, ...] = ("license_manifest", "candidate_set", "reddit", "dsld")


class SamplerError(Exception):
    """A configuration or input problem that must stop the run before any output."""


def normalize_text(text: str) -> str:
    """Normalization used for deduplication (Req 10.9)."""
    return " ".join(text.lower().split())


def _allocate_strata(
    sizes: Mapping[Stratum, int],
    weights: Mapping[Stratum, float],
    total: int = TARGET_SIZE,
) -> tuple[dict[Stratum, int], int]:
    """Split ``total`` across strata by weight; return ``(allocation, shortfall)``.

    Each round shares the still-unallocated count among strata with room left, in
    proportion to weight, using largest-remainder rounding (ties by stratum order).
    A stratum that cannot take its share is capped at its size and the rest is
    redistributed in the next round. When fewer than ``total`` records exist, every
    record is allocated and ``shortfall = total - available``.
    """
    alloc: dict[Stratum, int] = dict.fromkeys(sizes, 0)
    available = sum(sizes.values())
    if available <= total:
        return dict(sizes), total - available
    remaining = total
    active = sorted(s for s, n in sizes.items() if n > 0)
    while remaining > 0 and active:
        ws = {s: Fraction(weights.get(s, 1.0)) for s in active}
        weight_sum = sum(ws.values())
        if weight_sum <= 0:
            ws = dict.fromkeys(active, Fraction(1))
            weight_sum = Fraction(len(active))
        exact = {s: remaining * ws[s] / weight_sum for s in active}
        shares = {s: int(exact[s]) for s in active}  # floor, values are non-negative
        leftover = remaining - sum(shares.values())
        by_remainder = sorted(active, key=lambda s: (-(exact[s] - shares[s]), s))
        for s in by_remainder[:leftover]:
            shares[s] += 1
        for s in active:
            take = min(shares[s], sizes[s] - alloc[s])
            alloc[s] += take
            remaining -= take
        active = [s for s in active if alloc[s] < sizes[s]]
    return alloc, remaining


@dataclass(frozen=True)
class _Prepared:
    claim: ClaimRecord
    category: str
    topic: str


@dataclass
class SamplerResult:
    candidates: list[CandidateRecord]
    summary: dict[str, object]
    shortfall: int = 0
    strata_counts: dict[str, int] = field(default_factory=dict)


def _str_field(obj: Mapping[str, object], name: str) -> str | None:
    value = obj.get(name)
    return value if isinstance(value, str) else None


def parse_record(line: str) -> ClaimRecord | None:
    """Parse one raw JSONL line into the claim schema, or ``None`` if invalid."""
    try:
        obj = json.loads(line)
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    text = _str_field(obj, "claim_text")
    if text is None or not text.strip():
        return None
    if "source_dataset" in obj:
        dataset = _str_field(obj, "source_dataset")
        claim_id = _str_field(obj, "claim_id")
        url = _str_field(obj, "source_url")
        label = _str_field(obj, "original_label")
        label_source = _str_field(obj, "label_source")
        if dataset is None or not dataset.strip() or None in (claim_id, url, label):
            return None
        if not claim_id or label_source not in LABEL_SOURCES:
            return None
        return ClaimRecord(claim_id, text, dataset, url or "", label or "", label_source or "")
    verdict = _str_field(obj, "verdict")
    publisher = _str_field(obj, "publisher")
    review_url = _str_field(obj, "url")
    if not verdict or not publisher or not review_url:
        return None
    return ClaimRecord(
        claim_id=fact_check_key(text, publisher, review_url),
        claim_text=text,
        source_dataset="fact_check_api",
        source_url=review_url,
        original_label=verdict,
        label_source="verbatim",
    )


def read_raw_lines(raw_dir: Path) -> list[str]:
    """Read every claim / fact-check JSONL line from ``raw_dir`` in sorted file order."""
    lines: list[str] = []
    for path in sorted(raw_dir.glob("*.jsonl")):
        if any(marker in path.name for marker in _SKIPPED_FILE_MARKERS):
            continue
        data = path.read_bytes()
        parts = data.split(b"\n")
        if parts and parts[-1] == b"":
            parts.pop()
        for part in parts:
            lines.append(part.decode("utf-8", errors="replace") if part else "")
    return lines


def sample(
    lines: Iterable[str],
    topic_tagger: TopicTagger,
    license_config: LicenseConfig,
    verdicts: VerdictConfig,
    seed: int = DEFAULT_SEED,
) -> SamplerResult:
    """Run the full sampling pipeline on in-memory JSONL lines. Performs no I/O."""
    invalid = 0
    claims: list[ClaimRecord] = []
    for line in lines:
        claim = parse_record(line)
        if claim is None:
            invalid += 1
        else:
            claims.append(claim)

    # Req 10.18: every source_dataset needs a valid license entry before anything is drawn.
    try:
        for name in sorted({c.source_dataset for c in claims}):
            license_config.require(name)
    except LicenseConfigError as exc:
        raise SamplerError(str(exc)) from exc

    datasets_seen = sorted({c.source_dataset for c in claims})
    unmapped = 0
    mapped: list[tuple[ClaimRecord, str]] = []
    for claim in claims:
        category = verdicts.category_for(claim.original_label)
        if category is None:
            unmapped += 1
        else:
            mapped.append((claim, category))

    out_of_scope = 0
    in_scope: list[_Prepared] = []
    for claim, category in mapped:
        topic = topic_tagger.tag(claim.claim_text)
        if topic == OUT_OF_SCOPE:
            out_of_scope += 1
        else:
            in_scope.append(_Prepared(claim, category, topic))

    seen: set[str] = set()
    unique: list[_Prepared] = []
    duplicates = 0
    for prepared in in_scope:
        key = normalize_text(prepared.claim.claim_text)
        if key in seen:
            duplicates += 1
        else:
            seen.add(key)
            unique.append(prepared)

    groups: dict[Stratum, list[_Prepared]] = {}
    for prepared in unique:
        groups.setdefault((prepared.claim.source_dataset, prepared.category), []).append(prepared)
    sizes = {s: len(g) for s, g in groups.items()}
    weights = {s: verdicts.weight_for(s) for s in groups}
    allocation, shortfall = _allocate_strata(sizes, weights, TARGET_SIZE)

    selected: list[_Prepared] = []
    if shortfall > 0 or sum(sizes.values()) <= TARGET_SIZE:
        selected = list(unique)
    else:
        rng = random.Random(seed)
        for stratum in sorted(groups):
            members = groups[stratum]
            count = allocation[stratum]
            if count >= len(members):
                selected.extend(members)
            elif count > 0:
                selected.extend(members[i] for i in sorted(rng.sample(range(len(members)), count)))

    candidates: list[CandidateRecord] = []
    for prepared in selected:
        entry = license_config.require(prepared.claim.source_dataset)
        c = prepared.claim
        candidates.append(
            CandidateRecord(
                claim_id=c.claim_id,
                claim_text=c.claim_text,
                source_dataset=c.source_dataset,
                source_url=c.source_url,
                original_label=c.original_label,
                label_source=c.label_source,
                topic=prepared.topic,
                license=entry.license,
                redistributable=entry.redistributable,
            )
        )

    strata_counter: Counter[str] = Counter(
        f"{p.claim.source_dataset}/{p.category}" for p in selected
    )
    strata_counts = {
        f"{d}/{cat}": strata_counter.get(f"{d}/{cat}", 0)
        for d in datasets_seen
        for cat in verdicts.categories
    }
    topic_counter = Counter(p.topic for p in selected)
    topic_counts = {t: topic_counter.get(t, 0) for t in IN_SCOPE_TOPICS}
    licenses_used = {
        d: {
            "license": license_config.require(d).license,
            "redistributable": license_config.require(d).redistributable,
        }
        for d in sorted({c.source_dataset for c in candidates})
    }
    summary: dict[str, object] = {
        "seed": seed,
        "target_size": TARGET_SIZE,
        "total": len(candidates),
        "shortfall": shortfall,
        "stratum_counts": strata_counts,
        "topic_counts": topic_counts,
        "excluded_out_of_scope": out_of_scope,
        "excluded_invalid": invalid,
        "excluded_unmapped_verdict": unmapped,
        "excluded_duplicates": duplicates,
        "licenses": licenses_used,
    }
    return SamplerResult(candidates, summary, shortfall, strata_counts)


def _load_configs(config_dir: Path) -> tuple[TopicTagger, LicenseConfig, VerdictConfig]:
    try:
        topic_cfg = load_topic_config(config_dir / "topics.yaml")
        license_cfg = load_license_config(config_dir / "licenses.yaml")
        verdicts = load_verdict_config(config_dir / VERDICTS_FILE)
    except (TopicConfigError, LicenseConfigError, VerdictConfigError) as exc:
        raise SamplerError(str(exc)) from exc
    return TopicTagger(topic_cfg), license_cfg, verdicts


def run(
    config_dir: Path | str = DEFAULT_CONFIG_DIR,
    output_dir: Path | str = DEFAULT_OUTPUT_DIR,
    seed: int = DEFAULT_SEED,
) -> SamplerResult:
    """Load configs, read ``output_dir``, write the candidate set and summary files.

    Raises ``SamplerError`` before writing anything if a config or license is invalid.
    A shortfall is reported in the returned result after all files are written.
    """
    cfg_dir = Path(config_dir)
    out_dir = Path(output_dir)
    tagger, license_cfg, verdicts = _load_configs(cfg_dir)
    result = sample(read_raw_lines(out_dir), tagger, license_cfg, verdicts, seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    body = "".join(to_json_line(c) for c in result.candidates)
    (out_dir / CANDIDATE_FILE).write_bytes(body.encode("utf-8"))
    summary_text = json.dumps(result.summary, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    (out_dir / SUMMARY_FILE).write_bytes(summary_text.encode("utf-8"))
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Draw the benchmark candidate set.")
    parser.add_argument("--config-dir", type=Path, default=DEFAULT_CONFIG_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        result = run(args.config_dir, args.output_dir, args.seed)
    except (SamplerError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    _LOG.info("wrote %d candidate records", len(result.candidates))
    if result.shortfall > 0:
        print(
            f"error: shortfall of {result.shortfall} records: only "
            f"{len(result.candidates)} in-scope records available, {TARGET_SIZE} required",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
