import unittest
from unittest.mock import patch

from app.audit_events import list_audit_events, reset_audit_event_store
from app.main import app
from app.prediction_markets import (
    add_prediction_market_watchlist_item,
    create_prediction_market_metadata_sync_gate,
    create_prediction_market_orderbook_sync_gate,
    create_prediction_market_position_sync_gate,
    create_prediction_market_real_order_cancel_gate,
    create_prediction_market_real_order_preview_gate,
    create_prediction_market_real_order_reconciliation_gate,
    create_prediction_market_real_order_submit_gate,
    create_prediction_market_resolution_sync_gate,
    create_prediction_market_simulated_order_preview,
    evaluate_prediction_market_risk,
    get_prediction_market_compliance_gate,
    get_prediction_market_credential_readiness,
    get_prediction_market_detail,
    get_prediction_market_operations_readiness,
    get_prediction_market_orderbook,
    get_prediction_market_redemption_gate,
    get_prediction_market_risk_policy,
    list_prediction_market_positions,
    list_prediction_market_real_orders,
    list_prediction_market_simulated_order_previews,
    list_prediction_market_strategy_ideas,
    list_prediction_market_watchlist,
    remove_prediction_market_watchlist_item,
    search_prediction_markets,
    update_prediction_market_watchlist_item,
)
from app.schemas import (
    CreatePredictionMarketRealOrderPreviewRequest,
    CreatePredictionMarketRealOrderSubmitRequest,
    CreatePredictionMarketRiskEvaluationRequest,
    CreatePredictionMarketSimulatedOrderPreviewRequest,
    CreatePredictionMarketWatchlistItemRequest,
    UpdatePredictionMarketWatchlistItemRequest,
)
from fastapi.testclient import TestClient


