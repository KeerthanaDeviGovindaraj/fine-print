import json
from pathlib import Path

import pytest

from collect.common.paths import DEFAULT_CONFIG_DIR
from collect.common.verdict_config import VerdictConfigError, load_verdict_config
from collect.sampler import parse_record


def _write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "verdicts.yaml"
    p.write_text(text, encoding="utf-8")
    return p


def test_shipped_config_loads_and_normalizes() -> None:
    cfg = load_verdict_config(DEFAULT_CONFIG_DIR / "verdicts.yaml")
    assert cfg.category_for("  NOT_ENOUGH_INFO ") == "unproven"
    assert cfg.category_for("nonsense") is None


@pytest.mark.parametrize(
    "body",
    [
        "categories: [a, a]\nlabels: {}\n",
        "categories: ['']\nlabels: {}\n",
        "categories: [a, b]\nlabels: {a: [X_y], b: [x y]}\n",
        "categories: [a]\nlabels: {b: [x]}\n",
        "categories: [a]\nlabels: {a: [x]}\nweights: {ds/b: 1}\n",
        "categories: [a]\nlabels: {a: [x]}\nweights: {ds/a: 0}\n",
        "categories: [a]\nlabels: {a: [x]}\nweights: {ds/a: -2}\n",
        "categories: [a\n",
    ],
)
def test_invalid_config_names_file(tmp_path: Path, body: str) -> None:
    p = _write(tmp_path, body)
    with pytest.raises(VerdictConfigError, match="verdicts.yaml"):
        load_verdict_config(p)


def test_missing_config_names_file(tmp_path: Path) -> None:
    with pytest.raises(VerdictConfigError, match="verdicts.yaml"):
        load_verdict_config(tmp_path / "verdicts.yaml")


@pytest.mark.parametrize("value", [None, "", "other"])
def test_claim_without_valid_label_source_is_invalid(value: str | None) -> None:
    obj = {
        "claim_id": "c",
        "claim_text": "t",
        "source_dataset": "scifact",
        "source_url": "u",
        "original_label": "SUPPORT",
    }
    if value is not None:
        obj["label_source"] = value
    assert parse_record(json.dumps(obj)) is None
    obj["label_source"] = "derived"
    assert parse_record(json.dumps(obj)) is not None
