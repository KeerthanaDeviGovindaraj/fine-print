"""Loader for ``config/verdicts.yaml`` (Req 10.3, 10.19-10.23).

Only the Sampler imports this module; the collection scripts never read the file.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import yaml

type Stratum = tuple[str, str]  # (source_dataset, verdict category)


class VerdictConfigError(Exception):
    """``verdicts.yaml`` is missing or malformed. The message names the file."""


def normalize_label(label: str) -> str:
    """Lowercase, turn underscores into spaces, collapse whitespace runs and trim."""
    return " ".join(label.replace("_", " ").lower().split())


@dataclass(frozen=True)
class VerdictConfig:
    categories: tuple[str, ...]
    label_map: Mapping[str, str]  # normalized label -> category
    weights: Mapping[str, float]  # "<source_dataset>/<category>" -> weight

    def category_for(self, label: str) -> str | None:
        return self.label_map.get(normalize_label(label))

    def weight_for(self, stratum: Stratum) -> float:
        return self.weights.get(f"{stratum[0]}/{stratum[1]}", 1.0)


def load_verdict_config(path: str | Path) -> VerdictConfig:
    p = Path(path)
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise VerdictConfigError(f"{p}: verdict config file not found") from None
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise VerdictConfigError(f"{p}: cannot read verdict config: {exc}") from exc
    if not isinstance(data, Mapping):
        raise VerdictConfigError(f"{p}: top level must be a mapping")
    cats = data.get("categories")
    if (
        not isinstance(cats, list)
        or not cats
        or not all(isinstance(c, str) and c.strip() for c in cats)
    ):
        raise VerdictConfigError(f"{p}: 'categories' must be a list of non-empty strings")
    if len(set(cats)) != len(cats):
        raise VerdictConfigError(f"{p}: 'categories' repeats a category name")
    labels = data.get("labels")
    if not isinstance(labels, Mapping):
        raise VerdictConfigError(f"{p}: 'labels' must map each category to a list of labels")
    label_map: dict[str, str] = {}
    for cat, values in labels.items():
        if cat not in cats:
            raise VerdictConfigError(f"{p}: labels key '{cat}' is not in 'categories'")
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            raise VerdictConfigError(f"{p}: labels for '{cat}' must be a list of strings")
        for value in values:
            norm = normalize_label(value)
            if not norm:
                raise VerdictConfigError(f"{p}: empty label under '{cat}'")
            if label_map.setdefault(norm, cat) != cat:
                raise VerdictConfigError(f"{p}: label '{norm}' is mapped to two categories")
    raw_weights = data.get("weights")
    if raw_weights is None:
        raw_weights = {}
    if not isinstance(raw_weights, Mapping):
        raise VerdictConfigError(f"{p}: 'weights' must be a mapping")
    weights: dict[str, float] = {}
    for key, value in raw_weights.items():
        dataset, sep, cat = str(key).partition("/")
        if not sep or not dataset.strip() or not cat:
            raise VerdictConfigError(
                f"{p}: weight key '{key}' must be '<source_dataset>/<category>'"
            )
        if cat not in cats:
            raise VerdictConfigError(
                f"{p}: weights key '{key}' uses a category not in 'categories'"
            )
        if isinstance(value, bool) or not isinstance(value, int | float) or not value > 0:
            raise VerdictConfigError(f"{p}: weight for '{key}' must be a positive number")
        weights[str(key)] = float(value)
    return VerdictConfig(tuple(cats), label_map, weights)
