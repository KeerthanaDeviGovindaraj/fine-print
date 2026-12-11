"""Reddit client tests (Req 5.1-5.20, 8.9, 12.3). No network."""

from __future__ import annotations

import copy
import json
import logging
import re
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from collect import reddit
from collect.common.http import HttpClient
from collect.common.rate_limiter import RateLimiter
from collect.common.retry import RetryPolicy
from collect.reddit import (
    ALLOWED_HOSTS,
    LISTING_URL,
    SOURCE_NAME,
    TOKEN_URL,
    RedditAuthError,
    RedditClient,
    RedditRequestError,
    RedditSettingsError,
    subtract_months,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "reddit"
NOW = datetime(2024, 6, 15, 10, 0, tzinfo=UTC)
CLIENT_ID = "fake-client-id"
CLIENT_SECRET = "fake-client-secret"
USER_AGENT = "fine-print-tests/0.0"
FAKE_TOKEN = "fake-token-for-tests"
MID_WINDOW_TS = 1714564800  # 2024-05-01 12:00 UTC


class FakeResponse:
    def __init__(self, status_code: int, body: object) -> None:
        self.status_code = status_code
        self._body = body
        self.headers: dict[str, str] = {}

    def json(self) -> object:
        return self._body


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _listing(*posts: tuple[str, str, int], after: str | None = None) -> dict:
    return {
        "kind": "Listing",
        "data": {
            "after": after,
            "children": [
                {
                    "kind": "t3",
                    "data": {"id": pid, "title": title, "selftext": "", "created_utc": ts},
                }
                for pid, title, ts in posts
            ],
        },
    }


Handler = Callable[[str, dict], FakeResponse]


class FakeSession:
    """Routes the OAuth call and each listing call to canned responses; records every call."""

    def __init__(
        self,
        listings: dict[str, list[FakeResponse]] | None = None,
        token: FakeResponse | None = None,
        default: dict | None = None,
    ) -> None:
        self.listings = {k: list(v) for k, v in (listings or {}).items()}
        self.token = token or FakeResponse(200, _load("token.json"))
        self.default = default
        self.calls: list[dict] = []

    def request(self, method: str, url: str, **kwargs: object) -> FakeResponse:
        self.calls.append({"method": method, "url": url, **kwargs})
        if url == TOKEN_URL:
            return self.token
        for name, queue in self.listings.items():
            if url == LISTING_URL.format(subreddit=name) and queue:
                return queue.pop(0)
        if self.default is not None:
            return FakeResponse(200, copy.deepcopy(self.default))
        return FakeResponse(404, {})

    @property
    def listing_calls(self) -> list[dict]:
        return [c for c in self.calls if c["url"] != TOKEN_URL]


def _http(session: FakeSession) -> HttpClient:
    return HttpClient(
        SOURCE_NAME,
        ALLOWED_HOSTS,
        RateLimiter({SOURCE_NAME: 100}, sleep=lambda s: None),
        RetryPolicy(3, sleep=lambda s: None),
        session=session,  # type: ignore[arg-type]
    )


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REDDIT_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("REDDIT_CLIENT_SECRET", CLIENT_SECRET)
    monkeypatch.setenv("REDDIT_USER_AGENT", USER_AGENT)


@pytest.fixture
def patched_http(monkeypatch: pytest.MonkeyPatch) -> Callable[[FakeSession], None]:
    """Make ``main()`` use a sleep-free HttpClient bound to a fake session."""

    def install(session: FakeSession) -> None:
        monkeypatch.setattr(
            reddit,
            "HttpClient",
            lambda source, hosts, limiter, retry: _http(session),
        )

    return install


def _client(
    session: FakeSession,
    raw_dir: Path,
    licenses_yaml: Path,
    **kwargs: object,
) -> RedditClient:
    options: dict[str, object] = {"subreddits": ["supplements"]}
    options.update(kwargs)
    return RedditClient(
        _http(session),
        output_dir=raw_dir,
        config_dir=licenses_yaml.parent,
        now=lambda: NOW,
        **options,  # type: ignore[arg-type]
    )


def _records(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _cli(raw_dir: Path, licenses_yaml: Path, *extra: str) -> list[str]:
    return [
        "--enable",
        "--output-dir",
        str(raw_dir),
        "--config-dir",
        str(licenses_yaml.parent),
        *extra,
    ]


# --- auth and query (Req 5.1, 5.2, 5.10) ---------------------------------------------------


@pytest.mark.usefixtures("env")
def test_reddit_auth_and_query(raw_dir: Path, licenses_yaml: Path) -> None:
    session = FakeSession(default=_load("listing.json"))
    client = _client(session, raw_dir, licenses_yaml, subreddits=["supplements", "sleep"])

    client.run()

    first = session.calls[0]
    assert first["url"] == TOKEN_URL
    assert first["method"] == "POST"
    assert first["auth"] == (CLIENT_ID, CLIENT_SECRET)
    assert first["headers"]["User-Agent"] == USER_AGENT
    assert [c["url"] for c in session.calls if c["url"] == TOKEN_URL] == [TOKEN_URL]

    urls = {c["url"] for c in session.listing_calls}
    assert urls == {
        LISTING_URL.format(subreddit="supplements"),
        LISTING_URL.format(subreddit="sleep"),
    }
    for call in session.listing_calls:
        assert call["headers"]["Authorization"] == f"bearer {FAKE_TOKEN}"
        assert call["headers"]["User-Agent"] == USER_AGENT


# --- phrase patterns (Req 5.4, 5.5, 5.12-5.14) ----------------------------------------------


@pytest.mark.usefixtures("env")
def test_reddit_phrase_patterns_default_case_insensitive(
    raw_dir: Path, licenses_yaml: Path
) -> None:
    session = FakeSession(default=_load("listing.json"))
    # Listing timestamps are 2024-05-01, inside the window ending NOW.
    summary = _client(session, raw_dir, licenses_yaml).run()

    ids = sorted(r["post_id"] for r in _records(raw_dir / "reddit_posts.jsonl"))
    assert ids == ["lst1", "lst2", "lst3"]  # lst4-lst6 do not match and are skipped
    assert summary.matched_per_subreddit == {"supplements": 3}


@pytest.mark.usefixtures("env")
def test_reddit_phrase_patterns_custom(raw_dir: Path, licenses_yaml: Path) -> None:
    session = FakeSession(default=_load("listing.json"))
    client = _client(session, raw_dir, licenses_yaml, phrase_patterns=["PROTEIN powder"])

    client.run()

    assert [r["post_id"] for r in _records(raw_dir / "reddit_posts.jsonl")] == ["lst4"]


@pytest.mark.usefixtures("env")
@pytest.mark.parametrize(
    ("x_length", "should_match"),
    [(0, False), (1, True), (200, True), (201, False)],
)
def test_reddit_phrase_patterns_x_length(
    raw_dir: Path, licenses_yaml: Path, x_length: int, should_match: bool
) -> None:
    title = "does " + "a" * x_length + " work" if x_length else "does  work"
    session = FakeSession(default=_listing(("p1", title, MID_WINDOW_TS)))

    _client(session, raw_dir, licenses_yaml).run()

    path = raw_dir / "reddit_posts.jsonl"
    assert path.exists() == should_match
    if should_match:
        assert [r["post_id"] for r in _records(path)] == ["p1"]


# --- date window and cap (Req 5.8, 5.9, 5.15, 5.16) -----------------------------------------


@pytest.mark.usefixtures("env")
def test_reddit_date_window_and_cap(raw_dir: Path, licenses_yaml: Path) -> None:
    session = FakeSession(default=_load("dated_listing.json"))

    summary = _client(session, raw_dir, licenses_yaml).run()

    ids = [r["post_id"] for r in _records(raw_dir / "reddit_posts.jsonl")]
    # Window is 2023-06-15 .. 2024-06-15 inclusive; the future post and older posts are dropped.
    assert ids == ["dt_end", "dt_mid", "dt_leap", "dt_start"]
    assert summary.matched_per_subreddit == {"supplements": 4}
    assert summary.window_start == date(2023, 6, 15)
    assert summary.window_end == date(2024, 6, 15)


@pytest.mark.usefixtures("env")
def test_reddit_cap_counts_only_in_window_matches(raw_dir: Path, licenses_yaml: Path) -> None:
    session = FakeSession(default=_load("dated_listing.json"))

    summary = _client(session, raw_dir, licenses_yaml, max_posts_per_subreddit=2).run()

    # dt_future is outside the window and is not counted toward the cap.
    ids = [r["post_id"] for r in _records(raw_dir / "reddit_posts.jsonl")]
    assert ids == ["dt_end", "dt_mid"]
    assert summary.matched_per_subreddit == {"supplements": 2}


@pytest.mark.usefixtures("env")
def test_reddit_cap_counts_already_stored_posts(raw_dir: Path, licenses_yaml: Path) -> None:
    first = FakeSession(default=_load("dated_listing.json"))
    _client(first, raw_dir, licenses_yaml, max_posts_per_subreddit=1).run()
    path = raw_dir / "reddit_posts.jsonl"
    assert [r["post_id"] for r in _records(path)] == ["dt_end"]

    second = FakeSession(default=_load("dated_listing.json"))
    summary = _client(second, raw_dir, licenses_yaml, max_posts_per_subreddit=2).run()

    # dt_end (already stored) counts toward the cap of 2, so only dt_mid is new.
    assert summary.written == 1
    assert [r["post_id"] for r in _records(path)] == ["dt_end", "dt_mid"]


@pytest.mark.usefixtures("env")
def test_reddit_created_date_is_utc_iso(raw_dir: Path, licenses_yaml: Path) -> None:
    session = FakeSession(default=_load("dated_listing.json"))

    _client(session, raw_dir, licenses_yaml).run()

    by_id = {r["post_id"]: r for r in _records(raw_dir / "reddit_posts.jsonl")}
    # dt_leap is 2024-02-29 23:30 UTC; dt_end is 23:59:59 UTC on the window end.
    assert by_id["dt_leap"]["created_date"] == "2024-02-29"
    assert by_id["dt_end"]["created_date"] == "2024-06-15"
    assert all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", r["created_date"]) for r in by_id.values())


# --- window month clamping (Req 5.15) -------------------------------------------------------


@pytest.mark.parametrize(
    ("day", "months", "expected"),
    [
        (date(2024, 3, 31), 1, date(2024, 2, 29)),
        (date(2023, 3, 31), 1, date(2023, 2, 28)),
        (date(2024, 1, 31), 2, date(2023, 11, 30)),
        (date(2024, 1, 15), 1, date(2023, 12, 15)),
        (date(2024, 6, 15), 12, date(2023, 6, 15)),
        (date(2024, 2, 29), 12, date(2023, 2, 28)),
    ],
)
def test_reddit_window_month_clamping(day: date, months: int, expected: date) -> None:
    assert subtract_months(day, months) == expected


@pytest.mark.usefixtures("env")
def test_reddit_window_month_clamping_in_run(raw_dir: Path, licenses_yaml: Path) -> None:
    session = FakeSession(default=_listing(("p1", "is this legit", MID_WINDOW_TS)))
    client = RedditClient(
        _http(session),
        subreddits=["supplements"],
        window_months=1,
        output_dir=raw_dir,
        config_dir=licenses_yaml.parent,
        now=lambda: datetime(2024, 3, 31, 12, tzinfo=UTC),
    )

    summary = client.run()

    assert summary.window_start == date(2024, 2, 29)
    assert summary.window_end == date(2024, 3, 31)


# --- settings validation (Req 5.3, 5.17, 5.18) ----------------------------------------------


@pytest.mark.usefixtures("env")
@pytest.mark.parametrize(
    ("args", "setting"),
    [
        ([], "subreddits"),
        (["--subreddit", ""], "subreddits"),
        (["--subreddit", "a", "--max-posts-per-subreddit", "0"], "max_posts_per_subreddit"),
        (["--subreddit", "a", "--max-posts-per-subreddit", "1001"], "max_posts_per_subreddit"),
        (["--subreddit", "a", "--max-posts-per-subreddit", "ten"], "max_posts_per_subreddit"),
        (["--subreddit", "a", "--window-months", "0"], "window_months"),
        (["--subreddit", "a", "--window-months", "121"], "window_months"),
        (["--subreddit", "a", "--window-months", "x"], "window_months"),
        (["--subreddit", "a", "--pattern", ""], "phrase_patterns"),
        (["--subreddit", "a", "--pattern", "(unclosed"], "phrase_patterns"),
    ],
)
def test_reddit_settings_validation(
    args: list[str],
    setting: str,
    raw_dir: Path,
    licenses_yaml: Path,
    patched_http: Callable[[FakeSession], None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    session = FakeSession(default=_load("listing.json"))
    patched_http(session)

    code = reddit.main(_cli(raw_dir, licenses_yaml, *args))

    assert code != 0
    assert setting in capsys.readouterr().err
    assert session.calls == []  # not even the OAuth request
    assert list(raw_dir.iterdir()) == []


@pytest.mark.usefixtures("env")
def test_reddit_settings_validation_boundaries_accepted() -> None:
    names, max_posts, months, patterns = reddit.validate_settings(["a"], 1000, 120, ["x"])
    assert (names, max_posts, months, len(patterns)) == (["a"], 1000, 120, 1)
    with pytest.raises(RedditSettingsError, match="max_posts_per_subreddit"):
        reddit.validate_settings(["a"], True, 12, ["x"])
    with pytest.raises(RedditSettingsError, match="subreddits"):
        reddit.validate_settings([], 10, 12, ["x"])


@pytest.mark.usefixtures("env")
def test_reddit_missing_env_vars_fail_before_any_request(
    monkeypatch: pytest.MonkeyPatch,
    raw_dir: Path,
    licenses_yaml: Path,
    patched_http: Callable[[FakeSession], None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    for name in ("REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET", "REDDIT_USER_AGENT"):
        monkeypatch.delenv(name)
    session = FakeSession(default=_load("listing.json"))
    patched_http(session)

    code = reddit.main(_cli(raw_dir, licenses_yaml, "--subreddit", "supplements"))

    err = capsys.readouterr().err
    assert code != 0
    for name in ("REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET", "REDDIT_USER_AGENT"):
        assert name in err
    assert session.calls == []


# --- auth rejected (Req 5.11) ---------------------------------------------------------------


@pytest.mark.usefixtures("env")
def test_reddit_auth_rejected(
    raw_dir: Path,
    licenses_yaml: Path,
    patched_http: Callable[[FakeSession], None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    session = FakeSession(token=FakeResponse(401, _load("token_401.json")))
    with pytest.raises(RedditAuthError) as excinfo:
        _client(session, raw_dir, licenses_yaml).run()
    assert CLIENT_ID not in str(excinfo.value)
    assert CLIENT_SECRET not in str(excinfo.value)
    assert session.listing_calls == []
    assert list(raw_dir.iterdir()) == []

    session = FakeSession(token=FakeResponse(401, _load("token_401.json")))
    patched_http(session)
    code = reddit.main(_cli(raw_dir, licenses_yaml, "--subreddit", "supplements"))

    captured = capsys.readouterr()
    assert code != 0
    assert CLIENT_ID not in captured.err + captured.out
    assert CLIENT_SECRET not in captured.err + captured.out
    assert session.listing_calls == []
    assert list(raw_dir.iterdir()) == []


# --- inaccessible subreddit (Req 5.17) ------------------------------------------------------


@pytest.mark.usefixtures("env")
def test_reddit_inaccessible_subreddit_skipped(
    raw_dir: Path, licenses_yaml: Path, caplog: pytest.LogCaptureFixture
) -> None:
    session = FakeSession(
        listings={
            "privatesub": [FakeResponse(403, _load("forbidden.json"))],
            "missingsub": [FakeResponse(404, {})],
            "supplements": [FakeResponse(200, _load("listing.json"))],
        }
    )
    client = _client(
        session, raw_dir, licenses_yaml, subreddits=["privatesub", "missingsub", "supplements"]
    )

    with caplog.at_level(logging.WARNING, logger="collect.reddit"):
        summary = client.run()

    assert summary.skipped_subreddits == ["privatesub", "missingsub"]
    assert summary.written == 3
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("privatesub" in m for m in warnings)
    assert any("missingsub" in m for m in warnings)
    assert {r["subreddit"] for r in _records(raw_dir / "reddit_posts.jsonl")} == {"supplements"}


# --- failure exits non-zero (Req 5.19, 7.x) -------------------------------------------------


@pytest.mark.usefixtures("env")
def test_reddit_failure_exits_nonzero_keeping_written_records(
    raw_dir: Path, licenses_yaml: Path
) -> None:
    page_one = _listing(("p1", "is this legit", MID_WINDOW_TS), after="cursor1")
    session = FakeSession(
        listings={
            "supplements": [FakeResponse(200, page_one)] + [FakeResponse(500, {})] * 3,
            "sleep": [FakeResponse(200, _load("listing.json"))],
        }
    )
    client = _client(session, raw_dir, licenses_yaml, subreddits=["supplements", "sleep"])

    with pytest.raises(RedditRequestError, match="status=500"):
        client.run()

    assert [r["post_id"] for r in _records(raw_dir / "reddit_posts.jsonl")] == ["p1"]
    assert all(c["url"] != LISTING_URL.format(subreddit="sleep") for c in session.calls)


@pytest.mark.usefixtures("env")
def test_reddit_failure_main_exit_code_names_failure(
    raw_dir: Path,
    licenses_yaml: Path,
    patched_http: Callable[[FakeSession], None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    session = FakeSession(listings={"supplements": [FakeResponse(500, {})] * 3})
    patched_http(session)

    code = reddit.main(_cli(raw_dir, licenses_yaml, "--subreddit", "supplements"))

    assert code != 0
    assert "status=500" in capsys.readouterr().err


# --- output file, manifest, idempotency (Req 5.19, 5.20, 8.9) -------------------------------


@pytest.mark.usefixtures("env")
def test_reddit_output_separate_file_and_manifest(raw_dir: Path, licenses_yaml: Path) -> None:
    claims = raw_dir / "claims.jsonl"
    fact_checks = raw_dir / "fact_checks.jsonl"
    claims.write_text('{"claim_id": "c1"}\n', encoding="utf-8")
    fact_checks.write_text('{"claim_id": "f1"}\n', encoding="utf-8")
    session = FakeSession(default=_load("listing.json"))

    _client(session, raw_dir, licenses_yaml).run()

    assert claims.read_text(encoding="utf-8") == '{"claim_id": "c1"}\n'
    assert fact_checks.read_text(encoding="utf-8") == '{"claim_id": "f1"}\n'
    assert {p.name for p in raw_dir.iterdir()} == {
        "claims.jsonl",
        "fact_checks.jsonl",
        "reddit_posts.jsonl",
        "license_manifest.jsonl",
    }
    manifest = _records(raw_dir / "license_manifest.jsonl")
    assert len(manifest) == 1
    entry = manifest[0]
    assert entry["file"] == "reddit_posts.jsonl"
    assert entry["source"] == "reddit"
    assert entry["license"] == "Reddit-API-ToS"
    assert entry["redistributable"] is False
    for record in _records(raw_dir / "reddit_posts.jsonl"):
        assert set(record) == {"post_id", "text", "subreddit", "created_date"}


@pytest.mark.usefixtures("env")
def test_reddit_missing_license_entry_fails_before_any_request(
    raw_dir: Path,
    licenses_yaml: Path,
    patched_http: Callable[[FakeSession], None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    lines = licenses_yaml.read_text(encoding="utf-8").splitlines()
    licenses_yaml.write_text(
        "\n".join(line for line in lines if not line.startswith("reddit:")) + "\n",
        encoding="utf-8",
    )
    session = FakeSession(default=_load("listing.json"))
    patched_http(session)

    code = reddit.main(_cli(raw_dir, licenses_yaml, "--subreddit", "supplements"))

    assert code != 0
    assert "reddit" in capsys.readouterr().err
    assert session.calls == []
    assert list(raw_dir.iterdir()) == []


@pytest.mark.usefixtures("env")
def test_reddit_rerun_is_idempotent(raw_dir: Path, licenses_yaml: Path) -> None:
    first = _client(FakeSession(default=_load("listing.json")), raw_dir, licenses_yaml).run()
    posts = raw_dir / "reddit_posts.jsonl"
    manifest = raw_dir / "license_manifest.jsonl"
    posts_bytes, manifest_bytes = posts.read_bytes(), manifest.read_bytes()
    assert first.written == 3

    second = _client(FakeSession(default=_load("listing.json")), raw_dir, licenses_yaml).run()

    assert second.written == 0
    assert posts.read_bytes() == posts_bytes
    assert manifest.read_bytes() == manifest_bytes


# --- disabled by default (Req 5.21-5.24, 12.34) ----------------------------------------------
def test_reddit_main_without_enable_refuses_and_does_nothing(
    tmp_path: Path,
    patched_http: Callable[[FakeSession], None],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET", "REDDIT_USER_AGENT"):
        monkeypatch.delenv(name, raising=False)
    session = FakeSession(default=_load("listing.json"))
    patched_http(session)
    out = tmp_path / "out"
    out.mkdir()
    missing_config = tmp_path / "no-config"  # no licenses.yaml, no credentials
    code = reddit.main(
        [
            "--subreddit",
            "supplements",
            "--output-dir",
            str(out),
            "--config-dir",
            str(missing_config),
        ]
    )
    err = capsys.readouterr().err
    assert code != 0
    assert session.calls == []
    assert list(out.iterdir()) == []
    assert not missing_config.exists()
    assert "docs/decisions/0005-reddit-api-unavailable.md" in err
    assert "manual approval" in err
    assert "REDDIT_CLIENT_ID" not in err


def test_reddit_main_without_enable_skips_settings_validation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = reddit.main(["--max-posts-per-subreddit", "0", "--output-dir", str(tmp_path)])
    err = capsys.readouterr().err
    assert code != 0
    assert "max_posts_per_subreddit" not in err
    assert "0005-reddit-api-unavailable" in err
    assert list(tmp_path.iterdir()) == []


@pytest.mark.usefixtures("env")
def test_reddit_main_with_enable_runs_as_before(
    raw_dir: Path,
    licenses_yaml: Path,
    patched_http: Callable[[FakeSession], None],
) -> None:
    session = FakeSession(default=_load("listing.json"))
    patched_http(session)
    code = reddit.main(_cli(raw_dir, licenses_yaml, "--subreddit", "supplements"))
    assert code == 0
    assert session.calls
