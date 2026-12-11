"""Load the SciFact claim dataset (Req 1.1, 1.3, 1.4, 1.5, 1.15, 1.17 to 1.22).

Official source: Wadden et al., "Fact or Fiction: Verifying Scientific Claims" (EMNLP 2020),
https://github.com/allenai/scifact (CC BY-NC 2.0).

Source_Files: ``claims_train.jsonl`` and ``claims_dev.jsonl``. The test claim file is not used
because its labels are withheld. The official release publishes them only inside the archive
``https://scifact.s3-us-west-2.amazonaws.com/release/latest/data.tar.gz`` (about 3 MB, the file
``script/download-data.sh`` of the repository fetches), so both Source_Files share that primary
URL: the archive is downloaded once per run and ``select_bytes`` extracts ``data/<file name>``
from it. The manifest checksum is that of the extracted file, the same bytes a user supplies
with ``--from-file claims_train.jsonl --from-file claims_dev.jsonl``. There is no raw-file mirror
on an allowed host (the GitHub repository holds no data files and the Hugging Face copy is
Parquet), so the mirror lists are empty.

Each line is ``{"id": int, "claim": str, "evidence": {doc_id: [{"sentences": [...], "label":
str}]}, "cited_doc_ids": [...]}``. SciFact has no claim-level label, so ``original_label`` is
derived from ``evidence`` by the Evidence_Label_Rule (``derive_scifact_label``) and
``label_source`` is ``"derived"``. Claims without evidence are kept (label ``NOT_ENOUGH_INFO``).
"""

from __future__ import annotations

import io
import json
import tarfile
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import ClassVar

from collect.common.dataset_loader import (
    DERIVED,
    BaseDatasetLoader,
    MalformedRow,
    SourceFile,
    run_cli,
)

DATASET = "scifact"
ARCHIVE_URL = "https://scifact.s3-us-west-2.amazonaws.com/release/latest/data.tar.gz"
SOURCE_FILES: tuple[SourceFile, ...] = (
    SourceFile("claims_train.jsonl", ARCHIVE_URL),
    SourceFile("claims_dev.jsonl", ARCHIVE_URL),
)
ARCHIVE_DIR = "data"
NOT_ENOUGH_INFO = "NOT_ENOUGH_INFO"

Row = Mapping[str, object]


def derive_scifact_label(evidence: Mapping[str, Sequence[Mapping[str, object]]]) -> str:
    """Evidence_Label_Rule: no evidence gives ``NOT_ENOUGH_INFO``, one distinct label gives that
    label, both give the sorted distinct labels joined with a comma (``CONTRADICT,SUPPORT``)."""
    labels = {str(entry["label"]) for entries in evidence.values() for entry in entries}
    return ",".join(sorted(labels)) if labels else NOT_ENOUGH_INFO


class ScifactLoader(BaseDatasetLoader[Row]):
    label_source: ClassVar[str] = DERIVED

    def __init__(
        self,
        config_dir: Path | str,
        output_dir: Path | str,
        from_files: Mapping[str, Path] | None = None,
        source_files: Sequence[SourceFile] = SOURCE_FILES,
        expected_rows: Mapping[str, int] | None = None,
    ) -> None:
        super().__init__(
            DATASET,
            source_files,
            config_dir=config_dir,
            output_dir=output_dir,
            from_files=from_files,
            expected_rows=expected_rows,
        )

    def select_bytes(self, source_file: SourceFile, downloaded: bytes) -> bytes:
        member = f"{ARCHIVE_DIR}/{source_file.name}"
        with tarfile.open(fileobj=io.BytesIO(downloaded), mode="r:*") as archive:
            handle = archive.extractfile(member)
            if handle is None:
                raise ValueError(f"{member} not found in archive")
            return handle.read()

    def parse(self, source_file_name: str, raw: bytes) -> Iterable[Row | MalformedRow]:
        """A line that is not valid JSON makes the file unparseable (Req 1.9). A JSON line that
        is not an object, or lacks ``id`` or ``claim``, is a ``malformed_row`` (Req 1.34)."""
        rows: list[Row | MalformedRow] = []
        for number, line in enumerate(raw.decode("utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            obj = json.loads(line)
            if isinstance(obj, dict) and "id" in obj and "claim" in obj:
                rows.append(obj)
            else:
                rows.append(MalformedRow(f"line {number}: not an object with id and claim"))
        return rows

    def native_id(self, row: Row) -> str | None:
        value = row["id"]
        return None if value is None else str(value)

    def claim_text(self, row: Row) -> str | None:
        value = row["claim"]
        return value if isinstance(value, str) else None

    def original_label(self, row: Row) -> str | None:
        evidence = row["evidence"]
        if not isinstance(evidence, dict):
            return None
        return derive_scifact_label(evidence)


def main(argv: Sequence[str] | None = None) -> int:
    return run_cli(
        "Download and normalize the SciFact claims.",
        lambda config_dir, output_dir, from_files: ScifactLoader(
            config_dir, output_dir, from_files
        ),
        argv,
    )


if __name__ == "__main__":
    raise SystemExit(main())
