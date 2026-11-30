"""License manifest writer (``license_manifest.jsonl``)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from collect.common.records import LicenseManifestEntry
from collect.common.storage import JsonlStore

MANIFEST_FILENAME = "license_manifest.jsonl"


def utc_now_iso() -> str:
    """Current UTC time in ISO 8601 (``YYYY-MM-DDTHH:MM:SSZ``)."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def manifest_key(obj: dict[str, Any]) -> str:
    """Key an entry by file, source, URL and checksum (not by download time)."""
    return json.dumps(
        [obj["file"], obj["source"], obj.get("url"), obj.get("sha256")],
        ensure_ascii=False,
    )


class LicenseManifest:
    """Appends one entry per downloaded or output file, idempotently."""

    def __init__(self, output_dir: Path | str, store: JsonlStore | None = None) -> None:
        self.path = Path(output_dir) / MANIFEST_FILENAME
        self._store = store or JsonlStore()
        self._loaded = False

    def add(self, entry: LicenseManifestEntry) -> bool:
        """Append ``entry``; returns False if an equivalent entry already exists."""
        if not self._loaded:
            self._store.load_existing_keys(self.path, manifest_key)
            self._loaded = True
        key = manifest_key(
            {"file": entry.file, "source": entry.source, "url": entry.url, "sha256": entry.sha256}
        )
        return self._store.append_if_new(self.path, entry, key)
