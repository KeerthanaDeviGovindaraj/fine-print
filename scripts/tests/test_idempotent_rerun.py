"""Every script is idempotent: a second run writes nothing new (Req 8.3, 8.4, 8.5, 12.5).

Each script runs twice in a row against the same recorded fixtures and the same output
directory. The second run must report 0 written records and leave every output file
(records and ``license_manifest.jsonl``) byte-identical. No network, no real keys.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_loaders import FakeSession as BytesSession
from test_loaders import make_loader, sample_payload
from test_sampler import _corpus, _write_raw

from collect.common.http import HttpClient
from collect.common.paths import DEFAULT_CONFIG_DIR
from collect.common.rate_limiter import RateLimiter
from collect.common.retry import RetryPolicy
from collect.dsld import API_HOST as DSLD_HOST
from collect.dsld import LABEL_URL, SEARCH_URL, DsldClient
from collect.fact_check import API_HOST as FACT_CHECK_HOST
from collect.fact_check import API_KEY_ENV, FactCheckClient
from collect.fact_check import SOURCE as FACT_CHECK_SOURCE
from collect.reddit import ALLOWED_HOSTS, LISTING_URL, TOKEN_URL, RedditClient
from collect.reddit import SOURCE_NAME as REDDIT_SOURCE
from collect.sampler import CANDIDATE_FILE, SUMMARY_FILE
from collect.sampler import main as sampler_main

FIXTURES = Path(__file__).parent / "fixtures"
MANIFEST = "license_manifest.jsonl"

# A run returns the number of records it wrote, or None when the script does not expose it.
RunFn = Callable[[Path, Path], int | None]


class FakeResponse:
    def __init__(self, status_code: int, body: object) -> None:
        self.status_code = status_code
        self._body = body
        self.headers: dict[str, str] = {}

    def json(self) -> object:
        return self._body


def _load(*parts: str) -> object:
    return json.loads(FIXTURES.joinpath(*parts).read_text(encoding="utf-8"))


class JsonSession:
    """Stateless fake: ``handler(url)`` returns the JSON body, so reruns see identical input."""

    def __init__(self, handler: Callable[[str], object]) -> None:
        self._handler = handler
        self.calls = 0

    def request(self, method: str, url: str, **kwargs: object) -> FakeResponse:
        self.calls += 1
        return FakeResponse(200, self._handler(url))


def _http(source: str, hosts: list[str], session: object) -> HttpClient:
    return HttpClient(
        source,
        hosts,
        RateLimiter({source: 100}, sleep=lambda s: None),
        RetryPolicy(sleep=lambda s: None),
        session=session,  # type: ignore[arg-type]
    )


def _snapshot(out_dir: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(out_dir.iterdir()) if p.is_file()}


def _line_count(data: bytes) -> int:
    return len(data.splitlines())


# --- one runner per script ----------------------------------------------------------------


def _loader_runner(dataset: str) -> RunFn:
    def run(config_dir: Path, out_dir: Path) -> int:
        session = BytesSession(sample_payload(dataset).routes)
        return make_loader(dataset, config_dir, out_dir, session).run().written

    return run


def _run_fact_check(config_dir: Path, out_dir: Path) -> int | None:
    session = JsonSession(lambda url: _load("fact_check", "success_200.json"))
    http = _http(FACT_CHECK_SOURCE, [FACT_CHECK_HOST], session)
    assert FactCheckClient(out_dir, config_dir / "licenses.yaml", http=http).run(["detox"]) == 0
    return None


def _run_dsld(config_dir: Path, out_dir: Path) -> int | None:
    labels = _load("dsld", "label_200.json")

    def handler(url: str) -> object:
        if url == SEARCH_URL:
            return _load("dsld", "success_200.json")
        assert url.startswith(f"{LABEL_URL}/")
        assert isinstance(labels, dict)
        return labels[url.rsplit("/", 1)[1]]

    http = _http("dsld", [DSLD_HOST], JsonSession(handler))
    assert DsldClient(out_dir, config_dir / "licenses.yaml", http=http).run(["vitamin d"]) == 0
    return None


def _run_reddit(config_dir: Path, out_dir: Path) -> int | None:
    def handler(url: str) -> object:
        if url == TOKEN_URL:
            return _load("reddit", "token.json")
        return _load("reddit", "success_200.json")

    assert LISTING_URL.format(subreddit="supplements")
    http = _http(REDDIT_SOURCE, ALLOWED_HOSTS, JsonSession(handler))
    client = RedditClient(
        http,
        subreddits=["supplements"],
        output_dir=out_dir,
        config_dir=config_dir,
        now=lambda: datetime(2024, 6, 15, tzinfo=UTC),
    )
    return client.run().written


RUNNERS: dict[str, RunFn] = {
    "scifact": _loader_runner("scifact"),
    "pubhealth": _loader_runner("pubhealth"),
    "healthver": _loader_runner("healthver"),
    "fact_check": _run_fact_check,
    "dsld": _run_dsld,
    "reddit": _run_reddit,
}
# Files that must exist after the first run (the records file and, for clients, the manifest).
EXPECTED_FILES = {
    "scifact": {"scifact.jsonl", MANIFEST},
    "pubhealth": {"pubhealth.jsonl", MANIFEST},
    "healthver": {"healthver.jsonl", MANIFEST},
    "fact_check": {"fact_check.jsonl", MANIFEST},
    "dsld": {"dsld_labels.jsonl", MANIFEST},
    "reddit": {MANIFEST},
}


@pytest.fixture(autouse=True)
def _fake_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(API_KEY_ENV, "fake-key-for-tests-only")
    monkeypatch.setenv("REDDIT_CLIENT_ID", "fake-client-id")
    monkeypatch.setenv("REDDIT_CLIENT_SECRET", "fake-client-secret")
    monkeypatch.setenv("REDDIT_USER_AGENT", "fine-print-tests/0.0")


@pytest.mark.parametrize("script", sorted(RUNNERS) + ["sampler"])
def test_every_script_idempotent_rerun(
    script: str, raw_dir: Path, licenses_yaml: Path, topics_yaml: Path
) -> None:
    config_dir = licenses_yaml.parent

    if script == "sampler":
        shutil.copy(DEFAULT_CONFIG_DIR / "verdicts.yaml", config_dir / "verdicts.yaml")
        _write_raw(raw_dir, _corpus())
        argv = ["--config-dir", str(config_dir), "--output-dir", str(raw_dir), "--seed", "42"]
        assert sampler_main(argv) == 0
        first = _snapshot(raw_dir)
        assert {CANDIDATE_FILE, SUMMARY_FILE} <= set(first)

        assert sampler_main(argv) == 0

        assert _snapshot(raw_dir) == first  # candidate_set.jsonl, summary and raw inputs
        return

    run = RUNNERS[script]
    first_written = run(config_dir, raw_dir)
    first = _snapshot(raw_dir)
    assert EXPECTED_FILES[script] <= set(first)
    records_file = next(name for name in first if name != MANIFEST and name.endswith(".jsonl"))
    assert _line_count(first[records_file]) > 0
    if first_written is not None:
        assert first_written == _line_count(first[records_file])

    second_written = run(config_dir, raw_dir)
    second = _snapshot(raw_dir)

    if second_written is not None:
        assert second_written == 0
    assert set(second) == set(first)
    for name, data in first.items():
        assert _line_count(second[name]) == _line_count(data), name
        assert second[name] == data, f"{name} changed on rerun"
