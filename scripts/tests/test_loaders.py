"""Dataset loader tests with synthetic fixtures (Req 1.1 to 1.32, 3.8, 12.x).

No network: a fake session replays bytes through the injectable ``HttpClient``; archives are built
in the tests from the synthetic files under ``fixtures/{scifact,pubhealth,healthver}``.
"""

from __future__ import annotations

import hashlib
import inspect
import io
import json
import logging
import re
import tarfile
import zipfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import pytest
import requests

from collect.common.dataset_loader import (
    BaseDatasetLoader,
    DatasetDownloadError,
    DatasetParseError,
    LocalFileError,
    SkipCounts,
    SourceFile,
    parse_delimited_rows,
    run_cli,
)
from collect.common.hosts import ALLOWED_MIRROR_HOSTS, DisallowedHostError, host_of
from collect.common.http import HttpClient
from collect.common.ids import derive_claim_id
from collect.common.license_config import LicenseConfigError
from collect.common.rate_limiter import RateLimiter
from collect.common.retry import RetryPolicy
from collect.healthver import FILE_NAMES as HEALTHVER_FILES
from collect.healthver import MIRROR_BASE, RAW_BASE, HealthverLoader
from collect.healthver import main as healthver_main
from collect.pubhealth import PRIMARY_URL as PUBHEALTH_URL
from collect.pubhealth import PubhealthLoader, undocumented_label_counts
from collect.pubhealth import main as pubhealth_main
from collect.scifact import ARCHIVE_URL, ScifactLoader, derive_scifact_label
from collect.scifact import main as scifact_main

FIXTURES = Path(__file__).parent / "fixtures"
RAW_FIELDS = {
    "claim_id",
    "claim_text",
    "source_dataset",
    "source_url",
    "original_label",
    "label_source",
}
DATASETS = ("scifact", "pubhealth", "healthver")
MAINS: dict[str, Callable[[list[str]], int]] = {
    "scifact": scifact_main,
    "pubhealth": pubhealth_main,
    "healthver": healthver_main,
}
ISO_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


# --- fakes and builders -------------------------------------------------------------------


class FakeResponse:
    def __init__(self, status_code: int, content: bytes) -> None:
        self.status_code = status_code
        self.content = content
        self.headers: dict[str, str] = {}


class FakeSession:
    """Serves ``routes`` (URL to bytes); every other URL answers 404. Counts requests."""

    def __init__(self, routes: Mapping[str, bytes]) -> None:
        self.routes = dict(routes)
        self.calls: list[str] = []

    def request(self, method: str, url: str, **kwargs: object) -> FakeResponse:
        self.calls.append(url)
        if url in self.routes:
            return FakeResponse(200, self.routes[url])
        return FakeResponse(404, b"")


def _fixture(*parts: str) -> bytes:
    return FIXTURES.joinpath(*parts).read_bytes()


def make_tar(
    train: bytes, dev: bytes, test: bytes = b'{"id": 99, "claim": "Test claim."}\n'
) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, payload in (
            ("claims_train.jsonl", train),
            ("claims_dev.jsonl", dev),
            ("claims_test.jsonl", test),
        ):
            info = tarfile.TarInfo(f"data/{name}")
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
    return buffer.getvalue()


def make_zip(train: bytes, dev: bytes, test: bytes) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("PUBHEALTH/train.tsv", train)
        archive.writestr("PUBHEALTH/dev.tsv", dev)
        archive.writestr("PUBHEALTH/test.tsv", test)
    return buffer.getvalue()


@dataclass
class Payload:
    """Source_File contents of one dataset: by download URL and by Source_File name."""

    routes: dict[str, bytes] = field(default_factory=dict)
    local: dict[str, bytes] = field(default_factory=dict)
    records: int = 0
    skipped: int = 0


def sample_payload(dataset: str) -> Payload:
    if dataset == "scifact":
        train, dev = (
            _fixture("scifact", "sample_train.jsonl"),
            _fixture("scifact", "sample_dev.jsonl"),
        )
        return Payload(
            {ARCHIVE_URL: make_tar(train, dev)},
            {"claims_train.jsonl": train, "claims_dev.jsonl": dev},
            records=5,
            skipped=1,
        )
    if dataset == "pubhealth":
        archive = make_zip(
            _fixture("pubhealth", "sample_train.tsv"),
            _fixture("pubhealth", "sample_dev.tsv"),
            _fixture("pubhealth", "sample_test.tsv"),
        )
        return Payload({PUBHEALTH_URL: archive}, {"PUBHEALTH.zip": archive}, records=10, skipped=2)
    files = {name: _fixture("healthver", name) for name in HEALTHVER_FILES}
    return Payload({RAW_BASE + n: b for n, b in files.items()}, dict(files), records=6, skipped=1)


