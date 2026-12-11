"""Shared download, parse and write logic for the claim dataset loaders (Requirement 1).

Per-dataset modules subclass ``BaseDatasetLoader`` and supply the ordered ``SourceFile`` list, the
``label_source`` ("verbatim" or "derived"), ``parse`` and the three row extractors. This module
never reads the topic or verdict config.

Run order (design.md, "Dataset loaders"):

1. license check (before any request and before reading any Local_File),
2. mirror host validation for every Source_File (config validation; it also applies with
   ``--from-file``, where the mirrors go unused),
3. ``--from-file`` resolution (match by file name; unknown names and missing Source_Files are
   errors; downloaded and local files are never mixed),
4. obtain the bytes of every Source_File (local read, or primary download with mirror fallback),
5. parse every Source_File,
6. only then write the records and the manifest entries (all-or-nothing).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import logging
import sys
from abc import ABC, abstractmethod
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar, Literal, Protocol

from collect.common.hosts import (
    ALLOWED_MIRROR_HOSTS,
    DisallowedHostError,
    check_host_allowed,
    host_of,
)
from collect.common.http import DEFAULT_TIMEOUT_S, HttpClient
from collect.common.ids import derive_claim_id
from collect.common.license_config import LicenseConfigError, load_license_config
from collect.common.license_manifest import LicenseManifest, utc_now_iso
from collect.common.paths import DEFAULT_CONFIG_DIR, DEFAULT_OUTPUT_DIR
from collect.common.rate_limiter import RateLimiter
from collect.common.records import ClaimRecord, LicenseManifestEntry
from collect.common.storage import JsonlStore, StorageError

_LOG = logging.getLogger(__name__)

LICENSES_FILENAME = "licenses.yaml"
DEFAULT_RPS = 1.0
VERBATIM = "verbatim"
DERIVED = "derived"


class DatasetLoaderError(Exception):
    """Base class for typed loader failures that map to a non-zero exit status."""


class DatasetDownloadError(DatasetLoaderError):
    """The primary URL and every configured mirror of a Source_File failed."""


class DatasetParseError(DatasetLoaderError):
    """A Source_File could not be parsed."""


class LocalFileError(DatasetLoaderError):
    """A ``--from-file`` path is missing, unreadable, or does not match the dataset's files."""


@dataclass(frozen=True)
class SourceFile:
    """One file of a dataset: its name, primary URL and ordered mirrors."""

    name: str
    primary_url: str
    mirrors: tuple[str, ...] = ()


@dataclass(frozen=True)
class FileLoad:
    """What was obtained for one Source_File."""

    name: str
    url: str  # URL actually used, or the original primary URL for a Local_File
    sha256: str
    downloaded_at: str


SkipReason = Literal["empty_label", "empty_claim_text", "malformed_row"]
SKIP_REASONS: tuple[SkipReason, ...] = ("empty_label", "empty_claim_text", "malformed_row")


@dataclass(frozen=True)
class SkipCounts:
    """Skipped source rows by Skip_Reason (Req 1.10, 1.34, 1.35)."""

    empty_label: int = 0
    empty_claim_text: int = 0
    malformed_row: int = 0

    @property
    def total(self) -> int:
        return self.empty_label + self.empty_claim_text + self.malformed_row


@dataclass(frozen=True)
class MalformedRow:
    """Returned by ``parse`` in place of a row that does not have the documented columns.

    ``group`` is the report group (Source_File or split name) the row belongs to; the base class
    uses the Source_File name when it is None.
    """

    reason: str
    group: str | None = None


@dataclass(frozen=True)
class LoadResult:
    """Summary of one successful loader run."""

    dataset: str
    files: tuple[FileLoad, ...]
    written: int
    skipped_existing: int
    skips: SkipCounts
    #: Claim_Records written per Source_File (per split for PUBHEALTH), in file order.
    written_per_file: dict[str, int] = field(default_factory=dict)
    #: Rows skipped per Source_File (split), same keys as ``written_per_file``.
    skipped_per_file: dict[str, int] = field(default_factory=dict)
    #: PUBHEALTH labels outside the documented four, sorted by label (empty for other datasets).
    label_counts: dict[str, int] = field(default_factory=dict)

    @property
    def skipped_rows(self) -> int:
        """Total skipped rows; always equal to ``skips.total``."""
        return self.skips.total


