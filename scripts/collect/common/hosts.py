"""Host allow-listing for outgoing requests (Req 1.13, 1.14, 11.5, 11.7)."""

from __future__ import annotations

from collections.abc import Iterable
from urllib.parse import urlsplit

ALLOWED_MIRROR_HOSTS: frozenset[str] = frozenset(
    {
        "github.com",
        "raw.githubusercontent.com",
        "drive.google.com",
        "drive.usercontent.google.com",
        "huggingface.co",
    }
)


class DisallowedHostError(Exception):
    """Raised when a URL's host is not in the allow-list of its source."""

    def __init__(self, source: str | None, host: str) -> None:
        self.source = source
        self.host = host
        label = f"dataset/source {source!r}: " if source else ""
        super().__init__(f"{label}host {host!r} is not in the allowed host list")


def host_of(url: str) -> str:
    """Return the lower-cased host of ``url`` (empty string if none)."""
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def check_host_allowed(url: str, allowed_hosts: Iterable[str], source: str | None = None) -> str:
    """Return the host of ``url`` if it is in ``allowed_hosts``, else raise.

    Raises ``DisallowedHostError`` naming ``source`` (dataset) and the host. Only the scheme
    http/https with an exact host match is accepted; subdomains are not implicitly allowed.
    """
    host = host_of(url)
    scheme = urlsplit(url).scheme.lower() if url else ""
    allowed = {h.lower() for h in allowed_hosts}
    if scheme not in ("http", "https") or not host or host not in allowed:
        raise DisallowedHostError(source, host or url)
    return host
