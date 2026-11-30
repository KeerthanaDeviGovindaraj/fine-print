"""Fact Check client retries after HTTP 429 and stores the 200 page (Req 2.1, 7.2, 7.4, 12.3)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from collect.common.http import HttpClient
from collect.common.rate_limiter import RateLimiter
from collect.common.retry import RetryPolicy
from collect.fact_check import API_HOST, API_KEY_ENV, API_URL, SOURCE, FactCheckClient

FIXTURES = Path(__file__).parent / "fixtures" / "fact_check"
FAKE_KEY = "fake-key-for-tests-only"


class FakeResponse:
    def __init__(self, status_code: int, body: dict, headers: dict | None = None) -> None:
        self.status_code = status_code
        self.headers = headers or {}
        self._body = body

    def json(self) -> dict:
        return self._body


class FakeSession:
    """Returns queued responses in order and records every request."""

    def __init__(self, responses: list[FakeResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[dict] = []

    def request(self, method, url, **kwargs):
        self.calls.append({"method": method, "url": url, **kwargs})
        return self._responses.pop(0)


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_fact_check_429_then_200(
    monkeypatch: pytest.MonkeyPatch, raw_dir: Path, licenses_yaml: Path
) -> None:
    monkeypatch.setenv(API_KEY_ENV, FAKE_KEY)
    success = _load("success_200.json")
    session = FakeSession(
        [
            FakeResponse(429, _load("rate_limited_429.json"), {"Retry-After": "2"}),
            FakeResponse(200, success),
        ]
    )
    sleeps: list[float] = []
    http = HttpClient(
        SOURCE,
        [API_HOST],
        RateLimiter({SOURCE: 100}, sleep=lambda s: None),
        RetryPolicy(3, sleep=sleeps.append),
        session=session,  # type: ignore[arg-type]
    )

    code = FactCheckClient(raw_dir, licenses_yaml, http=http).run(["detox"])

    assert code == 0
    # Exactly one retry: 429 first, then the 200, against the same URL and parameters.
    assert len(session.calls) == 2
    assert [c["url"] for c in session.calls] == [API_URL, API_URL]
    assert session.calls[0]["params"] == session.calls[1]["params"]
    assert session.calls[1]["params"]["key"] == FAKE_KEY
    # The wait honoured Retry-After (2s >= first backoff of 1s) without really sleeping.
    assert sleeps == [2.0]

    lines = (raw_dir / "fact_check.jsonl").read_text(encoding="utf-8").splitlines()
    records = [json.loads(line) for line in lines]
    expected = [
        (claim["text"], review["textualRating"], review["publisher"]["name"], review["url"])
        for claim in success["claims"]
        for review in claim["claimReview"]
    ]
    assert [(r["claim_text"], r["verdict"], r["publisher"], r["url"]) for r in records] == expected
    assert all(r["search_term"] == "detox" for r in records)
    # Claimant and the API key are not persisted.
    raw_text = "\n".join(lines)
    assert "claimant" not in raw_text
    assert "Example Wellness Blog" not in raw_text
    assert FAKE_KEY not in raw_text
