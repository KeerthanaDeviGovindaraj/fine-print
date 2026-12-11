"""Reddit Data API collector for user-research posts (Req 5, 6.2-6.4, 7.4, 11.1, 11.2, 11.4).

Disabled by default (Req 5.21-5.24): the Reddit Data API now needs manual approval, so the
command-line entry point (``fp-collect-reddit`` / ``python -m collect.reddit``) refuses to run
unless the explicit opt-in flag ``--enable`` is given. Without it the command exits non-zero,
sends no request and writes nothing. See docs/decisions/0005-reddit-api-unavailable.md.
To enable it (only with approved API access), pass ``--enable`` plus the usual options.

Only official Reddit Data API endpoints are used (``www.reddit.com/api/v1/access_token`` for
OAuth and ``oauth.reddit.com`` for listings). No author, profile link or flair is ever stored,
and ``u/<name>`` mentions in text are replaced by ``[user]``.
"""

from __future__ import annotations

import argparse
import calendar
import logging
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from collect.common.env import MissingEnvError, redact, require_env
from collect.common.hosts import DisallowedHostError
from collect.common.http import HttpClient
from collect.common.license_config import LicenseConfigError, load_license_config
from collect.common.license_manifest import LicenseManifest, utc_now_iso
from collect.common.paths import DEFAULT_CONFIG_DIR, DEFAULT_OUTPUT_DIR
from collect.common.rate_limiter import RateLimiter
from collect.common.records import LicenseManifestEntry, RedditPostRecord
from collect.common.retry import RetryOutcome, RetryPolicy
from collect.common.storage import JsonlStore, StorageError

logger = logging.getLogger(__name__)

SOURCE_NAME = "reddit"
OUTPUT_FILENAME = "reddit_posts.jsonl"
TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
LISTING_URL = "https://oauth.reddit.com/r/{subreddit}/new"
ADR_PATH = "docs/decisions/0005-reddit-api-unavailable.md"
DISABLED_MESSAGE = (
    "Reddit collection is disabled: the Reddit Data API needs manual approval and is "
    f"unavailable. See {ADR_PATH}. To run it anyway with approved access, pass --enable."
)
ALLOWED_HOSTS: tuple[str, ...] = ("www.reddit.com", "oauth.reddit.com")
DEFAULT_REQUESTS_PER_SECOND = 1.0
PAGE_SIZE = 100

ENV_CLIENT_ID = "REDDIT_CLIENT_ID"
ENV_CLIENT_SECRET = "REDDIT_CLIENT_SECRET"
ENV_USER_AGENT = "REDDIT_USER_AGENT"

DEFAULT_MAX_POSTS = 100
MIN_MAX_POSTS, MAX_MAX_POSTS = 1, 1000
DEFAULT_WINDOW_MONTHS = 12
MIN_WINDOW_MONTHS, MAX_WINDOW_MONTHS = 1, 120
DEFAULT_PATTERNS: tuple[str, ...] = (r"is this legit", r"does .{1,200} work")

_SUBREDDIT_NAME = re.compile(r"[A-Za-z0-9_]{1,50}")
_MENTION = re.compile(r"(?<![A-Za-z0-9_])/?u/[A-Za-z0-9_-]+", re.IGNORECASE)
_INACCESSIBLE_STATUSES = frozenset({403, 404})
_REMOVED_BODIES = frozenset({"[removed]", "[deleted]"})


class RedditError(Exception):
    """Base class for fatal Reddit collection errors."""


class RedditSettingsError(RedditError):
    """A setting is missing or invalid. The message names the setting."""


class RedditAuthError(RedditError):
    """OAuth failed. The message never contains credential values."""


class RedditRequestError(RedditError):
    """A request failed after retries; collection stopped."""


@dataclass
class RedditRunSummary:
    """Outcome of a successful run."""

    written: int = 0
    matched_per_subreddit: dict[str, int] = field(default_factory=dict)
    skipped_subreddits: list[str] = field(default_factory=list)
    window_start: date | None = None
    window_end: date | None = None


