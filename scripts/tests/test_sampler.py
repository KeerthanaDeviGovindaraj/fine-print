"""Sampler tests (Req 3.7, 10.1-10.23, 12.7, 12.12, 12.13, 12.19, 12.20)."""

import json
import shutil
from pathlib import Path

import pytest

from collect.common.ids import fact_check_key
from collect.common.paths import DEFAULT_CONFIG_DIR
from collect.common.verdict_config import VerdictConfigError, load_verdict_config
from collect.sampler import (
    CANDIDATE_FILE,
    SUMMARY_FILE,
    TARGET_SIZE,
    SamplerResult,
    _load_configs,
    main,
    run,
    sample,
)

TOPIC_STEMS = ("Vitamin D", "diet", "sleep", "exercise")
FIELDS = {
    "claim_id",
    "claim_text",
    "source_dataset",
    "source_url",
    "original_label",
    "label_source",
    "topic",
    "license",
    "redistributable",
}
# (dataset, labels, label_source)
DATASET_LABELS: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("pubhealth", ("true", "false", "mixture", "unproven"), "verbatim"),
    ("scifact", ("SUPPORT", "CONTRADICT", "NOT_ENOUGH_INFO"), "derived"),
    ("healthver", ("Supports", "Refutes", "Neutral"), "verbatim"),
)
PER_STRATUM = 30


def _claim(
    i: int, dataset: str, label: str, source: str = "verbatim", text: str | None = None
) -> str:
    stem = TOPIC_STEMS[i % len(TOPIC_STEMS)]
    return json.dumps(
        {
            "claim_id": f"{dataset}-{i}",
            "claim_text": text if text is not None else f"{stem} claim number {i}",
            "source_dataset": dataset,
            "source_url": f"https://example.org/{dataset}/{i}",
            "original_label": label,
            "label_source": source,
        }
    )


def _corpus() -> dict[str, list[str]]:
    """Synthetic raw files: 10 strata of 30 claims each (300 in total)."""
    files: dict[str, list[str]] = {}
    i = 0
    for dataset, labels, source in DATASET_LABELS:
        lines: list[str] = []
        for label in labels:
            for _ in range(PER_STRATUM):
                lines.append(_claim(i, dataset, label, source))
                i += 1
        files[f"{dataset}.jsonl"] = lines
    return files


def _write_raw(raw: Path, files: dict[str, list[str]]) -> None:
    raw.mkdir(parents=True, exist_ok=True)
    for name, lines in files.items():
        (raw / name).write_bytes(("\n".join(lines) + "\n").encode("utf-8"))


@pytest.fixture
def cfg(tmp_path: Path, topics_yaml: Path, licenses_yaml: Path) -> Path:
    """Config dir with the shipped verdicts.yaml plus the fixture topics/licenses."""
    shutil.copy(DEFAULT_CONFIG_DIR / "verdicts.yaml", topics_yaml.parent / "verdicts.yaml")
    return topics_yaml.parent


@pytest.fixture
def raw(tmp_path: Path) -> Path:
    path = tmp_path / "raw"
    _write_raw(path, _corpus())
    return path


def _sample(cfg: Path, lines: list[str], seed: int = 42) -> SamplerResult:
    tagger, licenses, verdicts = _load_configs(cfg)
    return sample(lines, tagger, licenses, verdicts, seed)


def _run_main(cfg: Path, raw: Path, seed: int = 42) -> int:
    return main(["--config-dir", str(cfg), "--output-dir", str(raw), "--seed", str(seed)])


def _candidates(raw: Path) -> list[dict[str, object]]:
    text = (raw / CANDIDATE_FILE).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


def _summary(raw: Path) -> dict[str, object]:
    return json.loads((raw / SUMMARY_FILE).read_text(encoding="utf-8"))


def _no_output(raw: Path) -> bool:
    return not (raw / CANDIDATE_FILE).exists() and not (raw / SUMMARY_FILE).exists()


def _raw_snapshot(raw: Path) -> dict[str, bytes]:
    return {
        p.name: p.read_bytes()
        for p in raw.glob("*.jsonl")
        if p.name not in (CANDIDATE_FILE, SUMMARY_FILE)
    }


