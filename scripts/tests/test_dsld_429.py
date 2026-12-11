"""DSLD collector retries a 429 and stores the ingredient records (Req 4.1, 7.2, 7.4, 12.3, 12.4).

No network and no API key: a fake session replays synthetic fixtures.
"""

from __future__ import annotations

import json
from pathlib import Path

from collect.common.http import HttpClient
from collect.common.rate_limiter import RateLimiter
from collect.common.retry import RetryPolicy
from collect.dsld import API_HOST, LABEL_URL, OUTPUT_FILENAME, SEARCH_URL, DsldClient

FIXTURES = Path(__file__).parent / "fixtures" / "dsld"
QUERY = "vitamin d"
RETRY_AFTER_S = 3


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class FakeResponse:
    def __init__(self, status_code: int, body: dict, headers: dict | None = None) -> None:
        self.status_code = status_code
        self._body = body
        self.headers = headers or {}

    def json(self) -> dict:
        return self._body


class FakeSession:
    """Returns the 429 once for the search endpoint, then the 200 pages."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict | None]] = []
        self._labels = _load("label_200.json")
        self._search_hits = 0

    def request(self, method, url, params=None, **kwargs):
        self.calls.append((url, params))
        if url == SEARCH_URL:
            self._search_hits += 1
            if self._search_hits == 1:
                return FakeResponse(
                    429, _load("rate_limited_429.json"), {"Retry-After": str(RETRY_AFTER_S)}
                )
            return FakeResponse(200, _load("success_200.json"))
        assert url.startswith(f"{LABEL_URL}/")
        return FakeResponse(200, self._labels[url.rsplit("/", 1)[1]])


def test_dsld_429_then_200(raw_dir: Path, licenses_yaml: Path, monkeypatch) -> None:
    monkeypatch.delenv("DSLD_API_KEY", raising=False)  # DSLD needs no key
    sleeps: list[float] = []
    session = FakeSession()
    http = HttpClient(
        "dsld",
        [API_HOST],
        RateLimiter({"dsld": 100}, sleep=lambda s: None),
        RetryPolicy(sleep=sleeps.append),
        session=session,  # type: ignore[arg-type]
    )

    code = DsldClient(raw_dir, licenses_yaml, http=http).run([QUERY])

    assert code == 0
    # The 429 endpoint is requested exactly twice: the 429, then the successful retry.
    search_calls = [c for c in session.calls if c[0] == SEARCH_URL]
    assert len(search_calls) == 2
    assert search_calls[0][1] == search_calls[1][1] == {"q": QUERY, "from": 0, "size": 50}
    # Backoff honoured the Retry-After header via the fake sleep (no real waiting).
    assert sleeps == [float(RETRY_AFTER_S)]
    # One label fetch per product from the 200 page.
    assert [c[0] for c in session.calls if c[0] != SEARCH_URL] == [
        f"{LABEL_URL}/900001",
        f"{LABEL_URL}/900002",
    ]

    lines = (raw_dir / OUTPUT_FILENAME).read_text(encoding="utf-8").splitlines()
    records = [json.loads(line) for line in lines]
    assert records == [
        {
            "product_id": "900001",
            "ingredient": "Vitamin D3",
            "amount": 50.0,
            "unit": "mcg",
            "unit_raw": "mcg",
            "amount_disclosed": True,
        },
        {
            "product_id": "900001",
            "ingredient": "Cholecalciferol",
            "amount": None,
            "unit": None,
            "unit_raw": None,
            "amount_disclosed": True,
        },
        {
            "product_id": "900002",
            "ingredient": "Magnesium",
            "amount": 200.0,
            "unit": "mg",
            "unit_raw": "mg",
            "amount_disclosed": True,
        },
    ]
