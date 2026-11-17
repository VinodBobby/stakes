import os
import unittest
from unittest.mock import patch

from app.alpaca import StaticAlpacaHistoricalBarsGateway
from app.backtests import (
    default_backtest_store,
    reset_backtest_store,
    run_single_stock_backtest,
)
from app.confidence import (
    append_confidence_assessment,
    assess_backtest_evidence,
    build_ai_initial_confidence,
    build_strategy_confidence_history,
)
from app.main import app
from app.schemas import CreateBacktestRequest, StrategyConfidenceAssessmentResponse
from app.strategy_lifecycle import (
    default_strategy_policy_repository,
    get_strategy_policy,
)
from fastapi.testclient import TestClient


class ConfidenceTests(unittest.TestCase):
    def test_caps_ai_initial_confidence_until_validation_evidence_exists(self) -> None:
        confidence = build_ai_initial_confidence(
            platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            strategy_id="strat-aapl-cash",
            strategy_version_id="strat-aapl-cash-v1",
            proposed_score=95,
        )

        self.assertEqual(confidence.score, 40)
        self.assertEqual(confidence.label, "MEDIUM")
        self.assertEqual(confidence.status, "draft")
        self.assertEqual(confidence.source, "AI_INITIAL")
        self.assertIn("VALIDATION_EVIDENCE_PENDING", confidence.reason_codes)
        self.assertIn("No completed validation run", confidence.limitations)
        self.assertEqual(confidence.evidence, [])

    def test_confidence_history_is_append_only(self) -> None:
        history = build_strategy_confidence_history(
            platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            strategy_id="strat-aapl-cash",
            strategy_version_id="strat-aapl-cash-v1",
            source="AI_GENERATED",
        )

        appended = append_confidence_assessment(
            history,
            StrategyConfidenceAssessmentResponse(
                confidence_id="conf-strat-aapl-cash-v1-backtest",
                platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                strategy_id="strat-aapl-cash",
                strategy_version_id="strat-aapl-cash-v1",
                score=68,
                label="MEDIUM",
                status="backtested",
                source="BACKTEST",
                reason_codes=["BACKTEST_COMPLETED"],
                limitations=["Paper-trading evidence pending"],
                evidence=[],
                assessed_at="2026-05-13T15:10:00Z",
            ),
        )

        self.assertEqual(len(history), 2)
        self.assertEqual(len(appended), 3)
        self.assertEqual(history[0].source, "AI_INITIAL")
        self.assertEqual(history[1].source, "SYSTEM_VALIDATION")
        self.assertEqual(appended[2].source, "BACKTEST")

    def test_strategy_list_includes_latest_confidence(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/strategies"
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        latest_confidence = body[0]["latest_confidence"]
        self.assertEqual(latest_confidence["source"], "SYSTEM_VALIDATION")
        self.assertEqual(latest_confidence["score"], 55)
        self.assertEqual(latest_confidence["status"], "validated")
        self.assertIn("Backtest evidence pending", latest_confidence["limitations"])
        self.assertEqual(
            latest_confidence["evidence"][0]["evidence_type"],
            "validation_run",
        )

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