def parse_delimited_rows(
    text: str,
    *,
    delimiter: str,
    required: Sequence[str],
    group: str | None = None,
) -> list[dict[str, str | None] | MalformedRow]:
    """Parse delimited text with CSV quoting (double quote), keyed by the header names.

    Quoted fields may hold the delimiter and newlines. A header lacking a required column raises
    ``ValueError`` (the file cannot be parsed). After parsing, a row whose column count differs
    from the header is a ``MalformedRow``; a wholly blank line is not a row and is ignored.
    """
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, quotechar='"')
    header = next(reader, None)
    if header is None or not set(required) <= set(header):
        raise ValueError(f"missing {'/'.join(required)} columns")
    rows: list[dict[str, str | None] | MalformedRow] = []
    for values in reader:
        if not values:
            continue
        if len(values) != len(header):
            rows.append(
                MalformedRow(
                    f"line {reader.line_num}: {len(values)} columns, expected {len(header)}",
                    group,
                )
            )
        else:
            rows.append(dict(zip(header, values, strict=True)))
    return rows


def _is_blank(value: object) -> bool:
    return not isinstance(value, str) or not value.strip()


class Runnable(Protocol):
    def run(self) -> LoadResult: ...


class BaseDatasetLoader[RowT](ABC):
    """Obtain every Source_File of a dataset, normalize it and record its license."""

    #: "verbatim" when ``original_label`` is the dataset's own label, "derived" otherwise.
    label_source: ClassVar[str] = VERBATIM

    def __init__(
        self,
        dataset_name: str,
        source_files: Sequence[SourceFile],
        *,
        config_dir: Path | str = DEFAULT_CONFIG_DIR,
        output_dir: Path | str = DEFAULT_OUTPUT_DIR,
        from_files: Mapping[str, Path] | None = None,
        http_client: HttpClient | None = None,
        rps: float = DEFAULT_RPS,
        timeout: float = DEFAULT_TIMEOUT_S,
        expected_rows: Mapping[str, int] | None = None,
    ) -> None:
        self.dataset_name = dataset_name
        #: Optional expected row count per report group (Source_File or split name).
        self.expected_rows: dict[str, int] = dict(expected_rows or {})
        self.source_files: tuple[SourceFile, ...] = tuple(source_files)
        self.config_dir = Path(config_dir)
        self.output_dir = Path(output_dir)
        #: Local_Files by Source_File name; empty means "download".
        self.from_files: dict[str, Path] = dict(from_files or {})
        self._http = http_client
        self._rps = rps
        self._timeout = timeout

    # --- per-dataset hooks -------------------------------------------------

    @abstractmethod
    def parse(self, source_file_name: str, raw: bytes) -> Iterable[RowT | MalformedRow]:
        """Parse the bytes of one Source_File into rows.

        Raise any exception when the file as a whole cannot be parsed. Return a ``MalformedRow``
        in place of a row that does not have the documented columns.
        """

    @abstractmethod
    def native_id(self, row: RowT) -> str | None:
        """Return the dataset's own claim identifier for ``row``."""

    @abstractmethod
    def claim_text(self, row: RowT) -> str | None:
        """Return the claim text of ``row`` (None if missing)."""

    @abstractmethod
    def original_label(self, row: RowT) -> str | None:
        """Return the label string for ``row`` (verbatim, or derived per ``label_source``)."""

    def report_groups(self, source_file_name: str) -> tuple[str, ...]:
        """Names under which the rows of a Source_File are counted in the Run_Report.

        Default: the Source_File itself. PUBHEALTH has one zip holding three splits and reports
        one group per split.
        """
        return (source_file_name,)

    def report_group(self, source_file_name: str, row: RowT) -> str:
        """The report group of ``row`` (one of ``report_groups(source_file_name)``)."""
        return source_file_name

    def label_counts(self, rows: Sequence[RowT]) -> dict[str, int]:
        """Dataset-specific label counts for the Run_Report, over the rows kept (default: none)."""
        return {}

    def select_bytes(self, source_file: SourceFile, downloaded: bytes) -> bytes:
        """Turn downloaded bytes into the Source_File's content (default: unchanged).

        Overridden when several Source_Files live inside one downloaded archive (SciFact).
        Not applied to Local_Files, which are the Source_File itself.
        """
        return downloaded

    # --- run ---------------------------------------------------------------

    @property
    def output_path(self) -> Path:
        return self.output_dir / f"{self.dataset_name}.jsonl"

    def run(self) -> LoadResult:
        # 1. License check, before any request, any local read or any write (Req 1.8).
        licenses = load_license_config(self.config_dir / LICENSES_FILENAME)
        entry = licenses.require(self.dataset_name)

        # 2. Mirror hosts of every Source_File, before any request (Req 1.13, 1.14).
        for source_file in self.source_files:
            for mirror in source_file.mirrors:
                check_host_allowed(mirror, ALLOWED_MIRROR_HOSTS, self.dataset_name)

        # 3. --from-file resolution (Req 1.30, 1.31, 1.32).
        self._check_from_files()

        # 4. Obtain the bytes of every Source_File (Req 1.1, 1.12, 1.25, 1.29).
        obtained: list[tuple[SourceFile, str, bytes]] = []
        cache: dict[str, bytes] = {}
        failed: dict[str, str] = {}
        for source_file in self.source_files:
            if self.from_files:
                url, raw = (
                    source_file.primary_url,
                    self._read_local(self.from_files[source_file.name]),
                )
            else:
                url, raw = self._download(source_file, cache, failed)
            obtained.append((source_file, url, raw))

        # 5. Parse every file before writing anything (Req 1.9, 1.24).
        parsed: list[tuple[str, str, list[RowT | MalformedRow]]] = []
        for source_file, url, raw in obtained:
            try:
                parsed.append((source_file.name, url, list(self.parse(source_file.name, raw))))
            except Exception as exc:
                _LOG.error("%s: cannot parse %s: %s", self.dataset_name, source_file.name, exc)
                raise DatasetParseError(
                    f"{self.dataset_name}: cannot parse {source_file.name}: {exc}"
                ) from exc

        # 6. Write. Rows without usable claim text are skipped and counted (Req 1.10).
        #    The same claim_id in several files: the first occurrence wins and later ones are
        #    skipped by the idempotent key rule, so claim_id stays unique in the output (Req 1.5).
        store = JsonlStore(_LOG)
        path = self.output_path
        store.load_existing_keys(path, lambda obj: str(obj["claim_id"]))
        reasons: Counter[str] = Counter()
        written_per_file: dict[str, int] = {}
        skipped_per_file: dict[str, int] = {}
        for name, _url, _rows in parsed:
            for group in self.report_groups(name):
                written_per_file[group] = 0
                skipped_per_file[group] = 0
        kept: list[RowT] = []
        written = 0
        for name, url, rows in parsed:
            for item in rows:
                row: RowT | None
                outcome: ClaimRecord | SkipReason
                if isinstance(item, MalformedRow):
                    group, row, outcome = item.group or name, None, "malformed_row"
                else:
                    group, row = self.report_group(name, item), item
                    outcome = self._build_record(item, url)
                if isinstance(outcome, str):
                    reasons[outcome] += 1
                    skipped_per_file[group] = skipped_per_file.get(group, 0) + 1
                    continue
                if row is not None:
                    kept.append(row)
                if store.append_if_new(path, outcome, outcome.claim_id):
                    written += 1
                    written_per_file[group] = written_per_file.get(group, 0) + 1

        # 7. One manifest entry per Source_File (Req 1.7, 1.28).
        manifest = LicenseManifest(self.output_dir)
        loads: list[FileLoad] = []
        for source_file, url, raw in obtained:
            digest = hashlib.sha256(raw).hexdigest()
            stamp = utc_now_iso()
            manifest.add(
                LicenseManifestEntry(
                    file=source_file.name,
                    source=self.dataset_name,
                    license=entry.license,
                    redistributable=entry.redistributable,
                    url=url,
                    sha256=digest,
                    downloaded_at=stamp,
                )
            )
            loads.append(FileLoad(source_file.name, url, digest, stamp))

        # 8. Run_Report, once, at the end. No per-row warning is logged (Req 1.36).
        result = LoadResult(
            dataset=self.dataset_name,
            files=tuple(loads),
            written=written,
            skipped_existing=store.skipped_existing,
            skips=SkipCounts(
                empty_label=reasons["empty_label"],
                empty_claim_text=reasons["empty_claim_text"],
                malformed_row=reasons["malformed_row"],
            ),
            written_per_file=written_per_file,
            skipped_per_file=skipped_per_file,
            label_counts=self.label_counts(kept),
        )
        store.log_summary(f"{self.dataset_name}:")
        self.log_run_report(result)
        return result

    def log_run_report(self, result: LoadResult) -> None:
        """Write the Run_Report (Req 1.36 to 1.38): one Skip_Summary line with all three reasons
        (zero counts shown), the records written per Source_File or split, the optional
        difference to the configured ``expected_rows``, and dataset-specific label counts."""
        skips = result.skips
        name = result.dataset
        _LOG.info(
            "%s skipped_rows=%d empty_label=%d empty_claim_text=%d malformed_row=%d",
            name,
            result.skipped_rows,
            skips.empty_label,
            skips.empty_claim_text,
            skips.malformed_row,
        )
        written = " ".join(f"{k}={v}" for k, v in result.written_per_file.items())
        _LOG.info("%s written_per_file %s", name, written)
        for group, expected in self.expected_rows.items():
            actual = result.written_per_file.get(group, 0) + result.skipped_per_file.get(group, 0)
            _LOG.info(
                "%s expected_rows %s: written+skipped=%d expected=%d difference=%+d",
                name,
                group,
                actual,
                expected,
                actual - expected,
            )
        if result.label_counts:
            _LOG.info("%s undocumented_labels %s", name, result.label_counts)

    # --- internals ---------------------------------------------------------

    def _check_from_files(self) -> None:
        if not self.from_files:
            return
        names = {source_file.name for source_file in self.source_files}
        for name, path in self.from_files.items():
            if name not in names:
                raise LocalFileError(
                    f"{self.dataset_name}: --from-file {path} matches no source file "
                    f"(expected one of: {', '.join(sorted(names))})"
                )
        missing = [n for n in (s.name for s in self.source_files) if n not in self.from_files]
        if missing:
            raise LocalFileError(
                f"{self.dataset_name}: --from-file given but no local file for: "
                f"{', '.join(missing)} (downloaded and local files are not mixed)"
            )

    def _read_local(self, path: Path) -> bytes:
        try:
            return path.read_bytes()
        except OSError as exc:
            raise LocalFileError(f"{self.dataset_name}: cannot read {path}: {exc}") from exc

    def _build_record(self, row: RowT, url_used: str) -> ClaimRecord | SkipReason:
        """The record for ``row``, or the one Skip_Reason that applies, checked in the order
        malformed_row, empty_claim_text, empty_label (Req 1.10, 1.34, 1.35)."""
        try:
            text = self.claim_text(row)
            native = self.native_id(row)
            label = self.original_label(row)
        except (KeyError, IndexError, TypeError, AttributeError, ValueError):
            return "malformed_row"
        if _is_blank(native) or native is None:
            return "malformed_row"
        if label is None and self.label_source == DERIVED:
            return "malformed_row"  # a derived label that cannot be derived: unreadable row
        if text is None or _is_blank(text):
            return "empty_claim_text"
        if label is None or _is_blank(label):
            return "empty_label"
        return ClaimRecord(
            claim_id=derive_claim_id(self.dataset_name, native),
            claim_text=text,
            source_dataset=self.dataset_name,
            source_url=url_used,
            original_label=label,
            label_source=self.label_source,
        )

    def _client(self) -> HttpClient:
        if self._http is None:
            allowed = set(ALLOWED_MIRROR_HOSTS)
            for source_file in self.source_files:
                primary_host = host_of(source_file.primary_url)
                if primary_host:
                    allowed.add(primary_host)
            self._http = HttpClient(
                self.dataset_name,
                allowed,
                RateLimiter({self.dataset_name: self._rps}),
                timeout=self._timeout,
            )
        return self._http

    def _download(
        self, source_file: SourceFile, cache: dict[str, bytes], failed: dict[str, str]
    ) -> tuple[str, bytes]:
        """Primary URL, then each mirror in order. ``cache`` and ``failed`` are per-run, so
        Source_Files that share one URL (SciFact's archive) cost one request."""
        client = self._client()
        last_reason = "no URL configured"
        for url in (source_file.primary_url, *source_file.mirrors):
            if url in cache:
                return url, self._select(source_file, cache[url])
            if url in failed:
                last_reason = failed[url]
                continue
            try:
                outcome = client.get(url)
            except DisallowedHostError as exc:
                last_reason = failed[url] = str(exc)
                _LOG.warning("%s: %s", self.dataset_name, last_reason)
                continue
            if outcome.ok and outcome.response is not None:
                cache[url] = bytes(outcome.response.content)
                return url, self._select(source_file, cache[url])
            last_reason = failed[url] = f"status={outcome.last_status} error={outcome.last_error}"
            _LOG.warning("%s: download failed from %s (%s)", self.dataset_name, url, last_reason)
        _LOG.error(
            "%s: %s: all sources failed; last failure: %s",
            self.dataset_name,
            source_file.name,
            last_reason,
        )
        raise DatasetDownloadError(
            f"{self.dataset_name}: {source_file.name}: primary URL and all mirrors failed; "
            f"last failure: {last_reason}"
        )

    def _select(self, source_file: SourceFile, downloaded: bytes) -> bytes:
        try:
            return self.select_bytes(source_file, downloaded)
        except Exception as exc:
            raise DatasetParseError(
                f"{self.dataset_name}: cannot extract {source_file.name}: {exc}"
            ) from exc


