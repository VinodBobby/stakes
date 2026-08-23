from __future__ import annotations

from typing import Literal, Protocol

import httpx
from stakes_execution_policy import (
    ExecutionPolicyContext,
    ExecutionPolicyDecision,
    evaluate_execution_policy,
)

KILL_SWITCH_REASON_CODE = "KILL_SWITCH_ACTIVE"
KillSwitchState = Literal["inactive", "armed", "unknown"]


class KillSwitchError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        policy_decision: ExecutionPolicyDecision | None = None,
    ) -> None:
        self.policy_decision = policy_decision
        super().__init__(message)


class KillSwitchActiveError(KillSwitchError):
    def __init__(
        self,
        platform_account_id: str,
        *,
        policy_decision: ExecutionPolicyDecision | None = None,
    ) -> None:
        super().__init__(KILL_SWITCH_REASON_CODE, policy_decision=policy_decision)
        self.platform_account_id = platform_account_id


class KillSwitchUnavailableError(KillSwitchError):
    pass


class KillSwitchStateReader(Protocol):
    def read_state(self, platform_account_id: str) -> KillSwitchState: ...


class KillSwitchGuard(KillSwitchStateReader, Protocol):
    def ensure_not_armed(self, platform_account_id: str) -> str: ...


class UnavailableKillSwitchGuard:
    """Fail closed when the worker cannot share the API kill-switch store."""

    def __init__(self, reason: str = "WORKER_EXECUTION_STORE_UNAVAILABLE") -> None:
        self.reason = reason

    def read_state(self, platform_account_id: str) -> KillSwitchState:
        del platform_account_id
        raise KillSwitchUnavailableError(self.reason)

    def ensure_not_armed(self, platform_account_id: str) -> str:
        try:
            self.read_state(platform_account_id)
        except KillSwitchUnavailableError as error:
            error.policy_decision = evaluate_kill_switch_policy(
                "unavailable",
                platform_account_id,
            )
            raise
        return "inactive"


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

    def read_state(self, platform_account_id: str) -> KillSwitchState:
        if not self.supabase_url or not self.service_role_key:
            raise KillSwitchUnavailableError("SUPABASE_KILL_SWITCH_NOT_CONFIGURED")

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
                response = client.get(
                    "/rest/v1/platform_accounts",
                    params={
                        "id": f"eq.{platform_account_id}",
                        "select": "id,kill_switch",
                        "limit": "1",
                    },
                )
        except httpx.HTTPError as error:
            raise KillSwitchUnavailableError(
                "SUPABASE_KILL_SWITCH_UNAVAILABLE"
            ) from error

        if not response.is_success:
            raise KillSwitchUnavailableError("SUPABASE_KILL_SWITCH_UNAVAILABLE")

        try:
            rows = response.json()
        except ValueError as error:
            raise KillSwitchUnavailableError(
                "SUPABASE_KILL_SWITCH_UNAVAILABLE"
            ) from error
        if not isinstance(rows, list) or not rows:
            raise KillSwitchUnavailableError("PLATFORM_ACCOUNT_NOT_FOUND")
        if not isinstance(rows[0], dict):
            raise KillSwitchUnavailableError("SUPABASE_KILL_SWITCH_UNAVAILABLE")
        state = rows[0].get("kill_switch")
        if state == "inactive":
            return "inactive"
        if state == "armed":
            return "armed"
        return "unknown"

    def ensure_not_armed(self, platform_account_id: str) -> str:
        try:
            state = self.read_state(platform_account_id)
        except KillSwitchUnavailableError as error:
            error.policy_decision = evaluate_kill_switch_policy(
                "unavailable",
                platform_account_id,
            )
            raise
        decision = evaluate_kill_switch_policy(state, platform_account_id)
        if not decision.allowed:
            if state == "armed":
                raise KillSwitchActiveError(
                    platform_account_id,
                    policy_decision=decision,
                )
            raise KillSwitchUnavailableError(
                decision.reason_code,
                policy_decision=decision,
            )
        return state


def evaluate_kill_switch_policy(
    kill_switch: str | None,
    platform_account_id: str,
    *,
    audit_context: dict[str, str] | None = None,
) -> ExecutionPolicyDecision:
    """Evaluate only the kill-switch control for an early worker defense."""

    return evaluate_execution_policy(
        ExecutionPolicyContext(
            action="worker_execution",
            platform_account_id=platform_account_id,
            kill_switch=kill_switch,
            permission_granted=True,
            environment="paper",
            risk_allowed=True,
            require_strategy_lifecycle=False,
            require_freshness=False,
            require_execution_mode=False,
            audit_context=audit_context,
        )
    )