def corrupt_payload(dataset: str) -> Payload:
    if dataset == "scifact":
        bad = _fixture("scifact", "corrupt.jsonl")
        good = _fixture("scifact", "sample_dev.jsonl")
        return Payload(
            {ARCHIVE_URL: make_tar(bad, good)},
            {"claims_train.jsonl": bad, "claims_dev.jsonl": good},
        )
    if dataset == "pubhealth":
        bad = _fixture("pubhealth", "corrupt.tsv")
        return Payload({PUBHEALTH_URL: bad}, {"PUBHEALTH.zip": bad})
    files = {name: _fixture("healthver", name) for name in HEALTHVER_FILES}
    files["healthver_dev.csv"] = _fixture("healthver", "corrupt.csv")
    return Payload({RAW_BASE + n: b for n, b in files.items()}, files)


def make_http(loader: BaseDatasetLoader, session: FakeSession) -> HttpClient:
    allowed = set(ALLOWED_MIRROR_HOSTS) | {host_of(s.primary_url) for s in loader.source_files}
    return HttpClient(
        loader.dataset_name,
        allowed,
        RateLimiter({loader.dataset_name: 100}, sleep=lambda s: None),
        RetryPolicy(sleep=lambda s: None),
        session=session,  # type: ignore[arg-type]
    )


def make_loader(
    dataset: str,
    config_dir: Path,
    out_dir: Path,
    session: FakeSession,
    from_files: Mapping[str, Path] | None = None,
    **kwargs: object,
) -> BaseDatasetLoader:
    classes = {"scifact": ScifactLoader, "pubhealth": PubhealthLoader, "healthver": HealthverLoader}
    loader = classes[dataset](config_dir, out_dir, from_files, **kwargs)  # type: ignore[arg-type]
    loader._http = make_http(loader, session)
    return loader


def run_with_cli(
    dataset: str,
    config_dir: Path,
    out_dir: Path,
    session: FakeSession,
    from_paths: list[Path] | None = None,
) -> int:
    argv = ["--config-dir", str(config_dir), "--output-dir", str(out_dir)]
    for path in from_paths or []:
        argv += ["--from-file", str(path)]
    return run_cli(
        "test",
        lambda c, o, f: make_loader(dataset, c, o, session, f),
        argv,
    )


def read_records(out_dir: Path, dataset: str) -> list[dict]:
    path = out_dir / f"{dataset}.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def read_manifest(out_dir: Path) -> list[dict]:
    path = out_dir / "license_manifest.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def assert_nothing_written(out_dir: Path) -> None:
    assert list(out_dir.iterdir()) == []


def write_local(tmp_path: Path, payload: Payload) -> list[Path]:
    local_dir = tmp_path / "local"
    local_dir.mkdir()
    paths = []
    for name, data in payload.local.items():
        (local_dir / name).write_bytes(data)
        paths.append(local_dir / name)
    return paths


@pytest.fixture
def config_dir(licenses_yaml: Path) -> Path:
    return licenses_yaml.parent


# --- records written, labels, skipping ---------------------------------------------------------


def _assert_dataset_records(dataset: str, out_dir: Path, expected_count: int) -> list[dict]:
    records = read_records(out_dir, dataset)
    assert len(records) == expected_count
    assert len({r["claim_id"] for r in records}) == expected_count
    for record in records:
        assert set(record) == RAW_FIELDS
        assert all(isinstance(v, str) and v for v in record.values())
        assert record["source_dataset"] == dataset
        assert record["claim_id"].startswith(f"{dataset}:")
    return records


def test_scifact_loader_writes_records(config_dir: Path, raw_dir: Path) -> None:
    payload = sample_payload("scifact")
    session = FakeSession(payload.routes)

    result = make_loader("scifact", config_dir, raw_dir, session).run()

    assert session.calls == [ARCHIVE_URL]  # one archive download for both Source_Files
    assert result.written == 5
    records = _assert_dataset_records("scifact", raw_dir, 5)
    assert {r["label_source"] for r in records} == {"derived"}
    assert {r["source_url"] for r in records} == {ARCHIVE_URL}


def test_pubhealth_loader_writes_records(config_dir: Path, raw_dir: Path) -> None:
    session = FakeSession(sample_payload("pubhealth").routes)

    make_loader("pubhealth", config_dir, raw_dir, session).run()

    records = _assert_dataset_records("pubhealth", raw_dir, 10)  # train, dev and test splits
    assert {r["label_source"] for r in records} == {"verbatim"}
    assert {r["source_url"] for r in records} == {PUBHEALTH_URL}
    by_id = {r["claim_id"]: r for r in records}
    assert by_id[derive_claim_id("pubhealth", "3001")]["claim_text"] == (
        "Synthetic pubhealth claim five."
    )


