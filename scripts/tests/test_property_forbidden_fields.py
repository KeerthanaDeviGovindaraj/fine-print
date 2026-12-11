"""Property test: author identity, claimants and article bodies are never written."""

from __future__ import annotations

import json
import os
import re
import string
import tempfile
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

from collect.common.http import HttpClient
from collect.common.rate_limiter import RateLimiter
from collect.common.retry import RetryPolicy
from collect.dsld import build_records
from collect.fact_check import FactCheckClient
from collect.reddit import ALLOWED_HOSTS, SOURCE_NAME, TOKEN_URL, RedditClient

FORBIDDEN_FIELD_NAMES = frozenset(
    {
        "author",
        "author_fullname",
        "author_flair_text",
        "author_flair_css_class",
        "username",
        "user",
        "user_name",
        "claimant",
        "flair",
        "link_flair_text",
        "link_flair_css_class",
        "profile",
        "profile_url",
        "permalink",
        "article",
        "article_body",
        "article_text",
        "article_title",
        "body",
        "title",
        "selftext",
    }
)

FACT_CHECK_KEYS = frozenset({"claim_text", "verdict", "publisher", "url", "search_term"})
DSLD_KEYS = frozenset(
    {"product_id", "ingredient", "amount", "unit", "unit_raw", "amount_disclosed"}
)
REDDIT_KEYS = frozenset({"post_id", "text", "subreddit", "created_date"})
_MENTION_LEFT = re.compile(r"(?<![A-Za-z0-9_])/?u/", re.IGNORECASE)


def assert_no_forbidden_fields(
    records: Iterable[dict], allowed_keys: frozenset[str], raw: bytes, markers: Iterable[str]
) -> None:
    """Records have exactly ``allowed_keys`` and no forbidden value appears in ``raw``."""
    for record in records:
        keys = set(record)
        assert keys == allowed_keys, f"unexpected fields: {sorted(keys ^ allowed_keys)}"
        assert not {k.lower() for k in keys} & FORBIDDEN_FIELD_NAMES
    for marker in markers:
        assert marker.encode("utf-8") not in raw, f"forbidden value leaked: {marker}"


# Allowed content is lowercase only; forbidden values are uppercase-only markers, so a marker
# can never appear in the output by coincidence.
_lower = st.text(alphabet=string.ascii_lowercase, min_size=1, max_size=15)
_marker = st.text(alphabet=string.ascii_uppercase, min_size=8, max_size=12).map("ZZ".__add__)
_username = st.text(alphabet=string.ascii_uppercase + "_-", min_size=8, max_size=12).map(
    "ZZ".__add__
)


def _read_records(path: Path) -> tuple[list[dict], bytes]:
    if not path.exists():
        return [], b""
    raw = path.read_bytes()
    return [json.loads(line) for line in raw.decode("utf-8").splitlines()], raw


# Feature: data-collection-scripts, Property 4: Forbidden fields are never written
# **Validates: Requirements 2.4, 2.5, 2.6, 11.2, 11.3**
@given(
    claim_text=_lower,
    verdict=_lower,
    publisher=_lower,
    term=_lower,
    claimant=_marker,
    title=_marker,
    body=_marker,
    article=_marker,
)
def test_fact_check_never_writes_forbidden_fields(
    claim_text, verdict, publisher, term, claimant, title, body, article
):
    claim = {
        "text": claim_text,
        "claimant": claimant,
        "claimDate": "2024-01-01",
        "claimReview": [
            {
                "publisher": {"name": publisher, "site": claimant},
                "url": "https://example.org/" + publisher,
                "title": title,
                "textualRating": verdict,
                "body": body,
                "articleText": article,
                "languageCode": "en",
            }
        ],
    }
    with tempfile.TemporaryDirectory() as tmp:
        client = FactCheckClient(output_dir=tmp)
        client._store.load_existing_keys(client.output_path, lambda obj: str(obj["url"]))
        assert client._store_claim(claim, term) == 1
        records, raw = _read_records(client.output_path)
    assert len(records) == 1
    assert_no_forbidden_fields(records, FACT_CHECK_KEYS, raw, [claimant, title, body, article])


