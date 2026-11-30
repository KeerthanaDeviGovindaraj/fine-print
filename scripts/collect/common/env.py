"""Environment variable access and secret redaction (Req 6.1-6.4)."""

from __future__ import annotations

import os
from collections.abc import Iterable

REDACTED_ENV_NAMES: tuple[str, ...] = (
    "GOOGLE_FACT_CHECK_API_KEY",
    "REDDIT_CLIENT_ID",
    "REDDIT_CLIENT_SECRET",
    "REDDIT_USER_AGENT",
)

REDACTION_PLACEHOLDER = "[REDACTED]"


class MissingEnvError(Exception):
    """Raised when required environment variables are unset, empty or whitespace-only.

    The message names every missing variable and never includes any variable's value.
    """

    def __init__(self, missing: Iterable[str]) -> None:
        self.missing: list[str] = list(missing)
        super().__init__("Missing required environment variable(s): " + ", ".join(self.missing))


def require_env(names: Iterable[str]) -> dict[str, str]:
    """Return ``{name: value}`` for ``names``; raise ``MissingEnvError`` listing all missing.

    A variable is missing when it is unset, empty, or contains only whitespace.
    """
    values: dict[str, str] = {}
    missing: list[str] = []
    for name in names:
        value = os.environ.get(name)
        if value is None or not value.strip():
            if name not in missing:
                missing.append(name)
        else:
            values[name] = value
    if missing:
        raise MissingEnvError(missing)
    return values


def redact(text: str) -> str:
    """Remove the current values of ``REDACTED_ENV_NAMES`` from ``text``.

    Longer values are replaced first so that a value containing another is fully hidden.
    """
    secrets = {
        v for name in REDACTED_ENV_NAMES if (v := os.environ.get(name)) is not None and v.strip()
    }
    # Also hide the stripped form, in case a value was echoed without padding.
    secrets |= {v.strip() for v in secrets}
    for secret in sorted(secrets, key=len, reverse=True):
        text = text.replace(secret, REDACTION_PLACEHOLDER)
    return text
