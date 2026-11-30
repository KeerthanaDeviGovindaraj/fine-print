"""Idempotent append-only JSONL storage."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import is_dataclass
from pathlib import Path
from typing import Any

from collect.common.records import to_json_line

_LOG = logging.getLogger(__name__)


class StorageError(Exception):
    """The output directory or file cannot be created, read or written."""


class JsonlStore:
    """Append-only JSONL writer that skips records whose key is already stored.

    Typical use: call ``load_existing_keys(path, key_fn)`` once per output file,
    then ``append_if_new(path, record, key)`` for each record.
    """

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self._log = logger or _LOG
        self._keys: dict[Path, set[str]] = {}
        self.written = 0
        self.skipped_existing = 0
        self.skipped_invalid = 0

    def load_existing_keys(
        self, path: Path | str, key_fn: Callable[[dict[str, Any]], str]
    ) -> set[str]:
        """Return the keys stored in ``path`` and remember them for this run.

        Lines that are not valid UTF-8, not a JSON object, or for which ``key_fn``
        fails are logged with their 1-based line number, excluded, and left in the
        file unchanged. A missing or empty file yields an empty set.
        """
        path = Path(path)
        keys: set[str] = set()
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            data = b""
        except OSError as exc:
            raise StorageError(f"cannot read {path}: {exc}") from exc

        if data:
            lines = data.split(b"\n")
            if lines and lines[-1] == b"":
                lines.pop()  # trailing newline, not an extra line
            for number, raw in enumerate(lines, start=1):
                try:
                    obj = json.loads(raw.decode("utf-8"))
                    if not isinstance(obj, dict):
                        raise ValueError("line is not a JSON object")
                    keys.add(key_fn(obj))
                except (ValueError, KeyError, TypeError, AttributeError) as exc:
                    self.skipped_invalid += 1
                    self._log.warning("%s: line %d is not a valid record (%s)", path, number, exc)
        self._keys[path] = keys
        return set(keys)

    def append_if_new(self, path: Path | str, record: object, key: str) -> bool:
        """Append ``record`` as one JSON line unless ``key`` is already stored.

        Returns True if written, False if skipped. ``load_existing_keys`` must
        have been called for ``path`` first.
        """
        path = Path(path)
        known = self._keys.get(path)
        if known is None:
            raise StorageError(f"load_existing_keys must be called before writing to {path}")
        if key in known:
            self.skipped_existing += 1
            return False

        line = _serialize(record)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            prefix = b""
            if path.exists() and path.stat().st_size > 0:
                with path.open("rb") as fh:
                    fh.seek(-1, 2)
                    if fh.read(1) != b"\n":
                        prefix = b"\n"  # keep a pre-existing partial line separate
            with path.open("ab") as fh:
                fh.write(prefix + line.encode("utf-8"))
                fh.flush()
        except OSError as exc:
            raise StorageError(f"cannot write {path}: {exc}") from exc
        known.add(key)
        self.written += 1
        return True

    def note_invalid(self) -> None:
        """Count an input record the caller rejected as invalid."""
        self.skipped_invalid += 1

    def log_summary(self, label: str = "") -> None:
        """Log the end-of-run written / skipped-existing / skipped-invalid counts."""
        self._log.info(
            "%s records written=%d skipped_existing=%d skipped_invalid=%d",
            label or "storage:",
            self.written,
            self.skipped_existing,
            self.skipped_invalid,
        )


def _serialize(record: object) -> str:
    if is_dataclass(record) and not isinstance(record, type):
        return to_json_line(record)
    if isinstance(record, dict):
        text = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
        text = text.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
        return text + "\n"
    raise TypeError(f"cannot serialize {type(record).__name__}")


__all__ = ["JsonlStore", "StorageError"]
