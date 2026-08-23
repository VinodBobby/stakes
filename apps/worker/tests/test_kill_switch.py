import unittest
from unittest.mock import patch

import httpx
from app.kill_switch import (
    KillSwitchActiveError,
    KillSwitchUnavailableError,
    SupabaseKillSwitchGuard,
    UnavailableKillSwitchGuard,
)


class SupabaseKillSwitchGuardTests(unittest.TestCase):
    def test_allows_inactive_account(self) -> None:
        guard = SupabaseKillSwitchGuard(
            supabase_url="https://project-ref.supabase.co",
            service_role_key="sb_service_role_test",
            timeout_seconds=5,
        )

        with patch("app.kill_switch.httpx.Client", _client_stub("inactive")):
            guard.ensure_not_armed("platform-account-id")

    def test_blocks_armed_account(self) -> None:
        guard = SupabaseKillSwitchGuard(
            supabase_url="https://project-ref.supabase.co",
            service_role_key="sb_service_role_test",
            timeout_seconds=5,
        )

        with patch("app.kill_switch.httpx.Client", _client_stub("armed")):
            with self.assertRaises(KillSwitchActiveError) as ctx:
                guard.ensure_not_armed("platform-account-id")

        self.assertEqual(ctx.exception.platform_account_id, "platform-account-id")

    def test_unknown_state_fails_closed(self) -> None:
        guard = SupabaseKillSwitchGuard(
            supabase_url="https://project-ref.supabase.co",
            service_role_key="sb_service_role_test",
            timeout_seconds=5,
        )

        with patch("app.kill_switch.httpx.Client", _client_stub("paused")):
            self.assertEqual(guard.read_state("platform-account-id"), "unknown")
            with self.assertRaisesRegex(
                KillSwitchUnavailableError,
                "KILL_SWITCH_STATE_INVALID",
            ):
                guard.ensure_not_armed("platform-account-id")

    def test_provider_failure_fails_closed(self) -> None:
        guard = SupabaseKillSwitchGuard(
            supabase_url="https://project-ref.supabase.co",
            service_role_key="sb_service_role_test",
            timeout_seconds=5,
        )

        with patch("app.kill_switch.httpx.Client", _failing_client_stub()):
            with self.assertRaisesRegex(
                KillSwitchUnavailableError,
                "SUPABASE_KILL_SWITCH_UNAVAILABLE",
            ):
                guard.read_state("platform-account-id")

    def test_missing_account_fails_closed(self) -> None:
        guard = SupabaseKillSwitchGuard(
            supabase_url="https://project-ref.supabase.co",
            service_role_key="sb_service_role_test",
            timeout_seconds=5,
        )

        with patch("app.kill_switch.httpx.Client", _client_stub(None)):
            with self.assertRaisesRegex(
                KillSwitchUnavailableError,
                "PLATFORM_ACCOUNT_NOT_FOUND",
            ):
                guard.read_state("platform-account-id")

    def test_local_worker_guard_fails_closed(self) -> None:
        with self.assertRaises(KillSwitchUnavailableError) as ctx:
            UnavailableKillSwitchGuard("LOCAL_WORKER_EXECUTION_DISABLED").ensure_not_armed(
                "platform-account-id"
            )

        self.assertEqual(str(ctx.exception), "LOCAL_WORKER_EXECUTION_DISABLED")


def _client_stub(kill_switch: str | None):
    class SupabaseClientStub:
        def __init__(self, **kwargs: object) -> None:
            self.kwargs = kwargs

        def __enter__(self) -> "SupabaseClientStub":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def get(
            self,
            path: str,
            params: dict[str, str],
        ) -> httpx.Response:
            return httpx.Response(
                200,
                json=(
                    []
                    if kill_switch is None
                    else [{"id": "platform-account-id", "kill_switch": kill_switch}]
                ),
                request=httpx.Request(
                    "GET",
                    f"https://project-ref.supabase.co{path}",
                ),
            )

    return SupabaseClientStub


def _failing_client_stub():
    class SupabaseClientStub:
        def __init__(self, **kwargs: object) -> None:
            self.kwargs = kwargs

        def __enter__(self) -> "SupabaseClientStub":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def get(self, *_args: object, **_kwargs: object) -> httpx.Response:
            raise httpx.ConnectError("provider unavailable")

    return SupabaseClientStub
