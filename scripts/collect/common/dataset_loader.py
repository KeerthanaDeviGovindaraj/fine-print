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
import hashlib
import logging
import sys
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, Protocol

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


@dataclass(frozen=True)
class LoadResult:
    """Summary of one successful loader run."""

    dataset: str
    files: tuple[FileLoad, ...]
    written: int
    skipped_rows: int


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
    ) -> None:
        self.dataset_name = dataset_name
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
    def parse(self, source_file_name: str, raw: bytes) -> Iterable[RowT]:
        """Parse the bytes of one Source_File into rows. Raise any exception on bad input."""

    @abstractmethod
    def native_id(self, row: RowT) -> str | None:
        """Return the dataset's own claim identifier for ``row``."""

    @abstractmethod
    def claim_text(self, row: RowT) -> str | None:
        """Return the claim text of ``row`` (None if missing)."""

    @abstractmethod
    def original_label(self, row: RowT) -> str | None:
        """Return the label string for ``row`` (verbatim, or derived per ``label_source``)."""

    def log_run_summary(self, rows: Sequence[RowT]) -> None:
        """Log dataset-specific facts about all parsed rows at the end of a run (default: none)."""
        return None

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
        parsed: list[tuple[str, str, list[RowT]]] = []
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
        skipped = 0
        written = 0
        for _name, url, rows in parsed:
            for row in rows:
                record = self._build_record(row, url)
                if record is None:
                    skipped += 1
                elif store.append_if_new(path, record, record.claim_id):
                    written += 1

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

        # 8. Skipped-row count (Req 1.10).
        _LOG.info("%s: skipped %d rows without usable claim text", self.dataset_name, skipped)
        store.log_summary(f"{self.dataset_name}:")
        self.log_run_summary([row for _name, _url, rows in parsed for row in rows])
        return LoadResult(self.dataset_name, tuple(loads), written, skipped)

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

    def _build_record(self, row: RowT, url_used: str) -> ClaimRecord | None:
        try:
            text = self.claim_text(row)
            native = self.native_id(row)
            label = self.original_label(row)
        except (KeyError, IndexError, TypeError, AttributeError, ValueError):
            return None
        if _is_blank(text) or text is None:
            return None
        if _is_blank(native) or native is None or label is None or label == "":
            _LOG.warning("%s: skipping row with missing id or label", self.dataset_name)
            return None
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
    "Runnable",
    "SourceFile",
    "VERBATIM",
    "build_arg_parser",
    "run_cli",
]