# Feature: data-collection-scripts, Property 4: Forbidden fields are never written
# **Validates: Requirements 11.1, 11.3**
@given(
    ingredient=_lower,
    amount=st.floats(min_value=0, max_value=1e6, allow_nan=False),
    unit=_lower,
    extra=_marker,
    brand=_marker,
)
def test_dsld_never_writes_forbidden_fields(ingredient, amount, unit, extra, brand):
    label = {
        "brandName": brand,
        "user": extra,
        "ingredientRows": [
            {
                "name": ingredient,
                "author": extra,
                "notes": brand,
                "quantity": [{"quantity": amount, "unit": unit, "operator": extra}],
                "nestedRows": [{"name": ingredient + "x", "claimant": extra}],
            }
        ],
    }
    records = [json.loads(json.dumps(r.__dict__)) for r in build_records("p1", label)]
    raw = json.dumps(records).encode("utf-8")
    assert len(records) == 2
    assert_no_forbidden_fields(records, DSLD_KEYS, raw, [extra, brand])


class _FakeResponse:
    def __init__(self, body: object) -> None:
        self.status_code = 200
        self.headers: dict[str, str] = {}
        self._body = body

    def json(self) -> object:
        return self._body


class _FakeSession:
    def __init__(self, listing: object) -> None:
        self._listing = listing

    def request(self, method, url, **kwargs):
        if url == TOKEN_URL:
            return _FakeResponse({"access_token": "tok"})
        return _FakeResponse(self._listing)


_mention_prefix = st.sampled_from(["u/", "/u/", "U/", "/U/"])


# Feature: data-collection-scripts, Property 4: Forbidden fields are never written
# **Validates: Requirements 5.6, 5.7, 11.1, 11.2, 11.4**
@given(
    users=st.lists(_username, min_size=1, max_size=3, unique=True),
    prefixes=st.lists(_mention_prefix, min_size=3, max_size=3),
    words=st.lists(_lower, min_size=1, max_size=4),
    flair=_marker,
)
def test_reddit_never_writes_forbidden_fields(users, prefixes, words, flair):
    author = users[0]
    mentions = [f"{prefixes[i % 3]}{users[i % len(users)]}" for i in range(3)]
    title = "is this legit? " + " ".join(words)
    selftext = f"{mentions[0]} said {' '.join(words)}, ask {mentions[1]}. cc {mentions[2]}"
    created = datetime(2024, 6, 1, tzinfo=UTC).timestamp()
    listing = {
        "data": {
            "after": None,
            "children": [
                {
                    "kind": "t3",
                    "data": {
                        "id": "abc123",
                        "title": title,
                        "selftext": selftext,
                        "created_utc": created,
                        "author": author,
                        "author_fullname": "t2_" + flair,
                        "author_flair_text": flair,
                        "link_flair_text": flair,
                        "permalink": f"/r/supplements/comments/abc123/{flair}/",
                        "url": f"https://www.reddit.com/user/{author}",
                    },
                }
            ],
        }
    }
    markers = [*users, flair, "t2_" + flair]

    # Pure helpers: identity fields are ignored and mentions scrubbed.
    post_id, text, _ = RedditClient._post_fields(listing["data"]["children"][0])
    assert post_id == "abc123"
    scrubbed = RedditClient._scrub_mentions(text)
    assert not _MENTION_LEFT.search(scrubbed)
    assert not any(u in scrubbed for u in users)

    # Full run through the real HttpClient with a fake session.
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        config_dir = root / "config"
        config_dir.mkdir()
        (config_dir / "licenses.yaml").write_text(
            'reddit: { license: "Reddit-API-ToS", redistributable: false }\n', encoding="utf-8"
        )
        out = root / "raw"
        out.mkdir()
        env = {
            "REDDIT_CLIENT_ID": "cid",
            "REDDIT_CLIENT_SECRET": "csecret",
            "REDDIT_USER_AGENT": "tests/0.0",
        }
        http = HttpClient(
            SOURCE_NAME,
            ALLOWED_HOSTS,
            RateLimiter({SOURCE_NAME: 100}, sleep=lambda s: None),
            RetryPolicy(1, sleep=lambda s: None),
            session=_FakeSession(listing),  # type: ignore[arg-type]
        )
        client = RedditClient(
            http,
            subreddits=["supplements"],
            output_dir=out,
            config_dir=config_dir,
            now=lambda: datetime(2024, 6, 15, tzinfo=UTC),
        )
        with mock.patch.dict(os.environ, env):
            summary = client.run()
        records, raw = _read_records(client.output_path)

    assert summary.written == 1
    assert_no_forbidden_fields(records, REDDIT_KEYS, raw, markers)
    assert not _MENTION_LEFT.search(records[0]["text"])
    assert "[user]" in records[0]["text"]
