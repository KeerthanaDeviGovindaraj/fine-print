"""Property test for Sampler determinism (Req 10.6, 12.7)."""

import json
import tempfile
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from collect.common.license_config import load_license_config
from collect.common.paths import DEFAULT_CONFIG_DIR
from collect.common.records import to_json_line
from collect.common.topic_config import load_topic_config
from collect.common.topic_tagger import TopicTagger
from collect.sampler import (
    CANDIDATE_FILE,
    SUMMARY_FILE,
    load_verdict_config,
    run,
    sample,
)

DATASETS = ("pubhealth", "scifact", "healthver")
# Mapped labels (several spellings) plus labels that are not in verdicts.yaml.
LABELS = ("true", "FALSE", "Mixture", "half_true", "supports", "not a verdict", "???")
# Claim text stems: in-scope topics, plus text that matches no topic.
STEMS = (
    "Vitamin D supplement claim",
    "A low sodium diet claim",
    "Sleep and insomnia claim",
    "Strength training exercise claim",
    "The weather is nice claim",
)


@st.composite
def _lines(draw: st.DrawFn) -> list[str]:
    n = draw(st.integers(min_value=0, max_value=260))
    lines: list[str] = []
    for i in range(n):
        # Small index range so normalized duplicates occur.
        text = f"{draw(st.sampled_from(STEMS))} {draw(st.integers(0, 60))}"
        label = draw(st.sampled_from(LABELS))
        kind = draw(st.integers(0, 9))
        if kind == 0:
            lines.append(
                json.dumps(
                    {
                        "claim_text": text,
                        "verdict": label,
                        "publisher": "pub",
                        "url": f"https://example.org/review/{i}",
                    }
                )
            )
        elif kind == 1:
            lines.append("not json")
        else:
            lines.append(
                json.dumps(
                    {
                        "claim_id": f"c{i}",
                        "claim_text": text,
                        "source_dataset": draw(st.sampled_from(DATASETS)),
                        "source_url": f"https://example.org/{i}",
                        "original_label": label,
                        "label_source": draw(st.sampled_from(["verbatim", "derived"])),
                    }
                )
            )
    return lines


def _configs():
    tagger = TopicTagger(load_topic_config(DEFAULT_CONFIG_DIR / "topics.yaml"))
    licenses = load_license_config(DEFAULT_CONFIG_DIR / "licenses.yaml")
    verdicts = load_verdict_config(DEFAULT_CONFIG_DIR / "verdicts.yaml")
    return tagger, licenses, verdicts


def _write_raw(directory: Path, lines: list[str]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "claims.jsonl").write_bytes(("\n".join(lines) + "\n").encode("utf-8"))


# Feature: data-collection-scripts, Property 6: Sampler determinism
@given(lines=_lines(), seed=st.integers(min_value=0, max_value=2**32 - 1))
def test_sampler_is_deterministic(lines: list[str], seed: int) -> None:
    """**Validates: Requirements 10.6, 12.7**"""
    first = sample(list(lines), *_configs(), seed=seed)
    second = sample(list(lines), *_configs(), seed=seed)

    assert [c.claim_id for c in first.candidates] == [c.claim_id for c in second.candidates]
    first_bytes = "".join(to_json_line(c) for c in first.candidates).encode("utf-8")
    second_bytes = "".join(to_json_line(c) for c in second.candidates).encode("utf-8")
    assert first_bytes == second_bytes
    assert first.summary == second.summary
    assert first.shortfall == second.shortfall

    with tempfile.TemporaryDirectory() as tmp:
        outputs = []
        for name in ("a", "b"):
            out = Path(tmp) / name
            _write_raw(out, lines)
            run(DEFAULT_CONFIG_DIR, out, seed)
            outputs.append(((out / CANDIDATE_FILE).read_bytes(), (out / SUMMARY_FILE).read_bytes()))
        assert outputs[0] == outputs[1]
        assert outputs[0][0] == first_bytes
