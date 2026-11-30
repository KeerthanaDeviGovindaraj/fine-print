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
leading index column, which is ignored. Quote characters are not special in these files.

``original_label`` is the ``label`` column verbatim (``true``, ``false``, ``mixture`` or
``unproven``). The files contain a few odd rows (an empty label, or a stray value such as
``snopes``). The loader does not filter by label: a row with any non-empty label is kept as is
(no trimming, no case change) and the Sampler's verdict mapping decides what is excluded. At the
end of a run the loader logs one WARNING line with a sorted label-to-count mapping of the rows
whose label is outside the four documented values, with ``<empty>`` for a missing or empty
label. Rows with an empty label are skipped by the base class (Requirement 1.4).
"""

from __future__ import annotations

import csv
import io
import logging
import sys
import zipfile
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from collect.common.dataset_loader import BaseDatasetLoader, SourceFile, run_cli

_LOG = logging.getLogger(__name__)

DATASET = "pubhealth"
EMPTY_LABEL = "<empty>"
PRIMARY_URL = "https://drive.google.com/uc?export=download&id=1eTtRs5cUlBP5dXsx-FTAlmXuB6JQi2qj"
MIRRORS: tuple[str, ...] = (
    "https://drive.usercontent.google.com/download"
    "?id=1eTtRs5cUlBP5dXsx-FTAlmXuB6JQi2qj&export=download&confirm=t",
)
SOURCE_FILE = SourceFile("PUBHEALTH.zip", PRIMARY_URL, MIRRORS)
MEMBERS: tuple[str, ...] = ("PUBHEALTH/train.tsv", "PUBHEALTH/dev.tsv", "PUBHEALTH/test.tsv")
DOCUMENTED_LABELS: frozenset[str] = frozenset({"true", "false", "mixture", "unproven"})

Row = dict[str, str | None]


class PubhealthLoader(BaseDatasetLoader[Row]):
    def __init__(
        self,
        config_dir: Path | str,
        output_dir: Path | str,
        from_files: Mapping[str, Path] | None = None,
        source_file: SourceFile = SOURCE_FILE,
    ) -> None:
        super().__init__(
            DATASET,
            (source_file,),
            config_dir=config_dir,
            output_dir=output_dir,
            from_files=from_files,
        )

    def parse(self, source_file_name: str, raw: bytes) -> Iterable[Row]:
        csv.field_size_limit(min(sys.maxsize, 2**31 - 1))
        rows: list[Row] = []
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            for member in MEMBERS:
                text = io.StringIO(archive.read(member).decode("utf-8"), newline="")
                reader = csv.DictReader(text, delimiter="\t", quoting=csv.QUOTE_NONE)
                if reader.fieldnames is None or not {"claim_id", "claim", "label"} <= set(
                    reader.fieldnames
                ):
                    raise ValueError(f"{member}: missing claim_id/claim/label columns")
                rows.extend(reader)
        return rows

    def native_id(self, row: Row) -> str | None:
        return row["claim_id"]

    def claim_text(self, row: Row) -> str | None:
        return row["claim"]

    def original_label(self, row: Row) -> str | None:
        return row["label"]

    def log_run_summary(self, rows: Sequence[Row]) -> None:
        counts = undocumented_label_counts(rows)
        if counts:
            _LOG.warning("%s: rows with undocumented labels: %s", DATASET, counts)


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
