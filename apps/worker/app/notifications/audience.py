# ruff: noqa: E501

"""Supabase-backed active-member lookups for system-list notifications."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import httpx


class NotificationAudienceError(RuntimeError):
    retryable = True


@dataclass(frozen=True)
class SystemAudienceMember:
    user_id: str
    email: str
    display_name: str | None


class AudienceSource(Protocol):
    def is_active_member(self, platform_account_id: str, user_id: str) -> bool: ...

    def list_members(
        self,
        platform_account_id: str,
        *,
        after: str | None,
        limit: int,
    ) -> list[SystemAudienceMember]: ...


class SupabaseAudienceSource:
    """Read only the service-role audience RPC and account membership state."""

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

    def is_active_member(self, platform_account_id: str, user_id: str) -> bool:
        if not self.supabase_url or not self.service_role_key:
            raise NotificationAudienceError("SUPABASE_AUDIENCE_NOT_CONFIGURED")
        response = self._request(
            "GET",
            "/rest/v1/account_memberships",
            params={
                "platform_account_id": f"eq.{platform_account_id}",
                "supabase_user_id": f"eq.{user_id}",
                "status": "eq.active",
                "select": "supabase_user_id",
                "limit": "1",
            },
        )
        rows = _rows(response)
        if not rows:
            return False
        profile = _rows(
            self._request(
                "GET",
                "/rest/v1/app_user_profiles",
                params={
                    "supabase_user_id": f"eq.{user_id}",
                    "status": "eq.active",
                    "select": "supabase_user_id",
                    "limit": "1",
                },
            )
        )
        account = _rows(
            self._request(
                "GET",
                "/rest/v1/platform_accounts",
                params={
                    "id": f"eq.{platform_account_id}",
                    "status": "eq.active",
                    "select": "id",
                    "limit": "1",
                },
            )
        )
        return bool(profile and account)

    def list_members(
        self,
        platform_account_id: str,
        *,
        after: str | None,
        limit: int,
    ) -> list[SystemAudienceMember]:
        if not self.supabase_url or not self.service_role_key:
            raise NotificationAudienceError("SUPABASE_AUDIENCE_NOT_CONFIGURED")
        response = self._request(
            "POST",
            "/rest/v1/rpc/list_notification_audience",
            json={
                "p_platform_account_id": platform_account_id,
                "p_after": after,
                "p_limit": limit,
            },
        )
        members: list[SystemAudienceMember] = []
        for row in _rows(response):
            user_id = row.get("supabase_user_id")
            email = row.get("email")
            display_name = row.get("display_name")
            if not isinstance(user_id, str) or not isinstance(email, str):
                raise NotificationAudienceError("SUPABASE_AUDIENCE_RESPONSE_INVALID")
            members.append(
                SystemAudienceMember(
                    user_id=user_id,
                    email=email,
                    display_name=display_name
                    if isinstance(display_name, str)
                    else None,
                )
            )
        return members

    def _request(self, method: str, path: str, **kwargs: object) -> httpx.Response:
        try:
            with httpx.Client(
                base_url=self.supabase_url,
                timeout=self.timeout_seconds,
                headers={
                    "apikey": self.service_role_key,
                    "Authorization": f"Bearer {self.service_role_key}",
                    "Content-Type": "application/json",
                },
            ) as client:
                response = client.request(method, path, **kwargs)
        except httpx.HTTPError as error:
            raise NotificationAudienceError("SUPABASE_AUDIENCE_UNAVAILABLE") from error
        if not response.is_success:
            raise NotificationAudienceError("SUPABASE_AUDIENCE_UNAVAILABLE")
        return response


def _rows(response: httpx.Response) -> list[dict[str, object]]:
    try:
        value = response.json()
    except ValueError as error:
        raise NotificationAudienceError("SUPABASE_AUDIENCE_RESPONSE_INVALID") from error
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise NotificationAudienceError("SUPABASE_AUDIENCE_RESPONSE_INVALID")
    return value