def subtract_months(day: date, months: int) -> date:
    """``day`` minus ``months`` calendar months, clamped to the last day of the target month."""
    index = day.year * 12 + (day.month - 1) - months
    year, month = divmod(index, 12)
    month += 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last))


def _int_in_range(value: object, low: int, high: int) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if low <= value <= high else None


def validate_settings(
    subreddits: object,
    max_posts_per_subreddit: object,
    window_months: object,
    patterns: object,
) -> tuple[list[str], int, int, list[re.Pattern[str]]]:
    """Validate settings, returning normalized values. Raises ``RedditSettingsError``."""
    if (
        not isinstance(subreddits, (list, tuple))
        or not subreddits
        or not all(isinstance(s, str) for s in subreddits)
    ):
        raise RedditSettingsError("setting 'subreddits' must be a non-empty list of names")
    names = [s.strip().removeprefix("r/").removeprefix("/r/") for s in subreddits]
    if not all(_SUBREDDIT_NAME.fullmatch(n) for n in names):
        raise RedditSettingsError(
            "setting 'subreddits' contains an empty or invalid subreddit name"
        )
    max_posts = _int_in_range(max_posts_per_subreddit, MIN_MAX_POSTS, MAX_MAX_POSTS)
    if max_posts is None:
        raise RedditSettingsError(
            f"setting 'max_posts_per_subreddit' must be an integer from {MIN_MAX_POSTS} "
            f"to {MAX_MAX_POSTS}"
        )
    months = _int_in_range(window_months, MIN_WINDOW_MONTHS, MAX_WINDOW_MONTHS)
    if months is None:
        raise RedditSettingsError(
            f"setting 'window_months' must be an integer from {MIN_WINDOW_MONTHS} "
            f"to {MAX_WINDOW_MONTHS}"
        )
    if not isinstance(patterns, (list, tuple)) or not patterns:
        raise RedditSettingsError("setting 'phrase_patterns' must be a non-empty list")
    compiled: list[re.Pattern[str]] = []
    for pattern in patterns:
        if not isinstance(pattern, str) or not pattern.strip():
            raise RedditSettingsError("setting 'phrase_patterns' contains an empty pattern")
        try:
            compiled.append(re.compile(pattern, re.IGNORECASE))
        except re.error as exc:
            raise RedditSettingsError(
                f"setting 'phrase_patterns' has an invalid regular expression: {exc}"
            ) from exc
    return names, max_posts, months, compiled


def _utc_now() -> datetime:
    return datetime.now(UTC)