def test_pubhealth_logs_undocumented_label_counts(
    config_dir: Path, raw_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    session = FakeSession(sample_payload("pubhealth").routes)
    with caplog.at_level(logging.INFO):
        result = make_loader("pubhealth", config_dir, raw_dir, session).run()
    # The empty label is skipped (empty_label), so only kept rows are counted, sorted by label.
    expected = {" mixture": 1, "True": 1, "Unproven": 1, "snopes": 2}
    assert result.label_counts == expected
    assert run_report_lines(caplog, "pubhealth undocumented_labels") == [
        f"pubhealth undocumented_labels {expected}"
    ]
    assert warnings_logged(caplog) == []


def run_report_lines(caplog: pytest.LogCaptureFixture, prefix: str) -> list[str]:
    return [m for m in caplog.messages if m.startswith(prefix)]


def warnings_logged(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]


PUBHEALTH_HEADER = "claim_id\tclaim\texplanation\tlabel\n"
PUBHEALTH_TEST_HEADER = "\tclaim_id\tclaim\texplanation\tlabel\n"


def pubhealth_zip(train: bytes, dev: bytes | None = None, test: bytes | None = None) -> bytes:
    """A PUBHEALTH archive; splits not given hold only the header."""
    return make_zip(
        train,
        PUBHEALTH_HEADER.encode() if dev is None else dev,
        PUBHEALTH_TEST_HEADER.encode() if test is None else test,
    )


def test_pubhealth_quoted_tab_and_newline_one_row(config_dir: Path, raw_dir: Path) -> None:
    archive = pubhealth_zip(_fixture("pubhealth", "quoted_fields.tsv"))

    loader = make_loader("pubhealth", config_dir, raw_dir, FakeSession({PUBHEALTH_URL: archive}))
    outcome = loader.run()

    texts = {r["claim_id"]: r["claim_text"] for r in read_records(raw_dir, "pubhealth")}
    # The quoted field with an embedded tab and newline stays in one row, intact.
    assert texts[derive_claim_id("pubhealth", "5001")] == (
        "Quoted claim with a tab:\there and a\nnewline inside."
    )
    # A stray quote inside an unquoted field is literal and does not swallow the next rows.
    assert texts[derive_claim_id("pubhealth", "5004")] == 'Claim with a stray "quote inside.'
    assert derive_claim_id("pubhealth", "5002") in texts
    # The row with the wrong column count is skipped and counted, not an exception.
    assert derive_claim_id("pubhealth", "5003") not in texts
    assert outcome.written == 3
    assert outcome.skips == SkipCounts(malformed_row=1)
    assert outcome.skipped_rows == 1


def test_pubhealth_parser_does_not_use_unquoted_splitting() -> None:
    source = inspect.getsource(PubhealthLoader.parse) + inspect.getsource(parse_delimited_rows)
    assert "QUOTE_NONE" not in source
    assert "quoting=" not in source  # default quoting (QUOTE_MINIMAL) with quotechar '"'


def test_pubhealth_rows_missing_required_columns_are_malformed_not_fatal(
    config_dir: Path, raw_dir: Path
) -> None:
    # Header fine, one row too wide and one too narrow: both counted, the good row is kept.
    train = PUBHEALTH_HEADER + "7001\tGood claim.\tNote.\ttrue\n7002\ttoo\tmany\tcolumns\there\tx\n"
    train += "7003\n"
    result = make_loader(
        "pubhealth",
        config_dir,
        raw_dir,
        FakeSession({PUBHEALTH_URL: pubhealth_zip(train.encode())}),
    ).run()
    assert result.written == 1
    assert result.skips == SkipCounts(malformed_row=2)


def test_pubhealth_run_report_labels_and_split_counts(
    config_dir: Path, raw_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    archive = pubhealth_zip(
        _fixture("pubhealth", "undocumented_labels.tsv"),
        dev=(PUBHEALTH_HEADER + "7001\tDev claim.\tNote.\tunproven\n").encode(),
    )
    session = FakeSession({PUBHEALTH_URL: archive})

    with caplog.at_level(logging.INFO):
        code = run_cli(
            "test",
            lambda c, o, f: make_loader(
                "pubhealth", c, o, session, f, expected_rows={"train": 8, "dev": 1, "test": 0}
            ),
            ["--config-dir", str(config_dir), "--output-dir", str(raw_dir)],
        )

    assert code == 0  # a difference to the expected rows does not change the exit status
    assert run_report_lines(caplog, "pubhealth undocumented_labels") == [
        "pubhealth undocumented_labels {'False': 1, 'banana': 2, 'snopes': 1}"
    ]
    assert run_report_lines(caplog, "pubhealth written_per_file") == [
        "pubhealth written_per_file train=5 dev=1 test=0"
    ]
    assert run_report_lines(caplog, "pubhealth expected_rows") == [
        "pubhealth expected_rows train: written+skipped=6 expected=8 difference=-2",
        "pubhealth expected_rows dev: written+skipped=1 expected=1 difference=+0",
        "pubhealth expected_rows test: written+skipped=0 expected=0 difference=+0",
    ]
    assert len(read_records(raw_dir, "pubhealth")) == 6


def _skip_payload(dataset: str) -> tuple[dict[str, bytes], str]:
    """Source bytes with one row of each skip reason that applies, and the exact Skip_Summary."""
    if dataset == "pubhealth":
        train = (
            PUBHEALTH_HEADER
            + "1\tGood claim.\tNote.\ttrue\n"
            + "2\tClaim with a whitespace-only label.\tNote.\t  \n"
            + "3\t   \tNote.\ttrue\n"
            + "4\tWrong column count.\ttrue\n"
        )
        routes = {PUBHEALTH_URL: pubhealth_zip(train.encode())}
        return routes, "pubhealth skipped_rows=3 empty_label=1 empty_claim_text=1 malformed_row=1"
    if dataset == "healthver":
        files = {name: _fixture("healthver", name) for name in HEALTHVER_FILES}
        files["healthver_train.csv"] = (
            b"id,evidence,claim,label,topic_ip,question\n"
            b"1,e,Good claim.,Supports,1,q\n"
            b"2,e,Claim with a whitespace-only label.,   ,1,q\n"
            b"3,e,   ,Supports,1,q\n"
            b"4,e,Wrong column count.\n"
        )
        routes = {RAW_BASE + n: b for n, b in files.items()}
        # The sample dev file adds one blank-claim row (empty_claim_text).
        return routes, "healthver skipped_rows=4 empty_label=1 empty_claim_text=2 malformed_row=1"
    train = (
        b'{"id": 1, "claim": "Good claim.", "evidence": {}}\n'
        b'{"id": 2, "claim": "   ", "evidence": {}}\n'
        b'{"id": 3, "evidence": {}}\n'
    )
    dev = b'{"id": 4, "claim": "Another good claim.", "evidence": {}}\n'
    return (
        {ARCHIVE_URL: make_tar(train, dev)},
        "scifact skipped_rows=2 empty_label=0 empty_claim_text=1 malformed_row=1",
    )


@pytest.mark.parametrize("dataset", DATASETS)
def test_loader_skip_reasons_and_single_report_line(
    dataset: str, config_dir: Path, raw_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    routes, expected_line = _skip_payload(dataset)

    with caplog.at_level(logging.INFO):
        result = make_loader(dataset, config_dir, raw_dir, FakeSession(routes)).run()

    # Exactly one Skip_Summary line, in the fixed format with every reason shown.
    assert run_report_lines(caplog, f"{dataset} skipped_rows=") == [expected_line]
    counts = dict(re.findall(r"(\w+)=(\d+)", expected_line))
    assert result.skipped_rows == int(counts["skipped_rows"]) == result.skips.total
    assert result.skips == SkipCounts(
        empty_label=int(counts["empty_label"]),
        empty_claim_text=int(counts["empty_claim_text"]),
        malformed_row=int(counts["malformed_row"]),
    )
    # No per-row warning for any skipped row.
    assert warnings_logged(caplog) == []
    assert not any("skipping row" in m for m in caplog.messages)


def test_loader_summary_shows_zero_counts(
    config_dir: Path, raw_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    train = (PUBHEALTH_HEADER + "1\tGood claim.\tNote.\ttrue\n").encode()
    session = FakeSession({PUBHEALTH_URL: pubhealth_zip(train)})
    with caplog.at_level(logging.INFO):
        result = make_loader("pubhealth", config_dir, raw_dir, session).run()
    assert run_report_lines(caplog, "pubhealth skipped_rows=") == [
        "pubhealth skipped_rows=0 empty_label=0 empty_claim_text=0 malformed_row=0"
    ]
    assert result.skipped_rows == 0
    assert result.written_per_file == {"train": 1, "dev": 0, "test": 0}


def test_pubhealth_split_counts_for_sample(config_dir: Path, raw_dir: Path) -> None:
    session = FakeSession(sample_payload("pubhealth").routes)
    result = make_loader("pubhealth", config_dir, raw_dir, session).run()
    assert result.written_per_file == {"train": 6, "dev": 3, "test": 1}
    assert result.skipped_per_file == {"train": 1, "dev": 1, "test": 0}
    assert result.skips == SkipCounts(empty_label=1, empty_claim_text=1)


def test_pubhealth_documented_labels_not_counted() -> None:
    rows: list[dict[str, str | None]] = [
        {"label": "true"},
        {"label": "false"},
        {"label": "mixture"},
        {"label": "unproven"},
    ]
    assert undocumented_label_counts(rows) == {}
    assert undocumented_label_counts([*rows, {"label": None}, {"label": "x"}]) == {
        "<empty>": 1,
        "x": 1,
    }


def test_healthver_loader_writes_records(config_dir: Path, raw_dir: Path) -> None:
    session = FakeSession(sample_payload("healthver").routes)

    make_loader("healthver", config_dir, raw_dir, session).run()

    records = _assert_dataset_records("healthver", raw_dir, 6)
    assert {r["label_source"] for r in records} == {"verbatim"}
    comma = next(r for r in records if r["claim_id"] == derive_claim_id("healthver", "1"))
    assert comma["claim_text"] == "Synthetic claim, with a comma."


def test_loader_original_label_verbatim(config_dir: Path, raw_dir: Path, tmp_path: Path) -> None:
    session = FakeSession(sample_payload("pubhealth").routes)
    make_loader("pubhealth", config_dir, raw_dir, session).run()
    labels = {r["claim_id"]: r["original_label"] for r in read_records(raw_dir, "pubhealth")}
    assert labels == {
        derive_claim_id("pubhealth", "1001"): "true",
        derive_claim_id("pubhealth", "1002"): "false",
        derive_claim_id("pubhealth", "1003"): "mixture",
        derive_claim_id("pubhealth", "2001"): "unproven",
        derive_claim_id("pubhealth", "3001"): "true",
        # Labels outside the four documented values are kept byte-for-byte (Req 1.6).
        derive_claim_id("pubhealth", "1004"): "True",
        derive_claim_id("pubhealth", "1005"): "snopes",
        derive_claim_id("pubhealth", "1006"): " mixture",
        derive_claim_id("pubhealth", "2003"): "Unproven",
        derive_claim_id("pubhealth", "2004"): "snopes",
    }
    assert {r["label_source"] for r in read_records(raw_dir, "pubhealth")} == {"verbatim"}

    out = tmp_path / "hv"
    out.mkdir()
    session = FakeSession(sample_payload("healthver").routes)
    make_loader("healthver", config_dir, out, session).run()
    labels = {r["claim_id"]: r["original_label"] for r in read_records(out, "healthver")}
    # Odd case and surrounding whitespace survive untouched.
    assert labels == {
        derive_claim_id("healthver", "1"): "Supports",
        derive_claim_id("healthver", "2"): "Refutes",
        derive_claim_id("healthver", "3"): "Neutral",
        derive_claim_id("healthver", "4"): "SUPPORTS",
        derive_claim_id("healthver", "5"): " Refutes ",
        derive_claim_id("healthver", "7"): "supports",
    }


def test_derive_scifact_label() -> None:
    support = {"label": "SUPPORT"}
    contradict = {"label": "CONTRADICT"}
    assert derive_scifact_label({}) == "NOT_ENOUGH_INFO"
    assert derive_scifact_label({"1": [support], "2": [support, support]}) == "SUPPORT"
    assert derive_scifact_label({"1": [contradict]}) == "CONTRADICT"
    assert derive_scifact_label({"1": [support], "2": [contradict]}) == "CONTRADICT,SUPPORT"
    assert derive_scifact_label({"1": [contradict], "2": [support]}) == "CONTRADICT,SUPPORT"


def test_scifact_derived_label_examples(config_dir: Path, raw_dir: Path) -> None:
    session = FakeSession(sample_payload("scifact").routes)

    result = make_loader("scifact", config_dir, raw_dir, session).run()

    labels = {r["claim_id"]: r for r in read_records(raw_dir, "scifact")}
    expected = {
        "1": "NOT_ENOUGH_INFO",  # no evidence: kept, not a skipped row
        "2": "SUPPORT",  # one label across several documents
        "3": "CONTRADICT,SUPPORT",  # SUPPORT listed first
        "4": "CONTRADICT,SUPPORT",  # CONTRADICT listed first
        "5": "CONTRADICT",
    }
    assert {
        k: labels[derive_claim_id("scifact", k)]["original_label"] for k in expected
    } == expected
    assert {r["label_source"] for r in labels.values()} == {"derived"}
    assert result.skipped_rows == 1  # only the blank claim, not the empty-evidence claim


def test_scifact_skips_test_claims(config_dir: Path, raw_dir: Path) -> None:
    session = FakeSession(sample_payload("scifact").routes)
    make_loader("scifact", config_dir, raw_dir, session).run()
    ids = {r["claim_id"] for r in read_records(raw_dir, "scifact")}
    assert derive_claim_id("scifact", "99") not in ids
    assert [s.name for s in ScifactLoader(config_dir, raw_dir).source_files] == [
        "claims_train.jsonl",
        "claims_dev.jsonl",
    ]


@pytest.mark.parametrize("dataset", DATASETS)
def test_loader_skips_blank_claim_rows(dataset: str, config_dir: Path, raw_dir: Path) -> None:
    payload = sample_payload(dataset)

    result = make_loader(dataset, config_dir, raw_dir, FakeSession(payload.routes)).run()

    assert result.skipped_rows == payload.skipped
    assert result.written == payload.records
    texts = [r["claim_text"] for r in read_records(raw_dir, dataset)]
    assert all(t.strip() for t in texts)


@pytest.mark.parametrize("dataset", DATASETS)
def test_loader_unparseable_file_exits_nonzero(
    dataset: str, config_dir: Path, raw_dir: Path
) -> None:
    payload = corrupt_payload(dataset)
    with pytest.raises(DatasetParseError):
        make_loader(dataset, config_dir, raw_dir, FakeSession(payload.routes)).run()
    assert_nothing_written(raw_dir)

    code = run_with_cli(dataset, config_dir, raw_dir, FakeSession(payload.routes))
    assert code != 0
    assert_nothing_written(raw_dir)


# --- mirrors, failures, manifest -------------------------------------------------------------


def test_loader_mirror_fallback(config_dir: Path, raw_dir: Path) -> None:
    files = {name: _fixture("healthver", name) for name in HEALTHVER_FILES}
    routes = {MIRROR_BASE + name: data for name, data in files.items()}  # primary URLs answer 404
    session = FakeSession(routes)

    make_loader("healthver", config_dir, raw_dir, session).run()

    expected_calls = []
    for name in HEALTHVER_FILES:
        expected_calls += [RAW_BASE + name, MIRROR_BASE + name]
    assert session.calls == expected_calls  # primary first, then the mirror, per file
    records = read_records(raw_dir, "healthver")
    assert {r["source_url"] for r in records} <= {MIRROR_BASE + n for n in HEALTHVER_FILES}
    assert {e["url"] for e in read_manifest(raw_dir)} == {MIRROR_BASE + n for n in HEALTHVER_FILES}


@pytest.mark.parametrize("dataset", DATASETS)
def test_loader_all_sources_fail(dataset: str, config_dir: Path, raw_dir: Path) -> None:
    session = FakeSession({})
    with pytest.raises(DatasetDownloadError):
        make_loader(dataset, config_dir, raw_dir, session).run()
    assert session.calls
    assert_nothing_written(raw_dir)

    assert run_with_cli(dataset, config_dir, raw_dir, FakeSession({})) != 0
    assert_nothing_written(raw_dir)


@pytest.mark.parametrize("dataset", DATASETS)
def test_loader_manifest_entry(dataset: str, config_dir: Path, raw_dir: Path) -> None:
    payload = sample_payload(dataset)
    session = FakeSession(payload.routes)

    make_loader(dataset, config_dir, raw_dir, session).run()

    entries = read_manifest(raw_dir)
    assert len(entries) == len(payload.local)
    assert {e["file"] for e in entries} == set(payload.local)
    for entry in entries:
        assert entry["source"] == dataset
        assert entry["url"] in session.calls
        assert re.fullmatch(r"[0-9a-f]{64}", entry["sha256"])
        assert ISO_UTC.match(entry["downloaded_at"])
        assert isinstance(entry["redistributable"], bool)
    licenses = {"scifact": ("CC-BY-NC-2.0", False), "pubhealth": ("MIT", True)}
    licenses["healthver"] = ("research-only", False)
    for entry in entries:
        assert (entry["license"], entry["redistributable"]) == licenses[dataset]
    # The checksum is that of the Source_File bytes (the extracted file for SciFact).
    for entry in entries:
        assert entry["sha256"] == hashlib.sha256(payload.local[entry["file"]]).hexdigest()


def test_healthver_three_splits_one_output_three_manifest_entries(
    config_dir: Path, raw_dir: Path
) -> None:
    session = FakeSession(sample_payload("healthver").routes)
    make_loader("healthver", config_dir, raw_dir, session).run()

    assert sorted(p.name for p in raw_dir.iterdir()) == [
        "healthver.jsonl",
        "license_manifest.jsonl",
    ]
    entries = read_manifest(raw_dir)
    assert [e["file"] for e in entries] == list(HEALTHVER_FILES)
    assert [e["url"] for e in entries] == [RAW_BASE + n for n in HEALTHVER_FILES]
    assert len({e["sha256"] for e in entries}) == 3
    assert len(read_records(raw_dir, "healthver")) == 6  # train 3, dev 2, test 1


def test_healthver_one_file_fails_writes_nothing(config_dir: Path, raw_dir: Path) -> None:
    routes = sample_payload("healthver").routes
    del routes[RAW_BASE + "healthver_dev.csv"]  # the dev file and its mirror answer 404
    session = FakeSession(routes)

    code = run_with_cli("healthver", config_dir, raw_dir, session)

    assert code != 0
    assert_nothing_written(raw_dir)
    assert RAW_BASE + "healthver_train.csv" in session.calls  # train was fetched, then discarded


def test_loader_rejects_disallowed_mirror_host(config_dir: Path, raw_dir: Path) -> None:
    bad = SourceFile("PUBHEALTH.zip", PUBHEALTH_URL, ("https://evil.example.com/PUBHEALTH.zip",))
    session = FakeSession(sample_payload("pubhealth").routes)
    loader = make_loader("pubhealth", config_dir, raw_dir, session, source_file=bad)

    with pytest.raises(DisallowedHostError, match="evil.example.com"):
        loader.run()

    assert session.calls == []
    assert_nothing_written(raw_dir)


def test_loader_disallowed_mirror_host_exit_code(
    config_dir: Path, raw_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = SourceFile("PUBHEALTH.zip", PUBHEALTH_URL, ("https://evil.example.com/PUBHEALTH.zip",))
    session = FakeSession(sample_payload("pubhealth").routes)
    code = run_cli(
        "test",
        lambda c, o, f: make_loader("pubhealth", c, o, session, f, source_file=bad),
        ["--config-dir", str(config_dir), "--output-dir", str(raw_dir)],
    )
    err = capsys.readouterr().err
    assert code != 0
    assert "pubhealth" in err
    assert "evil.example.com" in err
    assert session.calls == []


@pytest.mark.parametrize("dataset", DATASETS)
def test_loader_ignores_topic_and_verdict_config(
    dataset: str, config_dir: Path, raw_dir: Path
) -> None:
    (config_dir / "topics.yaml").write_text("topics: [this is: not valid", encoding="utf-8")
    (config_dir / "verdicts.yaml").write_text("- nonsense\n", encoding="utf-8")
    payload = sample_payload(dataset)

    code = run_with_cli(dataset, config_dir, raw_dir, FakeSession(payload.routes))

    assert code == 0
    records = read_records(raw_dir, dataset)
    assert len(records) == payload.records
    assert all(set(r) == RAW_FIELDS for r in records)
    assert not any({"topic", "license", "redistributable"} & set(r) for r in records)


# --- license check ---------------------------------------------------------------------------


@pytest.mark.parametrize("dataset", DATASETS)
def test_loader_license_missing_exits_nonzero(
    dataset: str, tmp_path: Path, raw_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = tmp_path / "cfg_missing"
    cfg.mkdir()
    (cfg / "licenses.yaml").write_text(
        'dsld: { license: "US-Govt-Public-Domain", redistributable: true }\n', encoding="utf-8"
    )
    session = FakeSession(sample_payload(dataset).routes)

    with pytest.raises(LicenseConfigError, match=dataset):
        make_loader(dataset, cfg, raw_dir, session).run()
    code = run_with_cli(dataset, cfg, raw_dir, session)

    assert code != 0
    assert dataset in capsys.readouterr().err
    assert session.calls == []
    assert_nothing_written(raw_dir)


# --- --from-file -------------------------------------------------------------------------------


@pytest.fixture
def request_counter(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Counts anything that reaches the requests transport layer (must stay empty offline)."""
    sent: list[str] = []

    def fake_send(self: requests.adapters.HTTPAdapter, request: requests.PreparedRequest, **kw):
        sent.append(str(request.url))
        raise AssertionError("network request in an offline test")

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", fake_send)
    return sent


def _assert_from_file_offline(
    dataset: str, config_dir: Path, raw_dir: Path, tmp_path: Path, request_counter: list[str]
) -> None:
    payload = sample_payload(dataset)
    argv = ["--config-dir", str(config_dir), "--output-dir", str(raw_dir)]
    for path in write_local(tmp_path, payload):
        argv += ["--from-file", str(path)]

    # The real main() builds the real HttpClient; the socket guard would fail any connection.
    assert MAINS[dataset](argv) == 0

    assert request_counter == []
    assert len(read_records(raw_dir, dataset)) == payload.records


def test_scifact_from_file_no_requests(
    config_dir: Path, raw_dir: Path, tmp_path: Path, request_counter: list[str]
) -> None:
    _assert_from_file_offline("scifact", config_dir, raw_dir, tmp_path, request_counter)


def test_pubhealth_from_file_no_requests(
    config_dir: Path, raw_dir: Path, tmp_path: Path, request_counter: list[str]
) -> None:
    _assert_from_file_offline("pubhealth", config_dir, raw_dir, tmp_path, request_counter)


def test_healthver_from_file_no_requests(
    config_dir: Path, raw_dir: Path, tmp_path: Path, request_counter: list[str]
) -> None:
    _assert_from_file_offline("healthver", config_dir, raw_dir, tmp_path, request_counter)


@pytest.mark.parametrize("dataset", DATASETS)
def test_from_file_source_url_manifest_and_claim_id(
    dataset: str, config_dir: Path, tmp_path: Path
) -> None:
    payload = sample_payload(dataset)
    downloaded = tmp_path / "downloaded"
    local_out = tmp_path / "local_out"
    downloaded.mkdir()
    local_out.mkdir()
    primary_urls = list(payload.routes)
    make_loader(dataset, config_dir, downloaded, FakeSession(payload.routes)).run()
    session = FakeSession({})

    code = run_with_cli(dataset, config_dir, local_out, session, write_local(tmp_path, payload))

    assert code == 0
    assert session.calls == []
    from_file = read_records(local_out, dataset)
    assert {r["claim_id"] for r in from_file} == {
        r["claim_id"] for r in read_records(downloaded, dataset)
    }
    assert {r["source_url"] for r in from_file} <= set(primary_urls)
    assert not any("local" in r["source_url"] for r in from_file)
    entries = read_manifest(local_out)
    assert {e["file"] for e in entries} == set(payload.local)
    for entry in entries:
        assert entry["url"] in primary_urls
        assert entry["sha256"] == hashlib.sha256(payload.local[entry["file"]]).hexdigest()
        assert ISO_UTC.match(entry["downloaded_at"])


def test_from_file_claim_id_same_when_downloaded_from_mirror(
    config_dir: Path, tmp_path: Path
) -> None:
    payload = sample_payload("healthver")
    mirrored = {MIRROR_BASE + n: d for n, d in payload.local.items()}
    mirror_out, local_out = tmp_path / "m", tmp_path / "l"
    mirror_out.mkdir()
    local_out.mkdir()
    make_loader("healthver", config_dir, mirror_out, FakeSession(mirrored)).run()

    assert (
        run_with_cli(
            "healthver", config_dir, local_out, FakeSession({}), write_local(tmp_path, payload)
        )
        == 0
    )

    via_mirror = {r["claim_id"]: r for r in read_records(mirror_out, "healthver")}
    via_local = {r["claim_id"]: r for r in read_records(local_out, "healthver")}
    assert via_mirror.keys() == via_local.keys()
    assert all(r["source_url"].startswith(RAW_BASE) for r in via_local.values())
    assert all(r["source_url"].startswith(MIRROR_BASE) for r in via_mirror.values())


@pytest.mark.parametrize("dataset", DATASETS)
def test_from_file_license_checked_first_and_missing_file(
    dataset: str, config_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    payload = sample_payload(dataset)
    paths = write_local(tmp_path, payload)
    out = tmp_path / "out"
    out.mkdir()

    # License missing: error names the dataset even though the local file does not exist.
    cfg = tmp_path / "nolicense"
    cfg.mkdir()
    (cfg / "licenses.yaml").write_text("dsld: { license: x, redistributable: true }\n")
    ghost = tmp_path / "missing" / paths[0].name
    code = run_with_cli(dataset, cfg, out, FakeSession({}), [ghost, *paths[1:]])
    err = capsys.readouterr().err
    assert code != 0
    assert dataset in err
    assert str(ghost) not in err  # the file was never looked at
    assert_nothing_written(out)

    # License fine, file missing: error names the path.
    code = run_with_cli(dataset, config_dir, out, FakeSession({}), [ghost, *paths[1:]])
    assert code != 0
    assert str(ghost) in capsys.readouterr().err
    assert_nothing_written(out)

    with pytest.raises(LocalFileError):
        local = {p.name: p for p in [ghost, *paths[1:]]}
        make_loader(dataset, config_dir, out, FakeSession({}), local).run()


def test_healthver_from_file_matching(
    config_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    payload = sample_payload("healthver")
    paths = write_local(tmp_path, payload)
    out = tmp_path / "out"
    out.mkdir()
    session = FakeSession(payload.routes)

    # Only some of the three files: error names the unmatched Source_Files.
    code = run_with_cli("healthver", config_dir, out, session, paths[:2])
    err = capsys.readouterr().err
    assert code != 0
    assert "healthver_test.csv" in err
    assert "healthver_train.csv" not in err
    assert_nothing_written(out)

    # A file name that matches no Source_File: error names that path.
    stray = tmp_path / "local" / "other.csv"
    stray.write_text("id,claim,label\n1,x,y\n")
    code = run_with_cli("healthver", config_dir, out, session, [*paths, stray])
    assert code != 0
    assert str(stray) in capsys.readouterr().err
    assert_nothing_written(out)

    # The same file name twice is rejected too.
    assert run_with_cli("healthver", config_dir, out, session, [*paths, paths[0]]) != 0
    assert_nothing_written(out)
    assert session.calls == []

    # All three, given in any order, are matched by name.
    assert run_with_cli("healthver", config_dir, out, session, list(reversed(paths))) == 0
    assert session.calls == []
    assert [e["file"] for e in read_manifest(out)] == list(HEALTHVER_FILES)
    assert len(read_records(out, "healthver")) == 6


def test_run_cli_exit_codes(config_dir: Path, raw_dir: Path, tmp_path: Path) -> None:
    payload = sample_payload("pubhealth")
    assert run_with_cli("pubhealth", config_dir, raw_dir, FakeSession(payload.routes)) == 0

    failed_out = tmp_path / "failed"
    failed_out.mkdir()
    assert run_with_cli("pubhealth", config_dir, failed_out, FakeSession({})) == 1

    with pytest.raises(SystemExit) as excinfo:  # argparse rejects unknown options with status 2
        run_cli("test", lambda c, o, f: make_loader("pubhealth", c, o, FakeSession({}), f), ["--x"])
    assert excinfo.value.code == 2
