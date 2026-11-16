from __future__ import annotations

from datetime import UTC, datetime
from typing import overload


@overload
def utc_timestamp(value: str) -> str: ...


@overload
def utc_timestamp(value: str | None) -> str | None: ...


def utc_timestamp(value: str | None) -> str | None:
    """Normalize a Supabase REST timestamp to the contract's UTC ``Z`` form.

    PostgREST returns ``timestamptz`` columns with a ``+00:00`` offset, which the
    web contract's ``z.string().datetime()`` rejects.
    """

    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return value
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")
