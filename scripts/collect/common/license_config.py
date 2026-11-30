"""Loader for ``config/licenses.yaml`` (Req 1.8, 2.13, 4.10, 5.20, 10.18, 11.8)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import yaml


class LicenseConfigError(Exception):
    """Raised when the license file or one of its entries is missing or malformed."""


@dataclass(frozen=True)
class LicenseEntry:
    license: str
    redistributable: bool


def _parse_entry(path: Path, source: str, raw: object) -> LicenseEntry:
    if not isinstance(raw, Mapping):
        raise LicenseConfigError(
            f"{path}: entry for source '{source}' must be a mapping with "
            "'license' and 'redistributable'"
        )
    lic = raw.get("license")
    if not isinstance(lic, str) or not lic.strip():
        raise LicenseConfigError(
            f"{path}: entry for source '{source}' needs a non-empty string 'license'"
        )
    redistributable = raw.get("redistributable")
    if not isinstance(redistributable, bool):
        raise LicenseConfigError(
            f"{path}: entry for source '{source}' needs a boolean 'redistributable'"
        )
    return LicenseEntry(license=lic, redistributable=redistributable)


class LicenseConfig(dict):  # dict[str, LicenseEntry]
    """Mapping of source name to ``LicenseEntry`` with a validating ``require``.

    Entries are validated lazily so that one malformed entry does not block
    sources that are valid; ``require`` reports the problem for the named source.
    """

    def __init__(self, path: Path, raw_entries: Mapping[str, object]) -> None:
        super().__init__()
        self.path = path
        self._raw = dict(raw_entries)
        for name, raw in self._raw.items():
            try:
                self[name] = _parse_entry(path, name, raw)
            except LicenseConfigError:
                pass  # reported by require(name)

    def require(self, source_name: str) -> LicenseEntry:
        if source_name not in self._raw:
            raise LicenseConfigError(f"{self.path}: no license entry for source '{source_name}'")
        return _parse_entry(self.path, source_name, self._raw[source_name])


def load_license_config(path: str | Path) -> LicenseConfig:
    """Parse the license file. Raises ``LicenseConfigError`` if missing or unparseable."""
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise LicenseConfigError(f"{p}: license config file not found") from None
    except (OSError, UnicodeDecodeError) as exc:
        raise LicenseConfigError(f"{p}: cannot read license config: {exc}") from exc
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise LicenseConfigError(f"{p}: cannot parse license config: {exc}") from exc
    if data is None:
        data = {}
    if not isinstance(data, Mapping):
        raise LicenseConfigError(f"{p}: top level must be a mapping of source name to entry")
    return LicenseConfig(p, {str(k): v for k, v in data.items()})
