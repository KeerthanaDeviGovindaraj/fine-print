"""Unit tests for RateLimiter (Req 7.1) using a fake clock and sleep."""

from __future__ import annotations

import itertools

import pytest

from collect.common.rate_limiter import RateLimiter


class FakeTime:
    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.mark.parametrize("rps", [0.5, 1, 10, 100])
def test_rate_limiter_window(rps: float) -> None:
    ft = FakeTime()
    limiter = RateLimiter({"src": rps}, clock=ft.clock, sleep=ft.sleep)
    stamps = []
    for _ in range(25):
        limiter.acquire("src")
        stamps.append(ft.now)
    gaps = [b - a for a, b in itertools.pairwise(stamps)]
    assert all(g >= 1 / rps - 1e-6 for g in gaps)
    # No sliding 1-second window holds more than max(1, rps) requests.
    limit = max(1, int(rps))
    for i, start in enumerate(stamps):
        in_window = [s for s in stamps[i:] if s < start + 1.0 - 1e-9]
        assert len(in_window) <= limit


@pytest.mark.parametrize("rps", [0, 101])
def test_rate_limiter_rejects_invalid_rate(rps: float) -> None:
    with pytest.raises(ValueError):
        RateLimiter({"src": rps})


def test_rate_limiter_unknown_source() -> None:
    with pytest.raises(ValueError):
        RateLimiter({"src": 1}).acquire("other")
