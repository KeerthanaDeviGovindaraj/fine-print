"""Shared test harness: network guard, Hypothesis profile, fixtures, runtime budget."""

import socket
import time
from pathlib import Path

import pytest
from hypothesis import HealthCheck, settings

MAX_SUITE_SECONDS = 60.0

settings.register_profile(
    "collect",
    max_examples=100,
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
settings.load_profile("collect")


class NetworkAccessError(AssertionError):
    """Raised when a test tries to open a real network connection."""


def _host_of(address: object) -> str:
    if isinstance(address, tuple) and address:
        return str(address[0])
    return str(address)


@pytest.fixture(autouse=True)
def _network_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail any test that attempts a real network connection, naming the host."""
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def _is_local_unix(sock: socket.socket) -> bool:
        return sock.family == getattr(socket, "AF_UNIX", None)

    def guarded_connect(self: socket.socket, address: object) -> None:
        if _is_local_unix(self):
            return real_connect(self, address)  # type: ignore[arg-type]
        raise NetworkAccessError(
            f"Network access blocked in tests: attempted connection to {_host_of(address)}"
        )

    def guarded_connect_ex(self: socket.socket, address: object) -> int:
        if _is_local_unix(self):
            return real_connect_ex(self, address)  # type: ignore[arg-type]
        raise NetworkAccessError(
            f"Network access blocked in tests: attempted connection to {_host_of(address)}"
        )

    def guarded_create_connection(address: object, *args: object, **kwargs: object) -> None:
        raise NetworkAccessError(
            f"Network access blocked in tests: attempted connection to {_host_of(address)}"
        )

    def guarded_getaddrinfo(host: object, *args: object, **kwargs: object) -> None:
        raise NetworkAccessError(f"Network access blocked in tests: attempted DNS lookup of {host}")

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
    monkeypatch.setattr(socket, "create_connection", guarded_create_connection)
    monkeypatch.setattr(socket, "getaddrinfo", guarded_getaddrinfo)


@pytest.fixture
def raw_dir(tmp_path: Path) -> Path:
    """Empty output directory standing in for data/raw/."""
    path = tmp_path / "raw"
    path.mkdir()
    return path


_LICENSES_YAML = """\
scifact: { license: "CC-BY-NC-2.0", redistributable: false }
pubhealth: { license: "MIT", redistributable: true }
healthver: { license: "research-only", redistributable: false }
fact_check_api: { license: "Google-ToS", redistributable: false }
dsld: { license: "US-Govt-Public-Domain", redistributable: true }
reddit: { license: "Reddit-API-ToS", redistributable: false }
"""

_TOPICS_YAML = """\
topics:
  - name: supplements
    keywords: ["supplement", "vitamin d", "multivitamin"]
  - name: nutrition
    keywords: ["diet", "nutrient", "protein intake"]
  - name: sleep
    keywords: ["sleep", "insomnia"]
  - name: exercise
    keywords: ["exercise", "workout"]
"""


@pytest.fixture
def licenses_yaml(tmp_path: Path) -> Path:
    """A valid licenses.yaml in a temporary config directory."""
    config_dir = tmp_path / "config"
    config_dir.mkdir(exist_ok=True)
    path = config_dir / "licenses.yaml"
    path.write_text(_LICENSES_YAML, encoding="utf-8")
    return path


@pytest.fixture
def topics_yaml(tmp_path: Path) -> Path:
    """A valid topics.yaml in a temporary config directory."""
    config_dir = tmp_path / "config"
    config_dir.mkdir(exist_ok=True)
    path = config_dir / "topics.yaml"
    path.write_text(_TOPICS_YAML, encoding="utf-8")
    return path


_session_start: float = 0.0


def pytest_sessionstart(session: pytest.Session) -> None:
    global _session_start
    _session_start = time.monotonic()


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Fail the run when the whole suite takes longer than 60 seconds (Req 12.9)."""
    elapsed = time.monotonic() - _session_start
    if elapsed > MAX_SUITE_SECONDS:
        print(f"\nTest suite took {elapsed:.1f}s, exceeding the {MAX_SUITE_SECONDS:.0f}s limit.")
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
