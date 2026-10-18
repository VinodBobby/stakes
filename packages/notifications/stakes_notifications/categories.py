"""Notification categories and the system lists each account receives."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ListCategory = Literal[
    "trading_activity",
    "strategy_alerts",
    "product",
    "marketing",
]
NotificationCategory = Literal[
    "security",
    "trading_activity",
    "strategy_alerts",
    "product",
    "marketing",
    "subscription",
]


@dataclass(frozen=True)
class SystemList:
    """The immutable definition of one default-on account list."""

    key: str
    name: str
    description: str
    category: ListCategory


SYSTEM_LISTS: tuple[SystemList, ...] = (
    SystemList(
        key="system.trading_activity",
        name="Trading activity",
        description="Paper-trading activity and account updates.",
        category="trading_activity",
    ),
    SystemList(
        key="system.strategy_alerts",
        name="Strategy alerts",
        description="Strategy and trade-call updates.",
        category="strategy_alerts",
    ),
    SystemList(
        key="system.product",
        name="Product updates",
        description="Product and service updates from Stakes.",
        category="product",
    ),
)

SYSTEM_LIST_BY_KEY = {item.key: item for item in SYSTEM_LISTS}


def system_list_for_key(key: str) -> SystemList | None:
    """Return the system-list definition for an exact key."""

    return SYSTEM_LIST_BY_KEY.get(key)
