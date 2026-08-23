import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.alpaca import (
    AlpacaPaperTradingGateway,
    default_alpaca_asset_gateway,
    default_alpaca_portfolio_gateway,
    is_static_alpaca_data_enabled,
)
from app.auth import AuthContext
from app.demo import is_explicit_demo_mode
from app.identity import current_user_profile
from app.operations import list_provider_requests
from app.portfolio import (
    MemoryPortfolioSnapshotStore,
    list_portfolio_snapshots,
    sample_current_portfolio,
)
from app.prediction_markets import (
    list_prediction_market_positions,
    list_prediction_market_strategy_ideas,
    search_prediction_markets,
)
from app.strategies import sample_strategy_versions
from fastapi import HTTPException


class DemoModeTests(unittest.TestCase):
    def test_demo_mode_requires_explicit_safe_runtime(self) -> None:
        self.assertTrue(
            is_explicit_demo_mode(
                environment="local",
                auth_mode="local",
                demo_mode=True,
            )
        )
        for environment, auth_mode in (
            ("shared", "local"),
            ("staging", "local"),
            ("production", "local"),
            ("local", "supabase"),
        ):
            with self.subTest(environment=environment, auth_mode=auth_mode):
                self.assertFalse(
                    is_explicit_demo_mode(
                        environment=environment,
                        auth_mode=auth_mode,
                        demo_mode=True,
                    )
                )

    def test_non_demo_alpaca_defaults_never_select_static_gateways(self) -> None:
        with patch.dict(
            os.environ,
            {
                "STAKES_AUTH_MODE": "supabase",
                "STAKES_ENVIRONMENT": "production",
                "STAKES_DEMO_MODE": "true",
            },
            clear=True,
        ):
            self.assertFalse(is_static_alpaca_data_enabled())
            self.assertIsInstance(
                default_alpaca_asset_gateway(), AlpacaPaperTradingGateway
            )
            self.assertIsInstance(
                default_alpaca_portfolio_gateway(), AlpacaPaperTradingGateway
            )

    def test_non_demo_storage_stays_empty_and_sample_portfolio_is_blocked(self) -> None:
        with patch.dict(
            os.environ,
            {
                "STAKES_AUTH_MODE": "supabase",
                "STAKES_ENVIRONMENT": "shared",
                "STAKES_DEMO_MODE": "true",
            },
            clear=True,
        ):
            store = MemoryPortfolioSnapshotStore()
            self.assertEqual(
                list_portfolio_snapshots("account-id", store=store),
                [],
            )
            with self.assertRaises(HTTPException) as context:
                sample_current_portfolio("account-id")
        self.assertEqual(context.exception.detail, "DEMO_DATA_NOT_AVAILABLE")

    def test_non_demo_fixture_reads_return_typed_empty_states(self) -> None:
        with patch.dict(
            os.environ,
            {
                "STAKES_AUTH_MODE": "supabase",
                "STAKES_ENVIRONMENT": "production",
                "STAKES_DEMO_MODE": "true",
            },
            clear=True,
        ):
            search = search_prediction_markets("account-id")
            ideas = list_prediction_market_strategy_ideas("account-id")
            positions = list_prediction_market_positions("account-id")
            strategies = sample_strategy_versions("account-id")

        self.assertEqual(search.source, "unavailable")
        self.assertEqual(search.markets, [])
        self.assertEqual(ideas.source, "unavailable")
        self.assertEqual(ideas.strategies, [])
        self.assertEqual(positions.positions, [])
        self.assertEqual(strategies, [])

    def test_non_demo_auth_does_not_return_static_profile(self) -> None:
        with (
            patch.dict(
                os.environ,
                {
                    "STAKES_AUTH_MODE": "local",
                    "STAKES_ENVIRONMENT": "shared",
                    "STAKES_DEMO_MODE": "true",
                },
                clear=True,
            ),
            patch(
                "app.identity.settings.auth_mode",
                "local",
            ),
            patch(
                "app.identity.get_current_auth_context",
                return_value=AuthContext(
                    user_id="usr-admin",
                    email="admin@stakes.example.com",
                    role="authenticated",
                    claims={},
                ),
            ),
        ):
            profile = current_user_profile()

        self.assertEqual(profile.user_id, "usr-admin")
        self.assertEqual(profile.profile_type, "regular_user")
        self.assertEqual(profile.accessible_platform_account_ids, [])

    def test_non_demo_provider_requests_do_not_include_static_market_reads(
        self,
    ) -> None:
        with (
            patch.dict(
                os.environ,
                {
                    "STAKES_AUTH_MODE": "supabase",
                    "STAKES_ENVIRONMENT": "production",
                    "STAKES_DEMO_MODE": "true",
                },
                clear=True,
            ),
            patch("app.operations.get_platform_account"),
            patch(
                "app.operations.get_current_portfolio",
                return_value=SimpleNamespace(request_metadata=[]),
            ),
            patch("app.operations.list_backtest_results", return_value=[]),
            patch("app.operations.list_audit_events", return_value=[]),
        ):
            requests = list_provider_requests("account-id")

        self.assertEqual(
            [
                request.source
                for request in requests
                if request.provider == "POLYMARKET"
            ],
            [],
        )
