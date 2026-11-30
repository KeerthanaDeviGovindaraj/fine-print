"""HTTP client combining rate limiting, retries, timeouts and host allow-listing."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import urljoin

import requests

from collect.common.env import redact
from collect.common.hosts import DisallowedHostError, check_host_allowed
from collect.common.rate_limiter import RateLimiter
from collect.common.retry import RetryOutcome, RetryPolicy

logger = logging.getLogger(__name__)

MIN_TIMEOUT_S = 1.0
MAX_TIMEOUT_S = 120.0
DEFAULT_TIMEOUT_S = 30.0
MAX_REDIRECTS = 5
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


def validate_timeout(timeout: float) -> float:
    """Return ``timeout`` as a float if 1 <= timeout <= 120, else raise ``ValueError``."""
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise ValueError(f"timeout must be a number, got {timeout!r}")
    value = float(timeout)
    if not (MIN_TIMEOUT_S <= value <= MAX_TIMEOUT_S):  # also rejects NaN
        raise ValueError(f"timeout must be between 1 and 120 seconds, got {timeout!r}")
    return value


class HttpClient:
    """Wraps a ``requests.Session``; every request is host-checked, rate limited and retried.

    ``source`` is the rate-limiter key and the name reported in errors. ``allowed_hosts`` is the
    per-source host allow-list; a request (or redirect) to any other host is blocked before it
    is sent and raises ``DisallowedHostError`` so the caller can report it and continue with
    other sources.
    """

    def __init__(
        self,
        source: str,
        allowed_hosts: Iterable[str],
        rate_limiter: RateLimiter,
        retry_policy: RetryPolicy | None = None,
        timeout: float = DEFAULT_TIMEOUT_S,
        session: requests.Session | None = None,
    ) -> None:
        self.source = source
        self.allowed_hosts: frozenset[str] = frozenset(h.lower() for h in allowed_hosts)
        self.timeout = validate_timeout(timeout)
        self._rate_limiter = rate_limiter
        self._retry = retry_policy if retry_policy is not None else RetryPolicy()
        self._session = session if session is not None else requests.Session()

    def request(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        data: Mapping[str, str] | None = None,
        auth: tuple[str, str] | None = None,
    ) -> RetryOutcome:
        """Send one logical request. Raises ``DisallowedHostError`` for a blocked host.

        Returns a ``RetryOutcome``; failures are logged with secrets redacted.
        """
        try:
            check_host_allowed(url, self.allowed_hosts, self.source)
        except DisallowedHostError as exc:
            logger.error("%s", redact(f"Blocked request: {exc}"))
            raise

        def attempt() -> requests.Response:
            self._rate_limiter.acquire(self.source)
            return self._send_following_redirects(
                method, url, params=params, headers=headers, data=data, auth=auth
            )

        try:
            outcome = self._retry.send(attempt)
        except DisallowedHostError as exc:
            logger.error("%s", redact(f"Blocked redirect: {exc}"))
            raise
        if not outcome.ok:
            logger.error(
                "%s",
                redact(
                    f"Request failed: source={self.source} {method} {url} "
                    f"status={outcome.last_status} error={outcome.last_error} "
                    f"attempts={outcome.attempts}"
                ),
            )
        return outcome

    def get(
        self,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> RetryOutcome:
        return self.request("GET", url, params=params, headers=headers)

    def post(
        self,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        data: Mapping[str, str] | None = None,
        auth: tuple[str, str] | None = None,
    ) -> RetryOutcome:
        return self.request("POST", url, params=params, headers=headers, data=data, auth=auth)

    def _send_following_redirects(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, Any] | None,
        headers: Mapping[str, str] | None,
        data: Mapping[str, str] | None,
        auth: tuple[str, str] | None,
    ) -> requests.Response:
        """Send one attempt, checking the host of every redirect hop against the allow-list."""
        current_url = url
        for _ in range(MAX_REDIRECTS + 1):
            response = self._session.request(
                method,
                current_url,
                params=params if current_url == url else None,
                headers=dict(headers) if headers else None,
                data=data,
                auth=auth,
                timeout=self.timeout,
                allow_redirects=False,
            )
            location = response.headers.get("Location") if response.headers else None
            if response.status_code not in _REDIRECT_STATUSES or not location:
                return response
            current_url = urljoin(current_url, location)
            check_host_allowed(current_url, self.allowed_hosts, self.source)
        return response
