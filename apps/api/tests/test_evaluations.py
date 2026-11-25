import unittest
from datetime import UTC, datetime, timedelta

from app.alpaca import AlpacaBarRecord, StaticAlpacaHistoricalBarsGateway
from app.backtests import (
    persist_backtest_result,
    reset_backtest_store,
    run_single_stock_backtest,
)
from app.config import settings
from app.evaluations import build_evaluation_scorecard
from app.identity import current_user_profile
from app.main import app
from app.schemas import (
    CreateBacktestRequest,
    CreateEvaluationScorecardRequest,
    EvaluationMetricSnapshotRequest,
)
from app.strategy_lifecycle import backtest_strategy_definition, get_strategy_policy
from fastapi.testclient import TestClient


class EvaluationScorecardTests(unittest.TestCase):
    platform_account_id = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"

    def setUp(self) -> None:
        self.original_auth_mode = settings.auth_mode
        self.original_local_auth_token = settings.local_auth_token
        self.original_local_auth_user_id = settings.local_auth_user_id
        self.original_local_auth_email = settings.local_auth_email
        self.original_evaluation_scorecard_store = settings.evaluation_scorecard_store
        self.original_backtest_store = settings.backtest_store
        settings.auth_mode = "local"
        settings.local_auth_token = "local-test-token"
        settings.local_auth_user_id = "usr-admin"
        settings.local_auth_email = "admin@stakes.example.com"
        settings.evaluation_scorecard_store = "memory"
        settings.backtest_store = "memory"
        reset_backtest_store()
        self.policy = get_strategy_policy(
            self.platform_account_id,
            "strat-aapl-cash",
        )
        persisted_backtest = run_single_stock_backtest(
            self.platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
            strategy_id=self.policy.strategy_id,
            strategy_name=self.policy.name,
            strategy_definition=backtest_strategy_definition(self.policy),
        )
        self.backtest = persisted_backtest.model_copy(
            update={
                # Keep the approval fixture positive after system policies
                # begin applying their stored moving-average rules.
                "total_return_pct": 12.5,
                "annualized_return_pct": 4.2,
                "max_drawdown_pct": -8.4,
                "benchmark_return_pct": 7.0,
                # Keep the approval fixture within the configured turnover limit.
                "turnover_pct": 12.0,
            }
        )
        self.backtest_run_id = self.backtest.backtest_id
        persist_backtest_result(self.backtest)

    def tearDown(self) -> None:
        settings.auth_mode = self.original_auth_mode
        settings.local_auth_token = self.original_local_auth_token
        settings.local_auth_user_id = self.original_local_auth_user_id
        settings.local_auth_email = self.original_local_auth_email
        settings.evaluation_scorecard_store = self.original_evaluation_scorecard_store
        reset_backtest_store()
        settings.backtest_store = self.original_backtest_store

    def test_builds_passed_scorecard_with_reviewer_decision(self) -> None:
        scorecard = build_evaluation_scorecard(
            platform_account_id=self.platform_account_id,
            strategy_id="strat-aapl-cash",
            strategy_version_id="strat-aapl-cash-v1",
            request=CreateEvaluationScorecardRequest(
                backtest_run_id=self.backtest_run_id,
                optimization_run_id="opt-strat-aapl-cash-v1",
                reviewer_decision="approved",
                reviewer_notes="Approved for paper evaluation.",
                metrics=self.passing_metrics(),
            ),
            reviewer=current_user_profile(),
        )

        self.assertEqual(scorecard.verdict, "watch")
        self.assertLess(scorecard.score, 100)
        self.assertEqual(scorecard.reviewer_decision.decision, "approved")
        confidence_gate = next(
            gate for gate in scorecard.gates if gate.section == "ai_confidence"
        )
        self.assertEqual(confidence_gate.status, "watch")
        self.assertIn("OUTCOME_CALIBRATION_UNAVAILABLE", confidence_gate.reason_codes)
        self.assertTrue(
            all(
                gate.status == "pass"
                for gate in scorecard.gates
                if gate.section != "ai_confidence"
            )
        )
        self.assertEqual(
            scorecard.scorecard["thresholds"]["max_drawdown_pct"],
            -20.0,
        )

    def test_failed_gates_block_passed_verdict(self) -> None:
        failed_backtest = self.backtest.model_copy(
            update={
                "backtest_id": "bt-incomplete-aapl-cash-v1",
                "max_drawdown_pct": -25,
                "missing_data_flags": ["AAPL_MISSING_2024_01_02"],
            }
        )
        persist_backtest_result(failed_backtest)
        scorecard = build_evaluation_scorecard(
            platform_account_id=self.platform_account_id,
            strategy_id="strat-aapl-cash",
            strategy_version_id="strat-aapl-cash-v1",
            request=CreateEvaluationScorecardRequest(
                backtest_run_id=failed_backtest.backtest_id,
                reviewer_decision="approved",
                metrics=self.passing_metrics(),
            ),
            reviewer=current_user_profile(),
        )

        self.assertEqual(scorecard.verdict, "fail")
        risk_gate = next(
            gate for gate in scorecard.gates if gate.section == "risk_policy"
        )
        data_gate = next(
            gate for gate in scorecard.gates if gate.section == "data_sufficiency"
        )
        self.assertEqual(risk_gate.status, "fail")
        self.assertIn("MAX_DRAWDOWN_LIMIT_EXCEEDED", risk_gate.reason_codes)
        self.assertEqual(data_gate.status, "fail")
        self.assertIn("BACKTEST_DATA_MISSING", data_gate.reason_codes)

    def test_approval_requires_backtest_evidence(self) -> None:
        scorecard = build_evaluation_scorecard(
            platform_account_id=self.platform_account_id,
            strategy_id="strat-aapl-cash",
            strategy_version_id="strat-aapl-cash-v1",
            request=CreateEvaluationScorecardRequest(
                reviewer_decision="approved",
                metrics=self.passing_metrics(),
            ),
            reviewer=current_user_profile(),
        )

        evidence_gate = next(
            gate for gate in scorecard.gates if gate.section == "backtest_evidence"
        )
        self.assertEqual(scorecard.verdict, "fail")
        self.assertEqual(evidence_gate.status, "fail")
        self.assertIn("BACKTEST_EVIDENCE_REQUIRED", evidence_gate.reason_codes)

    def test_evaluation_uses_persisted_backtest_metrics(self) -> None:
        scorecard = build_evaluation_scorecard(
            platform_account_id=self.platform_account_id,
            strategy_id="strat-aapl-cash",
            strategy_version_id="strat-aapl-cash-v1",
            request=CreateEvaluationScorecardRequest(
                backtest_run_id=self.backtest_run_id,
                reviewer_decision="approved",
                metrics=self.passing_metrics().model_copy(
                    update={
                        "total_return_pct": -99,
                        "annualized_return_pct": -99,
                        "max_drawdown_pct": 0,
                        "turnover_pct": 0,
                        "bar_count": 0,
                        "trade_count": 0,
                        "benchmark_return_pct": -99,
                        "missing_data_flags": ["FABRICATED_INPUT"],
                    }
                ),
            ),
            reviewer=current_user_profile(),
        )

        quality_gate = next(
            gate for gate in scorecard.gates if gate.section == "backtest_quality"
        )
        data_gate = next(
            gate for gate in scorecard.gates if gate.section == "data_sufficiency"
        )
        self.assertEqual(quality_gate.actual_value, self.backtest.total_return_pct)
        self.assertEqual(data_gate.actual_value, self.backtest.bar_count)
        self.assertNotIn("FABRICATED_INPUT", data_gate.reason_codes)

    def test_invalid_market_data_snapshot_blocks_approval(self) -> None:
        invalid_snapshot = self.backtest.market_data_snapshot.model_copy(
            update={"content_hash": "0" * 64}
        )
        invalid_backtest = self.backtest.model_copy(
            update={
                "backtest_id": "bt-invalid-market-data-snapshot",
                "market_data_snapshot": invalid_snapshot,
            }
        )
        persist_backtest_result(invalid_backtest)

        scorecard = build_evaluation_scorecard(
            platform_account_id=self.platform_account_id,
            strategy_id="strat-aapl-cash",
            strategy_version_id="strat-aapl-cash-v1",
            request=CreateEvaluationScorecardRequest(
                backtest_run_id=invalid_backtest.backtest_id,
                reviewer_decision="approved",
                metrics=self.passing_metrics(),
            ),
            reviewer=current_user_profile(),
        )

        evidence_gate = next(
            gate for gate in scorecard.gates if gate.section == "backtest_evidence"
        )
        self.assertEqual(scorecard.verdict, "fail")
        self.assertEqual(evidence_gate.status, "fail")
        self.assertIn(
            "BACKTEST_MARKET_DATA_SNAPSHOT_INVALID",
            evidence_gate.reason_codes,
        )

    def test_expired_market_data_snapshot_blocks_approval(self) -> None:
        assert self.backtest.market_data_snapshot is not None
        expired_backtest = self.backtest.model_copy(
            update={
                "backtest_id": "bt-expired-market-data-snapshot",
                "market_data_snapshot": self.backtest.market_data_snapshot.model_copy(
                    update={
                        "captured_at": (
                            datetime.now(UTC) - timedelta(days=181)
                        ).isoformat().replace("+00:00", "Z")
                    }
                ),
            }
        )
        persist_backtest_result(expired_backtest)

        scorecard = build_evaluation_scorecard(
            platform_account_id=self.platform_account_id,
            strategy_id="strat-aapl-cash",
            strategy_version_id="strat-aapl-cash-v1",
            request=CreateEvaluationScorecardRequest(
                backtest_run_id=expired_backtest.backtest_id,
                reviewer_decision="approved",
                metrics=self.passing_metrics(),
            ),
            reviewer=current_user_profile(),
        )

        evidence_gate = next(
            gate for gate in scorecard.gates if gate.section == "backtest_evidence"
        )
        self.assertEqual(scorecard.verdict, "fail")
        self.assertEqual(evidence_gate.status, "fail")
        self.assertIn(
            "BACKTEST_MARKET_DATA_SNAPSHOT_EXPIRED",
            evidence_gate.reason_codes,
        )

    def test_turnover_gate_uses_executed_portfolio_notional(self) -> None:
        gateway = StaticAlpacaHistoricalBarsGateway(
            bars={
                "AAPL": [
                    AlpacaBarRecord("AAPL", "2024-01-02T21:00:00Z", 100),
                    AlpacaBarRecord("AAPL", "2024-01-03T21:00:00Z", 100),
                    AlpacaBarRecord("AAPL", "2024-01-04T21:00:00Z", 1000),
                ],
                "SPY": [
                    AlpacaBarRecord("SPY", "2024-01-02T21:00:00Z", 100),
                    AlpacaBarRecord("SPY", "2024-01-03T21:00:00Z", 100),
                    AlpacaBarRecord("SPY", "2024-01-04T21:00:00Z", 100),
                ],
            }
        )
        result = run_single_stock_backtest(
            self.platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2024-01-01",
                end_date="2024-01-05",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
            strategy_id=self.policy.strategy_id,
            strategy_name=self.policy.name,
            strategy_definition=backtest_strategy_definition(self.policy),
            gateway=gateway,
        )
        persist_backtest_result(result)

        scorecard = build_evaluation_scorecard(
            platform_account_id=self.platform_account_id,
            strategy_id="strat-aapl-cash",
            strategy_version_id="strat-aapl-cash-v1",
            request=CreateEvaluationScorecardRequest(
                backtest_run_id=result.backtest_id,
                reviewer_decision="approved",
                metrics=self.passing_metrics(),
            ),
            reviewer=current_user_profile(),
        )

        turnover_gate = next(
            gate for gate in scorecard.gates if gate.section == "turnover_cost"
        )
        self.assertEqual(result.turnover_pct, 110.0)
        self.assertEqual(turnover_gate.status, "fail")
        self.assertIn("TURNOVER_LIMIT_EXCEEDED", turnover_gate.reason_codes)

    def test_approval_rejects_backtest_for_other_strategy_version(self) -> None:
        scorecard = build_evaluation_scorecard(
            platform_account_id=self.platform_account_id,
            strategy_id="strat-spy-cash",
            strategy_version_id="strat-spy-cash-v2",
            request=CreateEvaluationScorecardRequest(
                backtest_run_id=self.backtest_run_id,
                reviewer_decision="approved",
                metrics=self.passing_metrics(),
            ),
            reviewer=current_user_profile(),
        )

        evidence_gate = next(
            gate for gate in scorecard.gates if gate.section == "backtest_evidence"
        )
        self.assertEqual(scorecard.verdict, "fail")
        self.assertIn(
            "BACKTEST_STRATEGY_VERSION_MISMATCH",
            evidence_gate.reason_codes,
        )

    def test_approval_rejects_backtest_with_identity_mismatch(self) -> None:
        mismatched_result = self.backtest.model_copy(
            update={
                "backtest_id": "bt-mismatched-identity-aapl-cash-v1",
                "strategy_id": "strat-other",
                "symbol": "MSFT",
                "universe_symbols": ["MSFT", "CASH"],
                "strategy_definition": {
                    **self.backtest.strategy_definition,
                    "strategy_id": "strat-other",
                    "symbols": ["MSFT"],
                },
            }
        )
        persist_backtest_result(mismatched_result)

        scorecard = build_evaluation_scorecard(
            platform_account_id=self.platform_account_id,
            strategy_id="strat-aapl-cash",
            strategy_version_id="strat-aapl-cash-v1",
            request=CreateEvaluationScorecardRequest(
                backtest_run_id=mismatched_result.backtest_id,
                reviewer_decision="approved",
                metrics=self.passing_metrics(),
            ),
            reviewer=current_user_profile(),
        )

        evidence_gate = next(
            gate for gate in scorecard.gates if gate.section == "backtest_evidence"
        )
        self.assertEqual(scorecard.verdict, "fail")
        self.assertIn("BACKTEST_STRATEGY_ID_MISMATCH", evidence_gate.reason_codes)
        self.assertIn("BACKTEST_SYMBOL_MISMATCH", evidence_gate.reason_codes)
        self.assertIn("BACKTEST_UNIVERSE_MISMATCH", evidence_gate.reason_codes)
        self.assertIn(
            "BACKTEST_STRATEGY_DEFINITION_MISMATCH",
            evidence_gate.reason_codes,
        )

    def test_approval_rejects_failed_backtest(self) -> None:
        failed_result = self.backtest.model_copy(
            update={
                "backtest_id": "bt-failed-aapl-cash-v1",
                "status": "failed",
                "completed_at": None,
                "failure_cases": ["BACKTEST_ENGINE_ERROR"],
            }
        )
        persist_backtest_result(failed_result)

        scorecard = build_evaluation_scorecard(
            platform_account_id=self.platform_account_id,
            strategy_id="strat-aapl-cash",
            strategy_version_id="strat-aapl-cash-v1",
            request=CreateEvaluationScorecardRequest(
                backtest_run_id=failed_result.backtest_id,
                reviewer_decision="approved",
                metrics=self.passing_metrics(),
            ),
            reviewer=current_user_profile(),
        )

        evidence_gate = next(
            gate for gate in scorecard.gates if gate.section == "backtest_evidence"
        )
        self.assertEqual(scorecard.verdict, "fail")
        self.assertIn("BACKTEST_NOT_COMPLETED", evidence_gate.reason_codes)
        self.assertIn("BACKTEST_FAILURE_CASES_PRESENT", evidence_gate.reason_codes)

    def test_approval_rejects_backtest_with_mismatched_definition(self) -> None:
        mismatched_result = self.backtest.model_copy(
            update={
                "backtest_id": "bt-mismatched-policy-aapl-cash-v1",
                "strategy_definition": {
                    **self.backtest.strategy_definition,
                    "target_stock_allocation_pct": 11,
                },
            }
        )
        persist_backtest_result(mismatched_result)

        scorecard = build_evaluation_scorecard(
            platform_account_id=self.platform_account_id,
            strategy_id="strat-aapl-cash",
            strategy_version_id="strat-aapl-cash-v1",
            request=CreateEvaluationScorecardRequest(
                backtest_run_id=mismatched_result.backtest_id,
                reviewer_decision="approved",
                metrics=self.passing_metrics(),
            ),
            reviewer=current_user_profile(),
        )

        evidence_gate = next(
            gate for gate in scorecard.gates if gate.section == "backtest_evidence"
        )
        self.assertEqual(scorecard.verdict, "fail")
        self.assertIn(
            "BACKTEST_STRATEGY_DEFINITION_MISMATCH",
            evidence_gate.reason_codes,
        )

    def test_create_and_read_evaluation_scorecard_endpoint(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            f"/accounts/{self.platform_account_id}/strategies/strat-aapl-cash/"
            "versions/strat-aapl-cash-v1/evaluation",
            json={
                "backtest_run_id": self.backtest_run_id,
                "optimization_run_id": "opt-strat-aapl-cash-v1",
                "reviewer_decision": "approved",
                "reviewer_notes": "Approved for paper mode.",
                "metrics": self.passing_metrics().model_dump(mode="json"),
            },
        )

        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body["verdict"], "pass")
        self.assertEqual(body["reviewer_decision"]["decision"], "approved")
        self.assertEqual(body["strategy_version_id"], "strat-aapl-cash-v1")

        detail_response = client.get(
            f"/accounts/{self.platform_account_id}/evaluations/"
            f"{body['evaluation_id']}"
        )

        self.assertEqual(detail_response.status_code, 200)
        self.assertEqual(detail_response.json()["evaluation_id"], body["evaluation_id"])

    def test_regular_user_cannot_create_reviewer_scorecard(self) -> None:
        original_user_id = settings.local_auth_user_id
        original_email = settings.local_auth_email
        try:
            settings.local_auth_user_id = "usr-analyst"
            settings.local_auth_email = "analyst@stakes.example.com"
            client = TestClient(
                app,
                headers={"Authorization": "Bearer local-test-token"},
            )

            response = client.post(
                f"/accounts/{self.platform_account_id}/strategies/strat-aapl-cash/"
                "versions/strat-aapl-cash-v1/evaluation",
                json={
                    "reviewer_decision": "approved",
                    "metrics": self.passing_metrics().model_dump(mode="json"),
                },
            )
        finally:
            settings.local_auth_user_id = original_user_id
            settings.local_auth_email = original_email

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "RBAC_ROLE_REQUIRED")

    def passing_metrics(self) -> EvaluationMetricSnapshotRequest:
        return EvaluationMetricSnapshotRequest(
            total_return_pct=12.5,
            annualized_return_pct=4.2,
            max_drawdown_pct=-8.4,
            turnover_pct=18.0,
            time_in_stock_pct=80.0,
            time_in_cash_pct=20.0,
            bar_count=252,
            trade_count=8,
            benchmark_return_pct=7.0,
        )


if __name__ == "__main__":
    unittest.main()
