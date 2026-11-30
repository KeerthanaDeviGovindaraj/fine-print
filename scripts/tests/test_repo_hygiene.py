"""Repository hygiene tests (Requirements 6.5, 9.4, 12.8, 12.17)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"

REQUIRED_EMPTY_VARS = (
    "GOOGLE_FACT_CHECK_API_KEY",
    "REDDIT_CLIENT_ID",
    "REDDIT_CLIENT_SECRET",
)


def _parse_env_example() -> dict[str, str]:
    values: dict[str, str] = {}
    text = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        values[name.strip()] = value.strip()
    return values


def test_env_example_contents() -> None:
    values = _parse_env_example()
    for name in REQUIRED_EMPTY_VARS:
        assert name in values, f"{name} missing from .env.example"
        assert values[name] == "", f"{name} must have an empty value"
    assert "REDDIT_USER_AGENT" in values
    assert "DSLD_API_KEY" not in values
    assert "DSLD_API_KEY" not in (REPO_ROOT / ".env.example").read_text(encoding="utf-8")


def test_gitignore_covers_raw_dir() -> None:
    def check(path: str) -> int:
        return subprocess.run(
            ["git", "check-ignore", "-q", path],
            cwd=REPO_ROOT,
            capture_output=True,
        ).returncode

    assert check("data/raw/sample.jsonl") == 0
    assert check("data/raw/nested/file.json") == 0
    # The tracked placeholder at data/.gitkeep must stay unignored.
    assert check("data/.gitkeep") != 0


_SECRET_PATTERNS = {
    "api key": re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
    "key assignment": re.compile(
        r"(?i)[\"']?(api[_-]?key|client[_-]?secret|secret|password)[\"']?\s*[:=]\s*[\"'][^\"'\s]{12,}[\"']"
    ),
    "token": re.compile(
        r"(?i)(sk-[A-Za-z0-9]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9-]{10,})"
    ),
    "authorization": re.compile(
        r"(?i)authorization[\"']?\s*[:=]\s*[\"']?\s*(bearer|basic|token)\s+\S+"
    ),
    "bearer": re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{16,}"),
    "email": re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"),
    "reddit username": re.compile(r"(?<![A-Za-z0-9_])/?u/[A-Za-z0-9_\-]{3,20}"),
}

# Allowed synthetic placeholders.
_ALLOWED = re.compile(r"(?i)@example\.(com|org|net)\b|\[user\]")


# Req 12.6: this one fixture carries synthetic author fields and ``u/<name>`` mentions by design,
# to prove the Reddit collector scrubs them. Only the "reddit username" check is waived, and only
# for this exact file; every other check still applies to it, and all checks apply elsewhere.
_USERNAME_ALLOWLIST = {"reddit/with_authors.json"}


def test_fixture_hygiene() -> None:
    assert FIXTURES_DIR.is_dir()
    findings: list[str] = []
    for path in sorted(FIXTURES_DIR.rglob("*")):
        if not path.is_file() or path.name == ".gitkeep":
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        relative = path.relative_to(FIXTURES_DIR).as_posix()
        for label, pattern in _SECRET_PATTERNS.items():
            if label == "reddit username" and relative in _USERNAME_ALLOWLIST:
                continue
            for match in pattern.finditer(text):
                if label == "email" and _ALLOWED.search(match.group(0)):
                    continue
                findings.append(f"{path.relative_to(FIXTURES_DIR)}: {label}")
    assert not findings, f"sensitive content in fixtures: {findings}"
