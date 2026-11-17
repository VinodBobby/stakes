import unittest

from app.alpaca import AlpacaBarRecord, StaticAlpacaHistoricalBarsGateway
from app.audit_events import reset_audit_event_store
from app.backtests import (
    persist_backtest_result,
    reset_backtest_store,
    run_single_stock_backtest,
)
from app.config import settings
from app.main import app
from app.schemas import CreateBacktestRequest
from app.strategy_lifecycle import (
    _record_event,
    default_strategy_policy_repository,
    get_strategy_policy,
    reset_strategy_policy_repository,
)
from fastapi import HTTPException
from fastapi.testclient import TestClient

ACCOUNT_ID = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"


class StrategyLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original_backtest_store = settings.backtest_store
        settings.backtest_store = "memory"
        reset_strategy_policy_repository()
        reset_audit_event_store()
        reset_backtest_store()
        self.client = TestClient(
            app,
            headers={"Authorization": "Bearer local-test-token"},
        )

    def tearDown(self) -> None:
        reset_backtest_store()
        settings.backtest_store = self.original_backtest_store

    def _create_strategy(self) -> dict[str, object]:
        response = self.client.post(
            f"/accounts/{ACCOUNT_ID}/strategies",
            json={
                "name": "AAPL Core Thesis",
                "symbol": "AAPL",
                "cash_buffer_pct": 5,
                "max_stock_allocation_pct": 80,
                "thesis": "Hold the core position while the trend remains intact.",
                "cadence": "long_term",
                "review_date": "2026-12-31",
                "target_range_min": 180,
                "target_range_max": 220,
                "entry_moving_average_days": 21,
                "exit_moving_average_days": 34,
                "rebalance_drift_threshold_pct": 7,
                "sentiment_triggers": ["thesis_invalidated"],
                "condition_triggers": ["price_below_exit_average"],
                "position_size_pct": 8,
                "exit_plan": ["price_below_moving_average"],
                "owner_user_id": "spoofed-owner",
            },
        )
        self.assertEqual(response.status_code, 201)
        return response.json()

    def _create_backtest(self, strategy: dict[str, object]) -> str:
        strategy_id = str(strategy["strategy_id"])
        strategy_version_id = str(
            strategy.get("execution_version_id")
            or strategy.get("strategy_version_id")
            or f"{strategy_id}-v1"
        )
        response = self.client.post(
            f"/accounts/{ACCOUNT_ID}/backtests",
            json={
                "strategy_version_id": strategy_version_id,
                "symbol": "AAPL",
                "start_date": "2021-01-01",
                "end_date": "2025-12-31",
                "initial_capital": 100000,
                "benchmark_symbol": "SPY",
            },
        )
        self.assertEqual(response.status_code, 201)
        return str(response.json()["backtest_id"])

    def test_manual_draft_keeps_author_and_source_after_revision(self) -> None:
        strategy = self._create_strategy()
        strategy_id = strategy["strategy_id"]
        policy_url = f"/accounts/{ACCOUNT_ID}/strategies/{strategy_id}/policy"
        original = self.client.get(policy_url).json()
        revised = self.client.patch(
            policy_url,
            json={"exit_moving_average_days": 42, "reason": "Update draft exit rule"},
        )
        self.assertEqual(revised.status_code, 200)
        reloaded = self.client.get(policy_url).json()
        self.assertEqual(reloaded["owner_user_id"], original["owner_user_id"])
        self.assertEqual(reloaded["execution_rules"]["exit"]["moving_average_days"], 42)
        self.assertEqual(reloaded["draft_request"]["exit_moving_average_days"], 42)
        versions = self.client.get(f"/accounts/{ACCOUNT_ID}/strategies").json()
        stored = next(item for item in versions if item["strategy_id"] == strategy_id)
        self.assertEqual(stored["source"], "MANUAL")

    def test_draft_revision_preserves_author_and_rejects_stale_or_non_draft_edits(
        self,
    ) -> None:
        strategy = self._create_strategy()
        strategy_id = strategy["strategy_id"]
        policy_url = f"/accounts/{ACCOUNT_ID}/strategies/{strategy_id}/policy"
        draft_url = f"/accounts/{ACCOUNT_ID}/strategies/{strategy_id}/draft"
        original = self.client.get(policy_url).json()
        request = original["draft_request"]
        request.update(
            {
                "name": "Revised thesis",
                "thesis": "New thesis",
                "entry_moving_average_days": 35,
                "owner_user_id": "spoofed",
            }
        )
        body = {
            "expected_policy_version": original["policy_version"],
            "strategy": request,
        }
        response = self.client.patch(draft_url, json=body)
        self.assertEqual(response.status_code, 200, response.text)
        updated = response.json()
        self.assertEqual(updated["name"], "Revised thesis")
        self.assertEqual(updated["owner_user_id"], original["owner_user_id"])
        self.assertIsNone(updated["draft_request"]["owner_user_id"])
        self.assertEqual(updated["execution_rules"]["entry"]["moving_average_days"], 35)
        self.assertNotEqual(
            updated["execution_version_id"], original["execution_version_id"]
        )
        self.assertEqual(
            self.client.get(policy_url).json()["draft_request"]["thesis"], "New thesis"
        )
        spoofed_ai = {**request, "ai_generated": True}
        rejected_ai = self.client.patch(
            draft_url,
            json={
                "expected_policy_version": updated["policy_version"],
                "strategy": spoofed_ai,
            },
        )
        self.assertEqual(rejected_ai.status_code, 422)
        self.assertEqual(
            rejected_ai.json()["detail"], "STRATEGY_GENERATION_NOT_CONFIGURED"
        )
        other_account = "7e15af42-8e5c-471f-bb25-8ef38cdd6887"
        foreign = self.client.patch(
            f"/accounts/{other_account}/strategies/{strategy_id}/draft",
            json={
                "expected_policy_version": updated["policy_version"],
                "strategy": request,
            },
        )
        self.assertEqual(foreign.status_code, 404)
        stale = self.client.patch(draft_url, json=body)
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.json()["detail"], "STRATEGY_DRAFT_CONFLICT")
        self.assertEqual(
            self.client.patch(
                f"/accounts/{ACCOUNT_ID}/strategies/{strategy_id}/lifecycle",
                json={"lifecycle": "review", "reason": "Ready for review"},
            ).status_code,
            200,
        )
        body["expected_policy_version"] = updated["policy_version"]
        blocked = self.client.patch(draft_url, json=body)
        self.assertEqual(blocked.status_code, 409)
        self.assertEqual(blocked.json()["detail"], "STRATEGY_NOT_DRAFT")

    def test_two_stock_draft_revision_preserves_strategy_type(self) -> None:
        created = self.client.post(
            f"/accounts/{ACCOUNT_ID}/strategies",
            json={
                "name": "Two-stock draft",
                "symbols": ["AAPL", "MSFT"],
                "cash_buffer_pct": 5,
                "target_stock_allocations_pct": [50, 45],
                "target_cash_allocation_pct": 5,
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        strategy_id = created.json()["strategy_id"]
        policy = self.client.get(
            f"/accounts/{ACCOUNT_ID}/strategies/{strategy_id}/policy"
        ).json()
        request = policy["draft_request"]
        request["relative_strength_lookback_days"] = 42
        result = self.client.patch(
            f"/accounts/{ACCOUNT_ID}/strategies/{strategy_id}/draft",
            json={
                "expected_policy_version": policy["policy_version"],
                "strategy": request,
            },
        )
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(
            result.json()["strategy_type"], "two_stock_relative_strength_vs_cash"
        )
        self.assertEqual(
            result.json()["execution_rules"]["switch"]["lookback_days"], 42
        )

    def test_strategy_policy_has_explicit_lifecycle_and_scope(self) -> None:
        strategy = self._create_strategy()

        response = self.client.get(
            f"/accounts/{ACCOUNT_ID}/strategies/{strategy['strategy_id']}/policy"
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["lifecycle"], "draft")
        self.assertEqual(body["symbols"], ["AAPL"])
        self.assertNotEqual(body["owner_user_id"], "spoofed-owner")
        self.assertEqual(body["position_size_by_symbol"], {"AAPL": 8})
        self.assertEqual(body["cadence"], "long_term")
        self.assertEqual(
            body["target"],
            {"unit": "price", "value": None, "range_min": 180, "range_max": 220},
        )
        self.assertEqual(body["execution_rules"]["entry"]["moving_average_days"], 21)
        self.assertEqual(body["execution_rules"]["exit"]["moving_average_days"], 34)
        self.assertEqual(body["execution_rules"]["rebalance"]["drift_threshold_pct"], 7)
        self.assertEqual(body["approval_history"][0]["event_type"], "created")
        audit = self.client.get(
            f"/accounts/{ACCOUNT_ID}/audit-events",
            params={"action": "strategy.created"},
        )
        self.assertEqual(audit.status_code, 200)
        self.assertEqual(len(audit.json()), 1)

    def test_execution_is_blocked_until_review_and_approval(self) -> None:
        strategy = self._create_strategy()
        strategy_id = strategy["strategy_id"]
        backtest_id = self._create_backtest(strategy)

        response = self.client.post(
            f"/accounts/{ACCOUNT_ID}/strategies/{strategy_id}/order-preview"
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            response.json()["detail"]["code"], "STRATEGY_APPROVAL_REQUIRED"
        )

        deployment = self.client.post(
            f"/accounts/{ACCOUNT_ID}/deployments",
            json={
                "strategy_version_id": f"{strategy_id}-v1",
                "strategy_name": "AAPL Core Thesis",
                "mode": "automatic",
                "status": "running",
            },
        )
        self.assertEqual(deployment.status_code, 422)
        self.assertEqual(
            deployment.json()["detail"]["code"], "STRATEGY_APPROVAL_REQUIRED"
        )

        invalid_transition = self.client.patch(
            f"/accounts/{ACCOUNT_ID}/strategies/{strategy_id}/lifecycle",
            json={"lifecycle": "active", "reason": "skip review"},
        )
        self.assertEqual(invalid_transition.status_code, 422)
        self.assertEqual(
            invalid_transition.json()["detail"]["code"],
            "INVALID_STRATEGY_LIFECYCLE_TRANSITION",
        )

        review = self.client.patch(
            f"/accounts/{ACCOUNT_ID}/strategies/{strategy_id}/lifecycle",
            json={"lifecycle": "review", "reason": "Submit for review"},
        )
        self.assertEqual(review.status_code, 200)

        approved = self.client.patch(
            f"/accounts/{ACCOUNT_ID}/strategies/{strategy_id}/lifecycle",
            json={
                "lifecycle": "approved",
                "reason": "Reviewer approved the evidence",
                "evidence": [backtest_id, "manual-review-001"],
            },
        )
        self.assertEqual(approved.status_code, 200)
        self.assertEqual(approved.json()["lifecycle"], "approved")

        preview = self.client.post(
            f"/accounts/{ACCOUNT_ID}/strategies/{strategy_id}/order-preview"
        )
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.json()["strategy_policy_version"], 1)
        self.assertEqual(
            preview.json()["projected_allocation"]["target_allocation_pct"], 8
        )

    def test_failed_backtest_cannot_approve_strategy(self) -> None:
        strategy = self._create_strategy()
        failed_result = run_single_stock_backtest(
            ACCOUNT_ID,
            CreateBacktestRequest(
                strategy_version_id=f"{strategy['strategy_id']}-v1",
                symbol="AAPL",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
        ).model_copy(
            update={
                "backtest_id": "bt-failed-lifecycle-approval",
                "status": "failed",
                "completed_at": None,
                "failure_cases": ["BACKTEST_ENGINE_ERROR"],
            }
        )
        persist_backtest_result(failed_result)
        strategy_id = strategy["strategy_id"]
        self.client.patch(
            f"/accounts/{ACCOUNT_ID}/strategies/{strategy_id}/lifecycle",
            json={"lifecycle": "review", "reason": "Submit for review"},
        )

        response = self.client.patch(
            f"/accounts/{ACCOUNT_ID}/strategies/{strategy_id}/lifecycle",
            json={
                "lifecycle": "approved",
                "reason": "Approve failed evidence",
                "evidence": [failed_result.backtest_id],
            },
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            response.json()["detail"]["code"],
            "BACKTEST_APPROVAL_EVIDENCE_REQUIRED",
        )

    def test_backtest_evidence_must_match_strategy_definition(self) -> None:
        strategy = self._create_strategy()
        result = run_single_stock_backtest(
            ACCOUNT_ID,
            CreateBacktestRequest(
                strategy_version_id=f"{strategy['strategy_id']}-v1",
                symbol="AAPL",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
        ).model_copy(
            update={
                "backtest_id": "bt-mismatched-strategy-definition",
                "symbol": "MSFT",
                "universe_symbols": ["MSFT", "CASH"],
            }
        )
        persist_backtest_result(result)
        strategy_id = str(strategy["strategy_id"])
        self.client.patch(
            f"/accounts/{ACCOUNT_ID}/strategies/{strategy_id}/lifecycle",
            json={"lifecycle": "review", "reason": "Submit evidence"},
        )

        response = self.client.patch(
            f"/accounts/{ACCOUNT_ID}/strategies/{strategy_id}/lifecycle",
            json={
                "lifecycle": "approved",
                "reason": "Approve mismatched evidence",
                "evidence": [result.backtest_id],
            },
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            response.json()["detail"]["code"],
            "BACKTEST_APPROVAL_EVIDENCE_REQUIRED",
        )

    def test_incomplete_benchmark_cannot_approve_strategy(self) -> None:
        strategy = self._create_strategy()
        strategy_version_id = f"{strategy['strategy_id']}-v1"
        gateway = StaticAlpacaHistoricalBarsGateway(
            bars={
                "AAPL": [
                    AlpacaBarRecord("AAPL", "2024-01-02T21:00:00Z", 100),
                    AlpacaBarRecord("AAPL", "2024-01-03T21:00:00Z", 105),
                ],
                "SPY": [
                    AlpacaBarRecord("SPY", "2024-01-02T21:00:00Z", 100),
                ],
            }
        )
        incomplete_result = run_single_stock_backtest(
            ACCOUNT_ID,
            CreateBacktestRequest(
                strategy_version_id=strategy_version_id,
                symbol="AAPL",
                start_date="2024-01-01",
                end_date="2024-01-04",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
            gateway=gateway,
        )
        persist_backtest_result(incomplete_result)
        strategy_id = strategy["strategy_id"]
        self.client.patch(
            f"/accounts/{ACCOUNT_ID}/strategies/{strategy_id}/lifecycle",
            json={"lifecycle": "review", "reason": "Submit incomplete evidence"},
        )

        response = self.client.patch(
            f"/accounts/{ACCOUNT_ID}/strategies/{strategy_id}/lifecycle",
            json={
                "lifecycle": "approved",
                "reason": "Approve incomplete benchmark evidence",
                "evidence": [incomplete_result.backtest_id],
            },
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            response.json()["detail"]["code"],
            "BACKTEST_APPROVAL_EVIDENCE_REQUIRED",
        )

    def test_target_and_exit_revisions_create_auditable_review_version(self) -> None:
        strategy = self._create_strategy()
        strategy_id = strategy["strategy_id"]
        backtest_id = self._create_backtest(strategy)

        self.client.patch(
            f"/accounts/{ACCOUNT_ID}/strategies/{strategy_id}/lifecycle",
            json={"lifecycle": "review", "reason": "Submit for review"},
        )
        self.client.patch(
            f"/accounts/{ACCOUNT_ID}/strategies/{strategy_id}/lifecycle",
            json={
                "lifecycle": "approved",
                "reason": "Approved",
                "evidence": [backtest_id],
            },
        )

        revised = self.client.patch(
            f"/accounts/{ACCOUNT_ID}/strategies/{strategy_id}/policy",
            json={
                "target_range_min": 190,
                "target_range_max": 230,
                "exit_moving_average_days": 55,
                "exit_plan": None,
                "reason": "Updated target range after review",
            },
        )

        self.assertEqual(revised.status_code, 200)
        body = revised.json()
        self.assertEqual(body["policy_version"], 2)
        self.assertEqual(body["lifecycle"], "review")
        self.assertEqual(body["target"]["range_min"], 190)
        self.assertEqual(body["exit_plan"], ["price_below_moving_average"])
        self.assertEqual(body["execution_rules"]["exit"]["moving_average_days"], 55)
        self.assertTrue(all(event["event_id"] for event in body["approval_history"]))

        history = self.client.get(
            f"/accounts/{ACCOUNT_ID}/strategies/{strategy_id}/policy/history"
        )
        self.assertEqual(history.status_code, 200)
        self.assertEqual(
            [event["event_type"] for event in history.json()],
            ["created", "lifecycle_changed", "lifecycle_changed", "policy_revised"],
        )

        audit = self.client.get(
            f"/accounts/{ACCOUNT_ID}/audit-events",
            params={"action": "strategy.policy_revised"},
        )
        self.assertEqual(audit.status_code, 200)
        self.assertEqual(len(audit.json()), 1)
        self.assertIn(
            "STRATEGY_POLICY_VERSION_CREATED",
            audit.json()[0]["reason_codes"],
        )

    def test_two_stock_policy_keeps_small_basket_scope(self) -> None:
        response = self.client.post(
            f"/accounts/{ACCOUNT_ID}/strategies",
            json={
                "name": "AAPL MSFT Basket",
                "symbols": ["AAPL", "MSFT"],
                "cash_buffer_pct": 5,
                "target_stock_allocations_pct": [50, 45],
                "target_cash_allocation_pct": 5,
                "cadence": "weekly",
            },
        )
        self.assertEqual(response.status_code, 201)

        policy = self.client.get(
            f"/accounts/{ACCOUNT_ID}/strategies/{response.json()['strategy_id']}/policy"
        )
        self.assertEqual(policy.status_code, 200)
        self.assertEqual(policy.json()["symbols"], ["AAPL", "MSFT"])
        self.assertEqual(policy.json()["cadence"], "weekly")
        self.assertEqual(
            policy.json()["position_size_by_symbol"], {"AAPL": 5, "MSFT": 5}
        )
        self.assertEqual(policy.json()["position_size_pct"], 10)

    def test_two_stock_position_size_field_is_not_accepted(self) -> None:
        response = self.client.post(
            f"/accounts/{ACCOUNT_ID}/strategies",
            json={
                "name": "AAPL MSFT Invalid Position Size",
                "symbols": ["AAPL", "MSFT"],
                "cash_buffer_pct": 5,
                "target_stock_allocations_pct": [5, 5],
                "target_cash_allocation_pct": 90,
                "position_size_pct": 20,
            },
        )

        self.assertEqual(response.status_code, 422)

    def test_conflicting_event_payload_is_rejected(self) -> None:
        strategy = self._create_strategy()
        policy = get_strategy_policy(ACCOUNT_ID, strategy["strategy_id"])
        repository = default_strategy_policy_repository()
        first_event = _record_event(
            policy=policy,
            event_type="lifecycle_changed",
            from_lifecycle="draft",
            to_lifecycle="review",
            policy_version=policy.policy_version,
            changed_fields=["lifecycle"],
            reason="Submit for review",
            evidence=["evidence-a"],
            actor_user_id="user-a",
        )
        conflicting_event = _record_event(
            policy=policy,
            event_type="lifecycle_changed",
            from_lifecycle="draft",
            to_lifecycle="review",
            policy_version=policy.policy_version,
            changed_fields=["lifecycle"],
            reason="Submit for review",
            evidence=["evidence-b"],
            actor_user_id="user-a",
        )

        self.assertEqual(first_event.event_id, conflicting_event.event_id)
        repository.save(policy, first_event)
        with self.assertRaises(HTTPException) as context:
            repository.save(policy, conflicting_event)
        self.assertEqual(context.exception.detail, "STRATEGY_EVENT_CONFLICT")

    def test_unknown_exit_plan_is_rejected(self) -> None:
        response = self.client.post(
            f"/accounts/{ACCOUNT_ID}/strategies",
            json={
                "name": "AAPL Unknown Exit",
                "symbol": "AAPL",
                "cash_buffer_pct": 5,
                "max_stock_allocation_pct": 80,
                "exit_plan": ["Exit when the thesis is invalidated."],
            },
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"]["code"], "EXIT_PLAN_NOT_COMPILABLE")

    def test_duplicate_strategy_id_rejects_different_policy(self) -> None:
        self._create_strategy()
        response = self.client.post(
            f"/accounts/{ACCOUNT_ID}/strategies",
            json={
                "name": "AAPL Core Thesis",
                "symbol": "AAPL",
                "cash_buffer_pct": 5,
                "max_stock_allocation_pct": 80,
                "entry_moving_average_days": 22,
                "exit_plan": ["price_below_moving_average"],
            },
        )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json()["detail"],
            "STRATEGY_ID_ALREADY_EXISTS_WITH_DIFFERENT_POLICY",
        )

    def test_duplicate_strategy_request_is_rejected(self) -> None:
        strategy = self._create_strategy()

        response = self.client.post(
            f"/accounts/{ACCOUNT_ID}/strategies",
            json={
                "name": "AAPL Core Thesis",
                "symbol": "AAPL",
                "cash_buffer_pct": 5,
                "max_stock_allocation_pct": 80,
                "thesis": "Hold the core position while the trend remains intact.",
                "cadence": "long_term",
                "review_date": "2026-12-31",
                "target_range_min": 180,
                "target_range_max": 220,
                "entry_moving_average_days": 21,
                "exit_moving_average_days": 34,
                "rebalance_drift_threshold_pct": 7,
                "sentiment_triggers": ["thesis_invalidated"],
                "condition_triggers": ["price_below_exit_average"],
                "position_size_pct": 8,
                "exit_plan": ["price_below_moving_average"],
            },
        )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"], "STRATEGY_ALREADY_EXISTS")
        self.assertEqual(
            len(
                [
                    item
                    for item in self.client.get(
                        f"/accounts/{ACCOUNT_ID}/strategies"
                    ).json()
                    if item["strategy_id"] == strategy["strategy_id"]
                ]
            ),
            1,
        )

    def test_running_deployment_requires_exact_policy_version(self) -> None:
        strategy = self._create_strategy()
        strategy_id = strategy["strategy_id"]
        backtest_id = self._create_backtest(strategy)
        lifecycle_url = f"/accounts/{ACCOUNT_ID}/strategies/{strategy_id}/lifecycle"
        self.client.patch(
            lifecycle_url,
            json={"lifecycle": "review", "reason": "Submit for review"},
        )
        self.client.patch(
            lifecycle_url,
            json={
                "lifecycle": "approved",
                "reason": "Approved",
                "evidence": [backtest_id],
            },
        )
        revised = self.client.patch(
            f"/accounts/{ACCOUNT_ID}/strategies/{strategy_id}/policy",
            json={
                "target_value": 200,
                "exit_moving_average_days": 55,
                "reason": "Target update requires re-approval",
            },
        )
        self.assertEqual(revised.status_code, 200)
        revised_backtest_id = self._create_backtest(revised.json())
        self.client.patch(
            lifecycle_url,
            json={
                "lifecycle": "approved",
                "reason": "Re-approved",
                "evidence": [revised_backtest_id],
            },
        )

        stale = self.client.post(
            f"/accounts/{ACCOUNT_ID}/deployments",
            json={
                "strategy_version_id": f"{strategy_id}-v1",
                "strategy_name": "AAPL Core Thesis",
                "mode": "automatic",
                "status": "running",
            },
        )
        self.assertEqual(stale.status_code, 422)
        self.assertEqual(stale.json()["detail"]["code"], "STRATEGY_VERSION_MISMATCH")

        current = self.client.post(
            f"/accounts/{ACCOUNT_ID}/deployments",
            json={
                "strategy_version_id": revised.json()["execution_version_id"],
                "strategy_policy_version": 2,
                "strategy_name": "AAPL Core Thesis",
                "allocation": "$20,000",
                "mode": "automatic",
                "status": "running",
            },
        )
        self.assertEqual(current.status_code, 201)
        self.assertEqual(current.json()["strategy_policy_version"], 2)

        preview = self.client.post(
            f"/accounts/{ACCOUNT_ID}/strategies/{strategy_id}/order-preview"
        )
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.json()["strategy_policy_version"], 2)
        decision = self.client.get(
            f"/accounts/{ACCOUNT_ID}/strategies/{strategy_id}/decision/current"
        )
        self.assertEqual(decision.status_code, 200)


if __name__ == "__main__":
    unittest.main()
