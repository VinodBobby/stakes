from __future__ import annotations

from fastapi import HTTPException, status

from app.identity import get_platform_account

KILL_SWITCH_REASON_CODE = "KILL_SWITCH_ACTIVE"


def kill_switch_reason_codes(platform_account_id: str) -> list[str]:
    account = get_platform_account(platform_account_id)
    return [KILL_SWITCH_REASON_CODE] if account.kill_switch == "armed" else []


def require_kill_switch_inactive(
    platform_account_id: str,
    *,
    blocked_action: str,
) -> None:
    if not kill_switch_reason_codes(platform_account_id):
        return
    raise HTTPException(
        status_code=status.HTTP_423_LOCKED,
        detail={
            "code": KILL_SWITCH_REASON_CODE,
            "platform_account_id": platform_account_id,
            "blocked_action": blocked_action,
        },
    )
