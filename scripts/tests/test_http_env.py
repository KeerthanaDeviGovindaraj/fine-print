"""Unit tests for env, hosts and HTTP client (Req 6.1-6.4, 7.6, 11.5, 11.7). No network."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import pytest

from collect.common.env import REDACTED_ENV_NAMES, MissingEnvError, redact, require_env
from collect.common.hosts import DisallowedHostError
from collect.common.http import HttpClient
from collect.common.rate_limiter import RateLimiter
from collect.common.retry import RetryPolicy


@dataclass
class FakeResponse:
    status_code: int = 200
    headers: dict = field(default_factory=dict)


class FakeSession:
    """Records calls and returns queued responses keyed by URL."""

    def __init__(self, responses: dict[str, FakeResponse]) -> None:
        self.responses = responses
        self.calls: list[dict] = []

    def request(self, method, url, **kwargs):
        self.calls.append({"method": method, "url": url, **kwargs})
        return self.responses[url]


def _client(session: FakeSession, hosts=("good.example",), timeout: float = 30.0) -> HttpClient:
    return HttpClient(
        "src",
        hosts,
        RateLimiter({"src": 100}, sleep=lambda s: None),
        RetryPolicy(1, sleep=lambda s: None),
        timeout=timeout,
        session=session,  # type: ignore[arg-type]
    )


def test_env_missing_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VAR_OK", "value-ok-123")
    monkeypatch.delenv("VAR_UNSET", raising=False)
    monkeypatch.setenv("VAR_EMPTY", "")
    monkeypatch.setenv("VAR_BLANK", "   ")

    assert require_env(["VAR_OK"]) == {"VAR_OK": "value-ok-123"}

    with pytest.raises(MissingEnvError) as info:
        require_env(["VAR_OK", "VAR_UNSET", "VAR_EMPTY", "VAR_BLANK"])
    assert info.value.missing == ["VAR_UNSET", "VAR_EMPTY", "VAR_BLANK"]
    message = str(info.value)
    for name in ("VAR_UNSET", "VAR_EMPTY", "VAR_BLANK"):
        assert name in message
    assert "VAR_OK" not in message
    assert "value-ok-123" not in message


def test_redaction_hides_secrets(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    secrets = {name: f"secret-{i}-xyz" for i, name in enumerate(REDACTED_ENV_NAMES)}
    for name, value in secrets.items():
        monkeypatch.setenv(name, value)

    text = "failed: " + " ".join(secrets.values())
    cleaned = redact(text)
    for value in secrets.values():
        assert value not in cleaned
    assert "[REDACTED]" in cleaned

    # Secrets embedded in a failing URL do not reach the logs.
    session = FakeSession({"https://good.example/x?key=secret-0-xyz": FakeResponse(404)})
    with caplog.at_level(logging.ERROR):
        outcome = _client(session).get("https://good.example/x?key=secret-0-xyz")
    assert not outcome.ok
    assert caplog.records
    assert "secret-0-xyz" not in caplog.text
    assert "[REDACTED]" in caplog.text


def test_request_timeout_applied() -> None:
    session = FakeSession({"https://good.example/a": FakeResponse(200)})
    outcome = _client(session, timeout=7).get("https://good.example/a")
    assert outcome.ok
    assert session.calls[0]["timeout"] == 7.0
    assert session.calls[0]["allow_redirects"] is False

    for bad in (0.5, 121, float("nan"), True, "5"):
        with pytest.raises(ValueError):
            _client(session, timeout=bad)  # type: ignore[arg-type]
    for good in (1, 120):
        assert _client(session, timeout=good).timeout == float(good)


def test_blocked_host_reported_and_run_continues(caplog: pytest.LogCaptureFixture) -> None:
    session = FakeSession(
        {
            "https://good.example/ok": FakeResponse(200),
            "https://good.example/redir": FakeResponse(302, {"Location": "https://evil.example/z"}),
        }
    )
    client = _client(session)

    # Direct blocked host: raised before anything is sent, names source and host.
    with caplog.at_level(logging.ERROR):
        with pytest.raises(DisallowedHostError) as info:
            client.get("https://evil.example/data")
    assert info.value.source == "src"
    assert info.value.host == "evil.example"
    assert "evil.example" in caplog.text
    assert session.calls == []

    # Redirect to a blocked host: first hop sent, second never sent.
    with pytest.raises(DisallowedHostError) as info:
        client.get("https://good.example/redir")
    assert info.value.host == "evil.example"
    assert [c["url"] for c in session.calls] == ["https://good.example/redir"]

    # Non-http scheme is rejected too.
    with pytest.raises(DisallowedHostError):
        client.get("ftp://good.example/file")

    # The caller can continue with an allowed request afterwards.
    assert client.get("https://good.example/ok").ok
