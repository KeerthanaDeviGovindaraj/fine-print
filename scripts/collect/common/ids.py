"""Deterministic identifier helpers."""

from __future__ import annotations

import hashlib


def derive_claim_id(dataset_name: str, native_id: str) -> str:
    """Return ``<dataset>:<sha256(native_id)>``; independent of the source URL."""
    digest = hashlib.sha256(native_id.encode("utf-8")).hexdigest()
    return f"{dataset_name}:{digest}"


def fact_check_key(claim_text: str, publisher: str, url: str) -> str:
    """Return ``sha256(claim_text|publisher|url)`` as a hex string."""
    return hashlib.sha256(f"{claim_text}|{publisher}|{url}".encode()).hexdigest()
