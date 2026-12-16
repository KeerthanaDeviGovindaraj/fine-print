"""Cross-script example tests (Req 1.4, 3.8, 8.1, 8.2, 8.8, 8.9, 11.1 to 11.4, 11.8, 12.11,
12.13, 12.18, 12.20).

Every script runs offline against the recorded fixtures through the runners of
``test_idempotent_rerun`` (no duplicated idempotency checks here). No network, no real keys.
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Callable, Iterator
from dataclasses import fields
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_idempotent_rerun import RUNNERS, JsonSession, _http, _load
from test_loaders import (
    DATASETS,
    RAW_FIELDS,
    FakeSession,
    assert_nothing_written,
    run_with_cli,
    sample_payload,
)
from test_reddit_scrub import FakeSession as AuthorsSession
from test_sampler import _corpus, _write_raw

from collect import dsld, fact_check, reddit
from collect.common.paths import DEFAULT_CONFIG_DIR
from collect.common.records import (
    CandidateRecord,
    ClaimRecord,
    FactCheckRecord,
    LabelIngredientRecord,
    LicenseManifestEntry,
    RedditPostRecord,
)
from collect.dsld import LABEL_URL, SEARCH_URL
from collect.reddit import ALLOWED_HOSTS, SOURCE_NAME, RedditClient
from collect.sampler import CANDIDATE_FILE, SUMMARY_FILE, TARGET_SIZE
from collect.sampler import main as sampler_main

MANIFEST = "license_manifest.jsonl"
# Script key to the source name written to the License_Manifest and named in errors.
SOURCES = {
    "scifact": "scifact",
    "pubhealth": "pubhealth",
    "healthver": "healthver",
    "fact_check": "fact_check_api",
    "dsld": "dsld",
    "reddit": "reddit",
}
ALL_SOURCE_LINES = {
    "scifact": 'scifact: {{ license: "{l}", redistributable: {r} }}',
    "pubhealth": 'pubhealth: {{ license: "{l}", redistributable: {r} }}',
    "healthver": 'healthver: {{ license: "{l}", redistributable: {r} }}',
    "fact_check_api": 'fact_check_api: {{ license: "{l}", redistributable: {r} }}',
    "dsld": 'dsld: {{ license: "{l}", redistributable: {r} }}',
    "reddit": 'reddit: {{ license: "{l}", redistributable: {r} }}',
}


@pytest.fixture(autouse=True)
def _fake_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOOGLE_FACT_CHECK_API_KEY", "fake-key-for-tests-only")
    monkeypatch.setenv("REDDIT_CLIENT_ID", "fake-client-id")
    monkeypatch.setenv("REDDIT_CLIENT_SECRET", "fake-client-secret")
    monkeypatch.setenv("REDDIT_USER_AGENT", "fine-print-tests/0.0")


@pytest.fixture
def cfg(tmp_path: Path, licenses_yaml: Path, topics_yaml: Path) -> Path:
    """Config dir with valid licenses, topics and the shipped verdicts."""
    shutil.copy(DEFAULT_CONFIG_DIR / "verdicts.yaml", licenses_yaml.parent / "verdicts.yaml")
    return licenses_yaml.parent


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _record_files(out_dir: Path) -> dict[str, bytes]:
    """Bytes of every output file except the License_Manifest (which holds timestamps)."""
    return {p.name: p.read_bytes() for p in sorted(out_dir.glob("*.jsonl")) if p.name != MANIFEST}


def _run_all(config_dir: Path, out_dir: Path) -> None:
    for run in RUNNERS.values():
        run(config_dir, out_dir)


def _licenses_text(omit: str | None = None, override: tuple[str, str, str] | None = None) -> str:
    lines = []
    for name, template in ALL_SOURCE_LINES.items():
        if name == omit:
            continue
        if override is not None and name == override[0]:
            lines.append(template.format(l=override[1], r=override[2]))
        else:
            lines.append(template.format(l="Test-License-1.0", r="false"))
    return "\n".join(lines) + "\n"


# --- test_rerun_after_config_change ----------------------------------------------------------


def test_rerun_after_config_change(tmp_path: Path, cfg: Path, raw_dir: Path) -> None:
    sampler_raw = tmp_path / "sampler_raw"
    _write_raw(sampler_raw, _corpus())
    sampler_argv = ["--config-dir", str(cfg), "--output-dir", str(sampler_raw), "--seed", "42"]

    _run_all(cfg, raw_dir)
    collected = _record_files(raw_dir)
    assert len(collected) == 6  # one records file per script
    corpus_before = {p.name: p.read_bytes() for p in sampler_raw.glob("*.jsonl")}
    assert sampler_main(sampler_argv) == 0
    first = (sampler_raw / CANDIDATE_FILE).read_bytes()
    first_rows = _jsonl(sampler_raw / CANDIDATE_FILE)
    assert {r["topic"] for r in first_rows} == {"supplements", "nutrition", "sleep", "exercise"}
    assert any(r["original_label"] == "true" for r in first_rows)

    # Edit all three config files: topic keywords, license values, verdict label mapping.
    topics = (cfg / "topics.yaml").read_text(encoding="utf-8")
    (cfg / "topics.yaml").write_text(
        topics.replace('["exercise", "workout"]', '["zzzz"]'), encoding="utf-8"
    )
    licenses = (cfg / "licenses.yaml").read_text(encoding="utf-8")
    edited = licenses.replace(
        'pubhealth: { license: "MIT", redistributable: true }',
        'pubhealth: { license: "Other-1.0", redistributable: false }',
    )
    assert edited != licenses
    (cfg / "licenses.yaml").write_text(edited, encoding="utf-8")
    verdicts = (cfg / "verdicts.yaml").read_text(encoding="utf-8")
    without_true = verdicts.replace('    - "true"\n', "")
    assert without_true != verdicts
    (cfg / "verdicts.yaml").write_text(without_true, encoding="utf-8")

    # Collection reruns leave the raw records byte-identical.
    _run_all(cfg, raw_dir)
    assert _record_files(raw_dir) == collected

    # The Sampler output follows the edited config without touching its raw inputs.
    assert sampler_main(sampler_argv) == 0
    assert (sampler_raw / CANDIDATE_FILE).read_bytes() != first
    rows = _jsonl(sampler_raw / CANDIDATE_FILE)
    summary = json.loads((sampler_raw / SUMMARY_FILE).read_text(encoding="utf-8"))
    assert len(rows) == TARGET_SIZE
    assert "exercise" not in {r["topic"] for r in rows}
    assert all(r["original_label"] != "true" for r in rows)
    pubhealth = [r for r in rows if r["source_dataset"] == "pubhealth"]
    assert pubhealth
    assert {(r["license"], r["redistributable"]) for r in pubhealth} == {("Other-1.0", False)}
    assert summary["excluded_out_of_scope"] > 0
    assert summary["excluded_unmapped_verdict"] > 0
    assert {p.name: p.read_bytes() for p in sampler_raw.glob("*.jsonl")} == {
        **corpus_before,
        CANDIDATE_FILE: (sampler_raw / CANDIDATE_FILE).read_bytes(),
    }


# --- test_collection_scripts_succeed_with_invalid_topic_config ---------------------------------


INVALID_CONFIGS = {
    "topics_unparseable": {"topics.yaml": "topics: [unclosed\n"},
    "topics_missing_topic": {"topics.yaml": "topics:\n  - name: sleep\n    keywords: [sleep]\n"},
    "topics_deleted": {"topics.yaml": None},
    "verdicts_unparseable": {"verdicts.yaml": "categories: {unclosed\n"},
    "verdicts_deleted": {"verdicts.yaml": None},
    "both_invalid": {"topics.yaml": ":::\n", "verdicts.yaml": "- not\n- a mapping\n"},
}


@pytest.mark.parametrize("variant", sorted(INVALID_CONFIGS))
def test_collection_scripts_succeed_with_invalid_topic_config(
    variant: str, tmp_path: Path, cfg: Path, raw_dir: Path
) -> None:
    baseline_dir = tmp_path / "baseline"
    baseline_dir.mkdir()
    _run_all(cfg, baseline_dir)

    for name, body in INVALID_CONFIGS[variant].items():
        if body is None:
            (cfg / name).unlink()
        else:
            (cfg / name).write_text(body, encoding="utf-8")

    for script, run in RUNNERS.items():  # each runner asserts exit status 0 for the clients
        run(cfg, raw_dir)
        assert any(raw_dir.glob("*.jsonl")), script

    assert _record_files(raw_dir) == _record_files(baseline_dir)
    manifest = _jsonl(raw_dir / MANIFEST)
    assert {e["source"] for e in manifest} == set(SOURCES.values())


@pytest.mark.parametrize("dataset", DATASETS)
def test_loader_cli_succeeds_with_invalid_topic_and_verdict_config(
    dataset: str, cfg: Path, raw_dir: Path
) -> None:
    (cfg / "topics.yaml").write_text("topics: [unclosed\n", encoding="utf-8")
    (cfg / "verdicts.yaml").write_text("categories: {unclosed\n", encoding="utf-8")
    session = FakeSession(sample_payload(dataset).routes)

    assert run_with_cli(dataset, cfg, raw_dir, session) == 0
    assert (raw_dir / f"{dataset}.jsonl").exists()


# --- test_license_missing_for_each_source ------------------------------------------------------


Invoker = Callable[[Path, Path, pytest.MonkeyPatch], tuple[int, list[str]]]


def _invoke_loader(dataset: str) -> Invoker:
    def invoke(config_dir: Path, out_dir: Path, mp: pytest.MonkeyPatch) -> tuple[int, list[str]]:
        session = FakeSession(sample_payload(dataset).routes)
        return run_with_cli(dataset, config_dir, out_dir, session), session.calls

    return invoke


def _invoke_fact_check(
    config_dir: Path, out_dir: Path, mp: pytest.MonkeyPatch
) -> tuple[int, list[str]]:
    session = JsonSession(lambda url: _load("fact_check", "success_200.json"))
    mp.setattr(
        fact_check,
        "build_http_client",
        lambda **kw: _http(fact_check.SOURCE, [fact_check.API_HOST], session),
    )
    argv = ["--config-dir", str(config_dir), "--output-dir", str(out_dir), "--term", "detox"]
    return fact_check.main(argv), ["request"] * session.calls


def _invoke_dsld(config_dir: Path, out_dir: Path, mp: pytest.MonkeyPatch) -> tuple[int, list[str]]:
    session = JsonSession(lambda url: _load("dsld", "success_200.json"))
    mp.setattr(
        dsld,
        "build_http_client",
        lambda **kw: _http("dsld", [dsld.API_HOST], session),
    )
    argv = ["--config-dir", str(config_dir), "--output-dir", str(out_dir), "--query", "zinc"]
    assert SEARCH_URL and LABEL_URL
    return dsld.main(argv), ["request"] * session.calls


def _invoke_reddit(
    config_dir: Path, out_dir: Path, mp: pytest.MonkeyPatch
) -> tuple[int, list[str]]:
    session = JsonSession(lambda url: _load("reddit", "token.json"))
    mp.setattr(
        reddit,
        "HttpClient",
        lambda source, hosts, limiter, retry: _http(SOURCE_NAME, ALLOWED_HOSTS, session),
    )
    argv = [
        "--enable",
        "--subreddit",
        "supplements",
        "--config-dir",
        str(config_dir),
        "--output-dir",
        str(out_dir),
    ]
    return reddit.main(argv), ["request"] * session.calls


INVOKERS: dict[str, Invoker] = {
    "scifact": _invoke_loader("scifact"),
    "pubhealth": _invoke_loader("pubhealth"),
    "healthver": _invoke_loader("healthver"),
    "fact_check": _invoke_fact_check,
    "dsld": _invoke_dsld,
    "reddit": _invoke_reddit,
}


@pytest.mark.parametrize("script", sorted(INVOKERS))
def test_license_missing_for_each_source(
    script: str,
    tmp_path: Path,
    raw_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = SOURCES[script]
    config_dir = tmp_path / "cfg"
    config_dir.mkdir()
    licenses = config_dir / "licenses.yaml"

    # Entry missing: non-zero exit, error names the source, no request, no record.
    licenses.write_text(_licenses_text(omit=source), encoding="utf-8")
    code, requests_sent = INVOKERS[script](config_dir, raw_dir, monkeypatch)
    assert code != 0
    assert source in capsys.readouterr().err
    assert requests_sent == []
    assert_nothing_written(raw_dir)

    # Malformed entry (non-boolean redistributable) is treated the same way.
    licenses.write_text(
        _licenses_text(override=(source, "Test-License-1.0", '"yes"')), encoding="utf-8"
    )
    code, requests_sent = INVOKERS[script](config_dir, raw_dir, monkeypatch)
    assert code != 0
    assert source in capsys.readouterr().err
    assert requests_sent == []
    assert_nothing_written(raw_dir)

    # Entry present: the manifest carries the configured license and redistributable flag.
    licenses.write_text(
        _licenses_text(override=(source, "Configured-License-9.9", "true")), encoding="utf-8"
    )
    RUNNERS[script](config_dir, raw_dir)
    entries = [e for e in _jsonl(raw_dir / MANIFEST) if e["source"] == source]
    assert entries
    for entry in entries:
        assert entry["license"] == "Configured-License-9.9"
        assert entry["redistributable"] is True


# --- test_no_identity_or_media_fields_in_outputs ------------------------------------------------


FORBIDDEN_KEY_PARTS = (
    "author",
    "username",
    "user_name",
    "claimant",
    "flair",
    "profile",
    "media",
    "thumbnail",
    "image",
    "video",
    "article",
    "body",
    "selftext",
    "html",
)
MENTION = re.compile(r"(?:^|[^A-Za-z0-9])/?u/[A-Za-z0-9_-]+", re.IGNORECASE)


def _walk(value: object) -> Iterator[tuple[str, object]]:
    """Yield (key, value) for every mapping entry, plus ("", str) for every string value."""
    if isinstance(value, dict):
        for key, inner in value.items():
            yield str(key), inner
            yield from _walk(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _walk(inner)
    elif isinstance(value, str):
        yield "", value


def _scan_output(path: Path) -> None:
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        where = f"{path.name}:{number}"
        for key, value in _walk(json.loads(line)):
            lowered = key.lower()
            assert not any(part in lowered for part in FORBIDDEN_KEY_PARTS), f"{where}: {key}"
            if isinstance(value, str):
                assert not MENTION.search(value), f"{where}: u/ mention in {value!r}"


def test_no_identity_or_media_fields_in_outputs(tmp_path: Path, cfg: Path, raw_dir: Path) -> None:
    _run_all(cfg, raw_dir)

    # Reddit again on posts that carry author fields and u/ mentions in the source data.
    authors_dir = tmp_path / "authors"
    authors_dir.mkdir()
    reddit_http = _http(SOURCE_NAME, ALLOWED_HOSTS, AuthorsSession())
    RedditClient(
        reddit_http,
        subreddits=["supplements"],
        output_dir=authors_dir,
        config_dir=cfg,
        now=lambda: datetime(2024, 6, 15, tzinfo=UTC),
    ).run()

    # Sampler outputs (candidate set and summary).
    sampler_raw = tmp_path / "sampler_raw"
    _write_raw(sampler_raw, _corpus())
    assert sampler_main(["--config-dir", str(cfg), "--output-dir", str(sampler_raw)]) == 0

    scanned: set[str] = set()
    for directory in (raw_dir, authors_dir, sampler_raw):
        for path in sorted(directory.iterdir()):
            if path.name in (SUMMARY_FILE,) or path.name.endswith(".json"):
                summary = json.loads(path.read_text(encoding="utf-8"))
                for key, value in _walk(summary):
                    assert not any(p in key.lower() for p in FORBIDDEN_KEY_PARTS), key
                    if isinstance(value, str):
                        assert not MENTION.search(value), value
            else:
                _scan_output(path)
            scanned.add(f"{directory.name}/{path.name}")

    names = {s.split("/", 1)[1] for s in scanned}
    assert {
        "scifact.jsonl",
        "pubhealth.jsonl",
        "healthver.jsonl",
        "fact_check.jsonl",
        "dsld_labels.jsonl",
        "reddit_posts.jsonl",
        MANIFEST,
        CANDIDATE_FILE,
        SUMMARY_FILE,
    } <= names
    assert "[user]" in (authors_dir / "reddit_posts.jsonl").read_text(encoding="utf-8")


# --- test_exact_field_sets -----------------------------------------------------------------------


def _names(record_type: type) -> set[str]:
    return {f.name for f in fields(record_type)}


def test_exact_field_sets(tmp_path: Path, cfg: Path, raw_dir: Path) -> None:
    _run_all(cfg, raw_dir)

    claim_fields = {
        "claim_id",
        "claim_text",
        "source_dataset",
        "source_url",
        "original_label",
        "label_source",
    }
    assert RAW_FIELDS == claim_fields == _names(ClaimRecord)
    for dataset, label_source in (
        ("scifact", "derived"),
        ("pubhealth", "verbatim"),
        ("healthver", "verbatim"),
    ):
        rows = _jsonl(raw_dir / f"{dataset}.jsonl")
        assert rows
        for row in rows:
            assert set(row) == claim_fields
            assert row["label_source"] == label_source

    fact_check_fields = {"claim_text", "verdict", "publisher", "url", "search_term"}
    assert fact_check_fields == _names(FactCheckRecord)
    rows = _jsonl(raw_dir / "fact_check.jsonl")
    assert rows
    assert all(set(row) == fact_check_fields for row in rows)

    ingredient_fields = {
        "product_id",
        "ingredient",
        "amount",
        "unit",
        "unit_raw",
        "amount_disclosed",
    }
    assert ingredient_fields == _names(LabelIngredientRecord)
    rows = _jsonl(raw_dir / "dsld_labels.jsonl")
    assert rows
    assert all(set(row) == ingredient_fields for row in rows)
    assert all(isinstance(row["amount_disclosed"], bool) for row in rows)

    reddit_fields = {"post_id", "text", "subreddit", "created_date"}
    assert reddit_fields == _names(RedditPostRecord)
    rows = _jsonl(raw_dir / "reddit_posts.jsonl")
    assert rows
    assert all(set(row) == reddit_fields for row in rows)

    manifest_fields = {
        "file",
        "source",
        "license",
        "redistributable",
        "url",
        "sha256",
        "downloaded_at",
    }
    assert manifest_fields == _names(LicenseManifestEntry)
    entries = _jsonl(raw_dir / MANIFEST)
    assert {e["source"] for e in entries} == set(SOURCES.values())
    for entry in entries:
        assert set(entry) <= manifest_fields
        assert {"file", "source", "license", "redistributable"} <= set(entry)
        if entry["source"] in DATASETS:
            assert set(entry) == manifest_fields

    candidate_fields = claim_fields | {"topic", "license", "redistributable"}
    assert candidate_fields == _names(CandidateRecord)
    sampler_raw = tmp_path / "sampler_raw"
    _write_raw(sampler_raw, _corpus())
    assert sampler_main(["--config-dir", str(cfg), "--output-dir", str(sampler_raw)]) == 0
    rows = _jsonl(sampler_raw / CANDIDATE_FILE)
    assert len(rows) == TARGET_SIZE
    assert all(set(row) == candidate_fields for row in rows)
