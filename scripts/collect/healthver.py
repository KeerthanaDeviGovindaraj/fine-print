"""Load the HealthVer claim dataset (Req 1.1, 1.3 to 1.6, 1.15, 1.22, 1.23).

Official source: Sarrouti, Ben Abacha, Mrabet and Demner-Fushman, "Evidence-based Fact-Checking
of Health-related Claims" (EMNLP Findings 2021), https://github.com/sarrouti/HealthVer
(the repository README states CC BY 4.0; config/licenses.yaml records the conservative
"research-only" entry until verified).

Source_Files: the three splits of the official repository, ``healthver_train.csv`` (about
4 MB), ``healthver_dev.csv`` and ``healthver_test.csv``, each from
``https://raw.githubusercontent.com/sarrouti/HealthVer/master/data/<file>`` with the equivalent
``https://github.com/sarrouti/HealthVer/raw/master/data/<file>`` as its mirror. All three write
to the single output ``healthver.jsonl`` and get one manifest entry each. ``--from-file`` takes
the three CSVs (matched by file name).

Format: CSV with header ``id,evidence,claim,label,topic_ip,question``. ``id`` identifies a
(claim, evidence) row, so one claim text can appear under several ids, each kept as its own
record. ``claim_id`` is derived from ``id`` as is: checked on the files at the time of writing,
the ids are unique within each split and the three splits share no id (10590 + 1917 + 1823
distinct values), so no split prefix is needed. Should a later release repeat an id across
files, the first occurrence wins and the later row is skipped (base-class idempotent-key rule).

``original_label`` is the ``label`` column verbatim (``Supports``, ``Refutes`` or
``Neutral``). A row whose column count differs from the header is a ``malformed_row`` and a
blank label is an ``empty_label`` (both skipped and counted by the base class).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from collect.common.dataset_loader import (
    BaseDatasetLoader,
    MalformedRow,
    SourceFile,
    parse_delimited_rows,
    run_cli,
)

DATASET = "healthver"
RAW_BASE = "https://raw.githubusercontent.com/sarrouti/HealthVer/master/data/"
MIRROR_BASE = "https://github.com/sarrouti/HealthVer/raw/master/data/"
FILE_NAMES: tuple[str, ...] = ("healthver_train.csv", "healthver_dev.csv", "healthver_test.csv")
SOURCE_FILES: tuple[SourceFile, ...] = tuple(
    SourceFile(name, RAW_BASE + name, (MIRROR_BASE + name,)) for name in FILE_NAMES
)

Row = dict[str, str | None]


class HealthverLoader(BaseDatasetLoader[Row]):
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

    def parse(self, source_file_name: str, raw: bytes) -> Iterable[Row | MalformedRow]:
        return parse_delimited_rows(
            raw.decode("utf-8-sig"), delimiter=",", required=("id", "claim", "label")
        )

    def native_id(self, row: Row) -> str | None:
        return row["id"]

    def claim_text(self, row: Row) -> str | None:
        return row["claim"]

    def original_label(self, row: Row) -> str | None:
        return row["label"]


def main(argv: Sequence[str] | None = None) -> int:
    return run_cli(
        "Download and normalize the HealthVer claims.",
        lambda config_dir, output_dir, from_files: HealthverLoader(
            config_dir, output_dir, from_files
        ),
        argv,
    )


if __name__ == "__main__":
    raise SystemExit(main())
