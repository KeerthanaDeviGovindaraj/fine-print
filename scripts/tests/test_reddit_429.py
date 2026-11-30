"""Reddit 429-then-200 test (Req 5.1, 7.2, 7.4, 12.3, 12.4). No network."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from collect.common.http import HttpClient
from collect.common.rate_limiter import RateLimiter
from collect.common.retry import RetryPolicy
from collect.reddit import ALLOWED_HOSTS, LISTING_URL, SOURCE_NAME, TOKEN_URL, RedditClient

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "reddit"


class FakeResponse:
    def __init__(self, status_code: int, body: object, headers: dict | None = None) -> None:
        self.status_code = status_code
        self._body = body
        self.headers = headers or {}

    def json(self) -> object:
        return self._body


def _load(name: str) -> object:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class FakeSession:
    def __init__(self, listing_responses: list[FakeResponse]) -> None:
        self.listing_responses = list(listing_responses)
        self.calls: list[dict] = []

    def request(self, method, url, **kwargs):
        self.calls.append({"method": method, "url": url, **kwargs})
        if url == TOKEN_URL:
            return FakeResponse(200, _load("token.json"))
        return self.listing_responses.pop(0)


def test_reddit_429_then_200(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, licenses_yaml: Path
) -> None:
    monkeypatch.setenv("REDDIT_CLIENT_ID", "fake-client-id")
    monkeypatch.setenv("REDDIT_CLIENT_SECRET", "fake-client-secret")
    monkeypatch.setenv("REDDIT_USER_AGENT", "fine-print-tests/0.0")

    session = FakeSession(
        [
            FakeResponse(429, _load("rate_limited_429.json")),
            FakeResponse(200, _load("success_200.json")),
        ]
    )
    sleeps: list[float] = []
    http = HttpClient(
        SOURCE_NAME,
        ALLOWED_HOSTS,
        RateLimiter({SOURCE_NAME: 100}, sleep=lambda s: None),
        RetryPolicy(3, sleep=sleeps.append),
        session=session,  # type: ignore[arg-type]
    )
    output_dir = tmp_path / "raw"
    output_dir.mkdir()
    client = RedditClient(
        http,
        subreddits=["supplements"],
        output_dir=output_dir,
        config_dir=licenses_yaml.parent,
        now=lambda: datetime(2024, 6, 15, tzinfo=UTC),
    )

    summary = client.run()

    listing_calls = [
        c for c in session.calls if c["url"] == LISTING_URL.format(subreddit="supplements")
    ]
    assert len(listing_calls) == 2
    assert len([c for c in session.calls if c["url"] == TOKEN_URL]) == 1
    assert all(
        c["headers"]["Authorization"] == "bearer fake-token-for-tests" for c in listing_calls
    )
    assert sleeps == [1.0]
    assert summary.written == 2

    lines = client.output_path.read_text(encoding="utf-8").splitlines()
    records = [json.loads(line) for line in lines]
    assert sorted(r["post_id"] for r in records) == ["t3post1", "t3post2"]
    assert {r["subreddit"] for r in records} == {"supplements"}
