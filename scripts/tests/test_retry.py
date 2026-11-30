"""Example-based tests for RetryPolicy (Req 7.2-7.5, 7.7, 12.3) with fake transport and sleep."""

from __future__ import annotations

from dataclasses import dataclass, field

from collect.common.retry import RetryPolicy


@dataclass
class FakeResponse:
    status_code: int
    headers: dict = field(default_factory=dict)


def _run(responses, max_attempts=5):
    sleeps: list[float] = []
    it = iter(responses)
    calls = []

    def attempt():
        calls.append(1)
        return next(it)

    outcome = RetryPolicy(max_attempts, sleep=sleeps.append).send(attempt)
    return outcome, sleeps, len(calls)


def test_retry_examples() -> None:
    # 429 with Retry-After: 5 waits at least 5s, then succeeds.
    out, sleeps, calls = _run([FakeResponse(429, {"Retry-After": "5"}), FakeResponse(200)])
    assert out.ok and calls == 2 and sleeps == [5.0]

    # 503 then 200: one retry after the 1s initial backoff.
    out, sleeps, calls = _run([FakeResponse(503), FakeResponse(200)])
    assert out.ok and out.attempts == 2 and sleeps == [1.0]

    # 404 is not retried.
    out, sleeps, calls = _run([FakeResponse(404)])
    assert not out.ok and calls == 1 and sleeps == [] and out.last_status == 404

    # Retry-After above 300s is not retried and is reported as failure.
    out, sleeps, calls = _run([FakeResponse(429, {"Retry-After": "301"}), FakeResponse(200)])
    assert not out.ok and calls == 1 and sleeps == [] and out.last_status == 429
    assert "301" in out.last_error

    # Five consecutive failures exhaust attempts with exponential backoff 1,2,4,8.
    out, sleeps, calls = _run([FakeResponse(500)] * 5)
    assert not out.ok and calls == 5 and out.attempts == 5 and out.last_status == 500
    assert sleeps == [1.0, 2.0, 4.0, 8.0]
