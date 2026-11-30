"""Property test for RetryPolicy schedule bounds (fake transport, fake sleep)."""

from __future__ import annotations

from dataclasses import dataclass, field

from hypothesis import given
from hypothesis import strategies as st

from collect.common.retry import (
    MAX_BACKOFF_S,
    MAX_RETRY_AFTER_S,
    RetryPolicy,
)


@dataclass
class FakeResponse:
    status_code: int
    headers: dict = field(default_factory=dict)


# Outcome: ("timeout",), ("conn",), or ("status", code, retry_after or None)
_retryable_status = st.one_of(st.just(429), st.integers(500, 599))
_other_status = st.one_of(st.integers(200, 399), st.integers(400, 428), st.integers(430, 499))
_retry_after = st.one_of(
    st.none(),
    st.integers(0, 400),
    st.floats(0, 400, allow_nan=False, allow_infinity=False),
)
_outcome = st.one_of(
    st.just(("timeout", None, None)),
    st.just(("conn", None, None)),
    st.tuples(st.just("status"), _retryable_status, _retry_after),
    st.tuples(st.just("status"), _other_status, _retry_after),
)


def _expected_backoff(i: int) -> float:
    return min(1.0 * 2**i, 60.0)


# Feature: data-collection-scripts, Property 5: Retry schedule bounds
# **Validates: Requirements 7.2, 7.3, 7.5, 7.7**
@given(
    max_attempts=st.integers(1, 10),
    outcomes=st.lists(_outcome, min_size=10, max_size=10),
)
def test_retry_schedule_bounds(max_attempts, outcomes):
    sleeps: list[float] = []
    calls = 0

    def transport():
        nonlocal calls
        kind, code, ra = outcomes[calls]
        calls += 1
        if kind == "timeout":
            raise TimeoutError("t")
        if kind == "conn":
            raise ConnectionError("c")
        headers = {} if ra is None else {"Retry-After": str(ra)}
        return FakeResponse(code, headers)

    policy = RetryPolicy(max_attempts=max_attempts, sleep=sleeps.append)
    result = policy.send(transport)

    # Never more attempts than configured.
    assert 1 <= calls <= max_attempts
    assert result.attempts == calls or (not result.ok and result.attempts == max_attempts)

    # Reconstruct the expected behaviour from the outcome list.
    exp_calls = 0
    exp_sleeps: list[float] = []
    exp_ok = False
    for n in range(1, max_attempts + 1):
        kind, code, ra = outcomes[n - 1]
        exp_calls = n
        if kind != "status":
            retry_after = None
        elif code < 400:
            exp_ok = True
            break
        elif not (code == 429 or 500 <= code <= 599):
            break  # other 4xx never retried
        else:
            retry_after = None if ra is None else float(ra)
            if retry_after is not None and retry_after > MAX_RETRY_AFTER_S:
                break  # stop retrying
        if n == max_attempts:
            break
        delay = _expected_backoff(n - 1)
        if retry_after is not None:
            delay = max(delay, retry_after)
        exp_sleeps.append(delay)

    assert calls == exp_calls
    assert sleeps == exp_sleeps
    assert result.ok == exp_ok
    assert len(sleeps) <= max_attempts - 1

    # Each wait is at least the capped backoff and at most max(60, 300).
    for i, d in enumerate(sleeps):
        assert d >= _expected_backoff(i)
        assert d <= max(MAX_BACKOFF_S, MAX_RETRY_AFTER_S)


@given(code=st.integers(400, 499).filter(lambda c: c != 429), max_attempts=st.integers(1, 10))
def test_other_4xx_never_retried(code, max_attempts):
    # Feature: data-collection-scripts, Property 5: Retry schedule bounds
    # **Validates: Requirements 7.2, 7.3**
    sleeps: list[float] = []
    calls = 0

    def transport():
        nonlocal calls
        calls += 1
        return FakeResponse(code)

    result = RetryPolicy(max_attempts=max_attempts, sleep=sleeps.append).send(transport)
    assert calls == 1 and sleeps == [] and not result.ok


@given(max_attempts=st.integers(1, 10))
def test_backoff_sequence_capped(max_attempts):
    # Feature: data-collection-scripts, Property 5: Retry schedule bounds
    # **Validates: Requirements 7.5**
    sleeps: list[float] = []
    policy = RetryPolicy(max_attempts=max_attempts, sleep=sleeps.append)
    policy.send(lambda: FakeResponse(503))
    assert sleeps == [_expected_backoff(i) for i in range(max_attempts - 1)]
    assert all(s <= 60.0 for s in sleeps)