# --- CLI plumbing shared by all collection scripts --------------------------


def build_arg_parser(description: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument(
        "--config-dir",
        type=Path,
        default=DEFAULT_CONFIG_DIR,
        help="directory containing licenses.yaml (default: repository config/)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="directory for JSONL output (default: repository data/raw/)",
    )
    parser.add_argument(
        "--from-file",
        type=Path,
        action="append",
        default=[],
        metavar="PATH",
        help="use a manually downloaded copy of a source file instead of downloading it; "
        "repeat once per source file (matched by file name; all files or none)",
    )
    return parser


def run_cli(
    description: str,
    factory: Callable[[Path, Path, Mapping[str, Path]], Runnable],
    argv: Sequence[str] | None = None,
) -> int:
    """Parse shared options, build the loader and run it. Returns the process exit status."""
    args = build_arg_parser(description).parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        from_files: dict[str, Path] = {}
        for path in args.from_file:
            if path.name in from_files:
                raise LocalFileError(f"--from-file {path}: file name {path.name!r} given twice")
            from_files[path.name] = path
        factory(args.config_dir, args.output_dir, from_files).run()
    except (
        LicenseConfigError,
        DisallowedHostError,
        DatasetLoaderError,
        StorageError,
        ValueError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


__all__ = [
    "BaseDatasetLoader",
    "DatasetDownloadError",
    "DatasetLoaderError",
    "DatasetParseError",
    "DERIVED",
    "FileLoad",
    "LoadResult",
    "LocalFileError",
    "MalformedRow",
    "Runnable",
    "SKIP_REASONS",
    "SkipCounts",
    "SkipReason",
    "SourceFile",
    "VERBATIM",
    "build_arg_parser",
    "parse_delimited_rows",
    "run_cli",
]
