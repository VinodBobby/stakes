import unittest
from unittest.mock import patch

import httpx
from app.kill_switch import KillSwitchActiveError, SupabaseKillSwitchGuard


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


def _client_stub(kill_switch: str):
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
                json=[{"id": "platform-account-id", "kill_switch": kill_switch}],
                request=httpx.Request(
                    "GET",
                    f"https://project-ref.supabase.co{path}",
                ),
            )

    return SupabaseClientStub