def test_sampler_writes_160_with_fields(cfg: Path, raw: Path) -> None:
    assert _run_main(cfg, raw) == 0
    rows = _candidates(raw)
    assert len(rows) == TARGET_SIZE
    for row in rows:
        assert set(row) == FIELDS
        assert row["topic"] in {"supplements", "nutrition", "sleep", "exercise"}
        assert isinstance(row["redistributable"], bool)
        assert row["license"]
    assert len({row["claim_id"] for row in rows}) == TARGET_SIZE
    assert _summary(raw)["total"] == TARGET_SIZE


def test_sampler_carries_label_source(cfg: Path, raw: Path) -> None:
    assert _run_main(cfg, raw) == 0
    expected = {d: s for d, _, s in DATASET_LABELS}
    rows = _candidates(raw)
    assert {r["source_dataset"] for r in rows} == set(expected)
    for row in rows:
        assert row["label_source"] == expected[str(row["source_dataset"])]


def test_sampler_strata_and_unmapped_verdicts(cfg: Path, raw: Path) -> None:
    extra = [_claim(9000 + i, "pubhealth", "banana") for i in range(3)]
    result = _sample(cfg, [ln for v in _corpus().values() for ln in v] + extra)
    counts = result.summary["stratum_counts"]
    assert isinstance(counts, dict)
    # Every dataset seen x every category, zeros included; 10 non-empty strata.
    assert set(counts) == {
        f"{d}/{c}"
        for d in ("pubhealth", "scifact", "healthver")
        for c in ("supported", "refuted", "mixed", "unproven")
    }
    assert counts["scifact/mixed"] == 0
    assert counts["healthver/mixed"] == 0
    assert sum(counts.values()) == TARGET_SIZE
    assert result.summary["excluded_unmapped_verdict"] == 3
    assert all(c.original_label != "banana" for c in result.candidates)


def test_sampler_dedup_first_occurrence(cfg: Path) -> None:
    lines = [
        _claim(1, "pubhealth", "true", text="Vitamin D   helps  SLEEP"),
        _claim(2, "scifact", "SUPPORT", text="vitamin d helps sleep"),
        _claim(3, "healthver", "Supports", text=" VITAMIN D helps sleep "),
        _claim(4, "pubhealth", "true", text="A different diet claim"),
    ]
    result = _sample(cfg, lines)
    ids = [c.claim_id for c in result.candidates]
    assert ids == ["pubhealth-1", "pubhealth-4"]
    assert result.summary["excluded_duplicates"] == 2


def test_sampler_includes_non_redistributable(cfg: Path, raw: Path) -> None:
    assert _run_main(cfg, raw) == 0
    rows = _candidates(raw)
    flags = {str(r["source_dataset"]): r["redistributable"] for r in rows}
    assert flags == {"pubhealth": True, "scifact": False, "healthver": False}


def test_sampler_shortfall_exit(cfg: Path, raw: Path, capsys: pytest.CaptureFixture[str]) -> None:
    files = {"pubhealth.jsonl": [_claim(i, "pubhealth", "true") for i in range(100)]}
    for p in raw.glob("*.jsonl"):
        p.unlink()
    _write_raw(raw, files)
    assert _run_main(cfg, raw) != 0
    assert "shortfall of 60" in capsys.readouterr().err
    assert len(_candidates(raw)) == 100
    summary = _summary(raw)
    assert summary["shortfall"] == 60
    assert summary["total"] == 100


