"""Contact-safe email normalization and identifiers."""

from __future__ import annotations

import hashlib
import uuid


class ContactValueError(ValueError):
    """A contact value cannot be used safely."""


def normalize_email(value: str) -> str:
    """Normalize an already-validated email for lookup and hashing.

    API request handling must perform full RFC-aware validation with
    ``email-validator`` before calling this helper.  The worker only needs a
    stable, non-empty normalization rule for values persisted by the API.
    """

    if not isinstance(value, str):
        raise ContactValueError("Email must be text.")
    normalized = value.strip().lower()
    if not normalized or "@" not in normalized:
        raise ContactValueError("Email must include an address domain.")
    if any(character in normalized for character in "\r\n\x00"):
        raise ContactValueError("Email contains an unsafe character.")
    return normalized


def email_hash(value: str) -> str:
    """Return the stable SHA-256 hash used for privacy-preserving lookups."""

    normalized = normalize_email(value)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def new_id() -> str:
    """Create an opaque identifier compatible with existing application tables."""

    return uuid.uuid4().hex


def mask_email(value: str) -> str:
    """Return an email suitable for a token-authenticated preference page."""

    normalized = normalize_email(value)
    local_part, domain = normalized.rsplit("@", 1)
    visible = local_part[:1] if local_part else "*"
    return f"{visible}***@{domain}"
