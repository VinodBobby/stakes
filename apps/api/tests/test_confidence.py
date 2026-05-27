import unittest

from app.confidence import (
    append_confidence_assessment,
    build_ai_initial_confidence,
    build_strategy_confidence_history,
)
from app.main import app
from app.schemas import StrategyConfidenceAssessmentResponse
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

    def test_confidence_history_endpoint_returns_full_history(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/strategies/strat-aapl-cash/confidence-history"
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(len(body), 2)
        self.assertEqual(body[0]["source"], "AI_INITIAL")
        self.assertEqual(body[0]["score"], 40)
        self.assertEqual(body[1]["source"], "SYSTEM_VALIDATION")
        self.assertEqual(body[1]["score"], 55)
