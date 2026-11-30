"""Property test for stratum allocation (Req 10.2, 10.11, 10.12)."""

import json
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from collect.common.license_config import LicenseConfig
from collect.common.topic_config import TopicConfig
from collect.common.topic_tagger import TopicTagger
from collect.sampler import TARGET_SIZE, Stratum, VerdictConfig, _allocate_strata, sample

DATASETS = ("pubhealth", "scifact")
LABELS = ("true", "false")


def _stratum_names(n: int) -> list[Stratum]:
    return [(f"ds{i // 3}", f"cat{i % 3}") for i in range(n)]


@st.composite
def _strata(draw: st.DrawFn, min_size: int = 0, max_size: int = 400):
    n = draw(st.integers(min_value=1, max_value=9))
    names = _stratum_names(n)
    sizes = {s: draw(st.integers(min_value=min_size, max_value=max_size)) for s in names}
    weights = {s: draw(st.floats(min_value=0.01, max_value=100.0, allow_nan=False)) for s in names}
    return sizes, weights


# Feature: data-collection-scripts, Property 7: Allocation sums to 160 or reports shortfall
@given(data=_strata())
def test_allocation_sums_to_total_or_reports_shortfall(
    data: tuple[dict[Stratum, int], dict[Stratum, float]],
) -> None:
    """**Validates: Requirements 10.2, 10.11, 10.12**"""
    sizes, weights = data
    allocation, shortfall = _allocate_strata(sizes, weights, TARGET_SIZE)
    available = sum(sizes.values())

    assert set(allocation) == set(sizes)
    for stratum, count in allocation.items():
        assert 0 <= count <= sizes[stratum]
    if available >= TARGET_SIZE:
        assert sum(allocation.values()) == TARGET_SIZE
        assert shortfall == 0
    else:
        assert allocation == sizes
        assert shortfall == TARGET_SIZE - available


# Feature: data-collection-scripts, Property 7: Allocation sums to 160 or reports shortfall
@given(n=st.integers(min_value=1, max_value=9), extra=st.integers(min_value=1, max_value=50))
def test_equal_weights_differ_by_at_most_one_when_uncapped(n: int, extra: int) -> None:
    """**Validates: Requirements 10.2**"""
    names = _stratum_names(n)
    sizes = dict.fromkeys(names, TARGET_SIZE + extra)  # no stratum can be capped
    allocation, shortfall = _allocate_strata(sizes, dict.fromkeys(names, 1.0), TARGET_SIZE)
    assert shortfall == 0
    assert sum(allocation.values()) == TARGET_SIZE
    assert max(allocation.values()) - min(allocation.values()) <= 1


def _config() -> tuple[TopicTagger, LicenseConfig, VerdictConfig]:
    tagger = TopicTagger(TopicConfig(topics=(("sleep", ("sleep",)),)))
    licenses = LicenseConfig(
        Path("licenses.yaml"),
        {d: {"license": "MIT", "redistributable": True} for d in DATASETS},
    )
    verdicts = VerdictConfig(LABELS, {"true": "true", "false": "false"}, {})
    return tagger, licenses, verdicts


# Feature: data-collection-scripts, Property 7: Allocation sums to 160 or reports shortfall
@given(counts=st.lists(st.integers(min_value=0, max_value=120), min_size=4, max_size=4))
def test_sample_returns_160_or_all_available_with_shortfall(counts: list[int]) -> None:
    """**Validates: Requirements 10.2, 10.11, 10.12**"""
    strata = [(d, label) for d in DATASETS for label in LABELS]
    lines = [
        json.dumps(
            {
                "claim_id": f"{d}-{label}-{i}",
                "claim_text": f"sleep claim {d} {label} {i}",
                "source_dataset": d,
                "source_url": "https://example.org/x",
                "original_label": label,
                "label_source": "verbatim",
            }
        )
        for (d, label), count in zip(strata, counts, strict=True)
        for i in range(count)
    ]
    available = sum(counts)
    result = sample(lines, *_config())

    assert len(result.candidates) == min(TARGET_SIZE, available)
    assert result.shortfall == max(0, TARGET_SIZE - available)
    assert result.summary["shortfall"] == result.shortfall
    assert len({c.claim_id for c in result.candidates}) == len(result.candidates)
