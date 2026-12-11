"""Collect fact-check reviews from the Google Fact Check Tools API (Req 2)."""

from __future__ import annotations

import argparse
import logging
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from collect.common.env import MissingEnvError, redact, require_env
from collect.common.hosts import DisallowedHostError
from collect.common.http import DEFAULT_TIMEOUT_S, HttpClient
from collect.common.ids import fact_check_key
from collect.common.license_config import LicenseConfigError, load_license_config
from collect.common.license_manifest import LicenseManifest
from collect.common.paths import DEFAULT_LICENSES_PATH, DEFAULT_OUTPUT_DIR
from collect.common.rate_limiter import RateLimiter
from collect.common.records import FactCheckRecord, LicenseManifestEntry
from collect.common.retry import RetryPolicy
from collect.common.storage import JsonlStore, StorageError

logger = logging.getLogger(__name__)

SOURCE = "fact_check_api"
API_KEY_ENV = "GOOGLE_FACT_CHECK_API_KEY"
API_HOST = "factchecktools.googleapis.com"
API_URL = f"https://{API_HOST}/v1alpha1/claims:search"
OUTPUT_FILENAME = "fact_check.jsonl"
DEFAULT_TERMS: tuple[str, ...] = ("supplement", "cure", "detox", "sleep", "testosterone")
MAX_PAGES = 20
PAGE_SIZE = 100
MIN_TERMS = 1
MAX_TERMS = 50
MAX_TERM_LENGTH = 100
DEFAULT_RPS = 5.0
LANGUAGE_CODE = "en"


class SearchTermError(ValueError):
    """The supplied search-term list violates the 1-50 terms / 1-100 chars constraints."""


class MaxPagesError(ValueError):
    """``max_pages`` is not an integer from 1 to 20."""


def validate_max_pages(value: object) -> int:
    """Return ``value`` if it is an int (not bool) from 1 to ``MAX_PAGES``, else raise."""
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_PAGES:
        raise MaxPagesError(f"max_pages: expected an integer from 1 to {MAX_PAGES}, got {value!r}")
    return value


def parse_max_pages(raw: str | None) -> int:
    """Parse the ``--max-pages`` string (default 20 when absent) and validate its range."""
    if raw is None:
        return MAX_PAGES
    if re.fullmatch(r"-?[0-9]+", raw) is None:
        raise MaxPagesError(f"max_pages: expected an integer from 1 to {MAX_PAGES}, got {raw!r}")
    return validate_max_pages(int(raw))


def validate_terms(terms: Sequence[str]) -> list[str]:
    """Return ``terms`` as a list if it has 1-50 terms of 1-100 characters, else raise."""
    if not MIN_TERMS <= len(terms) <= MAX_TERMS:
        raise SearchTermError(
            f"search terms: expected {MIN_TERMS} to {MAX_TERMS} terms, got {len(terms)}"
        )
    for term in terms:
        if not isinstance(term, str) or not 1 <= len(term) <= MAX_TERM_LENGTH:
            raise SearchTermError(
                f"search terms: each term must be 1 to {MAX_TERM_LENGTH} characters long"
            )
    return list(terms)


def _text(value: object) -> str | None:
    """Return ``value`` if it is a non-blank string, else None."""
    if isinstance(value, str) and value.strip():
        return value
    return None


def _record_key(obj: Mapping[str, Any]) -> str:
    return fact_check_key(obj["claim_text"], obj["publisher"], obj["url"])


def build_http_client(timeout: float = DEFAULT_TIMEOUT_S, rps: float = DEFAULT_RPS) -> HttpClient:
    """Create the default HttpClient (rate limited, retried, host allow-listed)."""
    return HttpClient(
        source=SOURCE,
        allowed_hosts=[API_HOST],
        rate_limiter=RateLimiter({SOURCE: rps}),
        retry_policy=RetryPolicy(),
        timeout=timeout,
    )


