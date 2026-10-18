"""Stateless signed tokens for unsubscribe, confirmation, and undo flows."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

CONFIRMATION_TOKEN_TTL = timedelta(days=7)
_KID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class TokenError(ValueError):
    """A signed notification token is invalid or no longer valid."""


def parse_token_secrets(value: str) -> dict[str, str]:
    """Parse the ordered ``kid:secret`` ring from runtime configuration."""

    secrets: dict[str, str] = {}
    for item in value.split(","):
        candidate = item.strip()
        if not candidate:
            continue
        kid, separator, secret = candidate.partition(":")
        if not separator or not _KID.fullmatch(kid) or not secret:
            raise TokenError("Token secrets must use kid:secret entries.")
        if kid in secrets:
            raise TokenError("Token secret key identifiers must be unique.")
        secrets[kid] = secret
    if not secrets:
        raise TokenError("At least one token secret is required.")
    return secrets


def sign_unsubscribe_token(
    *,
    contact_id: str,
    list_id: str,
    delivery_id: str,
    channel: str,
    secrets: Mapping[str, str],
    now: datetime | None = None,
) -> str:
    """Sign a non-expiring unsubscribe token without an email address."""

    issued_at = _timestamp(now)
    return sign_token(
        {
            "v": 1,
            "ct": contact_id,
            "l": list_id,
            "d": delivery_id,
            "ch": channel,
            "iat": issued_at,
        },
        secrets,
    )


def verify_unsubscribe_token(
    token: str,
    secrets: Mapping[str, str],
) -> dict[str, object]:
    """Verify an unsubscribe token and its required routing claims."""

    return _require_claims(
        verify_token(token, secrets),
        ("ct", "l", "d", "ch", "iat"),
    )


def sign_confirmation_token(
    *,
    contact_id: str,
    list_id: str,
    secrets: Mapping[str, str],
    now: datetime | None = None,
) -> str:
    """Sign a seven-day confirmation token."""

    issued_at = _as_utc(now)
    return sign_token(
        {
            "v": 1,
            "ct": contact_id,
            "l": list_id,
            "iat": int(issued_at.timestamp()),
            "exp": int((issued_at + CONFIRMATION_TOKEN_TTL).timestamp()),
        },
        secrets,
    )


def verify_confirmation_token(
    token: str,
    secrets: Mapping[str, str],
    *,
    now: datetime | None = None,
) -> dict[str, object]:
    """Verify a confirmation token and enforce its expiration."""

    payload = _require_claims(verify_token(token, secrets), ("ct", "l", "iat", "exp"))
    _require_unexpired(payload, now=now)
    return payload


def sign_undo_token(
    *,
    contact_id: str,
    list_id: str,
    secrets: Mapping[str, str],
    now: datetime | None = None,
    window: timedelta = timedelta(days=30),
) -> str:
    """Sign a short-lived one-click re-subscription token."""

    issued_at = _as_utc(now)
    return sign_token(
        {
            "v": 1,
            "ct": contact_id,
            "l": list_id,
            "iat": int(issued_at.timestamp()),
            "exp": int((issued_at + window).timestamp()),
        },
        secrets,
    )


def verify_undo_token(
    token: str,
    secrets: Mapping[str, str],
    *,
    now: datetime | None = None,
) -> dict[str, object]:
    """Verify an Undo token and enforce its expiration."""

    payload = _require_claims(verify_token(token, secrets), ("ct", "l", "iat", "exp"))
    _require_unexpired(payload, now=now)
    return payload


def sign_token(payload: Mapping[str, object], secrets: Mapping[str, str]) -> str:
    """Serialize and sign a small JSON payload with the primary key in a ring."""

    kid, secret = _primary_secret(secrets)
    claims = dict(payload)
    claims["kid"] = kid
    encoded_payload = _encode_json(claims)
    signature = _sign(encoded_payload, secret)
    return f"{encoded_payload}.{signature}"


def verify_token(token: str, secrets: Mapping[str, str]) -> dict[str, object]:
    """Verify an HMAC token and return its JSON object claims."""

    encoded_payload, separator, encoded_signature = token.partition(".")
    if not separator or "." in encoded_signature:
        raise TokenError("Token format is invalid.")
    payload = _decode_json(encoded_payload)
    kid = payload.get("kid")
    if not isinstance(kid, str):
        raise TokenError("Token key identifier is invalid.")
    secret = secrets.get(kid)
    if not secret:
        raise TokenError("Token key identifier is not active.")
    expected_signature = _sign(encoded_payload, secret)
    if not hmac.compare_digest(encoded_signature, expected_signature):
        raise TokenError("Token signature is invalid.")
    version = payload.get("v")
    if version != 1:
        raise TokenError("Token version is unsupported.")
    return payload


def _primary_secret(secrets: Mapping[str, str]) -> tuple[str, str]:
    for kid, secret in secrets.items():
        if _KID.fullmatch(kid) and secret:
            return kid, secret
    raise TokenError("At least one valid token secret is required.")


def _require_claims(
    payload: dict[str, object],
    claims: tuple[str, ...],
) -> dict[str, object]:
    for claim in claims:
        value = payload.get(claim)
        if claim in {"iat", "exp"}:
            if isinstance(value, bool) or not isinstance(value, int):
                raise TokenError("Token timestamp is invalid.")
        elif not isinstance(value, str) or not value:
            raise TokenError("Token claims are invalid.")
    return payload


def _require_unexpired(payload: Mapping[str, object], *, now: datetime | None) -> None:
    expiration = payload.get("exp")
    if isinstance(expiration, bool) or not isinstance(expiration, int):
        raise TokenError("Token expiration is invalid.")
    if _timestamp(now) >= expiration:
        raise TokenError("Token has expired.")


def _encode_json(value: Mapping[str, object]) -> str:
    serialized = json.dumps(value, separators=(",", ":"), sort_keys=True).encode(
        "utf-8"
    )
    return _encode_bytes(serialized)


def _decode_json(value: str) -> dict[str, object]:
    try:
        decoded = base64.urlsafe_b64decode(_pad_base64(value))
        payload: Any = json.loads(decoded)
    except (binascii.Error, UnicodeDecodeError, ValueError) as error:
        raise TokenError("Token payload is invalid.") from error
    if not isinstance(payload, dict):
        raise TokenError("Token payload is invalid.")
    return payload


def _sign(encoded_payload: str, secret: str) -> str:
    digest = hmac.new(
        secret.encode("utf-8"),
        encoded_payload.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return _encode_bytes(digest)


def _encode_bytes(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _pad_base64(value: str) -> str:
    return value + "=" * (-len(value) % 4)


def _as_utc(value: datetime | None) -> datetime:
    current = value or datetime.now(UTC)
    if current.tzinfo is None:
        return current.replace(tzinfo=UTC)
    return current.astimezone(UTC)


def _timestamp(value: datetime | None) -> int:
    return int(_as_utc(value).timestamp())
