from __future__ import annotations

from typing import Protocol

import httpx

KILL_SWITCH_REASON_CODE = "KILL_SWITCH_ACTIVE"


class KillSwitchError(RuntimeError):
    pass


class KillSwitchActiveError(KillSwitchError):
    def __init__(self, platform_account_id: str) -> None:
        super().__init__(KILL_SWITCH_REASON_CODE)
        self.platform_account_id = platform_account_id


class KillSwitchUnavailableError(KillSwitchError):
    pass


class KillSwitchGuard(Protocol):
    def ensure_not_armed(self, platform_account_id: str) -> None: ...


class UnavailableKillSwitchGuard:
    """Fail closed when the worker cannot share the API kill-switch store."""

    def __init__(self, reason: str = "WORKER_EXECUTION_STORE_UNAVAILABLE") -> None:
        self.reason = reason

    def ensure_not_armed(self, platform_account_id: str) -> None:
        del platform_account_id
        raise KillSwitchUnavailableError(self.reason)


class SupabaseKillSwitchGuard:
    def __init__(
        self,
        *,
        supabase_url: str,
        service_role_key: str,
        timeout_seconds: float,
    ) -> None:
        self.supabase_url = supabase_url.rstrip("/")
        self.service_role_key = service_role_key
        self.timeout_seconds = timeout_seconds

    def ensure_not_armed(self, platform_account_id: str) -> None:
        if not self.supabase_url or not self.service_role_key:
            raise KillSwitchUnavailableError("SUPABASE_KILL_SWITCH_NOT_CONFIGURED")

        with httpx.Client(
            base_url=self.supabase_url,
            timeout=self.timeout_seconds,
            headers={
                "apikey": self.service_role_key,
                "Authorization": f"Bearer {self.service_role_key}",
                "Content-Type": "application/json",
            },
        ) as client:
            response = client.get(
                "/rest/v1/platform_accounts",
                params={
                    "id": f"eq.{platform_account_id}",
                    "select": "id,kill_switch",
                    "limit": "1",
                },
            )

        if not response.is_success:
            raise KillSwitchUnavailableError("SUPABASE_KILL_SWITCH_UNAVAILABLE")

        rows = response.json()
        if not rows:
            raise KillSwitchUnavailableError("PLATFORM_ACCOUNT_NOT_FOUND")
        if rows[0]["kill_switch"] == "armed":
            raise KillSwitchActiveError(platform_account_id)
