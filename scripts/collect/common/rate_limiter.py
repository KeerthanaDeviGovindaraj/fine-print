"""Token-bucket rate limiter keyed by source name (Requirement 7.1)."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping

MIN_RPS = 0.0  # exclusive
MAX_RPS = 100.0  # inclusive


def validate_rps(rps: float) -> float:
    """Return ``rps`` as a float if 0 < rps <= 100, else raise ``ValueError``."""
    if isinstance(rps, bool) or not isinstance(rps, (int, float)):
        raise ValueError(f"requests-per-second must be a number, got {rps!r}")
    value = float(rps)
    if not (MIN_RPS < value <= MAX_RPS):  # also rejects NaN
        raise ValueError(f"requests-per-second must be in (0, 100], got {rps!r}")
    return value


class RateLimiter:
    """Token bucket per source with capacity 1 and refill rate ``rps`` tokens/second.

    Capacity 1 means no bursts: consecutive acquisitions for a source are spaced at least
    ``1 / rps`` seconds apart, so no sliding 1-second window holds more than ``rps`` requests
    (rounded up to one for rates below 1).

    ``clock`` and ``sleep`` are injectable so tests can run without real waiting.
    """

    def __init__(
        self,
        rates: Mapping[str, float],
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._rates: dict[str, float] = {name: validate_rps(r) for name, r in rates.items()}
        self._clock = clock
        self._sleep = sleep
        self._tokens: dict[str, float] = {name: 1.0 for name in self._rates}
        self._updated: dict[str, float | None] = {name: None for name in self._rates}
        self._lock = threading.Lock()

    def acquire(self, source: str) -> None:
        """Block until a request to ``source`` may be sent, then consume one token."""
        if source not in self._rates:
            raise ValueError(f"no rate configured for source {source!r}")
        rate = self._rates[source]
        while True:
            with self._lock:
                now = self._clock()
                last = self._updated[source]
                if last is not None:
                    elapsed = max(0.0, now - last)
                    self._tokens[source] = min(1.0, self._tokens[source] + elapsed * rate)
                self._updated[source] = now
                if self._tokens[source] >= 1.0 - 1e-9:
                    self._tokens[source] = 0.0
                    return
                wait = (1.0 - self._tokens[source]) / rate
            self._sleep(wait)
