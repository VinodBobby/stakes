from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, EmailStr


class HealthResponse(BaseModel):
    service: str
    status: Literal["ok"]
    version: str


class MeResponse(BaseModel):
    user_id: str
    email: EmailStr
    profile_type: Literal["admin", "regular_user"]
    active_platform_account_id: Optional[str]  # noqa: UP007
    accessible_platform_account_ids: list[str]