class PredictionMarketSearchTests(unittest.TestCase):
    def test_prediction_market_search_returns_static_read_only_results(
        self,
    ) -> None:
        response = search_prediction_markets(
            platform_account_id="platform-account-id",
            query="",
            status=None,
            limit=10,
        )

        self.assertEqual(response.platform_account_id, "platform-account-id")
        self.assertEqual(response.provider, "polymarket")
        self.assertEqual(response.source, "static_sample")
        self.assertFalse(response.raw_payload_stored)
        self.assertGreaterEqual(len(response.markets), 3)
        self.assertTrue(
            all(market.provider == "polymarket" for market in response.markets)
        )

    def test_prediction_market_search_filters_by_query_and_status(self) -> None:
        response = search_prediction_markets(
            platform_account_id="platform-account-id",
            query="fed",
            status="open",
            limit=10,
        )

        self.assertEqual(
            [market.market_id for market in response.markets],
            ["mkt-fed-cut-september-2026"],
        )
        self.assertEqual(response.query, "fed")
        self.assertEqual(response.status, "open")

    def test_prediction_market_search_filters_by_market_metadata(self) -> None:
        response = search_prediction_markets(
            platform_account_id="platform-account-id",
            query="",
            status="open",
            limit=10,
            category="macro",
            tag="rates",
            min_volume_usd=2_000_000,
            min_liquidity_usd=100_000,
            close_after="2026-09-01T00:00:00Z",
            close_before="2026-10-01T00:00:00Z",
        )

        self.assertEqual(
            [market.market_id for market in response.markets],
            ["mkt-fed-cut-september-2026"],
        )

    def test_prediction_market_search_route_accepts_metadata_filters(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            (
                "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/"
                "prediction-markets/search"
            ),
            params={
                "status": "open",
                "category": "Technology",
                "tag": "policy",
                "minVolumeUsd": 500_000,
                "minLiquidityUsd": 50_000,
                "closeAfter": "2026-12-01T00:00:00Z",
                "closeBefore": "2027-01-01T00:00:00Z",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [market["market_id"] for market in response.json()["markets"]],
            ["mkt-new-ai-chip-export-rule-2026"],
        )

    def test_prediction_market_search_bounds_limit(self) -> None:
        response = search_prediction_markets(
            platform_account_id="platform-account-id",
            query="",
            status=None,
            limit=1,
        )

        self.assertEqual(len(response.markets), 1)
        self.assertEqual(response.markets[0].status, "open")

    def test_prediction_market_detail_returns_static_market(self) -> None:
        response = get_prediction_market_detail(
            platform_account_id="platform-account-id",
            market_id="mkt-fed-cut-september-2026",
        )

        self.assertIsNotNone(response)
        if response is None:
            return
        self.assertEqual(response.platform_account_id, "platform-account-id")
        self.assertEqual(response.provider, "polymarket")
        self.assertEqual(response.source, "static_sample")
        self.assertFalse(response.raw_payload_stored)
        self.assertEqual(response.market.market_id, "mkt-fed-cut-september-2026")
        self.assertEqual(response.market.resolution_status, "pending")
        self.assertIsNone(response.market.resolved_outcome_token_id)
        self.assertIsNone(response.market.resolved_outcome_label)
        self.assertGreaterEqual(len(response.market.outcomes), 2)
        self.assertEqual(
            [market.market_id for market in response.related_markets],
            ["mkt-fed-hold-september-2026"],
        )
        self.assertTrue(
            all(
                market.event_id == response.market.event_id
                for market in response.related_markets
            )
        )
        self.assertNotIn(
            response.market.market_id,
            [market.market_id for market in response.related_markets],
        )

    def test_prediction_market_detail_returns_none_for_unknown_market(self) -> None:
        response = get_prediction_market_detail(
            platform_account_id="platform-account-id",
            market_id="missing-market-id",
        )

        self.assertIsNone(response)

    def test_prediction_market_detail_includes_resolution_state(self) -> None:
        response = get_prediction_market_detail(
            platform_account_id="platform-account-id",
            market_id="mkt-may-2026-cpi-above-3",
        )

        self.assertIsNotNone(response)
        if response is None:
            return
        self.assertEqual(response.market.status, "resolved")
        self.assertEqual(response.market.resolution_status, "resolved")
        self.assertEqual(
            response.market.resolution_source,
            "Bureau of Labor Statistics CPI release",
        )
        self.assertEqual(
            response.market.resolved_outcome_token_id,
            "yes-may-2026-cpi-above-3",
        )
        self.assertEqual(response.market.resolved_outcome_label, "Yes")
        self.assertEqual(
            response.market.resolution_checked_at,
            "2026-06-10T14:00:00Z",
        )

    def test_prediction_market_metadata_sync_gate_is_blocked(self) -> None:
        response = create_prediction_market_metadata_sync_gate(
            platform_account_id="platform-account-id",
            market_id="mkt-fed-cut-september-2026",
        )

        self.assertIsNotNone(response)
        if response is None:
            return
        self.assertEqual(response.platform_account_id, "platform-account-id")
        self.assertEqual(response.provider, "polymarket")
        self.assertEqual(response.event_id, "evt-fed-september-2026")
        self.assertEqual(response.market_id, "mkt-fed-cut-september-2026")
        self.assertEqual(response.sync_status, "blocked")
        self.assertFalse(response.sync_accepted)
        self.assertFalse(response.worker_job_queued)
        self.assertFalse(response.provider_request_attempted)
        self.assertFalse(response.raw_payload_stored)
        self.assertEqual(response.source, "static_policy_gate")
        self.assertIn(
            "MARKET_METADATA_SYNC_WORKER_NOT_IMPLEMENTED",
            response.blocked_reason_codes,
        )

    def test_prediction_market_metadata_sync_gate_route_is_blocked(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/"
            "prediction-markets/markets/mkt-fed-cut-september-2026/sync",
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["event_id"], "evt-fed-september-2026")
        self.assertEqual(body["market_id"], "mkt-fed-cut-september-2026")
        self.assertEqual(body["sync_status"], "blocked")
        self.assertFalse(body["sync_accepted"])
        self.assertFalse(body["worker_job_queued"])
        self.assertFalse(body["provider_request_attempted"])
        self.assertFalse(body["raw_payload_stored"])

    def test_prediction_market_orderbook_returns_static_snapshot(self) -> None:
        response = get_prediction_market_orderbook(
            platform_account_id="platform-account-id",
            market_id="mkt-fed-cut-september-2026",
        )

        self.assertIsNotNone(response)
        if response is None:
            return
        self.assertEqual(response.platform_account_id, "platform-account-id")
        self.assertEqual(response.provider, "polymarket")
        self.assertEqual(response.source, "static_sample")
        self.assertFalse(response.raw_payload_stored)
        self.assertEqual(response.market_id, "mkt-fed-cut-september-2026")
        self.assertEqual(len(response.outcomes), 2)
        self.assertGreater(response.outcomes[0].depth_usd, 0)
        self.assertIsNotNone(response.outcomes[0].best_bid)
        self.assertIsNotNone(response.outcomes[0].best_ask)
        self.assertIsNotNone(response.outcomes[0].midpoint)
        self.assertGreaterEqual(len(response.outcomes[0].price_history), 3)

    def test_prediction_market_orderbook_returns_none_for_unknown_market(
        self,
    ) -> None:
        response = get_prediction_market_orderbook(
            platform_account_id="platform-account-id",
            market_id="missing-market-id",
        )

        self.assertIsNone(response)

    def test_prediction_market_orderbook_sync_gate_is_blocked(self) -> None:
        response = create_prediction_market_orderbook_sync_gate(
            platform_account_id="platform-account-id",
            market_id="mkt-fed-cut-september-2026",
        )

        self.assertIsNotNone(response)
        if response is None:
            return
        self.assertEqual(response.platform_account_id, "platform-account-id")
        self.assertEqual(response.provider, "polymarket")
        self.assertEqual(response.market_id, "mkt-fed-cut-september-2026")
        self.assertEqual(response.sync_status, "blocked")
        self.assertFalse(response.sync_accepted)
        self.assertFalse(response.worker_job_queued)
        self.assertFalse(response.provider_request_attempted)
        self.assertFalse(response.raw_payload_stored)
        self.assertEqual(response.source, "static_policy_gate")
        self.assertIn(
            "ORDERBOOK_SYNC_WORKER_NOT_IMPLEMENTED",
            response.blocked_reason_codes,
        )

    def test_prediction_market_orderbook_sync_gate_route_is_blocked(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/"
            "prediction-markets/markets/mkt-fed-cut-september-2026/orderbook/sync",
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["market_id"], "mkt-fed-cut-september-2026")
        self.assertEqual(body["sync_status"], "blocked")
        self.assertFalse(body["sync_accepted"])
        self.assertFalse(body["worker_job_queued"])
        self.assertFalse(body["provider_request_attempted"])
        self.assertFalse(body["raw_payload_stored"])

    def test_prediction_market_credential_readiness_is_metadata_only(self) -> None:
        response = get_prediction_market_credential_readiness(
            platform_account_id="platform-account-id",
        )

        self.assertEqual(response.platform_account_id, "platform-account-id")
        self.assertEqual(response.provider, "polymarket")
        self.assertEqual(response.environment, "live")
        self.assertEqual(response.credential_status, "not_configured")
        self.assertEqual(response.validation_status, "unavailable")
        self.assertIsNone(response.wallet_address)
        self.assertIsNone(response.funder_address)
        self.assertFalse(response.execution_enabled)
        self.assertEqual(response.source, "metadata_only")
        self.assertGreaterEqual(len(response.required_secrets), 3)
        self.assertTrue(
            all(
                secret.storage == "backend_vault_required"
                for secret in response.required_secrets
            )
        )
        self.assertIn(
            "Real Polymarket execution is disabled by default.",
            response.blocked_reasons,
        )

    def test_prediction_market_compliance_gate_blocks_real_execution(self) -> None:
        response = get_prediction_market_compliance_gate(
            platform_account_id="platform-account-id",
        )

        self.assertEqual(response.platform_account_id, "platform-account-id")
        self.assertEqual(response.provider, "polymarket")
        self.assertEqual(response.environment, "live")
        self.assertEqual(response.geoblock_status, "not_checked")
        self.assertEqual(response.compliance_status, "not_reviewed")
        self.assertEqual(response.account_execution_status, "disabled")
        self.assertFalse(response.execution_enabled)
        self.assertTrue(response.requires_refresh_before_order)
        self.assertEqual(response.source, "static_policy_gate")
        self.assertIsNone(response.checked_at)
        self.assertGreaterEqual(len(response.checks), 4)
        self.assertTrue(
            all(check.required_before_execution for check in response.checks)
        )
        self.assertIn(
            "Live Polymarket geoblock checks are not implemented.",
            response.blocked_reasons,
        )

    def test_prediction_market_redemption_gate_blocks_wallet_actions(self) -> None:
        response = get_prediction_market_redemption_gate(
            platform_account_id="platform-account-id",
        )

        self.assertEqual(response.platform_account_id, "platform-account-id")
        self.assertEqual(response.provider, "polymarket")
        self.assertEqual(response.environment, "live")
        self.assertEqual(response.redemption_status, "blocked")
        self.assertFalse(response.redeem_enabled)
        self.assertTrue(response.requires_refresh_before_redeem)
        self.assertFalse(response.provider_request_attempted)
        self.assertFalse(response.raw_payload_stored)
        self.assertEqual(response.source, "static_policy_gate")
        self.assertIsNone(response.checked_at)
        self.assertGreaterEqual(len(response.checks), 4)
        self.assertIn(
            "REDEMPTION_ADAPTER_NOT_IMPLEMENTED",
            response.blocked_reason_codes,
        )

    def test_prediction_market_redemption_gate_route_is_blocked(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/"
            "prediction-markets/redemption-gate",
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["redemption_status"], "blocked")
        self.assertFalse(body["redeem_enabled"])
        self.assertFalse(body["provider_request_attempted"])
        self.assertFalse(body["raw_payload_stored"])

    def test_prediction_market_resolution_sync_gate_is_blocked(self) -> None:
        account_id = "resolution-sync-account-a"
        reset_audit_event_store()
        response = create_prediction_market_resolution_sync_gate(
            platform_account_id=account_id,
        )

        self.assertEqual(response.platform_account_id, account_id)
        self.assertEqual(response.provider, "polymarket")
        self.assertEqual(response.environment, "live")
        self.assertEqual(response.sync_status, "blocked")
        self.assertFalse(response.sync_accepted)
        self.assertFalse(response.worker_job_queued)
        self.assertFalse(response.provider_request_attempted)
        self.assertFalse(response.raw_payload_stored)
        self.assertEqual(response.source, "static_policy_gate")
        self.assertIn(
            "RESOLUTION_SYNC_ADAPTER_NOT_IMPLEMENTED",
            response.blocked_reason_codes,
        )
        self.assertTrue(
            all(check.required_before_resolution_sync for check in response.checks)
        )
        audit_events = list_audit_events(account_id)
        self.assertEqual(len(audit_events), 1)
        self.assertEqual(
            audit_events[0].action,
            "prediction_market.resolution_sync_blocked",
        )
        self.assertEqual(
            audit_events[0].object_type,
            "prediction_market_resolution_sync",
        )
        self.assertEqual(audit_events[0].object_id, response.id)
        self.assertEqual(audit_events[0].outcome, "blocked")
        self.assertIn(
            "RESOLUTION_SYNC_WORKER_NOT_IMPLEMENTED",
            audit_events[0].reason_codes,
        )
        self.assertIsNone(audit_events[0].request_metadata)

    def test_prediction_market_resolution_sync_gate_route_is_blocked(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/"
            "prediction-markets/resolutions/sync",
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["sync_status"], "blocked")
        self.assertFalse(body["sync_accepted"])
        self.assertFalse(body["worker_job_queued"])
        self.assertFalse(body["provider_request_attempted"])
        self.assertFalse(body["raw_payload_stored"])

    def test_prediction_market_risk_policy_returns_static_defaults(self) -> None:
        response = get_prediction_market_risk_policy(
            platform_account_id="platform-account-id",
        )

        self.assertEqual(response.platform_account_id, "platform-account-id")
        self.assertEqual(response.provider, "polymarket")
        self.assertEqual(response.policy_status, "static_default")
        self.assertEqual(response.enforcement_mode, "metadata_only")
        self.assertEqual(response.source, "static_default_policy")
        self.assertEqual(response.max_order_notional_usd, 100.0)
        self.assertEqual(response.max_market_exposure_usd, 250.0)
        self.assertEqual(response.max_event_exposure_usd, 500.0)
        self.assertEqual(response.max_category_exposure_usd, 750.0)
        self.assertEqual(response.min_liquidity_usd, 25_000.0)
        self.assertIn("Macro", response.allowed_categories)
        self.assertIn("Elections", response.blocked_categories)
        self.assertTrue(response.requires_risk_check_before_preview)
        self.assertTrue(response.requires_risk_check_before_submit)
        self.assertTrue(response.risk_evaluation_enabled)
        self.assertGreaterEqual(len(response.warnings), 1)

    def test_prediction_market_risk_policy_route_returns_static_defaults(
        self,
    ) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/"
            "prediction-markets/risk-policy",
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["provider"], "polymarket")
        self.assertEqual(body["policy_status"], "static_default")
        self.assertEqual(body["enforcement_mode"], "metadata_only")
        self.assertEqual(body["source"], "static_default_policy")
        self.assertTrue(body["risk_evaluation_enabled"])

    def test_prediction_market_risk_evaluation_passes_clean_draft(self) -> None:
        account_id = "risk-evaluation-account-passed"
        reset_audit_event_store()
        response = evaluate_prediction_market_risk(
            platform_account_id=account_id,
            request=CreatePredictionMarketRiskEvaluationRequest(
                market_id="mkt-fed-cut-september-2026",
                outcome_token_id="yes-fed-cut-september-2026",
                side="buy",
                order_type="limit",
                size=100.0,
                limit_price=0.45,
            ),
        )

        self.assertIsNotNone(response)
        if response is None:
            return
        self.assertEqual(response.platform_account_id, account_id)
        self.assertEqual(response.provider, "polymarket")
        self.assertEqual(response.status, "passed")
        self.assertFalse(response.enforcement_enabled)
        self.assertEqual(response.source, "static_policy_evaluation")
        self.assertEqual(response.requested_notional_usd, 45.0)
        self.assertEqual(response.projected_market_exposure_usd, 108.0)
        self.assertEqual(response.projected_event_exposure_usd, 108.0)
        self.assertEqual(response.projected_category_exposure_usd, 108.0)
        self.assertTrue(all(check.status == "passed" for check in response.checks))
        audit_events = list_audit_events(account_id)
        self.assertEqual(len(audit_events), 1)
        self.assertEqual(audit_events[0].action, "prediction_market.risk_evaluated")
        self.assertEqual(
            audit_events[0].object_type,
            "prediction_market_risk_evaluation",
        )
        self.assertEqual(audit_events[0].object_id, response.id)
        self.assertEqual(audit_events[0].outcome, "succeeded")
        self.assertEqual(audit_events[0].reason_codes, [])
        self.assertIsNone(audit_events[0].request_metadata)

    def test_prediction_market_risk_evaluation_blocks_oversized_draft(self) -> None:
        account_id = "risk-evaluation-account-blocked"
        reset_audit_event_store()
        response = evaluate_prediction_market_risk(
            platform_account_id=account_id,
            request=CreatePredictionMarketRiskEvaluationRequest(
                market_id="mkt-fed-cut-september-2026",
                outcome_token_id="yes-fed-cut-september-2026",
                side="buy",
                order_type="limit",
                size=300.0,
                limit_price=0.45,
            ),
        )

        self.assertIsNotNone(response)
        if response is None:
            return
        self.assertEqual(response.status, "blocked")
        self.assertEqual(response.projected_market_exposure_usd, 198.0)
        self.assertEqual(response.projected_event_exposure_usd, 198.0)
        self.assertEqual(response.projected_category_exposure_usd, 198.0)
        max_market_check = next(
            check for check in response.checks if check.id == "max_market_exposure"
        )
        self.assertEqual(max_market_check.observed_value_usd, 198.0)
        blocked_codes = {
            code
            for check in response.checks
            for code in check.reason_codes
        }
        self.assertIn("MAX_ORDER_NOTIONAL_EXCEEDED", blocked_codes)
        audit_events = list_audit_events(account_id)
        self.assertEqual(len(audit_events), 1)
        self.assertEqual(audit_events[0].action, "prediction_market.risk_evaluated")
        self.assertEqual(
            audit_events[0].object_type,
            "prediction_market_risk_evaluation",
        )
        self.assertEqual(audit_events[0].object_id, response.id)
        self.assertEqual(audit_events[0].outcome, "blocked")
        self.assertIn("MAX_ORDER_NOTIONAL_EXCEEDED", audit_events[0].reason_codes)
        self.assertIsNone(audit_events[0].request_metadata)

    def test_prediction_market_risk_check_route_returns_evaluation(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/"
            "prediction-markets/risk-checks",
            json={
                "market_id": "mkt-fed-cut-september-2026",
                "outcome_token_id": "yes-fed-cut-september-2026",
                "side": "buy",
                "order_type": "limit",
                "size": 300,
                "limit_price": 0.45,
            },
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "blocked")
        self.assertFalse(body["enforcement_enabled"])
        self.assertEqual(body["source"], "static_policy_evaluation")
        self.assertEqual(body["requested_notional_usd"], 135.0)

    def test_prediction_market_risk_check_route_returns_404_for_unknown_market(
        self,
    ) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/"
            "prediction-markets/risk-checks",
            json={
                "market_id": "missing-market-id",
                "outcome_token_id": "yes-fed-cut-september-2026",
                "side": "buy",
                "order_type": "limit",
                "size": 100,
                "limit_price": 0.45,
            },
        )

        self.assertEqual(response.status_code, 404)

    def test_prediction_market_strategy_ideas_are_decision_support_only(
        self,
    ) -> None:
        account_id = "strategy-ideas-account-a"
        reset_audit_event_store()
        response = list_prediction_market_strategy_ideas(
            platform_account_id=account_id,
        )

        self.assertEqual(response.platform_account_id, account_id)
        self.assertEqual(response.provider, "polymarket")
        self.assertEqual(response.source, "static_strategy_sample")
        self.assertGreaterEqual(len(response.strategies), 2)
        strategy = response.strategies[0]
        self.assertEqual(strategy.platform_account_id, account_id)
        self.assertEqual(strategy.venue, "polymarket")
        self.assertEqual(strategy.status, "draft")
        self.assertTrue(strategy.simulated_preview_enabled)
        self.assertFalse(strategy.real_execution_enabled)
        self.assertTrue(strategy.backtest_available)
        self.assertEqual(strategy.backtest_window_days, 30)
        self.assertGreater(strategy.backtest_sample_count, 0)
        self.assertGreaterEqual(strategy.backtest_win_rate, 0.0)
        self.assertLessEqual(strategy.backtest_win_rate, 1.0)
        self.assertGreater(strategy.backtest_average_return_usd, 0.0)
        self.assertLessEqual(strategy.backtest_max_drawdown_usd, 0.0)
        self.assertIn("REAL_EXECUTION_DISABLED", strategy.reason_codes)
        self.assertIn(
            "Backtest summary is static sample metadata, not persisted results.",
            strategy.warnings,
        )
        self.assertGreaterEqual(len(strategy.candidates), 1)
        eligible_candidates = [
            candidate
            for candidate in strategy.candidates
            if candidate.signal_status == "eligible"
        ]
        self.assertGreaterEqual(len(eligible_candidates), 1)
        self.assertTrue(
            all(
                candidate.simulated_preview_eligible
                and not candidate.real_execution_enabled
                for candidate in eligible_candidates
            )
        )
        draft = eligible_candidates[0].simulated_preview_draft
        self.assertIsNotNone(draft)
        if draft is None:
            return
        self.assertEqual(draft.market_id, eligible_candidates[0].market_id)
        self.assertEqual(
            draft.outcome_token_id,
            eligible_candidates[0].outcome_token_id,
        )
        self.assertEqual(draft.side, "buy")
        self.assertEqual(draft.order_type, "limit")
        self.assertEqual(draft.size, 100.0)
        self.assertEqual(
            draft.limit_price,
            eligible_candidates[0].suggested_limit_price,
        )
        self.assertTrue(draft.simulation_only)
        self.assertFalse(draft.real_execution_enabled)

        simulation = create_prediction_market_simulated_order_preview(
            platform_account_id=account_id,
            request=CreatePredictionMarketSimulatedOrderPreviewRequest(
                market_id=draft.market_id,
                outcome_token_id=draft.outcome_token_id,
                side=draft.side,
                order_type=draft.order_type,
                size=draft.size,
                limit_price=draft.limit_price,
            ),
        )
        self.assertIsNotNone(simulation)
        if simulation is None:
            return
        preview = simulation.previews[0]
        self.assertEqual(preview.market_id, draft.market_id)
        self.assertEqual(preview.outcome_token_id, draft.outcome_token_id)
        self.assertTrue(preview.simulation_only)

    def test_prediction_market_strategy_ideas_route_returns_static_artifacts(
        self,
    ) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/"
            "prediction-markets/strategy-ideas",
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["provider"], "polymarket")
        self.assertEqual(body["source"], "static_strategy_sample")
        self.assertEqual(body["strategies"][0]["venue"], "polymarket")
        self.assertFalse(body["strategies"][0]["real_execution_enabled"])
        draft = body["strategies"][0]["candidates"][0]["simulated_preview_draft"]
        self.assertIsNotNone(draft)
        self.assertTrue(draft["simulation_only"])
        self.assertFalse(draft["real_execution_enabled"])

    def test_prediction_market_operations_readiness_reports_missing_env_names(
        self,
    ) -> None:
        with patch.dict(
            "os.environ",
            {
                "POLYMARKET_GAMMA_API_URL": "",
                "POLYMARKET_CLOB_API_URL": "",
                "POLYMARKET_GEOBLOCK_API_URL": "",
                "POLYMARKET_SYNC_ENABLED": "",
            },
        ):
            response = get_prediction_market_operations_readiness(
                platform_account_id="platform-account-id",
            )

        self.assertEqual(response.platform_account_id, "platform-account-id")
        self.assertEqual(response.provider, "polymarket")
        self.assertEqual(response.status, "blocked")
        self.assertEqual(response.source, "runtime_env_metadata")
        self.assertFalse(response.provider_request_attempted)
        self.assertFalse(response.raw_payload_stored)
        checks = {check.id: check for check in response.checks}
        self.assertEqual(
            checks["public_market_data_url"].missing_env,
            ["POLYMARKET_GAMMA_API_URL"],
        )
        self.assertEqual(checks["clob_api_url"].status, "blocked")
        self.assertIn(
            "POLYMARKET_CLOB_API_URL_MISSING",
            checks["clob_api_url"].reason_codes,
        )
        self.assertEqual(checks["metadata_retention"].status, "ok")
        self.assertEqual(checks["provider_request_metadata"].status, "ok")
        self.assertEqual(checks["bounded_worker_retries"].status, "ok")
        self.assertEqual(checks["audit_reconstruction"].status, "ok")
        self.assertEqual(
            checks["provider_request_metadata"].missing_env,
            [],
        )

    def test_prediction_market_operations_readiness_can_be_ready_when_configured(
        self,
    ) -> None:
        with patch.dict(
            "os.environ",
            {
                "POLYMARKET_GAMMA_API_URL": "https://gamma.example.test",
                "POLYMARKET_CLOB_API_URL": "https://clob.example.test",
                "POLYMARKET_GEOBLOCK_API_URL": "https://geo.example.test",
                "POLYMARKET_SYNC_ENABLED": "true",
            },
        ):
            response = get_prediction_market_operations_readiness(
                platform_account_id="platform-account-id",
            )

        self.assertEqual(response.status, "ready")
        self.assertTrue(all(check.status == "ok" for check in response.checks))
        self.assertTrue(all(check.missing_env == [] for check in response.checks))
        self.assertIn(
            "audit_reconstruction",
            {check.id for check in response.checks},
        )

    def test_prediction_market_operations_readiness_route_returns_metadata(
        self,
    ) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/"
            "prediction-markets/operations-readiness",
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["provider"], "polymarket")
        self.assertEqual(body["source"], "runtime_env_metadata")
        self.assertFalse(body["provider_request_attempted"])
        self.assertFalse(body["raw_payload_stored"])
        self.assertGreaterEqual(len(body["checks"]), 4)

    def test_prediction_market_real_order_preview_gate_is_blocked(self) -> None:
        account_id = "real-preview-account-a"
        reset_audit_event_store()
        response = create_prediction_market_real_order_preview_gate(
            platform_account_id=account_id,
            request=CreatePredictionMarketRealOrderPreviewRequest(
                market_id="mkt-fed-cut-september-2026",
                outcome_token_id="yes-fed-cut-september-2026",
                side="buy",
                order_type="limit",
                size=100.0,
                limit_price=0.45,
            ),
        )

        self.assertIsNotNone(response)
        if response is None:
            return
        self.assertEqual(response.platform_account_id, account_id)
        self.assertEqual(response.provider, "polymarket")
        self.assertEqual(response.market_id, "mkt-fed-cut-september-2026")
        self.assertEqual(response.outcome_token_id, "yes-fed-cut-september-2026")
        self.assertEqual(response.status, "blocked")
        self.assertFalse(response.submit_enabled)
        self.assertFalse(response.provider_request_attempted)
        self.assertIsNone(response.provider_order_id)
        self.assertFalse(response.raw_payload_stored)
        self.assertIsNone(response.preview_expires_at)
        self.assertEqual(response.source, "static_policy_gate")
        self.assertEqual(response.requested_cost_usd, 45.0)
        self.assertIn(
            "REAL_PREVIEW_NOT_IMPLEMENTED",
            response.blocked_reason_codes,
        )
        audit_events = list_audit_events(account_id)
        self.assertEqual(len(audit_events), 1)
        self.assertEqual(
            audit_events[0].action,
            "prediction_market.real_preview_blocked",
        )
        self.assertEqual(
            audit_events[0].object_type,
            "prediction_market_order_preview",
        )
        self.assertEqual(audit_events[0].object_id, response.id)
        self.assertEqual(audit_events[0].outcome, "blocked")
        self.assertIn("GEOBLOCK_NOT_CHECKED", audit_events[0].reason_codes)
        self.assertIsNone(audit_events[0].request_metadata)

    def test_prediction_market_real_order_preview_gate_returns_none_for_unknown_market(
        self,
    ) -> None:
        response = create_prediction_market_real_order_preview_gate(
            platform_account_id="platform-account-id",
            request=CreatePredictionMarketRealOrderPreviewRequest(
                market_id="missing-market-id",
                outcome_token_id="yes-fed-cut-september-2026",
                side="buy",
                order_type="limit",
                size=100.0,
                limit_price=0.45,
            ),
        )

        self.assertIsNone(response)

    def test_prediction_market_real_order_preview_gate_route_is_blocked(
        self,
    ) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/"
            "prediction-markets/real-order-previews",
            json={
                "market_id": "mkt-fed-cut-september-2026",
                "outcome_token_id": "yes-fed-cut-september-2026",
                "side": "buy",
                "order_type": "limit",
                "size": 100,
                "limit_price": 0.45,
            },
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "blocked")
        self.assertFalse(body["submit_enabled"])
        self.assertFalse(body["provider_request_attempted"])
        self.assertFalse(body["raw_payload_stored"])

    def test_prediction_market_real_order_submit_gate_is_blocked(self) -> None:
        account_id = "real-submit-account-a"
        reset_audit_event_store()
        response = create_prediction_market_real_order_submit_gate(
            platform_account_id=account_id,
            request=CreatePredictionMarketRealOrderSubmitRequest(
                preview_id="real-preview-blocked-platform-mkt-fed",
                idempotency_key="idem-real-submit-1",
            ),
        )

        self.assertEqual(response.platform_account_id, account_id)
        self.assertEqual(response.provider, "polymarket")
        self.assertEqual(response.preview_id, "real-preview-blocked-platform-mkt-fed")
        self.assertEqual(response.idempotency_key, "idem-real-submit-1")
        self.assertEqual(response.status, "blocked")
        self.assertFalse(response.submit_accepted)
        self.assertFalse(response.provider_request_attempted)
        self.assertIsNone(response.provider_order_id)
        self.assertFalse(response.raw_payload_stored)
        self.assertEqual(response.source, "static_policy_gate")
        self.assertIn(
            "REAL_SUBMIT_NOT_IMPLEMENTED",
            response.blocked_reason_codes,
        )
        audit_events = list_audit_events(account_id)
        self.assertEqual(len(audit_events), 1)
        self.assertEqual(
            audit_events[0].action,
            "prediction_market.real_submit_blocked",
        )
        self.assertEqual(
            audit_events[0].object_type,
            "prediction_market_order_submit",
        )
        self.assertEqual(audit_events[0].object_id, response.id)
        self.assertEqual(audit_events[0].outcome, "blocked")
        self.assertIn("PREVIEW_NOT_APPROVED", audit_events[0].reason_codes)
        self.assertIsNone(audit_events[0].request_metadata)

    def test_prediction_market_real_order_submit_gate_route_is_blocked(
        self,
    ) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/"
            "prediction-markets/real-orders",
            json={
                "preview_id": "real-preview-blocked-platform-mkt-fed",
                "idempotency_key": "idem-real-submit-1",
            },
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "blocked")
        self.assertFalse(body["submit_accepted"])
        self.assertFalse(body["provider_request_attempted"])
        self.assertFalse(body["raw_payload_stored"])

    def test_prediction_market_real_order_cancel_gate_is_blocked(self) -> None:
        account_id = "real-cancel-account-a"
        reset_audit_event_store()
        response = create_prediction_market_real_order_cancel_gate(
            platform_account_id=account_id,
            order_id="real-order-placeholder",
        )

        self.assertEqual(response.platform_account_id, account_id)
        self.assertEqual(response.provider, "polymarket")
        self.assertEqual(response.order_id, "real-order-placeholder")
        self.assertEqual(response.status, "blocked")
        self.assertFalse(response.cancel_accepted)
        self.assertFalse(response.provider_request_attempted)
        self.assertIsNone(response.provider_order_id)
        self.assertFalse(response.raw_payload_stored)
        self.assertEqual(response.source, "static_policy_gate")
        self.assertIn(
            "ORDER_CANCEL_NOT_IMPLEMENTED",
            response.blocked_reason_codes,
        )
        audit_events = list_audit_events(account_id)
        self.assertEqual(len(audit_events), 1)
        self.assertEqual(
            audit_events[0].action,
            "prediction_market.real_cancel_blocked",
        )
        self.assertEqual(
            audit_events[0].object_type,
            "prediction_market_order_cancel",
        )
        self.assertEqual(audit_events[0].object_id, response.id)
        self.assertEqual(audit_events[0].outcome, "blocked")
        self.assertIn("ORDER_CANCEL_NOT_IMPLEMENTED", audit_events[0].reason_codes)
        self.assertIsNone(audit_events[0].request_metadata)

    def test_prediction_market_real_order_cancel_gate_route_is_blocked(
        self,
    ) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/"
            "prediction-markets/real-orders/real-order-placeholder/cancel",
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["order_id"], "real-order-placeholder")
        self.assertEqual(body["status"], "blocked")
        self.assertFalse(body["cancel_accepted"])
        self.assertFalse(body["provider_request_attempted"])
        self.assertFalse(body["raw_payload_stored"])

    def test_prediction_market_real_order_reconciliation_gate_is_blocked(
        self,
    ) -> None:
        account_id = "real-reconciliation-account-a"
        reset_audit_event_store()
        response = create_prediction_market_real_order_reconciliation_gate(
            platform_account_id=account_id,
        )

        self.assertEqual(response.platform_account_id, account_id)
        self.assertEqual(response.provider, "polymarket")
        self.assertEqual(response.reconciliation_status, "blocked")
        self.assertFalse(response.reconciliation_accepted)
        self.assertFalse(response.worker_job_queued)
        self.assertFalse(response.provider_request_attempted)
        self.assertFalse(response.raw_payload_stored)
        self.assertEqual(response.source, "static_policy_gate")
        self.assertIn(
            "ORDER_RECONCILIATION_WORKER_NOT_IMPLEMENTED",
            response.blocked_reason_codes,
        )
        audit_events = list_audit_events(account_id)
        self.assertEqual(len(audit_events), 1)
        self.assertEqual(
            audit_events[0].action,
            "prediction_market.real_reconciliation_blocked",
        )
        self.assertEqual(
            audit_events[0].object_type,
            "prediction_market_order_reconciliation",
        )
        self.assertEqual(audit_events[0].object_id, response.id)
        self.assertEqual(audit_events[0].outcome, "blocked")
        self.assertIn(
            "ORDER_RECONCILIATION_WORKER_NOT_IMPLEMENTED",
            audit_events[0].reason_codes,
        )
        self.assertIsNone(audit_events[0].request_metadata)

    def test_prediction_market_real_order_reconciliation_gate_route_is_blocked(
        self,
    ) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/"
            "prediction-markets/real-orders/reconcile",
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["reconciliation_status"], "blocked")
        self.assertFalse(body["reconciliation_accepted"])
        self.assertFalse(body["worker_job_queued"])
        self.assertFalse(body["provider_request_attempted"])
        self.assertFalse(body["raw_payload_stored"])

    def test_prediction_market_real_orders_are_empty_until_live_submit_exists(
        self,
    ) -> None:
        response = list_prediction_market_real_orders(
            platform_account_id="platform-account-id",
            market_id="mkt-fed-cut-september-2026",
            status="open",
        )

        self.assertEqual(response.platform_account_id, "platform-account-id")
        self.assertEqual(response.provider, "polymarket")
        self.assertEqual(response.source, "static_policy_gate")
        self.assertFalse(response.raw_payload_stored)
        self.assertEqual(response.filters.market_id, "mkt-fed-cut-september-2026")
        self.assertEqual(response.filters.status, "open")
        self.assertEqual(response.orders, [])

    def test_prediction_market_real_orders_route_returns_empty_list(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/"
            "prediction-markets/real-orders?market_id=mkt-fed-cut-september-2026"
            "&status=open",
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["provider"], "polymarket")
        self.assertEqual(body["source"], "static_policy_gate")
        self.assertEqual(body["filters"]["market_id"], "mkt-fed-cut-september-2026")
        self.assertEqual(body["filters"]["status"], "open")
        self.assertEqual(body["orders"], [])

    def test_prediction_market_positions_are_separate_static_records(
        self,
    ) -> None:
        response = list_prediction_market_positions(
            platform_account_id="platform-account-id",
            status="open",
        )

        self.assertEqual(response.platform_account_id, "platform-account-id")
        self.assertEqual(response.provider, "polymarket")
        self.assertEqual(response.source, "static_policy_gate")
        self.assertEqual(response.sync_status, "not_configured")
        self.assertFalse(response.raw_payload_stored)
        self.assertEqual(response.filters.status, "open")
        self.assertGreaterEqual(len(response.warnings), 1)
        self.assertEqual(len(response.positions), 1)
        position = response.positions[0]
        self.assertEqual(position.platform_account_id, "platform-account-id")
        self.assertEqual(position.provider, "polymarket")
        self.assertEqual(position.event_id, "evt-fed-september-2026")
        self.assertEqual(position.market_id, "mkt-fed-cut-september-2026")
        self.assertEqual(position.condition_id, "cond-fed-cut-september-2026")
        self.assertEqual(
            position.outcome_token_id,
            "yes-fed-cut-september-2026",
        )
        self.assertEqual(position.quantity, 150.0)
        self.assertEqual(position.average_entry_price, 0.37)
        self.assertEqual(position.current_price, 0.42)
        self.assertEqual(position.current_estimated_value_usd, 63.0)
        self.assertEqual(position.cost_basis_usd, 55.5)
        self.assertEqual(position.unrealized_pnl_usd, 7.5)
        self.assertEqual(position.status, "open")
        self.assertEqual(position.resolution_status, "pending")
        self.assertFalse(position.raw_payload_stored)
        self.assertGreaterEqual(len(position.warnings), 1)

    def test_prediction_market_positions_filter_returns_redeemable_records(
        self,
    ) -> None:
        response = list_prediction_market_positions(
            platform_account_id="platform-account-id",
            status="redeemable",
        )

        self.assertEqual(response.filters.status, "redeemable")
        self.assertEqual(len(response.positions), 1)
        position = response.positions[0]
        self.assertEqual(position.market_id, "mkt-may-2026-cpi-above-3")
        self.assertEqual(position.outcome_token_id, "yes-may-2026-cpi-above-3")
        self.assertEqual(position.status, "redeemable")
        self.assertEqual(position.resolution_status, "redeemable")
        self.assertEqual(position.quantity, 80.0)
        self.assertEqual(position.average_entry_price, 0.44)
        self.assertEqual(position.current_price, 1.0)
        self.assertEqual(position.current_estimated_value_usd, 80.0)
        self.assertEqual(position.cost_basis_usd, 35.2)
        self.assertEqual(position.realized_pnl_usd, 44.8)
        self.assertEqual(position.redeemable_usd, 80.0)
        self.assertFalse(position.raw_payload_stored)

    def test_prediction_market_positions_filter_excludes_other_statuses(
        self,
    ) -> None:
        response = list_prediction_market_positions(
            platform_account_id="platform-account-id",
            status="closed",
        )

        self.assertEqual(response.filters.status, "closed")
        self.assertEqual(response.positions, [])

    def test_prediction_market_positions_route_returns_static_records(
        self,
    ) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/"
            "prediction-markets/positions?status=open",
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["provider"], "polymarket")
        self.assertEqual(body["source"], "static_policy_gate")
        self.assertEqual(body["sync_status"], "not_configured")
        self.assertEqual(body["filters"]["status"], "open")
        self.assertEqual(len(body["positions"]), 1)
        position = body["positions"][0]
        self.assertEqual(position["market_id"], "mkt-fed-cut-september-2026")
        self.assertEqual(position["outcome_token_id"], "yes-fed-cut-september-2026")
        self.assertEqual(position["status"], "open")
        self.assertEqual(position["resolution_status"], "pending")
        self.assertFalse(position["raw_payload_stored"])

    def test_prediction_market_position_sync_gate_is_blocked(self) -> None:
        account_id = "position-sync-account-a"
        reset_audit_event_store()
        response = create_prediction_market_position_sync_gate(
            platform_account_id=account_id,
        )

        self.assertEqual(response.platform_account_id, account_id)
        self.assertEqual(response.provider, "polymarket")
        self.assertEqual(response.sync_status, "blocked")
        self.assertFalse(response.sync_accepted)
        self.assertFalse(response.worker_job_queued)
        self.assertFalse(response.provider_request_attempted)
        self.assertFalse(response.raw_payload_stored)
        self.assertEqual(response.source, "static_policy_gate")
        self.assertIn(
            "POSITION_SYNC_ADAPTER_NOT_IMPLEMENTED",
            response.blocked_reason_codes,
        )
        self.assertTrue(
            all(check.required_before_sync for check in response.checks)
        )
        audit_events = list_audit_events(account_id)
        self.assertEqual(len(audit_events), 1)
        self.assertEqual(
            audit_events[0].action,
            "prediction_market.position_sync_blocked",
        )
        self.assertEqual(
            audit_events[0].object_type,
            "prediction_market_position_sync",
        )
        self.assertEqual(audit_events[0].object_id, response.id)
        self.assertEqual(audit_events[0].outcome, "blocked")
        self.assertIn(
            "POSITION_SYNC_WORKER_NOT_IMPLEMENTED",
            audit_events[0].reason_codes,
        )
        self.assertIsNone(audit_events[0].request_metadata)

    def test_prediction_market_position_sync_gate_route_is_blocked(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/"
            "prediction-markets/positions/sync",
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["sync_status"], "blocked")
        self.assertFalse(body["sync_accepted"])
        self.assertFalse(body["worker_job_queued"])
        self.assertFalse(body["provider_request_attempted"])
        self.assertFalse(body["raw_payload_stored"])

    def test_prediction_market_simulated_order_preview_is_saved(self) -> None:
        account_id = "simulated-preview-account-a"
        reset_audit_event_store()
        response = create_prediction_market_simulated_order_preview(
            platform_account_id=account_id,
            request=CreatePredictionMarketSimulatedOrderPreviewRequest(
                market_id="mkt-fed-cut-september-2026",
                outcome_token_id="yes-fed-cut-september-2026",
                side="buy",
                order_type="limit",
                size=100.0,
                limit_price=0.45,
            ),
        )

        self.assertIsNotNone(response)
        if response is None:
            return
        self.assertEqual(response.platform_account_id, account_id)
        self.assertEqual(response.source, "memory")
        self.assertEqual(len(response.previews), 1)
        preview = response.previews[0]
        self.assertTrue(preview.simulation_only)
        self.assertEqual(preview.market_id, "mkt-fed-cut-september-2026")
        self.assertEqual(preview.outcome_token_id, "yes-fed-cut-september-2026")
        self.assertEqual(preview.estimated_filled_size, 100.0)
        self.assertGreater(preview.estimated_cost_usd, 0)
        self.assertEqual(preview.max_loss_usd, 45.0)
        self.assertEqual(preview.max_payout_usd, 100.0)

        listed = list_prediction_market_simulated_order_previews(account_id)
        self.assertEqual([preview.id for preview in listed.previews], [preview.id])
        audit_events = list_audit_events(account_id)
        self.assertEqual(len(audit_events), 1)
        self.assertEqual(
            audit_events[0].action,
            "prediction_market.simulated_preview_created",
        )
        self.assertEqual(
            audit_events[0].object_type,
            "prediction_market_simulated_order_preview",
        )
        self.assertEqual(audit_events[0].object_id, preview.id)
        self.assertIn("SIMULATION_ONLY", audit_events[0].reason_codes)
        self.assertIsNone(audit_events[0].request_metadata)

    def test_prediction_market_simulated_order_preview_marks_unfilled_limit(
        self,
    ) -> None:
        response = create_prediction_market_simulated_order_preview(
            platform_account_id="simulated-preview-account-b",
            request=CreatePredictionMarketSimulatedOrderPreviewRequest(
                market_id="mkt-fed-cut-september-2026",
                outcome_token_id="yes-fed-cut-september-2026",
                side="buy",
                order_type="limit",
                size=100.0,
                limit_price=0.1,
            ),
        )

        self.assertIsNotNone(response)
        if response is None:
            return
        preview = response.previews[0]
        self.assertEqual(preview.estimated_filled_size, 0.0)
        self.assertIn(
            "Limit price is not marketable against sample asks.",
            preview.warnings,
        )

    def test_prediction_market_simulated_order_preview_returns_none_for_unknown_outcome(
        self,
    ) -> None:
        response = create_prediction_market_simulated_order_preview(
            platform_account_id="simulated-preview-account-c",
            request=CreatePredictionMarketSimulatedOrderPreviewRequest(
                market_id="mkt-fed-cut-september-2026",
                outcome_token_id="missing-outcome",
                side="buy",
                order_type="limit",
                size=100.0,
                limit_price=0.45,
            ),
        )

        self.assertIsNone(response)

    def test_prediction_market_watchlist_adds_and_removes_known_market(self) -> None:
        account_id = "watchlist-account-a"
        reset_audit_event_store()

        created = add_prediction_market_watchlist_item(
            platform_account_id=account_id,
            request=CreatePredictionMarketWatchlistItemRequest(
                market_id="mkt-fed-cut-september-2026",
                note="rate view",
            ),
        )

        self.assertIsNotNone(created)
        if created is None:
            return
        self.assertEqual(created.platform_account_id, account_id)
        self.assertEqual(created.source, "memory")
        self.assertEqual(len(created.items), 1)
        self.assertEqual(created.items[0].market_id, "mkt-fed-cut-september-2026")
        self.assertEqual(created.items[0].note, "rate view")
        created_item_id = created.items[0].id

        listed = list_prediction_market_watchlist(account_id)
        self.assertEqual(
            [item.market_id for item in listed.items],
            ["mkt-fed-cut-september-2026"],
        )

        removed = remove_prediction_market_watchlist_item(
            platform_account_id=account_id,
            market_id="mkt-fed-cut-september-2026",
        )

        self.assertEqual(removed.items, [])
        audit_events = list_audit_events(account_id)
        audit_events_by_action = {event.action: event for event in audit_events}
        self.assertEqual(
            set(audit_events_by_action),
            {
                "prediction_market.watchlist_item_added",
                "prediction_market.watchlist_item_removed",
            },
        )
        self.assertTrue(
            all(
                event.object_type == "prediction_market_watchlist_item"
                for event in audit_events
            )
        )
        self.assertTrue(
            all(event.object_id == created_item_id for event in audit_events)
        )
        self.assertTrue(
            all(event.request_metadata is None for event in audit_events)
        )

    def test_prediction_market_watchlist_returns_none_for_unknown_market(self) -> None:
        created = add_prediction_market_watchlist_item(
            platform_account_id="watchlist-account-unknown-market",
            request=CreatePredictionMarketWatchlistItemRequest(
                market_id="missing-market-id",
            ),
        )

        self.assertIsNone(created)

    def test_prediction_market_watchlist_is_account_scoped(self) -> None:
        add_prediction_market_watchlist_item(
            platform_account_id="watchlist-account-b",
            request=CreatePredictionMarketWatchlistItemRequest(
                market_id="mkt-eth-etf-10b-inflows-2026",
            ),
        )

        other_account_watchlist = list_prediction_market_watchlist(
            "watchlist-account-c",
        )

        self.assertEqual(other_account_watchlist.items, [])

    def test_prediction_market_watchlist_research_metadata_updates(self) -> None:
        account_id = "watchlist-account-research"
        market_id = "mkt-new-ai-chip-export-rule-2026"
        reset_audit_event_store()
        add_prediction_market_watchlist_item(
            platform_account_id=account_id,
            request=CreatePredictionMarketWatchlistItemRequest(
                market_id=market_id,
            ),
        )
        reset_audit_event_store()

        updated = update_prediction_market_watchlist_item(
            platform_account_id=account_id,
            market_id=market_id,
            request=UpdatePredictionMarketWatchlistItemRequest(
                note="Track policy risk",
                tags=[" AI ", "policy", "ai"],
                thesis="Export policy is a meaningful catalyst.",
                probability_estimate=0.41,
                confidence="medium",
            ),
        )

        self.assertIsNotNone(updated)
        if updated is None:
            return
        item = updated.items[0]
        self.assertEqual(item.note, "Track policy risk")
        self.assertEqual(item.tags, ["ai", "policy"])
        self.assertEqual(item.thesis, "Export policy is a meaningful catalyst.")
        self.assertEqual(item.probability_estimate, 0.41)
        self.assertEqual(item.confidence, "medium")
        audit_events = list_audit_events(account_id)
        self.assertEqual(len(audit_events), 1)
        self.assertEqual(
            audit_events[0].action,
            "prediction_market.watchlist_research_updated",
        )
        self.assertEqual(
            audit_events[0].object_type,
            "prediction_market_watchlist_item",
        )
        self.assertEqual(audit_events[0].object_id, item.id)
        self.assertIn(
            "PREDICTION_MARKET_WATCHLIST_RESEARCH_UPDATED",
            audit_events[0].reason_codes,
        )
        self.assertIsNone(audit_events[0].request_metadata)

    def test_prediction_market_watchlist_research_update_requires_item(self) -> None:
        updated = update_prediction_market_watchlist_item(
            platform_account_id="watchlist-account-missing-item",
            market_id="mkt-new-ai-chip-export-rule-2026",
            request=UpdatePredictionMarketWatchlistItemRequest(
                thesis="Should not create a watchlist item.",
            ),
        )

        self.assertIsNone(updated)