def test_sampler_summary_counts(cfg: Path, raw: Path) -> None:
    corpus = _corpus()
    corpus["extras.jsonl"] = [
        _claim(9001, "pubhealth", "true", text="The weather is nice"),
        _claim(9002, "scifact", "SUPPORT", text="Cloudy skies today"),
        _claim(9003, "healthver", "Refutes", text="Football scores"),
        "not json",
        "{}",
        _claim(9004, "pubhealth", "banana"),
        _claim(9005, "pubhealth", "???"),
        _claim(9006, "scifact", "CONTRADICT,SUPPORT"),
        _claim(9007, "healthver", "maybe"),
    ]
    _write_raw(raw, corpus)
    assert _run_main(cfg, raw, seed=7) == 0
    s = _summary(raw)
    assert s["seed"] == 7
    assert s["total"] == TARGET_SIZE
    assert s["excluded_out_of_scope"] == 3
    assert s["excluded_invalid"] == 2
    assert s["excluded_unmapped_verdict"] == 4
    assert s["excluded_duplicates"] == 0
    strata = s["stratum_counts"]
    topics = s["topic_counts"]
    assert isinstance(strata, dict) and isinstance(topics, dict)
    assert sum(strata.values()) == TARGET_SIZE
    assert sum(topics.values()) == TARGET_SIZE
    assert set(topics) == {"supplements", "nutrition", "sleep", "exercise"}
    assert strata["scifact/mixed"] == 0
    assert s["licenses"] == {
        "pubhealth": {"license": "MIT", "redistributable": True},
        "scifact": {"license": "CC-BY-NC-2.0", "redistributable": False},
        "healthver": {"license": "research-only", "redistributable": False},
    }


def test_sampler_summary_counts_duplicates(cfg: Path) -> None:
    lines = [_claim(i, "scifact", "SUPPORT", text=f"Sleep claim {i % 3}") for i in range(7)]
    result = _sample(cfg, lines)
    assert len(result.candidates) == 3
    assert result.summary["excluded_duplicates"] == 4


def test_sampler_excludes_out_of_scope(cfg: Path) -> None:
    lines = [_claim(1, "pubhealth", "true", text="Football scores are up")]
    lines += [_claim(2, "pubhealth", "true", text="Sleep matters")]
    result = _sample(cfg, lines)
    assert [c.claim_id for c in result.candidates] == ["pubhealth-2"]
    assert result.summary["excluded_out_of_scope"] == 1


def test_sampler_recomputes_from_current_config(cfg: Path, raw: Path) -> None:
    before_raw = _raw_snapshot(raw)
    assert _run_main(cfg, raw) == 0
    first = (raw / CANDIDATE_FILE).read_bytes()
    first_rows = _candidates(raw)
    assert {r["topic"] for r in first_rows} == {"supplements", "nutrition", "sleep", "exercise"}
    assert {r["license"] for r in first_rows if r["source_dataset"] == "pubhealth"} == {"MIT"}

    topics = (cfg / "topics.yaml").read_text(encoding="utf-8")
    (cfg / "topics.yaml").write_text(
        topics.replace('["exercise", "workout"]', '["zzzz"]'), encoding="utf-8"
    )
    licenses = (cfg / "licenses.yaml").read_text(encoding="utf-8")
    (cfg / "licenses.yaml").write_text(
        licenses.replace(
            'pubhealth: { license: "MIT", redistributable: true }',
            'pubhealth: { license: "Other-1.0", redistributable: false }',
        ),
        encoding="utf-8",
    )
    assert _run_main(cfg, raw) == 0
    assert (raw / CANDIDATE_FILE).read_bytes() != first
    rows = _candidates(raw)
    assert len(rows) == TARGET_SIZE
    assert "exercise" not in {r["topic"] for r in rows}
    pub = [r for r in rows if r["source_dataset"] == "pubhealth"]
    assert pub
    assert {(r["license"], r["redistributable"]) for r in pub} == {("Other-1.0", False)}
    assert _summary(raw)["excluded_out_of_scope"] == 75
    assert _raw_snapshot(raw) == before_raw


