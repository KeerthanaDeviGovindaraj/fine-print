"""Load the PUBHEALTH claim dataset (Req 1.1, 1.3, 1.4, 1.5, 1.15).

Official source: Kotonya and Toni, "Explainable Automated Fact-Checking for Public Health
Claims" (EMNLP 2020), https://github.com/neemakot/Health-Fact-Checking (MIT code license; the
claims come from third-party fact-check sites).

Download: the repository does not hold the data. Its ``src/download_data.sh`` fetches
``PUBHEALTH.zip`` (about 25 MB) from Google Drive file id ``1eTtRs5cUlBP5dXsx-FTAlmXuB6JQi2qj``.
The primary URL is the ``drive.google.com`` form from that script, and the mirror is the
``drive.usercontent.google.com`` form the first one redirects to.

The single Source_File is ``PUBHEALTH.zip``. Google Drive often blocks scripted downloads; in
that case download the zip by hand and run ``--from-file PUBHEALTH.zip`` (no request is made, and
``source_url`` stays the primary URL below). ``parse`` reads the zip with ``zipfile`` (stdlib)
and all three splits ``PUBHEALTH/{train,dev,test}.tsv``. Files are tab-separated with a header;
the columns used are ``claim_id``, ``claim`` and ``label``. ``test.tsv`` has an extra unnamed
leading index column, which is ignored.

Parsing (Req 1.33, 1.34): the TSV is read with ``csv.reader`` (tab delimiter, double quote as the
quote character, default ``QUOTE_MINIMAL``, never ``QUOTE_NONE``), so a quoted field with an
embedded tab or newline stays in one row. Checked on the real file: the train and test splits
parse to rows that all have the header's column count. The dev split has 7 rows broken by
unquoted newlines inside a field (the pieces have 1 to 8 columns instead of 9); each piece is a
``malformed_row``. Quoting matters: with ``QUOTE_NONE`` the dev split gives 18 wrong-width lines
and the test split 23 (quoted fields holding tabs or newlines are cut), with proper quoting the
test split is clean and no quote swallowed neighbouring rows. Wholly blank lines are not rows and
are ignored.

``original_label`` is the ``label`` column verbatim (``true``, ``false``, ``mixture`` or
``unproven``). The loader does not filter by label value: a row with any non-blank label is kept
as is (no trimming, no case change) and the Sampler's verdict mapping decides what is excluded.
A missing, empty or whitespace-only label skips the row as ``empty_label`` (Req 1.35). The
Run_Report (base class) carries the records written per split (``train``, ``dev``, ``test``)
and a sorted label-to-count mapping of the kept rows whose label is outside the four documented
values (Req 1.37, 1.38).
"""

from __future__ import annotations

import csv
import io
import sys
import zipfile
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from collect.common.dataset_loader import (
    BaseDatasetLoader,
    MalformedRow,
    SourceFile,
    parse_delimited_rows,
    run_cli,
)

DATASET = "pubhealth"
EMPTY_LABEL = "<empty>"
PRIMARY_URL = "https://drive.google.com/uc?export=download&id=1eTtRs5cUlBP5dXsx-FTAlmXuB6JQi2qj"
MIRRORS: tuple[str, ...] = (
    "https://drive.usercontent.google.com/download"
    "?id=1eTtRs5cUlBP5dXsx-FTAlmXuB6JQi2qj&export=download&confirm=t",
)
SOURCE_FILE = SourceFile("PUBHEALTH.zip", PRIMARY_URL, MIRRORS)
MEMBERS: tuple[str, ...] = ("PUBHEALTH/train.tsv", "PUBHEALTH/dev.tsv", "PUBHEALTH/test.tsv")
#: Report groups, one per split, in member order (Req 1.38).
SPLITS: tuple[str, ...] = ("train", "dev", "test")
#: Key under which ``parse`` records the split of a row (not a column of the source files).
SPLIT_KEY = "_split"
DOCUMENTED_LABELS: frozenset[str] = frozenset({"true", "false", "mixture", "unproven"})

Row = dict[str, str | None]


class PubhealthLoader(BaseDatasetLoader[Row]):
    def __init__(
        self,
        config_dir: Path | str,
        output_dir: Path | str,
        from_files: Mapping[str, Path] | None = None,
        source_file: SourceFile = SOURCE_FILE,
        expected_rows: Mapping[str, int] | None = None,
    ) -> None:
        super().__init__(
            DATASET,
            (source_file,),
            config_dir=config_dir,
            output_dir=output_dir,
            from_files=from_files,
            expected_rows=expected_rows,
        )

    def parse(self, source_file_name: str, raw: bytes) -> Iterable[Row | MalformedRow]:
        csv.field_size_limit(min(sys.maxsize, 2**31 - 1))
        rows: list[Row | MalformedRow] = []
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            for member, split in zip(MEMBERS, SPLITS, strict=True):
                text = archive.read(member).decode("utf-8")
                try:
                    parsed = parse_delimited_rows(
                        text, delimiter="\t", required=("claim_id", "claim", "label"), group=split
                    )
                except ValueError as exc:
                    raise ValueError(f"{member}: {exc}") from exc
                for item in parsed:
                    if not isinstance(item, MalformedRow):
                        item[SPLIT_KEY] = split
                    rows.append(item)
        return rows

    def report_groups(self, source_file_name: str) -> tuple[str, ...]:
        return SPLITS

    def report_group(self, source_file_name: str, row: Row) -> str:
        return row.get(SPLIT_KEY) or source_file_name

    def native_id(self, row: Row) -> str | None:
        return row["claim_id"]

    def claim_text(self, row: Row) -> str | None:
        return row["claim"]

    def original_label(self, row: Row) -> str | None:
        return row["label"]

    def label_counts(self, rows: Sequence[Row]) -> dict[str, int]:
        return undocumented_label_counts(rows)


def undocumented_label_counts(rows: Iterable[Row]) -> dict[str, int]:
    """Count rows whose label is not a documented value, keyed by the exact label, sorted by key.

    A missing or empty label is counted under ``EMPTY_LABEL``.
    """
    counter: Counter[str] = Counter()
    for row in rows:
        label = row.get("label")
        if not label:
            counter[EMPTY_LABEL] += 1
        elif label not in DOCUMENTED_LABELS:
            counter[label] += 1
    return dict(sorted(counter.items()))


def main(argv: Sequence[str] | None = None) -> int:
    return run_cli(
        "Download and normalize the PUBHEALTH claims.",
        lambda config_dir, output_dir, from_files: PubhealthLoader(
            config_dir, output_dir, from_files
        ),
        argv,
    )


if __name__ == "__main__":
    raise SystemExit(main())
