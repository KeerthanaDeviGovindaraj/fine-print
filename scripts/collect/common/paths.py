"""Repository paths shared by all collection scripts."""

from pathlib import Path

# scripts/collect/common/paths.py -> parents[0]=common, [1]=collect, [2]=scripts, [3]=repo root.
# The design specifies parents[2], which is `scripts/`; the repo root is one level higher.
REPO_ROOT: Path = Path(__file__).resolve().parents[3]

DEFAULT_CONFIG_DIR: Path = REPO_ROOT / "config"
DEFAULT_OUTPUT_DIR: Path = REPO_ROOT / "data" / "raw"

DEFAULT_LICENSES_PATH: Path = DEFAULT_CONFIG_DIR / "licenses.yaml"
DEFAULT_TOPICS_PATH: Path = DEFAULT_CONFIG_DIR / "topics.yaml"
