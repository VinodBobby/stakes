"""Append-only subscription event value objects."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime


@dataclass(frozen=True)
class SubscriptionEvent:
    """A persistence-ready ledger record with purgeable proof fields."""

    platform_account_id: str
    contact_id: str
    event: str
    source: str
    list_id: str | None = None
    delivery_id: str | None = None
    broadcast_id: str | None = None
    seconds_since_send: int | None = None
    suspected_automated: bool = False
    reason: str | None = None
    ip: str | None = None
    user_agent: str | None = None
    page_url: str | None = None
    consent_text_version: str | None = None
    consent_text_sha256: str | None = None
    consent_basis: str | None = None
    consent_description: str | None = None
    import_id: str | None = None
    occurred_at: datetime | None = None

    def database_values(self) -> dict[str, object]:
        """Return one row payload while ensuring an explicit event time."""

        values = asdict(self)
        values["occurred_at"] = self.occurred_at or datetime.now(UTC)
        return values
