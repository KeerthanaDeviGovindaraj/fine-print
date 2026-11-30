"""Unit tests for JsonlStore and LicenseManifest (Requirements 8.7, 9.2, 9.3, 9.5)."""

import logging
import shutil
from pathlib import Path

import pytest

from collect.common.license_manifest import MANIFEST_FILENAME, LicenseManifest
from collect.common.paths import DEFAULT_OUTPUT_DIR
from collect.common.records import LicenseManifestEntry
from collect.common.storage import JsonlStore, StorageError

FIXTURE = Path(__file__).parent / "fixtures" / "store" / "mixed_valid_invalid.jsonl"


def _key(obj: dict) -> str:
    return obj["claim_id"]


def _entry(**overrides) -> LicenseManifestEntry:
    fields = {
        "file": "claims.jsonl",
        "source": "synthetic",
        "license": "CC-BY-4.0",
        "redistributable": True,
        "url": "https://example.invalid/data.zip",
        "sha256": "0" * 64,
        "downloaded_at": "2024-01-01T00:00:00Z",
    }
    fields.update(overrides)
    return LicenseManifestEntry(**fields)


def test_store_isolates_malformed_lines(tmp_path, caplog):
    path = tmp_path / "claims.jsonl"
    shutil.copyfile(FIXTURE, path)
    before = path.read_bytes()
    store = JsonlStore()

    with caplog.at_level(logging.WARNING):
        keys = store.load_existing_keys(path, _key)

    assert keys == {"a1", "a2", "a3"}
    assert store.skipped_invalid == 3
    for line_no in (2, 4, 5):
        assert any(f"line {line_no} " in m for m in caplog.messages)
    assert path.read_bytes() == before  # invalid lines left unchanged

    assert store.append_if_new(path, {"claim_id": "a4"}, "a4") is True
    assert store.append_if_new(path, {"claim_id": "a1"}, "a1") is False
    after = path.read_bytes()
    assert after.startswith(before)
    assert after[len(before) :] == b'{"claim_id":"a4"}\n'


def test_missing_file_yields_empty_keys_and_is_created_on_write(tmp_path):
    path = tmp_path / "new.jsonl"
    store = JsonlStore()
    assert store.load_existing_keys(path, _key) == set()
    assert not path.exists()
    assert store.append_if_new(path, {"claim_id": "x"}, "x")
    assert path.read_bytes().endswith(b"\n")


def test_output_dir_created_and_unwritable(tmp_path):
    # Missing nested directories are created (9.2).
    nested = tmp_path / "a" / "b" / "out.jsonl"
    store = JsonlStore()
    store.load_existing_keys(nested, _key)
    assert store.append_if_new(nested, {"claim_id": "x"}, "x")
    assert nested.is_file()

    # A directory that cannot be created raises StorageError naming the path (9.3).
    blocker = tmp_path / "blocker"
    blocker.write_text("i am a file, not a directory")
    bad = blocker / "sub" / "out.jsonl"
    store2 = JsonlStore()
    with pytest.raises(StorageError) as excinfo:
        store2.load_existing_keys(bad, _key)
    assert str(bad) in str(excinfo.value)
    assert store2.written == 0
    assert blocker.read_text() == "i am a file, not a directory"


def _listing(directory: Path) -> list[str] | None:
    if not directory.exists():
        return None
    return sorted(p.name for p in directory.iterdir())


def test_output_dir_override(tmp_path):
    custom = tmp_path / "custom_out"
    default_before = _listing(DEFAULT_OUTPUT_DIR)

    manifest = LicenseManifest(custom)
    assert manifest.add(_entry()) is True

    assert (custom / MANIFEST_FILENAME).is_file()
    assert _listing(DEFAULT_OUTPUT_DIR) == default_before


def test_license_manifest_dedup(tmp_path):
    manifest = LicenseManifest(tmp_path)
    assert manifest.add(_entry()) is True
    # Same file/source/url/sha256, different download time: duplicate.
    assert manifest.add(_entry(downloaded_at="2025-06-06T00:00:00Z")) is False
    # Different checksum: new entry.
    assert manifest.add(_entry(sha256="1" * 64)) is True
    lines = (tmp_path / MANIFEST_FILENAME).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2

    # A fresh manifest instance reloads existing keys and still dedups.
    again = LicenseManifest(tmp_path)
    assert again.add(_entry()) is False
    assert len((tmp_path / MANIFEST_FILENAME).read_text(encoding="utf-8").splitlines()) == 2