class RedditClient:
    """Collects posts that match phrase patterns from configured subreddits."""

    def __init__(
        self,
        http: HttpClient,
        *,
        subreddits: Sequence[str] | None = None,
        max_posts_per_subreddit: object = DEFAULT_MAX_POSTS,
        window_months: object = DEFAULT_WINDOW_MONTHS,
        phrase_patterns: Sequence[str] | None = None,
        output_dir: Path | str = DEFAULT_OUTPUT_DIR,
        config_dir: Path | str = DEFAULT_CONFIG_DIR,
        now: Callable[[], datetime] = _utc_now,
        store: JsonlStore | None = None,
    ) -> None:
        self._http = http
        self._subreddits = list(subreddits) if subreddits is not None else []
        self._max_posts = max_posts_per_subreddit
        self._window_months = window_months
        self._patterns: list[str] = list(
            phrase_patterns if phrase_patterns is not None else DEFAULT_PATTERNS
        )
        self._output_dir = Path(output_dir)
        self._config_dir = Path(config_dir)
        self._now = now
        self._store = store or JsonlStore(logger)

    @staticmethod
    def _scrub_mentions(text: str) -> str:
        """Replace every ``u/<name>`` and ``/u/<name>`` mention with ``[user]``."""
        return _MENTION.sub("[user]", text)

    @property
    def output_path(self) -> Path:
        return self._output_dir / OUTPUT_FILENAME

    def run(self) -> RedditRunSummary:
        """Collect posts. Raises a ``RedditError`` subclass (or config/env errors) on failure."""
        # 1. Settings, before any request (Req 5.3, 5.18).
        names, max_posts, window_months, patterns = validate_settings(
            self._subreddits, self._max_posts, self._window_months, self._patterns
        )
        # 2. License entry and environment (Req 5.20, 6.3).
        license_entry = load_license_config(self._config_dir / "licenses.yaml").require(SOURCE_NAME)
        env = require_env([ENV_CLIENT_ID, ENV_CLIENT_SECRET, ENV_USER_AGENT])
        user_agent = env[ENV_USER_AGENT]

        # 3. OAuth (Req 5.1, 5.10).
        token = self._authenticate(env[ENV_CLIENT_ID], env[ENV_CLIENT_SECRET], user_agent)

        # 4. Date window (Req 5.15).
        end = self._now().astimezone(UTC).date()
        start = subtract_months(end, window_months)
        summary = RedditRunSummary(window_start=start, window_end=end)

        path = self.output_path
        self._store.load_existing_keys(path, lambda obj: str(obj["post_id"]))
        headers = {"Authorization": f"bearer {token}", "User-Agent": user_agent}

        failure: RedditRequestError | None = None
        try:
            for name in names:
                count = self._collect_subreddit(
                    name, headers, patterns, max_posts, start, end, summary
                )
                if count is None:
                    summary.skipped_subreddits.append(name)
                else:
                    summary.matched_per_subreddit[name] = count
        except RedditRequestError as exc:
            failure = exc
        finally:
            self._store.log_summary("reddit:")
            # 7. Manifest entry for the output file (Req 5.19).
            if path.exists():
                LicenseManifest(self._output_dir).add(
                    LicenseManifestEntry(
                        file=OUTPUT_FILENAME,
                        source=SOURCE_NAME,
                        license=license_entry.license,
                        redistributable=license_entry.redistributable,
                        downloaded_at=utc_now_iso(),
                    )
                )
        if failure is not None:
            raise failure
        summary.written = self._store.written
        return summary

    def _authenticate(self, client_id: str, client_secret: str, user_agent: str) -> str:
        try:
            outcome = self._http.post(
                TOKEN_URL,
                headers={"User-Agent": user_agent},
                data={"grant_type": "client_credentials"},
                auth=(client_id, client_secret),
            )
        except DisallowedHostError as exc:
            raise RedditAuthError(redact(f"Reddit authentication blocked: {exc}")) from exc
        if not outcome.ok:
            raise RedditAuthError(
                redact(
                    "Reddit authentication failed: "
                    f"status={outcome.last_status} error={outcome.last_error}"
                )
            )
        body = _json_body(outcome)
        token = body.get("access_token") if isinstance(body, dict) else None
        if not isinstance(token, str) or not token:
            raise RedditAuthError("Reddit authentication failed: no access token in response")
        return token

    def _collect_subreddit(
        self,
        name: str,
        headers: dict[str, str],
        patterns: list[re.Pattern[str]],
        max_posts: int,
        start: date,
        end: date,
        summary: RedditRunSummary,
    ) -> int | None:
        """Collect one subreddit. Returns the match count, or None if it was skipped."""
        url = LISTING_URL.format(subreddit=name)
        matched = 0
        after: str | None = None
        while matched < max_posts:
            params: dict[str, str | int] = {"limit": PAGE_SIZE, "raw_json": 1}
            if after:
                params["after"] = after
            try:
                outcome = self._http.get(url, params=params, headers=headers)
            except DisallowedHostError as exc:
                raise RedditRequestError(
                    redact(f"Reddit request blocked (disallowed host) for r/{name}: {exc}")
                ) from exc
            if not outcome.ok:
                if outcome.last_status in _INACCESSIBLE_STATUSES:
                    logger.warning("Skipping subreddit r/%s: missing or inaccessible", name)
                    return None if matched == 0 and after is None else matched
                raise RedditRequestError(
                    redact(
                        f"Reddit request failed for r/{name}: "
                        f"status={outcome.last_status} error={outcome.last_error}"
                    )
                )
            body = _json_body(outcome)
            data = body.get("data") if isinstance(body, dict) else None
            children = data.get("children") if isinstance(data, dict) else None
            if not isinstance(data, dict) or not isinstance(children, list):
                if after is None:
                    logger.warning("Skipping subreddit r/%s: missing or inaccessible", name)
                    return None
                raise RedditRequestError(f"Reddit request failed for r/{name}: malformed listing")

            for child in children:
                post = self._post_fields(child)
                if post is None:
                    continue
                post_id, text, created = post
                if not any(p.search(text) for p in patterns):
                    continue
                if not (start <= created <= end):
                    continue
                matched += 1
                record = RedditPostRecord(
                    post_id=post_id,
                    text=self._scrub_mentions(text),
                    subreddit=name,
                    created_date=created.isoformat(),
                )
                self._store.append_if_new(self.output_path, record, post_id)
                if matched >= max_posts:
                    break
            next_after = data.get("after")
            if not isinstance(next_after, str) or not next_after:
                break
            after = next_after
        return matched

    @staticmethod
    def _post_fields(child: object) -> tuple[str, str, date] | None:
        """Extract (post_id, text, created date) from a listing child; identity is ignored."""
        if not isinstance(child, dict) or child.get("kind") not in (None, "t3"):
            return None
        post = child.get("data")
        if not isinstance(post, dict):
            return None
        post_id = post.get("id")
        created_utc = post.get("created_utc")
        if not isinstance(post_id, str) or not post_id:
            return None
        if isinstance(created_utc, bool) or not isinstance(created_utc, (int, float)):
            return None
        title = post.get("title")
        body = post.get("selftext")
        parts: list[str] = []
        if isinstance(title, str) and title.strip():
            parts.append(title.strip())
        if isinstance(body, str) and body.strip() and body.strip() not in _REMOVED_BODIES:
            parts.append(body.strip())
        if not parts:
            return None
        created = datetime.fromtimestamp(float(created_utc), UTC).date()
        return post_id, "\n\n".join(parts), created