class FactCheckClient:
    """Searches the Fact Check Tools API and stores one record per claim review."""

    def __init__(
        self,
        output_dir: Path | str = DEFAULT_OUTPUT_DIR,
        licenses_path: Path | str = DEFAULT_LICENSES_PATH,
        http: HttpClient | None = None,
        store: JsonlStore | None = None,
    ) -> None:
        self.output_dir = Path(output_dir)
        self.licenses_path = Path(licenses_path)
        self._http = http
        self._store = store or JsonlStore(logger)
        self.output_path = self.output_dir / OUTPUT_FILENAME

    def run(self, search_terms: Sequence[str] = DEFAULT_TERMS, max_pages: int = MAX_PAGES) -> int:
        """Run all searches. Returns 0 on success, 1 if any term failed.

        ``max_pages`` (1 to 20) limits the pages requested per search term.
        Raises ``MaxPagesError``, ``SearchTermError``, ``LicenseConfigError``,
        ``MissingEnvError`` or ``StorageError`` before any request is sent when the
        setup is invalid.
        """
        max_pages = validate_max_pages(max_pages)
        terms = validate_terms(search_terms)
        licenses = load_license_config(self.licenses_path)
        entry = licenses.require(SOURCE)
        api_key = require_env([API_KEY_ENV])[API_KEY_ENV]
        http = self._http if self._http is not None else build_http_client()

        self._store.load_existing_keys(self.output_path, _record_key)
        failed_terms: list[str] = []
        for term in terms:
            if not self._search_term(http, api_key, term, max_pages):
                failed_terms.append(term)
        self._store.log_summary(SOURCE)

        if self.output_path.exists():
            LicenseManifest(self.output_dir).add(
                LicenseManifestEntry(
                    file=OUTPUT_FILENAME,
                    source=SOURCE,
                    license=entry.license,
                    redistributable=entry.redistributable,
                )
            )
        if failed_terms:
            logger.error("Fact check run finished with failed terms: %s", ", ".join(failed_terms))
            return 1
        return 0

    def _search_term(self, http: HttpClient, api_key: str, term: str, max_pages: int) -> bool:
        """Page through one term. Returns False if a request failed."""
        count = 0
        page_token: str | None = None
        for _ in range(max_pages):
            params: dict[str, str | int] = {
                "query": term,
                "languageCode": LANGUAGE_CODE,
                "pageSize": PAGE_SIZE,
                "key": api_key,
            }
            if page_token:
                params["pageToken"] = page_token
            body = self._fetch(http, term, params)
            if body is None:
                return False
            claims = body.get("claims")
            if isinstance(claims, list):
                for claim in claims:
                    count += self._store_claim(claim, term)
            token = body.get("nextPageToken")
            page_token = token if isinstance(token, str) and token else None
            if page_token is None:
                break
        if count == 0:
            logger.info("search term %r returned 0 reviews", term)
        return True

    def _fetch(
        self, http: HttpClient, term: str, params: Mapping[str, str | int]
    ) -> dict[str, Any] | None:
        try:
            outcome = http.get(API_URL, params=params)
        except DisallowedHostError as exc:
            logger.error("search term %r failed: %s", term, redact(str(exc)))
            return None
        if not outcome.ok or outcome.response is None:
            reason = f"status={outcome.last_status} error={outcome.last_error}"
            logger.error("search term %r failed: %s", term, redact(reason))
            return None
        try:
            body = outcome.response.json()
        except ValueError as exc:
            logger.error("search term %r failed: invalid JSON response: %s", term, redact(str(exc)))
            return None
        if not isinstance(body, dict):
            logger.error("search term %r failed: response is not a JSON object", term)
            return None
        return body

    def _store_claim(self, claim: object, term: str) -> int:
        """Store each review of ``claim``; returns the number of valid reviews seen."""
        if not isinstance(claim, dict):
            return 0
        claim_text = _text(claim.get("text"))
        reviews = claim.get("claimReview")
        if not isinstance(reviews, list):
            reviews = []
        if claim_text is None:
            for _ in reviews or [None]:
                logger.warning("skipping review for term %r: missing field claim_text", term)
                self._store.note_invalid()
            return 0
        seen = 0
        for review in reviews:
            if not isinstance(review, dict):
                continue
            publisher_obj = review.get("publisher")
            publisher = (
                _text(publisher_obj.get("name")) if isinstance(publisher_obj, dict) else None
            )
            fields = {
                "verdict": _text(review.get("textualRating")),
                "publisher": publisher,
                "url": _text(review.get("url")),
            }
            missing = next((name for name, value in fields.items() if value is None), None)
            if missing is not None:
                logger.warning("skipping review for term %r: missing field %s", term, missing)
                self._store.note_invalid()
                continue
            seen += 1
            record = FactCheckRecord(
                claim_text=claim_text,
                verdict=str(fields["verdict"]),
                publisher=str(fields["publisher"]),
                url=str(fields["url"]),
                search_term=term,
            )
            self._store.append_if_new(
                self.output_path, record, fact_check_key(claim_text, record.publisher, record.url)
            )
        return seen


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fp-collect-fact-check", description="Collect Google Fact Check Tools API reviews."
    )
    parser.add_argument("--term", action="append", dest="terms", help="search term (repeatable)")
    parser.add_argument(
        "--config-dir", type=Path, default=None, help="directory with licenses.yaml"
    )
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument(
        "--max-pages",
        default=None,
        help=f"pages to request per search term, integer 1 to {MAX_PAGES} (default {MAX_PAGES})",
    )
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S)
    parser.add_argument("--rps", type=float, default=DEFAULT_RPS)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    args = _build_parser().parse_args(argv)
    licenses_path = (
        Path(args.config_dir) / "licenses.yaml" if args.config_dir else DEFAULT_LICENSES_PATH
    )
    terms: Sequence[str] = args.terms if args.terms else DEFAULT_TERMS
    try:
        max_pages = parse_max_pages(args.max_pages)
        http = build_http_client(timeout=args.timeout, rps=args.rps)
        client = FactCheckClient(args.output_dir, licenses_path, http=http)
        return client.run(terms, max_pages=max_pages)
    except (
        MaxPagesError,
        SearchTermError,
        LicenseConfigError,
        MissingEnvError,
        StorageError,
        ValueError,
    ) as exc:
        print(redact(f"error: {exc}"), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
