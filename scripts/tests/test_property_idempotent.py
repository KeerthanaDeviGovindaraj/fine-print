"""Property test: rerunning a write against the same file is a no-op."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from collect.common.storage import JsonlStore

_texts = st.text(max_size=30)
_records = st.lists(
    st.fixed_dictionaries({"id": st.text(min_size=1, max_size=12), "text": _texts}),
    max_size=15,
)


def _key(obj: dict) -> str:
    # Key depends only on record content, never on config-derived fields.
    return f"{obj['id']}"


def _write_all(path: Path, records: list[dict], config: dict | None = None) -> int:
    store = JsonlStore()
    store.load_existing_keys(path, _key)
    for rec in records:
        store.append_if_new(path, rec, _key(rec))
    return store.written


# Feature: data-collection-scripts, Property 3: Idempotent rerun
# **Validates: Requirements 8.3, 8.4, 8.5, 8.6, 8.9**
@given(
    records=_records,
    stored=st.lists(st.text(min_size=1, max_size=12), max_size=5),
    cfg_a=st.dictionaries(st.text(max_size=5), st.integers(), max_size=3),
    cfg_b=st.dictionaries(st.text(max_size=5), st.integers(), max_size=3),
)
def test_idempotent_rerun(records, stored, cfg_a, cfg_b):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "out" / "data.jsonl"
        # Pre-store some keys (possibly none).
        pre = [{"id": k, "text": "pre"} for k in dict.fromkeys(stored)]
        if pre:
            assert _write_all(path, pre) == len(pre)
        before = path.read_bytes() if path.exists() else b""

        expected_new = len({r["id"] for r in records} - {r["id"] for r in pre})
        assert _write_all(path, records, cfg_a) == expected_new
        first = path.read_bytes() if path.exists() else b""

        # Appended part: complete newline-terminated JSON lines.
        appended = first[len(before) :]
        assert first.startswith(before)
        if appended:
            assert appended.endswith(b"\n")
            lines = appended.decode("utf-8").split("\n")[:-1]
            assert len(lines) == expected_new
            for line in lines:
                assert isinstance(json.loads(line), dict)

        # Rerun, with a different (irrelevant) config: nothing written, bytes equal.
        assert _write_all(path, records, cfg_b) == 0
        second = path.read_bytes() if path.exists() else b""
        assert second == first