def test_sampler_license_errors(cfg: Path, raw: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = cfg / "licenses.yaml"
    original = path.read_text(encoding="utf-8")
    # Missing entry for a source_dataset present in the raw files.
    path.write_text(
        "\n".join(ln for ln in original.splitlines() if not ln.startswith("scifact")),
        encoding="utf-8",
    )
    assert _run_main(cfg, raw) != 0
    assert "scifact" in capsys.readouterr().err
    assert _no_output(raw)
    # Entry present but invalid.
    path.write_text(
        original.replace(
            "redistributable: false }\npubhealth", 'redistributable: "no" }\npubhealth'
        ),
        encoding="utf-8",
    )
    assert _run_main(cfg, raw) != 0
    assert "scifact" in capsys.readouterr().err
    assert _no_output(raw)
    # Unparseable file.
    path.write_text("scifact: [unclosed\n", encoding="utf-8")
    assert _run_main(cfg, raw) != 0
    assert "licenses.yaml" in capsys.readouterr().err
    assert _no_output(raw)


def test_sampler_invalid_topics_yaml(
    cfg: Path, raw: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (cfg / "topics.yaml").write_text("topics: [oops\n", encoding="utf-8")
    assert _run_main(cfg, raw) != 0
    assert "topics.yaml" in capsys.readouterr().err
    assert _no_output(raw)
    (cfg / "topics.yaml").write_text("topics:\n  - name: astrology\n    keywords: [x]\n")
    assert _run_main(cfg, raw) != 0
    assert _no_output(raw)


def test_sampler_same_seed_same_output(cfg: Path, raw: Path) -> None:
    assert _run_main(cfg, raw, seed=5) == 0
    a = ((raw / CANDIDATE_FILE).read_bytes(), (raw / SUMMARY_FILE).read_bytes())
    assert _run_main(cfg, raw, seed=5) == 0
    b = ((raw / CANDIDATE_FILE).read_bytes(), (raw / SUMMARY_FILE).read_bytes())
    assert a == b


def test_sampler_different_seeds_can_differ(cfg: Path, raw: Path) -> None:
    assert _run_main(cfg, raw, seed=1) == 0
    a = _candidates(raw)
    assert _run_main(cfg, raw, seed=2) == 0
    b = _candidates(raw)
    assert [r["claim_id"] for r in a] != [r["claim_id"] for r in b]
    assert len(a) == len(b) == TARGET_SIZE


def test_sampler_maps_fact_check_records(cfg: Path) -> None:
    text, publisher, url = "Vitamin D cures all", "SomePub", "https://review.example/1"
    line = json.dumps(
        {"claim_text": text, "verdict": "Mostly False", "publisher": publisher, "url": url}
    )
    result = _sample(cfg, [line])
    assert len(result.candidates) == 1
    c = result.candidates[0]
    assert c.claim_id == fact_check_key(text, publisher, url)
    assert c.source_dataset == "fact_check_api"
    assert c.label_source == "verbatim"
    assert c.original_label == "Mostly False"
    assert c.source_url == url
    assert (c.license, c.redistributable) == ("Google-ToS", False)


def test_sampler_ignores_non_claim_files(cfg: Path, raw: Path) -> None:
    ignored = {
        "reddit_posts.jsonl": [_claim(8001, "reddit", "true", text="reddit sleep post")],
        "dsld_labels.jsonl": [_claim(8002, "dsld", "true", text="dsld vitamin d label")],
        "license_manifest.jsonl": [_claim(8003, "pubhealth", "true", text="manifest diet")],
        CANDIDATE_FILE: [_claim(8004, "pubhealth", "true", text="stale exercise candidate")],
    }
    _write_raw(raw, ignored)
    (raw / "reddit_posts.jsonl").write_bytes(b"\xff\xfe not even utf-8\n")
    assert _run_main(cfg, raw) == 0
    ids = {str(r["claim_id"]) for r in _candidates(raw)}
    assert not ids & {"reddit-8001", "dsld-8002", "pubhealth-8003", "pubhealth-8004"}
    s = _summary(raw)
    assert s["excluded_invalid"] == 0
    assert s["total"] == TARGET_SIZE


def test_claims_lacking_label_source_counted_invalid(cfg: Path) -> None:
    good = _claim(1, "pubhealth", "true", text="Sleep claim")
    missing = json.loads(_claim(2, "pubhealth", "true", text="Diet claim"))
    del missing["label_source"]
    bad = json.loads(_claim(3, "pubhealth", "true", text="Exercise claim"))
    bad["label_source"] = "guessed"
    result = _sample(cfg, [good, json.dumps(missing), json.dumps(bad)])
    assert result.summary["excluded_invalid"] == 2
    assert [c.claim_id for c in result.candidates] == ["pubhealth-1"]


# ----------------------------------------------------------------- Verdict_Config


@pytest.mark.parametrize(
    "body",
    [
        None,  # missing file
        "categories: [a\n",  # unparseable
        "categories: [a, a]\nlabels: {a: [x]}\n",  # repeated category
        "categories: [a]\nlabels: {b: [x]}\n",  # unknown category in labels
        "categories: [a]\nlabels: {a: [x]}\nweights: {pubhealth/b: 1}\n",  # unknown in weights
        "categories: [a, b]\nlabels: {a: [Some_Label], b: [some label]}\n",  # two categories
        "categories: [a]\nlabels: {a: [x]}\nweights: {pubhealth/a: 0}\n",
        "categories: [a]\nlabels: {a: [x]}\nweights: {pubhealth/a: -1}\n",
        "categories: [a]\nlabels: {a: [x]}\nweights: {pubhealth/a: heavy}\n",
    ],
)
def test_verdict_config_validation(cfg: Path, raw: Path, body: str | None) -> None:
    path = cfg / "verdicts.yaml"
    if body is None:
        path.unlink()
    else:
        path.write_text(body, encoding="utf-8")
    assert _run_main(cfg, raw) != 0
    assert _no_output(raw)
    with pytest.raises(VerdictConfigError, match="verdicts.yaml"):
        load_verdict_config(path)


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("NOT_ENOUGH_INFO", "unproven"),
        ("not enough info", "unproven"),
        ("  Not_Enough   Info ", "unproven"),
        ("CONTRADICT,SUPPORT", None),
    ],
)
def test_verdict_label_mapping_examples(label: str, expected: str | None) -> None:
    cfg = load_verdict_config(DEFAULT_CONFIG_DIR / "verdicts.yaml")
    assert cfg.category_for(label) == expected


