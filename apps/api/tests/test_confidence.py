import os
import unittest
from unittest.mock import patch

from app.alpaca import StaticAlpacaHistoricalBarsGateway
from app.backtests import (
    default_backtest_store,
    reset_backtest_store,
    run_single_stock_backtest,
)
from app.confidence import assess_backtest_evidence
from app.main import app
from app.schemas import CreateBacktestRequest
from app.strategy_lifecycle import (
    default_strategy_policy_repository,
    get_strategy_policy,
)
from fastapi.testclient import TestClient


class ConfidenceTests(unittest.TestCase):
    def test_strategy_list_has_no_unearned_confidence_score(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/strategies"
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertIsNone(body[0]["latest_confidence"])

    def test_confidence_history_excludes_demo_assessments(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/strategies/strat-aapl-cash/confidence-history"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])

    def test_persisted_backtest_history_without_demo_mode(self) -> None:
        account_id = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        strategy_id = "strat-aapl-cash"
        reset_backtest_store()
        self.addCleanup(reset_backtest_store)
        policy = get_strategy_policy(account_id, strategy_id)
        default_strategy_policy_repository().upsert(policy)

        class ProviderFixture(StaticAlpacaHistoricalBarsGateway):
            def fetch_bars(self, **kwargs):
                bars, metadata = super().fetch_bars(**kwargs)
                return bars, metadata.model_copy(
                    update={"source": "provider", "feed": "iex"}
                )

        request = CreateBacktestRequest(
            strategy_version_id=policy.execution_version_id,
            symbol="AAPL",
            start_date="2021-01-01",
            end_date="2025-12-31",
            initial_capital=100000,
        )
        fixture = run_single_stock_backtest(account_id, request)
        self.assertIsNone(assess_backtest_evidence(fixture))
        result = run_single_stock_backtest(
            account_id, request, gateway=ProviderFixture(), strategy_id=strategy_id
        )
        store = default_backtest_store()
        store.save(result)
        store.save(result)
        self.assertEqual(len(store.list_assessments(account_id, strategy_id)), 1)
        self.assertEqual(store.list_assessments("other-account", strategy_id), [])

        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})
        with (
            patch.dict(os.environ, {"STAKES_DEMO_MODE": "false"}),
            patch("app.rbac.resolve_account_context", return_value=object()),
        ):
            response = client.get(
                f"/accounts/{account_id}/strategies/{strategy_id}/confidence-history"
            )
            missing = client.get(
                f"/accounts/{account_id}/strategies/not-found/confidence-history"
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(missing.status_code, 404)
        assessment = response.json()[0]
        self.assertEqual(assessment["strategy_version_id"], policy.execution_version_id)
        self.assertEqual(assessment["source"], "BACKTEST")
        self.assertIsNone(assessment["score"])
        self.assertEqual(assessment["sample_size"], result.bar_count)
        self.assertEqual(assessment["data_feed"], "iex")
        self.assertEqual(assessment["evidence"][0]["reference_id"], result.backtest_id)

        with (
            patch.dict(os.environ, {"STAKES_DEMO_MODE": "false"}),
            patch("app.rbac.resolve_account_context", return_value=object()),
            patch.object(store, "get", return_value=None),
        ):
            unavailable = client.get(
                f"/accounts/{account_id}/strategies/{strategy_id}/confidence-history"
            )
        self.assertEqual(unavailable.json()[0]["status"], "expired")
        self.assertIn("EVIDENCE_UNAVAILABLE", unavailable.json()[0]["reason_codes"])

        empty_evidence = store.list_assessments(account_id, strategy_id)[0].model_copy(
            update={"evidence": []}
        )
        with (
            patch.dict(os.environ, {"STAKES_DEMO_MODE": "false"}),
            patch("app.rbac.resolve_account_context", return_value=object()),
            patch.object(store, "list_assessments", return_value=[empty_evidence]),
        ):
            missing_reference = client.get(
                f"/accounts/{account_id}/strategies/{strategy_id}/confidence-history"
            )
        self.assertEqual(missing_reference.status_code, 200)
        self.assertEqual(missing_reference.json()[0]["status"], "expired")
        self.assertIn(
            "EVIDENCE_UNAVAILABLE", missing_reference.json()[0]["reason_codes"]
        )
