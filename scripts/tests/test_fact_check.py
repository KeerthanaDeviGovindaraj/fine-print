"""Fact Check client behaviour (Req 2.1-2.13, 6.2-6.4, 12.3, 12.15, 12.18)."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path

import pytest

from collect.common.env import MissingEnvError
from collect.common.http import HttpClient
from collect.common.license_config import LicenseConfigError
from collect.common.rate_limiter import RateLimiter
from collect.common.retry import RetryPolicy
from collect.fact_check import (
    API_HOST,
    API_KEY_ENV,
    API_URL,
    DEFAULT_TERMS,
    SOURCE,
    FactCheckClient,
    MaxPagesError,
    SearchTermError,
    main,
)

FIXTURES = Path(__file__).parent / "fixtures" / "fact_check"
FAKE_KEY = "fake-key-for-tests-only"
CLAIMANT = "Synthetic Claimant Org"


class FakeResponse:
    def __init__(self, status_code: int, body: dict, headers: dict | None = None) -> None:
        self.status_code = status_code
        self.headers = headers or {}
        self._body = body

    def json(self) -> dict:
        return self._body


class FakeSession:
    """Answers each request with ``handler(params)`` and records every request."""

    def __init__(self, handler: Callable[[dict], FakeResponse]) -> None:
        self._handler = handler
        self.calls: list[dict] = []

    def request(self, method, url, **kwargs):
        self.calls.append({"method": method, "url": url, **kwargs})
        return self._handler(kwargs["params"])


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _http(session: FakeSession) -> HttpClient:
    return HttpClient(
        SOURCE,
        [API_HOST],
        RateLimiter({SOURCE: 100}, sleep=lambda s: None),
        RetryPolicy(3, sleep=lambda s: None),
        session=session,  # type: ignore[arg-type]
    )


def _ok(body: dict) -> Callable[[dict], FakeResponse]:
    return lambda params: FakeResponse(200, body)


def _run(
    raw_dir: Path,
    licenses_yaml: Path,
    session: FakeSession,
    terms: list[str],
) -> int:
    return FactCheckClient(raw_dir, licenses_yaml, http=_http(session)).run(terms)


def _records(raw_dir: Path) -> list[dict]:
    path = raw_dir / "fact_check.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


@pytest.fixture(autouse=True)
def _api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(API_KEY_ENV, FAKE_KEY)


def test_fact_check_maps_reviews(raw_dir: Path, licenses_yaml: Path) -> None:
    body = _load("multi_review.json")
    session = FakeSession(_ok(body))

    assert _run(raw_dir, licenses_yaml, session, ["tonic"]) == 0

    expected = [
        (claim["text"], review["textualRating"], review["publisher"]["name"], review["url"])
        for claim in body["claims"]
        for review in claim["claimReview"]
    ]
    records = _records(raw_dir)
    assert len(records) == 3
    assert [(r["claim_text"], r["verdict"], r["publisher"], r["url"]) for r in records] == expected
    assert all(r["search_term"] == "tonic" for r in records)
    assert all(
        set(r) == {"claim_text", "verdict", "publisher", "url", "search_term"} for r in records
    )


def test_fact_check_omits_claimant_and_article_text(raw_dir: Path, licenses_yaml: Path) -> None:
    session = FakeSession(_ok(_load("with_claimant.json")))

    assert _run(raw_dir, licenses_yaml, session, ["cleanse"]) == 0

    raw_text = (raw_dir / "fact_check.jsonl").read_text(encoding="utf-8")
    assert len(_records(raw_dir)) == 1
    assert CLAIMANT not in raw_text
    assert "claimant" not in raw_text
    assert "Article title gamma" not in raw_text
    assert "claimDate" not in raw_text


def test_fact_check_paging_and_language_code(raw_dir: Path, licenses_yaml: Path) -> None:
    page1, page2 = _load("page1.json"), _load("page2.json")

    def handler(params: dict) -> FakeResponse:
        return FakeResponse(200, page2 if params.get("pageToken") == "token-page-2" else page1)

    session = FakeSession(handler)

    assert _run(raw_dir, licenses_yaml, session, ["paged"]) == 0

    assert len(session.calls) == 2
    assert "pageToken" not in session.calls[0]["params"]
    assert session.calls[1]["params"]["pageToken"] == "token-page-2"
    assert all(c["params"]["languageCode"] == "en" for c in session.calls)
    assert all(c["params"]["query"] == "paged" for c in session.calls)
    assert [r["claim_text"] for r in _records(raw_dir)] == [
        "Synthetic paged claim one",
        "Synthetic paged claim two",
    ]


def _endless_session() -> FakeSession:
    """A session whose every response carries a nextPageToken and a unique review."""
    counter = {"n": 0}

    def handler(params: dict) -> FakeResponse:
        counter["n"] += 1
        n = counter["n"]
        return FakeResponse(
            200,
            {
                "claims": [
                    {
                        "text": f"Synthetic claim {n}",
                        "claimReview": [
                            {
                                "publisher": {"name": "Publisher One"},
                                "url": f"https://one.example/checks/{n}",
                                "textualRating": "False",
                            }
                        ],
                    }
                ],
                "nextPageToken": f"token-{n + 1}",
            },
        )

    return FakeSession(handler)


def _main_args(raw_dir: Path, licenses_yaml: Path, *extra: str) -> list[str]:
    return [
        "--config-dir",
        str(licenses_yaml.parent),
        "--output-dir",
        str(raw_dir),
        *extra,
    ]


def test_fact_check_page_limit_default_20(raw_dir: Path, licenses_yaml: Path) -> None:
    session = _endless_session()

    assert _run(raw_dir, licenses_yaml, session, ["endless"]) == 0

    assert len(session.calls) == 20
    assert len(_records(raw_dir)) == 20


def test_fact_check_default_20_pages_per_term_via_main(
    raw_dir: Path, licenses_yaml: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _endless_session()
    monkeypatch.setattr("collect.fact_check.build_http_client", lambda **kw: _http(session))

    code = main(_main_args(raw_dir, licenses_yaml, "--term", "a", "--term", "b"))

    assert code == 0
    assert len(session.calls) == 40


def test_fact_check_max_pages_1(
    raw_dir: Path, licenses_yaml: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _endless_session()
    monkeypatch.setattr("collect.fact_check.build_http_client", lambda **kw: _http(session))

    code = main(
        _main_args(raw_dir, licenses_yaml, "--term", "a", "--term", "b", "--max-pages", "1")
    )

    assert code == 0
    assert [c["params"]["query"] for c in session.calls] == ["a", "b"]
    assert all("pageToken" not in c["params"] for c in session.calls)


def test_fact_check_max_pages_3(raw_dir: Path, licenses_yaml: Path) -> None:
    session = _endless_session()

    code = FactCheckClient(raw_dir, licenses_yaml, http=_http(session)).run(["a", "b"], max_pages=3)

    assert code == 0
    assert len(session.calls) == 6
    assert [c["params"]["query"] for c in session.calls] == ["a"] * 3 + ["b"] * 3


@pytest.mark.parametrize("value", [1, 20])
def test_fact_check_max_pages_boundaries_accepted(
    raw_dir: Path, licenses_yaml: Path, value: int
) -> None:
    session = _endless_session()

    assert (
        FactCheckClient(raw_dir, licenses_yaml, http=_http(session)).run(["a"], max_pages=value)
        == 0
    )
    assert len(session.calls) == value


@pytest.mark.parametrize("value", ["0", "21", "-1", "abc", "2.5"])
def test_fact_check_max_pages_invalid_exits_2_before_any_request(
    raw_dir: Path,
    licenses_yaml: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    value: str,
) -> None:
    session = _endless_session()
    monkeypatch.setattr("collect.fact_check.build_http_client", lambda **kw: _http(session))

    code = main(_main_args(raw_dir, licenses_yaml, "--term", "x", f"--max-pages={value}"))

    assert code == 2
    assert "max_pages" in capsys.readouterr().err
    assert session.calls == []
    assert _records(raw_dir) == []
    assert not (raw_dir / "license_manifest.jsonl").exists()


def test_fact_check_max_pages_invalid_checked_before_license_and_env(
    monkeypatch: pytest.MonkeyPatch,
    raw_dir: Path,
    licenses_yaml: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv(API_KEY_ENV)
    licenses_yaml.write_text("{}\n", encoding="utf-8")

    code = main(_main_args(raw_dir, licenses_yaml, "--max-pages", "0"))

    assert code == 2
    err = capsys.readouterr().err
    assert "max_pages" in err
    assert "fact_check_api" not in err


@pytest.mark.parametrize("value", [0, 21, -1, True, "3", 2.5, None])
def test_fact_check_max_pages_invalid_direct_run_raises_before_request(
    raw_dir: Path, licenses_yaml: Path, value: object
) -> None:
    session = _endless_session()

    with pytest.raises(MaxPagesError, match="max_pages"):
        FactCheckClient(raw_dir, licenses_yaml, http=_http(session)).run(
            ["a"],
            max_pages=value,  # type: ignore[arg-type]
        )

    assert session.calls == []
    assert _records(raw_dir) == []


def test_fact_check_default_and_custom_terms(raw_dir: Path, licenses_yaml: Path) -> None:
    assert DEFAULT_TERMS == ("supplement", "cure", "detox", "sleep", "testosterone")
    session = FakeSession(_ok(_load("empty.json")))
    FactCheckClient(raw_dir, licenses_yaml, http=_http(session)).run()
    assert [c["params"]["query"] for c in session.calls] == list(DEFAULT_TERMS)

    custom = FakeSession(_ok(_load("empty.json")))
    _run(raw_dir, licenses_yaml, custom, ["alpha", "beta"])
    assert [c["params"]["query"] for c in custom.calls] == ["alpha", "beta"]


@pytest.mark.parametrize(
    "terms",
    [[], [f"t{i}" for i in range(51)], ["ok", "x" * 101], ["ok", ""]],
    ids=["zero", "fifty-one", "long-term", "empty-term"],
)
def test_fact_check_default_and_custom_terms_invalid_fail_before_request(
    raw_dir: Path, licenses_yaml: Path, terms: list[str]
) -> None:
    session = FakeSession(_ok(_load("empty.json")))

    with pytest.raises(SearchTermError):
        _run(raw_dir, licenses_yaml, session, terms)

    assert session.calls == []
    assert _records(raw_dir) == []


def test_fact_check_term_limits_accept_boundaries(raw_dir: Path, licenses_yaml: Path) -> None:
    session = FakeSession(_ok(_load("empty.json")))
    terms = ["x" * 100] + [f"t{i}" for i in range(49)]

    assert _run(raw_dir, licenses_yaml, session, terms) == 0
    assert len(session.calls) == 50


def test_fact_check_empty_result_logged(
    raw_dir: Path, licenses_yaml: Path, caplog: pytest.LogCaptureFixture
) -> None:
    def handler(params: dict) -> FakeResponse:
        if params["query"] == "nothing":
            return FakeResponse(200, _load("empty.json"))
        return FakeResponse(200, _load("with_claimant.json"))

    session = FakeSession(handler)
    with caplog.at_level(logging.INFO):
        code = _run(raw_dir, licenses_yaml, session, ["nothing", "cleanse"])

    assert code == 0
    assert [c["params"]["query"] for c in session.calls] == ["nothing", "cleanse"]
    assert any("'nothing'" in m and "0 reviews" in m for m in caplog.messages)
    assert not any("'cleanse'" in m and "0 reviews" in m for m in caplog.messages)
    assert len(_records(raw_dir)) == 1


def test_fact_check_failure_continues_and_exits_nonzero(
    raw_dir: Path, licenses_yaml: Path, caplog: pytest.LogCaptureFixture
) -> None:
    def handler(params: dict) -> FakeResponse:
        if params["query"] == "broken":
            return FakeResponse(500, {})
        if params["query"] == "before":
            return FakeResponse(200, _load("page1.json") | {"nextPageToken": ""})
        return FakeResponse(200, _load("page2.json"))

    session = FakeSession(handler)
    with caplog.at_level(logging.INFO):
        code = _run(raw_dir, licenses_yaml, session, ["before", "broken", "after"])

    assert code == 1
    queries = [c["params"]["query"] for c in session.calls]
    assert queries.count("broken") > 1  # retried before giving up
    assert "after" in queries
    assert {r["search_term"] for r in _records(raw_dir)} == {"before", "after"}
    assert any("broken" in m and "failed" in m for m in caplog.messages)
    assert FAKE_KEY not in caplog.text


def test_fact_check_skips_reviews_missing_fields_and_logs_field(
    raw_dir: Path, licenses_yaml: Path, caplog: pytest.LogCaptureFixture
) -> None:
    body = {
        "claims": [
            {
                "text": "Valid synthetic claim",
                "claimReview": [
                    {
                        "publisher": {"name": "P"},
                        "url": "https://p.example/ok",
                        "textualRating": "A",
                    },
                    {"publisher": {"name": "P"}, "url": "https://p.example/no-rating"},
                    {"publisher": {}, "url": "https://p.example/no-pub", "textualRating": "B"},
                    {"publisher": {"name": "P"}, "textualRating": "C"},
                ],
            },
            {
                "claimReview": [
                    {"publisher": {"name": "P"}, "url": "https://p.example/x", "textualRating": "D"}
                ]
            },
        ]
    }
    session = FakeSession(_ok(body))
    with caplog.at_level(logging.WARNING):
        code = _run(raw_dir, licenses_yaml, session, ["missing"])

    assert code == 0
    assert [r["url"] for r in _records(raw_dir)] == ["https://p.example/ok"]
    messages = " | ".join(caplog.messages)
    for field in ("verdict", "publisher", "url", "claim_text"):
        assert f"missing field {field}" in messages


def test_fact_check_missing_api_key_fails_before_request(
    monkeypatch: pytest.MonkeyPatch, raw_dir: Path, licenses_yaml: Path
) -> None:
    monkeypatch.delenv(API_KEY_ENV)
    session = FakeSession(_ok(_load("empty.json")))

    with pytest.raises(MissingEnvError):
        _run(raw_dir, licenses_yaml, session, ["x"])

    assert session.calls == []
    assert _records(raw_dir) == []


def test_fact_check_main_exits_nonzero_without_api_key(
    monkeypatch: pytest.MonkeyPatch, raw_dir: Path, licenses_yaml: Path
) -> None:
    monkeypatch.delenv(API_KEY_ENV)

    code = main(
        ["--config-dir", str(licenses_yaml.parent), "--output-dir", str(raw_dir), "--term", "x"]
    )

    assert code != 0
    assert _records(raw_dir) == []


def test_fact_check_missing_license_entry_fails_before_request(
    raw_dir: Path, licenses_yaml: Path
) -> None:
    licenses_yaml.write_text(
        'scifact: { license: "CC-BY-NC-2.0", redistributable: false }\n', encoding="utf-8"
    )
    session = FakeSession(_ok(_load("with_claimant.json")))

    with pytest.raises(LicenseConfigError):
        _run(raw_dir, licenses_yaml, session, ["x"])

    assert session.calls == []
    assert _records(raw_dir) == []

    code = main(
        ["--config-dir", str(licenses_yaml.parent), "--output-dir", str(raw_dir), "--term", "x"]
    )
    assert code != 0
    assert _records(raw_dir) == []


def test_fact_check_api_key_never_in_records_or_logs(
    raw_dir: Path, licenses_yaml: Path, caplog: pytest.LogCaptureFixture
) -> None:
    session = FakeSession(_ok(_load("multi_review.json")))
    with caplog.at_level(logging.DEBUG):
        _run(raw_dir, licenses_yaml, session, ["tonic"])

    assert session.calls[0]["params"]["key"] == FAKE_KEY
    assert FAKE_KEY not in caplog.text
    for path in raw_dir.iterdir():
        assert FAKE_KEY not in path.read_text(encoding="utf-8")


def test_fact_check_manifest_entry_and_record_fields(raw_dir: Path, licenses_yaml: Path) -> None:
    session = FakeSession(_ok(_load("with_claimant.json")))

    assert _run(raw_dir, licenses_yaml, session, ["cleanse"]) == 0

    manifest = [
        json.loads(line)
        for line in (raw_dir / "license_manifest.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(manifest) == 1
    assert manifest[0]["file"] == "fact_check.jsonl"
    assert manifest[0]["source"] == SOURCE
    assert manifest[0]["license"] == "Google-ToS"
    assert manifest[0]["redistributable"] is False
    for record in _records(raw_dir):
        assert not {"topic", "license", "redistributable"} & set(record)
    assert session.calls[0]["url"] == API_URL
