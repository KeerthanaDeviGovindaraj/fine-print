"""Reddit author/mention scrub test (Req 5.6, 5.7, 12.6, 12.16). No network."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from collect.common.http import HttpClient
from collect.common.rate_limiter import RateLimiter
from collect.common.retry import RetryPolicy
from collect.reddit import ALLOWED_HOSTS, SOURCE_NAME, TOKEN_URL, RedditClient

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "reddit"

SYNTHETIC_IDENTITIES = (
    "synth_alpha",
    "synth_beta",
    "synth_gamma",
    "synth_delta",
    "synthflair_alpha",
    "synthflair_beta",
    "synthlinkflair",
    "t2_synthfull1",
    "t2_synthfull2",
)


class FakeResponse:
    def __init__(self, status_code: int, body: object) -> None:
        self.status_code = status_code
        self._body = body
        self.headers: dict[str, str] = {}

    def json(self) -> object:
        return self._body


def _load(name: str) -> object:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class FakeSession:
    def request(self, method, url, **kwargs):
        if url == TOKEN_URL:
            return FakeResponse(200, _load("token.json"))
        return FakeResponse(200, _load("with_authors.json"))


def test_reddit_removes_authors_and_mentions(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, licenses_yaml: Path
) -> None:
    monkeypatch.setenv("REDDIT_CLIENT_ID", "fake-client-id")
    monkeypatch.setenv("REDDIT_CLIENT_SECRET", "fake-client-secret")
    monkeypatch.setenv("REDDIT_USER_AGENT", "fine-print-tests/0.0")
    http = HttpClient(
        SOURCE_NAME,
        ALLOWED_HOSTS,
        RateLimiter({SOURCE_NAME: 100}, sleep=lambda s: None),
        RetryPolicy(3, sleep=lambda s: None),
        session=FakeSession(),  # type: ignore[arg-type]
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

    assert summary.written == 2
    raw = client.output_path.read_bytes()
    records = [json.loads(line) for line in raw.decode("utf-8").splitlines()]
    assert len(records) == 2
    for record in records:
        assert set(record) == {"post_id", "text", "subreddit", "created_date"}

    lowered = raw.decode("utf-8").lower()
    for needle in (*SYNTHETIC_IDENTITIES, "u/", "reddit.com/user", "/user/"):
        assert needle not in lowered, f"{needle!r} leaked into output"

    by_id = {r["post_id"]: r["text"] for r in records}
    assert by_id["t3auth1"] == (
        "Is this legit? Asking for [user]\n\nThanks to [user] and [user]. Also [user] said so."
    )
    assert by_id["t3auth2"] == "Does zinc work for colds\n\nsee [user] and [user]."


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("u/name", "[user]"),
        ("/u/name", "[user]"),
        ("U/Name", "[user]"),
        ("see u/a and /u/b.", "see [user] and [user]."),
        ("no mention, menu/item", "no mention, menu/item"),
    ],
)
def test_scrub_mentions_forms(text: str, expected: str) -> None:
    assert RedditClient._scrub_mentions(text) == expected
