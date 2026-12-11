"""Collect supplement label ingredients from the NIH DSLD API (Req 4, 6.2, 7.4).

Official API: NIH Office of Dietary Supplements, Dietary Supplement Label Database (DSLD)
Label API v9 (public domain, no API key). Base URL ``https://api.ods.od.nih.gov/dsld/v9``.
Documentation: https://api.ods.od.nih.gov/dsld/s/swagger/index.html

Endpoints used (both ``GET``, JSON):

* ``/search-filter?q=<query>&from=<offset>&size=<page size>``: paginated search over all label
  fields. The body is ``{"hits": [{"_id": "<label id>", "_source": {...}}, ...],
  "stats": {"count": <total matches>}}``. Paging stops on an empty page or once ``count`` hits
  have been read (a ``total`` object or number is also accepted, as the browse endpoints
  report it that way). Hits carry no ingredient amounts, so each hit's id is resolved with:
* ``/label/<id>``: the full label. ``ingredientRows`` is a list of rows with ``name``,
  ``nestedRows`` (same shape) and ``quantity`` (a list of ``{"quantity": number, "unit":
  str, ...}``, one per serving size, possibly empty or with null values). The first entry
  with a usable quantity supplies ``amount``/``unit``; missing values are written as null.
  A unit of ``NP`` ("not present") is stored as amount null, unit null, ``unit_raw`` "NP" and
  ``amount_disclosed`` false; every other record has ``amount_disclosed`` true and ``unit_raw``
  equal to the API unit string (null when absent).

One ``LabelIngredientRecord`` is written per product and ingredient, keyed by
``(product_id, ingredient)``.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from collect.common.env import redact
from collect.common.hosts import DisallowedHostError
from collect.common.http import DEFAULT_TIMEOUT_S, HttpClient
from collect.common.license_config import LicenseConfigError, load_license_config
from collect.common.license_manifest import LicenseManifest
from collect.common.paths import DEFAULT_LICENSES_PATH, DEFAULT_OUTPUT_DIR
from collect.common.rate_limiter import RateLimiter
from collect.common.records import LabelIngredientRecord, LicenseManifestEntry
from collect.common.retry import RetryPolicy
from collect.common.storage import JsonlStore, StorageError

logger = logging.getLogger(__name__)

JsonObject = dict[str, object]

SOURCE = "dsld"
API_HOST = "api.ods.od.nih.gov"
API_BASE = f"https://{API_HOST}/dsld/v9"
SEARCH_URL = f"{API_BASE}/search-filter"
LABEL_URL = f"{API_BASE}/label"
OUTPUT_FILENAME = "dsld_labels.jsonl"
DEFAULT_QUERIES: tuple[str, ...] = ("vitamin d", "melatonin", "magnesium", "creatine", "zinc")
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 1000
DEFAULT_RPS = 5.0
MAX_INGREDIENT_LENGTH = 255
MAX_UNIT_LENGTH = 50
MAX_NESTING_DEPTH = 10
NP_UNIT = "NP"  # DSLD unit meaning the amount is "not present" on the label


class QueryError(ValueError):
    """The supplied query list or page size is invalid."""


def _record_key(obj: Mapping[str, object]) -> str:
    return json.dumps([obj["product_id"], obj["ingredient"]], ensure_ascii=False)


def build_http_client(timeout: float = DEFAULT_TIMEOUT_S, rps: float = DEFAULT_RPS) -> HttpClient:
    """Create the default HttpClient (rate limited, retried, host allow-listed)."""
    return HttpClient(
        source=SOURCE,
        allowed_hosts=[API_HOST],
        rate_limiter=RateLimiter({SOURCE: rps}),
        retry_policy=RetryPolicy(),
        timeout=timeout,
    )


def _reported_total(body: Mapping[str, object]) -> int | None:
    """Total number of matches reported by a search response, if any."""
    candidates: list[object] = [body.get("total")]
    stats = body.get("stats")
    if isinstance(stats, dict):
        candidates.append(stats.get("count"))
    for value in candidates:
        if isinstance(value, dict):
            value = value.get("value")
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return value
    return None


def build_ingredient_record(
    product_id: str, ingredient: str, amount: float | None, unit: str | None
) -> LabelIngredientRecord:
    """Apply the NP rule to an ingredient's API amount and unit (unit as the API gave it).

    * unit ``NP`` (not present): amount and unit null, ``unit_raw`` ``"NP"``, not disclosed.
    * any other unit string: amount (or null), the unit, ``unit_raw`` the same string, disclosed.
    * no unit: amount (or null), unit and ``unit_raw`` null, disclosed.
    """
    if unit == NP_UNIT:
        return LabelIngredientRecord(
            product_id=product_id,
            ingredient=ingredient,
            amount=None,
            unit=None,
            unit_raw=NP_UNIT,
            amount_disclosed=False,
        )
    has_unit = isinstance(unit, str) and bool(unit.strip())
    return LabelIngredientRecord(
        product_id=product_id,
        ingredient=ingredient,
        amount=amount,
        unit=unit.strip()[:MAX_UNIT_LENGTH] if isinstance(unit, str) and has_unit else None,
        unit_raw=unit if has_unit else None,
        amount_disclosed=True,
    )


def _amount_and_unit(row: Mapping[str, object]) -> tuple[float | None, str | None]:
    """First usable quantity of an ingredient row as (amount, unit as given by the API).

    An entry counts when it has a finite non-negative quantity or the NP unit. Returns
    (None, None) when the label has neither.
    """
    quantities = row.get("quantity")
    if not isinstance(quantities, list):
        return None, None
    for item in quantities:
        if not isinstance(item, dict):
            continue
        unit = item.get("unit")
        unit_text = unit if isinstance(unit, str) else None
        if unit_text == NP_UNIT:
            return None, NP_UNIT
        raw = item.get("quantity")
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            continue
        value = float(raw)
        if not math.isfinite(value) or value < 0:
            continue
        return value, unit_text
    return None, None


def _flatten_rows(rows: object, depth: int = 0) -> list[Mapping[str, object]]:
    """Ingredient rows including nested rows, in label order."""
    flat: list[Mapping[str, object]] = []
    if not isinstance(rows, list) or depth > MAX_NESTING_DEPTH:
        return flat
    for row in rows:
        if isinstance(row, dict):
            flat.append(row)
            flat.extend(_flatten_rows(row.get("nestedRows"), depth + 1))
    return flat


def build_records(product_id: str, label: Mapping[str, object]) -> list[LabelIngredientRecord]:
    """One record per ingredient row of ``label``; rows without a usable name are skipped."""
    records: list[LabelIngredientRecord] = []
    for row in _flatten_rows(label.get("ingredientRows")):
        name = row.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        amount, unit = _amount_and_unit(row)
        records.append(
            build_ingredient_record(product_id, name.strip()[:MAX_INGREDIENT_LENGTH], amount, unit)
        )
    return records


class DsldClient:
    """Searches the DSLD API and stores one record per product ingredient."""

    def __init__(
        self,
        output_dir: Path | str = DEFAULT_OUTPUT_DIR,
        licenses_path: Path | str = DEFAULT_LICENSES_PATH,
        http: HttpClient | None = None,
        store: JsonlStore | None = None,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> None:
        if isinstance(page_size, bool) or not 1 <= page_size <= MAX_PAGE_SIZE:
            raise QueryError(f"page size must be an integer from 1 to {MAX_PAGE_SIZE}")
        self.output_dir = Path(output_dir)
        self.licenses_path = Path(licenses_path)
        self.page_size = page_size
        self._http = http
        self._store = store or JsonlStore(logger)
        self.output_path = self.output_dir / OUTPUT_FILENAME
        self._done_products: set[str] = set()

    def run(self, queries: Sequence[str] = DEFAULT_QUERIES) -> int:
        """Run all queries. Returns 0 on success, 1 if any query failed.

        Raises ``QueryError`` or ``LicenseConfigError`` before any request is sent when the
        setup is invalid, and ``StorageError`` if the output cannot be written.
        """
        if not queries or any(not isinstance(q, str) or not q.strip() for q in queries):
            raise QueryError("queries must be a non-empty list of non-blank strings")
        licenses = load_license_config(self.licenses_path)
        entry = licenses.require(SOURCE)
        http = self._http if self._http is not None else build_http_client()

        self._store.load_existing_keys(self.output_path, _record_key)
        failed: list[str] = []
        for query in queries:
            if not self._run_query(http, query):
                failed.append(query)
        self._store.log_summary(SOURCE)

        if self.output_path.exists():
            LicenseManifest(self.output_dir).add(
                LicenseManifestEntry(
                    file=OUTPUT_FILENAME,
                    source=SOURCE,
                    license=entry.license,
                    redistributable=entry.redistributable,
                )
            )
        if failed:
            logger.error("DSLD run finished with failed queries: %s", ", ".join(failed))
            return 1
        return 0

    def _run_query(self, http: HttpClient, query: str) -> bool:
        """Page through one query. Returns False if a request failed."""
        offset = 0
        while True:
            body = self._get_json(
                http,
                query,
                SEARCH_URL,
                {"q": query, "from": offset, "size": self.page_size},
            )
            if body is None:
                return False
            hits = body.get("hits")
            if not isinstance(hits, list) or not hits:
                return True
            for hit in hits:
                if not self._store_hit(http, query, hit):
                    return False
            offset += len(hits)
            total = _reported_total(body)
            if total is not None and offset >= total:
                return True

    def _store_hit(self, http: HttpClient, query: str, hit: object) -> bool:
        if not isinstance(hit, dict):
            return True
        raw_id = hit.get("_id")
        if not isinstance(raw_id, (str, int)) or isinstance(raw_id, bool) or not str(raw_id):
            logger.warning("query %r: skipping hit without an id", query)
            self._store.note_invalid()
            return True
        product_id = str(raw_id)
        if product_id in self._done_products:
            return True
        label = self._get_json(http, query, f"{LABEL_URL}/{product_id}", None)
        if label is None:
            return False
        for record in build_records(product_id, label):
            key = _record_key({"product_id": record.product_id, "ingredient": record.ingredient})
            self._store.append_if_new(self.output_path, record, key)
        self._done_products.add(product_id)
        return True

    def _get_json(
        self,
        http: HttpClient,
        query: str,
        url: str,
        params: Mapping[str, str | int] | None,
    ) -> JsonObject | None:
        try:
            outcome = http.get(url, params=params)
        except DisallowedHostError as exc:
            logger.error("query %r failed: %s", query, redact(str(exc)))
            return None
        if not outcome.ok or outcome.response is None:
            reason = f"status={outcome.last_status} error={outcome.last_error}"
            logger.error("query %r failed: %s", query, redact(reason))
            return None
        try:
            body: object = outcome.response.json()
        except ValueError as exc:
            logger.error("query %r failed: invalid JSON response: %s", query, redact(str(exc)))
            return None
        if not isinstance(body, dict):
            logger.error("query %r failed: response is not a JSON object", query)
            return None
        return body


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fp-collect-dsld", description="Collect NIH DSLD label ingredients."
    )
    parser.add_argument("--query", action="append", dest="queries", help="query (repeatable)")
    parser.add_argument(
        "--config-dir", type=Path, default=None, help="directory with licenses.yaml"
    )
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S)
    parser.add_argument("--rps", type=float, default=DEFAULT_RPS)
    parser.add_argument("--page-size", type=int, default=DEFAULT_PAGE_SIZE)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    args = _build_parser().parse_args(argv)
    licenses_path = (
        Path(args.config_dir) / "licenses.yaml" if args.config_dir else DEFAULT_LICENSES_PATH
    )
    queries: Sequence[str] = args.queries if args.queries else DEFAULT_QUERIES
    try:
        http = build_http_client(timeout=args.timeout, rps=args.rps)
        client = DsldClient(args.output_dir, licenses_path, http=http, page_size=args.page_size)
        return client.run(queries)
    except (QueryError, LicenseConfigError, StorageError, ValueError) as exc:
        print(redact(f"error: {exc}"), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
