"""Retry policy with exponential backoff and Retry-After handling (Req 7.2-7.5, 7.7)."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

try:  # requests is a runtime dependency; keep import soft so the module stays testable.
    import requests

    _RETRYABLE_EXCEPTIONS: tuple[type[BaseException], ...] = (
        requests.Timeout,
        requests.ConnectionError,
        TimeoutError,
        ConnectionError,
    )
except ImportError:  # pragma: no cover
    _RETRYABLE_EXCEPTIONS = (TimeoutError, ConnectionError)

INITIAL_DELAY_S = 1.0
MULTIPLIER = 2.0
MAX_BACKOFF_S = 60.0
MAX_RETRY_AFTER_S = 300.0
DEFAULT_MAX_ATTEMPTS = 5
MIN_ATTEMPTS = 1
MAX_ATTEMPTS = 10


class _ResponseLike(Protocol):
    status_code: int
    headers: Mapping[str, str] | None


@dataclass(frozen=True)
class RetryOutcome:
    """Result of a retried request.

    On success, ``response`` is set and ``ok`` is True. On failure, ``last_status``
    and/or ``last_error`` describe the last attempt; ``response`` holds the last
    response received (if any).
    """

    ok: bool
    response: Any | None = None
    attempts: int = 0
    last_status: int | None = None
    last_error: str | None = None


def _parse_retry_after(headers: Mapping[str, str] | None) -> float | None:
    """Return Retry-After in seconds, or None if absent/unparseable (delta-seconds only)."""
    if not headers:
        return None
    value = headers.get("Retry-After")
    if value is None:
        value = headers.get("retry-after")
    if value is None:
        return None
    try:
        seconds = float(str(value).strip())
    except ValueError:
        return None
    if seconds != seconds or seconds < 0:  # NaN or negative
        return None
    return seconds


def _is_retryable_status(status: int) -> bool:
    return status == 429 or 500 <= status <= 599


class RetryPolicy:
    def __init__(
        self,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not MIN_ATTEMPTS <= max_attempts <= MAX_ATTEMPTS:
            raise ValueError(
                f"max_attempts must be between {MIN_ATTEMPTS} and {MAX_ATTEMPTS}, "
                f"got {max_attempts}"
            )
        self.max_attempts = max_attempts
        self._sleep = sleep

    @staticmethod
    def backoff_delay(retry_index: int) -> float:
        """Delay before retry number ``retry_index`` (0-based): 1s, 2s, 4s ... capped at 60s."""
        return min(INITIAL_DELAY_S * MULTIPLIER**retry_index, MAX_BACKOFF_S)

    def send(self, attempt: Callable[[], _ResponseLike]) -> RetryOutcome:
        """Run ``attempt`` until success, a non-retryable result, or attempts are exhausted."""
        last_status: int | None = None
        last_error: str | None = None
        last_response: Any | None = None

        for n in range(1, self.max_attempts + 1):
            retry_after: float | None = None
            try:
                response = attempt()
            except _RETRYABLE_EXCEPTIONS as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                last_status = None
                last_response = None
            else:
                status = response.status_code
                last_response = response
                last_status = status
                last_error = None
                if status < 400:
                    return RetryOutcome(True, response, n, status, None)
                if not _is_retryable_status(status):
                    last_error = f"HTTP {status}"
                    return RetryOutcome(False, response, n, status, last_error)
                last_error = f"HTTP {status}"
                retry_after = _parse_retry_after(getattr(response, "headers", None))
                if retry_after is not None and retry_after > MAX_RETRY_AFTER_S:
                    return RetryOutcome(
                        False,
                        response,
                        n,
                        status,
                        f"HTTP {status}: Retry-After {retry_after:g}s "
                        f"exceeds {MAX_RETRY_AFTER_S:g}s",
                    )

            if n == self.max_attempts:
                break
            delay = self.backoff_delay(n - 1)
            if retry_after is not None:
                delay = max(delay, retry_after)
            self._sleep(delay)

        return RetryOutcome(False, last_response, self.max_attempts, last_status, last_error)