def test_unmapped_label_counted_in_summary(cfg: Path) -> None:
    lines = [
        _claim(1, "scifact", "NOT_ENOUGH_INFO", text="Sleep claim one"),
        _claim(2, "scifact", "  Not_Enough   Info ", text="Sleep claim two"),
        _claim(3, "scifact", "CONTRADICT,SUPPORT", text="Sleep claim three"),
    ]
    result = _sample(cfg, lines)
    assert len(result.candidates) == 2
    assert result.summary["excluded_unmapped_verdict"] == 1
    counts = result.summary["stratum_counts"]
    assert isinstance(counts, dict)
    assert counts["scifact/unproven"] == 2


def test_sampler_weights_from_verdict_config(cfg: Path, raw: Path) -> None:
    assert _run_main(cfg, raw) == 0
    equal = _summary(raw)["stratum_counts"]
    assert isinstance(equal, dict)
    assert equal["pubhealth/supported"] == equal["scifact/supported"]
    path = cfg / "verdicts.yaml"
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            "weights: {}", "weights: {pubhealth/supported: 3}"
        ),
        encoding="utf-8",
    )
    assert _run_main(cfg, raw) == 0
    weighted = _summary(raw)["stratum_counts"]
    assert isinstance(weighted, dict)
    assert sum(weighted.values()) == TARGET_SIZE
    assert weighted["pubhealth/supported"] > equal["pubhealth/supported"]
    assert weighted["pubhealth/supported"] > weighted["scifact/supported"]


def test_sampler_recomputes_from_edited_verdicts(cfg: Path, raw: Path) -> None:
    before_raw = _raw_snapshot(raw)
    assert _run_main(cfg, raw) == 0
    first = _summary(raw)
    assert first["excluded_unmapped_verdict"] == 0
    path = cfg / "verdicts.yaml"
    path.write_text(
        path.read_text(encoding="utf-8").replace('    - "true"\n', ""), encoding="utf-8"
    )
    assert _run_main(cfg, raw) == 0
    second = _summary(raw)
    assert second["excluded_unmapped_verdict"] == PER_STRATUM
    assert all(r["original_label"] != "true" for r in _candidates(raw))
    assert second["total"] == TARGET_SIZE
    assert _raw_snapshot(raw) == before_raw


def test_run_returns_result_and_writes_files(cfg: Path, raw: Path) -> None:
    result = run(cfg, raw, 3)
    assert len(result.candidates) == TARGET_SIZE
    assert result.shortfall == 0
    assert (raw / CANDIDATE_FILE).exists()