def _json_body(outcome: RetryOutcome) -> object:
    try:
        return outcome.response.json() if outcome.response is not None else None
    except ValueError:
        return None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="collect.reddit", description=__doc__)
    parser.add_argument(
        "--enable",
        action="store_true",
        help="explicit opt-in; Reddit collection is disabled without it (see the ADR)",
    )
    parser.add_argument("--subreddit", action="append", dest="subreddits", default=None)
    parser.add_argument("--max-posts-per-subreddit", default=str(DEFAULT_MAX_POSTS))
    parser.add_argument("--window-months", default=str(DEFAULT_WINDOW_MONTHS))
    parser.add_argument("--pattern", action="append", dest="patterns", default=None)
    parser.add_argument("--config-dir", type=Path, default=DEFAULT_CONFIG_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    return parser


def _as_int(text: str) -> object:
    try:
        return int(text)
    except ValueError:
        return text  # rejected by validate_settings, which names the setting


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.enable:
        print(f"error: {DISABLED_MESSAGE}", file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    http = HttpClient(
        SOURCE_NAME,
        ALLOWED_HOSTS,
        RateLimiter({SOURCE_NAME: DEFAULT_REQUESTS_PER_SECOND}),
        RetryPolicy(),
    )
    client = RedditClient(
        http,
        subreddits=args.subreddits,
        max_posts_per_subreddit=_as_int(args.max_posts_per_subreddit),
        window_months=_as_int(args.window_months),
        phrase_patterns=args.patterns,
        output_dir=args.output_dir,
        config_dir=args.config_dir,
    )
    try:
        summary = client.run()
    except (RedditError, LicenseConfigError, MissingEnvError, StorageError) as exc:
        print(redact(f"error: {exc}"), file=sys.stderr)
        return 1
    logger.info(
        "reddit: wrote %d posts; skipped subreddits: %s",
        summary.written,
        ", ".join(summary.skipped_subreddits) or "none",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
