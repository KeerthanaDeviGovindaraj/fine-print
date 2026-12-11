"""DSLD collector behaviour (Req 4.1 to 4.10, 12.3).

No network and no API key: a fake session replays synthetic fixtures.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from collect.common.http import HttpClient
from collect.common.license_config import LicenseConfigError
from collect.common.rate_limiter import RateLimiter
from collect.common.records import LabelIngredientRecord, from_json_line, to_json_line
from collect.common.retry import RetryPolicy
from collect.dsld import (
    API_HOST,
    LABEL_URL,
    MAX_INGREDIENT_LENGTH,
    MAX_UNIT_LENGTH,
    OUTPUT_FILENAME,
    SEARCH_URL,
    DsldClient,
    QueryError,
    build_ingredient_record,
    main,
)

FIXTURES = Path(__file__).parent / "fixtures" / "dsld"


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _label(*rows: dict) -> dict:
    return {"ingredientRows": list(rows)}


def _row(name: str, amount: object = None, unit: object = None, nested: list | None = None) -> dict:
    return {
        "name": name,
        "quantity": [{"quantity": amount, "unit": unit}],
        "nestedRows": nested or [],
    }


class FakeResponse:
    def __init__(self, status_code: int, body: dict) -> None:
        self.status_code = status_code
        self._body = body
        self.headers: dict = {}

    def json(self) -> dict:
        return self._body


class FakeSession:
    """Serves search pages per query (by ``from`` offset) and labels by id."""

    def __init__(
        self,
        pages: dict[str, list[dict]] | None = None,
        labels: dict[str, dict] | None = None,
        failing_queries: frozenset[str] = frozenset(),
    ) -> None:
        self.pages = pages or {}
        self.labels = labels or {}
        self.failing_queries = failing_queries
        self.calls: list[tuple[str, dict | None]] = []

    def request(self, method, url, params=None, **kwargs):
        self.calls.append((url, params))
        if url == SEARCH_URL:
            query = params["q"]
            if query in self.failing_queries:
                return FakeResponse(500, {})
            pages = self.pages.get(query, [])
            index = sum(1 for c in self.search_calls if c["q"] == query) - 1
            return FakeResponse(200, pages[index] if index < len(pages) else _load("empty.json"))
        return FakeResponse(200, self.labels[url.rsplit("/", 1)[1]])

    @property
    def search_calls(self) -> list[dict]:
        return [p for u, p in self.calls if u == SEARCH_URL and p is not None]

    @property
    def label_urls(self) -> list[str]:
        return [u for u, _ in self.calls if u != SEARCH_URL]


def _http(session: FakeSession) -> HttpClient:
    return HttpClient(
        "dsld",
        [API_HOST],
        RateLimiter({"dsld": 100}, sleep=lambda s: None),
        RetryPolicy(max_attempts=3, sleep=lambda s: None),
        session=session,  # type: ignore[arg-type]
    )


def _records(raw_dir: Path) -> list[dict]:
    path = raw_dir / OUTPUT_FILENAME
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _rec(
    product_id: str,
    ingredient: str,
    amount: float | None,
    unit: str | None,
    unit_raw: str | None = None,
    disclosed: bool = True,
) -> dict:
    """Expected stored record; ``unit_raw`` defaults to the stored unit."""
    return {
        "product_id": product_id,
        "ingredient": ingredient,
        "amount": amount,
        "unit": unit,
        "unit_raw": unit if unit_raw is None else unit_raw,
        "amount_disclosed": disclosed,
    }


def _edge_session() -> FakeSession:
    fixture = _load("duplicates_and_missing.json")
    return FakeSession({"zinc": [fixture["search"]]}, fixture["labels"])


def test_dsld_writes_ingredients(raw_dir: Path, licenses_yaml: Path, monkeypatch) -> None:
    monkeypatch.delenv("DSLD_API_KEY", raising=False)
    labels = {
        "1": _label(
            _row("A", 1, "mg", nested=[_row("A1", 2.5, "mcg", nested=[_row("A2", 3, "g")])])
        ),
        "2": _label(_row("B", 4, "IU")),
    }
    hits = {"hits": [{"_id": "1"}, {"_id": 2}], "stats": {"count": 2}}
    session = FakeSession({"q": [hits]}, labels)

    assert DsldClient(raw_dir, licenses_yaml, http=_http(session)).run(["q"]) == 0

    assert _records(raw_dir) == [
        _rec("1", "A", 1.0, "mg"),
        _rec("1", "A1", 2.5, "mcg"),
        _rec("1", "A2", 3.0, "g"),
        _rec("2", "B", 4.0, "IU"),
    ]


def test_dsld_dedup_and_null_fields(raw_dir: Path, licenses_yaml: Path) -> None:
    session = _edge_session()

    assert DsldClient(raw_dir, licenses_yaml, http=_http(session)).run(["zinc"]) == 0

    assert _records(raw_dir) == [
        _rec("910001", "Zinc", 15.0, "mg"),
        _rec("910001", "Zinc Citrate", 5.0, "mg"),
        _rec("910001", "Copper", None, None),
        _rec("910001", "Selenium", None, None),
        _rec("910001", "Iron", None, None),
        _rec("910001", "Iodine", 150.0, None),
        _rec("910002", "Zinc", 15.0, "mg"),
    ]
    # A product repeated in the results is fetched once.
    assert session.label_urls == [f"{LABEL_URL}/910001", f"{LABEL_URL}/910002"]


def test_dsld_non_finite_amounts_and_truncation(raw_dir: Path, licenses_yaml: Path) -> None:
    long_name = "n" * (MAX_INGREDIENT_LENGTH + 40)
    long_unit = "u" * (MAX_UNIT_LENGTH + 40)
    labels = {
        "1": _label(
            _row("Inf", math.inf, "mg"),
            _row("NaN", math.nan, "mg"),
            _row("Neg", -0.5, "mg"),
            _row(long_name, 7, long_unit),
        )
    }
    session = FakeSession({"q": [{"hits": [{"_id": "1"}], "stats": {"count": 1}}]}, labels)

    assert DsldClient(raw_dir, licenses_yaml, http=_http(session)).run(["q"]) == 0

    records = _records(raw_dir)
    assert [(r["amount"], r["unit"]) for r in records[:3]] == [(None, None)] * 3
    assert records[3]["ingredient"] == "n" * MAX_INGREDIENT_LENGTH
    assert records[3]["unit"] == "u" * MAX_UNIT_LENGTH
    assert records[3]["amount"] == 7.0


def test_dsld_np_unit_stored_as_not_disclosed(raw_dir: Path, licenses_yaml: Path) -> None:
    labels = {
        "1": _label(
            _row("NP zero", 0, "NP"),
            _row("NP amount", 12, "NP"),
            _row("NP null", None, "NP"),
            _row("Plain", 5, "mg"),
            _row("No unit", 3, None),
            _row("Lower np", 1, "np"),
            _row("Padded NP", 1, "NP "),
        )
    }
    session = FakeSession({"q": [{"hits": [{"_id": "1"}], "stats": {"count": 1}}]}, labels)

    assert DsldClient(raw_dir, licenses_yaml, http=_http(session)).run(["q"]) == 0

    np_row = {"amount": None, "unit": None, "unit_raw": "NP", "amount_disclosed": False}
    assert _records(raw_dir) == [
        {"product_id": "1", "ingredient": "NP zero", **np_row},
        {"product_id": "1", "ingredient": "NP amount", **np_row},
        {"product_id": "1", "ingredient": "NP null", **np_row},
        _rec("1", "Plain", 5.0, "mg"),
        _rec("1", "No unit", 3.0, None),
        # Only the exact string "NP" is the NP unit; other strings are ordinary units.
        _rec("1", "Lower np", 1.0, "np"),
        _rec("1", "Padded NP", 1.0, "NP", unit_raw="NP "),
    ]


def test_build_ingredient_record_rules() -> None:
    np_rec = build_ingredient_record("p", "i", 4.0, "NP")
    assert (np_rec.amount, np_rec.unit, np_rec.unit_raw, np_rec.amount_disclosed) == (
        None,
        None,
        "NP",
        False,
    )
    other = build_ingredient_record("p", "i", None, "mg")
    assert (other.amount, other.unit, other.unit_raw, other.amount_disclosed) == (
        None,
        "mg",
        "mg",
        True,
    )
    absent = build_ingredient_record("p", "i", 2.0, None)
    assert (absent.amount, absent.unit, absent.unit_raw, absent.amount_disclosed) == (
        2.0,
        None,
        None,
        True,
    )
    blank = build_ingredient_record("p", "i", None, "  ")
    assert (blank.unit, blank.unit_raw, blank.amount_disclosed) == (None, None, True)


def test_dsld_pages_until_reported_total(raw_dir: Path, licenses_yaml: Path) -> None:
    pages = [_load("page1.json"), _load("page2.json")]
    labels = {i: _label(_row(f"I{i}", 1, "mg")) for i in ("900101", "900102", "900103")}
    session = FakeSession({"zinc": pages}, labels)

    client = DsldClient(raw_dir, licenses_yaml, http=_http(session), page_size=2)
    assert client.run(["zinc"]) == 0

    # The total (3) is reached after page 2, so no third request is made.
    assert session.search_calls == [
        {"q": "zinc", "from": 0, "size": 2},
        {"q": "zinc", "from": 2, "size": 2},
    ]
    assert [r["product_id"] for r in _records(raw_dir)] == ["900101", "900102", "900103"]


def test_dsld_pages_until_empty_page_without_total(raw_dir: Path, licenses_yaml: Path) -> None:
    pages = [_load("page1.json"), _load("page2.json")]
    for page in pages:
        del page["stats"]
    labels = {i: _label(_row(f"I{i}", 1, "mg")) for i in ("900101", "900102", "900103")}
    session = FakeSession({"zinc": pages}, labels)

    client = DsldClient(raw_dir, licenses_yaml, http=_http(session), page_size=2)
    assert client.run(["zinc"]) == 0

    assert [c["from"] for c in session.search_calls] == [0, 2, 3]
    assert len(_records(raw_dir)) == 3


def test_dsld_empty_result_writes_nothing(raw_dir: Path, licenses_yaml: Path) -> None:
    session = FakeSession({"none": [_load("empty.json")]})

    assert DsldClient(raw_dir, licenses_yaml, http=_http(session)).run(["none"]) == 0

    assert len(session.search_calls) == 1
    assert session.label_urls == []
    assert not (raw_dir / OUTPUT_FILENAME).exists()


def test_dsld_failure_continues_and_exits_nonzero(raw_dir: Path, licenses_yaml: Path) -> None:
    pages = {"good": [_load("page1.json"), _load("page2.json")]}
    labels = {i: _label(_row(f"I{i}", 1, "mg")) for i in ("900101", "900102", "900103")}
    session = FakeSession(pages, labels, failing_queries=frozenset({"bad"}))

    client = DsldClient(raw_dir, licenses_yaml, http=_http(session), page_size=2)
    assert client.run(["good", "bad", "good"]) == 1

    # The failing query was retried before giving up (3 attempts), the others still ran.
    assert sum(1 for c in session.search_calls if c["q"] == "bad") == 3
    assert len(_records(raw_dir)) == 3
    # Records of successful queries are kept in the manifest as well.
    manifest = (raw_dir / "license_manifest.jsonl").read_text(encoding="utf-8")
    assert json.loads(manifest.splitlines()[0])["file"] == OUTPUT_FILENAME


def test_dsld_manifest_and_license(raw_dir: Path, licenses_yaml: Path, monkeypatch) -> None:
    for var in ("DSLD_API_KEY", "REDDIT_CLIENT_ID", "FACT_CHECK_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    session = _edge_session()

    assert DsldClient(raw_dir, licenses_yaml, http=_http(session)).run(["zinc"]) == 0

    entries = [
        json.loads(line)
        for line in (raw_dir / "license_manifest.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(entries) == 1
    assert entries[0]["file"] == OUTPUT_FILENAME
    assert entries[0]["source"] == "dsld"
    assert entries[0]["license"] == "US-Govt-Public-Domain"
    assert entries[0]["redistributable"] is True


def test_dsld_missing_license_entry_fails_before_any_request(raw_dir: Path, tmp_path: Path) -> None:
    licenses = tmp_path / "licenses.yaml"
    licenses.write_text('scifact: { license: "CC-BY-NC-2.0", redistributable: false }\n')
    session = _edge_session()

    with pytest.raises(LicenseConfigError):
        DsldClient(raw_dir, licenses, http=_http(session)).run(["zinc"])

    assert session.calls == []
    assert list(raw_dir.iterdir()) == []


def test_dsld_missing_license_entry_cli_exits_nonzero(tmp_path: Path) -> None:
    config = tmp_path / "config"
    config.mkdir()
    (config / "licenses.yaml").write_text('scifact: { license: "MIT", redistributable: true }\n')
    out = tmp_path / "out"

    code = main(["--config-dir", str(config), "--output-dir", str(out), "--query", "zinc"])

    assert code != 0
    assert not (out / OUTPUT_FILENAME).exists()


@pytest.mark.parametrize("queries", [[], [""], ["  "], ["ok", " "]])
def test_dsld_invalid_query_list(raw_dir: Path, licenses_yaml: Path, queries: list[str]) -> None:
    session = FakeSession()

    with pytest.raises(QueryError):
        DsldClient(raw_dir, licenses_yaml, http=_http(session)).run(queries)

    assert session.calls == []
    assert list(raw_dir.iterdir()) == []


@pytest.mark.parametrize("page_size", [0, -1, 1001, True])
def test_dsld_invalid_page_size(raw_dir: Path, licenses_yaml: Path, page_size: int) -> None:
    with pytest.raises(QueryError):
        DsldClient(raw_dir, licenses_yaml, page_size=page_size)


def test_dsld_cli_invalid_page_size_exits_nonzero(tmp_path: Path, licenses_yaml: Path) -> None:
    code = main(
        ["--config-dir", str(licenses_yaml.parent), "--output-dir", str(tmp_path / "o"),
         "--page-size", "0"]
    )  # fmt: skip

    assert code != 0


def test_dsld_rerun_is_idempotent(raw_dir: Path, licenses_yaml: Path) -> None:
    first = DsldClient(raw_dir, licenses_yaml, http=_http(_edge_session()))
    assert first.run(["zinc"]) == 0
    path = raw_dir / OUTPUT_FILENAME
    manifest = raw_dir / "license_manifest.jsonl"
    before, manifest_before = path.read_bytes(), manifest.read_bytes()

    assert DsldClient(raw_dir, licenses_yaml, http=_http(_edge_session())).run(["zinc"]) == 0

    assert path.read_bytes() == before
    assert manifest.read_bytes() == manifest_before


def test_dsld_written_lines_round_trip(raw_dir: Path, licenses_yaml: Path) -> None:
    assert DsldClient(raw_dir, licenses_yaml, http=_http(_edge_session())).run(["zinc"]) == 0

    lines = (raw_dir / OUTPUT_FILENAME).read_text(encoding="utf-8").splitlines()
    assert lines
    for line in lines:
        record = from_json_line(LabelIngredientRecord, line)
        assert to_json_line(record) == line + "\n"
        assert record.amount is None or record.amount >= 0
        assert 0 < len(record.ingredient) <= MAX_INGREDIENT_LENGTH
