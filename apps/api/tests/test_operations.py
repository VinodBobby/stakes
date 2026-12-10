import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from app.account_context import AccountContext, role_names_for_profile
from app.alpaca import StaticAlpacaAssetGateway, StaticAlpacaHistoricalBarsGateway
from app.auth import AuthContext
from app.backtests import run_single_stock_backtest
from app.identity import current_user_profile, get_platform_account
from app.main import app
from app.operations import (
    MemoryOperationsStore,
    PostgresOperationsStore,
    _encode_automation_cycle_cursor,
    create_automation_deployment,
    get_account_settings,
    get_job,
    get_retention_policy,
    get_risk_policy,
    get_supported_strategy_symbols,
    list_automation_cycles,
    list_deployments,
    list_jobs,
    list_provider_requests,
    list_risk_checks,
    update_account_settings,
    update_retention_policy,
    update_supported_strategy_symbols,
)
from app.pilot_enrollment import reset_pilot_enrollment_store
from app.portfolio import sample_current_portfolio
from app.schemas import (
    AccountSettingsUpdateRequest,
    AutomationCycleResponse,
    ConnectedAccountResponse,
    CreateBacktestRequest,
    CreateDeploymentRequest,
    DeploymentCapsResponse,
    DeploymentPaperOrderResponse,
    JobDetailResponse,
    RetentionPolicyUpdateRequest,
    SupportedStrategySymbolsUpdateRequest,
)
from fastapi import HTTPException
from fastapi.testclient import TestClient


class OperationsTests(unittest.TestCase):
    account_id = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"

    def test_deployment_paper_order_contract_rejects_bad_formats_and_fields(
        self,
    ) -> None:
        with self.assertRaises(ValueError):
            DeploymentPaperOrderResponse(
                client_order_id="order-1",
                side="buy",
                notional="pending",
                status="accepted",
                filled_quantity="0",
                average_fill_price=None,
                approver_user_id="user-1",
                submitted_at="not-a-datetime",
                reconciled_at=None,
            )

        with self.assertRaises(ValueError):
            DeploymentPaperOrderResponse(
                client_order_id="order-1",
                side="buy",
                notional="$1,000",
                status="accepted",
                filled_quantity="0",
                average_fill_price=None,
                approver_user_id="user-1",
                submitted_at="2026-08-26T00:00:00Z",
                reconciled_at=None,
                unexpected_field=True,
            )

    def _account_context(self) -> AccountContext:
        profile = current_user_profile()
        return AccountContext(
            actor=AuthContext(
                user_id="usr-admin",
                email="admin@stakes.example.com",
                role="authenticated",
                claims={"sub": "usr-admin"},
            ),
            profile=profile,
            platform_account=get_platform_account(self.account_id),
            roles=role_names_for_profile(profile),
            environment="test",
            connected_financial_account=None,
            request_id="test-request",
            correlation_id="test-correlation",
        )

    def _cycle(
        self,
        cycle_id: str,
        *,
        account_id: str | None = None,
        queued_at: str = "2026-05-13T15:45:00Z",
    ) -> AutomationCycleResponse:
        return AutomationCycleResponse(
            id=cycle_id,
            platform_account_id=account_id or self.account_id,
            automation_deployment_id="deployment-1",
            strategy_version_id="strategy-1",
            environment="paper",
            mode="automatic",
            schedule="daily market open",
            tick_window=f"window-{cycle_id}",
            idempotency_key=f"idempotency-{cycle_id}",
            status="completed",
            attempt=1,
            queued_at=queued_at,
            updated_at=queued_at,
        )

    def test_account_operations_endpoints_are_available(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        for path in [
            f"/accounts/{self.account_id}/jobs",
            f"/accounts/{self.account_id}/automation-cycles",
            f"/accounts/{self.account_id}/alerts",
            f"/accounts/{self.account_id}/deployments",
            f"/accounts/{self.account_id}/risk-checks",
            f"/accounts/{self.account_id}/provider-requests",
        ]:
            response = client.get(path)
            self.assertEqual(response.status_code, 200, path)
            if path.endswith("/automation-cycles"):
                body = response.json()
                self.assertIsInstance(body, list)
                paginated = client.get(f"{path}?limit=1")
                self.assertEqual(paginated.status_code, 200)
                self.assertIsInstance(paginated.json()["items"], list)
            else:
                self.assertIsInstance(response.json(), list)

    def test_automation_cycles_paginate_newest_first_and_isolate_accounts(self) -> None:
        store = MemoryOperationsStore()
        for index in range(5):
            queued_at = (
                datetime(2026, 5, 13, 15, 45, tzinfo=UTC) + timedelta(minutes=index)
            ).isoformat().replace("+00:00", "Z")
            store.automation_cycles[f"cycle-{index}"] = self._cycle(
                f"cycle-{index}",
                queued_at=queued_at,
            )
        store.automation_cycles["other-account-cycle"] = self._cycle(
            "other-account-cycle",
            account_id="7e15af42-8e5c-471f-bb25-8ef38cdd6887",
            queued_at="2026-05-13T16:00:00Z",
        )

        first_page = list_automation_cycles(self.account_id, limit=2, store=store)
        second_page = list_automation_cycles(
            self.account_id,
            limit=2,
            cursor=first_page.next_cursor,
            store=store,
        )
        third_page = list_automation_cycles(
            self.account_id,
            limit=2,
            cursor=second_page.next_cursor,
            store=store,
        )

        self.assertEqual(
            [cycle.id for cycle in first_page.items],
            ["cycle-4", "cycle-3"],
        )
        self.assertEqual(
            [cycle.id for cycle in second_page.items],
            ["cycle-2", "cycle-1"],
        )
        self.assertEqual([cycle.id for cycle in third_page.items], ["cycle-0"])
        self.assertTrue(first_page.has_more)
        self.assertTrue(second_page.has_more)
        self.assertFalse(third_page.has_more)
        self.assertIsNone(third_page.next_cursor)
        self.assertNotIn(
            "other-account-cycle",
            [
                cycle.id
                for cycle in first_page.items + second_page.items + third_page.items
            ],
        )

    def test_automation_cycles_reject_invalid_pagination(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        invalid_limit = client.get(
            f"/accounts/{self.account_id}/automation-cycles?limit=0"
        )
        invalid_cursor = client.get(
            f"/accounts/{self.account_id}/automation-cycles?cursor=invalid"
        )

        self.assertEqual(invalid_limit.status_code, 422)
        self.assertEqual(invalid_cursor.status_code, 400)

    def test_automation_cycles_default_limit_boundaries_and_empty_page(self) -> None:
        store = MemoryOperationsStore()
        for index in range(101):
            queued_at = (
                datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=index)
            ).isoformat().replace("+00:00", "Z")
            cycle = self._cycle(f"cycle-{index}", queued_at=queued_at)
            store.automation_cycles[cycle.id] = cycle

        default_page = list_automation_cycles(self.account_id, store=store)
        smallest_page = list_automation_cycles(self.account_id, limit=1, store=store)
        largest_page = list_automation_cycles(self.account_id, limit=100, store=store)
        oldest_cycle = store.automation_cycles["cycle-0"]
        empty_page = list_automation_cycles(
            self.account_id,
            cursor=_encode_automation_cycle_cursor(oldest_cycle),
            store=store,
        )

        self.assertEqual(len(default_page.items), 100)
        self.assertTrue(default_page.has_more)
        self.assertEqual(len(smallest_page.items), 1)
        self.assertEqual(len(largest_page.items), 100)
        self.assertEqual(len(empty_page.items), 0)
        self.assertFalse(empty_page.has_more)
        with self.assertRaises(HTTPException):
            list_automation_cycles(self.account_id, limit=101, store=store)

    def test_automation_cycles_cursor_handles_equal_timestamps(self) -> None:
        store = MemoryOperationsStore()
        timestamp = "2026-05-13T15:45:00Z"
        store.automation_cycles["tie-a"] = self._cycle("tie-a", queued_at=timestamp)
        store.automation_cycles["tie-b"] = self._cycle("tie-b", queued_at=timestamp)

        first_page = list_automation_cycles(self.account_id, limit=1, store=store)
        second_page = list_automation_cycles(
            self.account_id,
            limit=1,
            cursor=first_page.next_cursor,
            store=store,
        )

        self.assertEqual([cycle.id for cycle in first_page.items], ["tie-b"])
        self.assertEqual([cycle.id for cycle in second_page.items], ["tie-a"])

    def test_postgres_automation_cycle_pagination_uses_keyset_query(self) -> None:
        queued_at = datetime(2026, 5, 13, 15, 45, tzinfo=UTC)
        row = (
            "cycle-db",
            self.account_id,
            "deployment-1",
            "strategy-1",
            "paper",
            "automatic",
            "daily market open",
            "window-db",
            "idempotency-db",
            "completed",
            1,
            {},
            {},
            {},
            {},
            queued_at,
            None,
            None,
            queued_at,
        )
        cursor = _AutomationCycleCursor([row])
        store = PostgresOperationsStore("postgresql://db/stakes")

        with patch.object(
            store,
            "_connect",
            return_value=_AutomationCycleConnection(cursor),
        ):
            page = list_automation_cycles(self.account_id, limit=1, store=store)

        self.assertEqual([cycle.id for cycle in page.items], ["cycle-db"])
        self.assertIn("order by queued_at desc, id desc", cursor.query.lower())
        self.assertEqual(cursor.params[-1], 2)

    def test_jobs_include_progress_logs_and_result_summary(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(f"/accounts/{self.account_id}/jobs")

        self.assertEqual(response.status_code, 200)
        job = response.json()[1]
        self.assertEqual(job["status"], "running")
        self.assertGreater(job["progress_pct"], 0)
        self.assertIn("Materialized strategy project", " ".join(job["log_lines"]))
        self.assertEqual(job["result_summary"]["latest_stage"], "parse_results")

    def test_job_detail_route_returns_full_result_after_status(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})
        detail = JobDetailResponse(
            id="bt-aapl-1",
            platform_account_id=self.account_id,
            name="AAPL backtest",
            status="completed",
            updated_at="2026-12-09T12:30:00Z",
            progress_pct=100,
            result_summary={"symbol": "AAPL"},
            result={"backtest_id": "bt-aapl-1", "total_return_pct": 12.5},
        )

        with patch("app.routes.operations.get_job", return_value=detail):
            response = client.get(
                f"/accounts/{self.account_id}/jobs/bt-aapl-1"
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "completed")
        self.assertEqual(body["result"]["backtest_id"], "bt-aapl-1")
        self.assertEqual(body["result"]["total_return_pct"], 12.5)

    def test_jobs_include_completed_backtest_status_and_summary(self) -> None:
        result = run_single_stock_backtest(
            self.account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
            asset_gateway=StaticAlpacaAssetGateway(),
            gateway=StaticAlpacaHistoricalBarsGateway(),
        )

        with (
            patch("app.operations.get_platform_account"),
            patch("app.operations.is_demo_mode_enabled", return_value=False),
            patch(
                "app.operations.list_persisted_backtest_results", return_value=[result]
            ),
        ):
            jobs = list_jobs(self.account_id, store=MemoryOperationsStore())

        backtest_job = next(job for job in jobs if job.id == result.backtest_id)
        self.assertEqual(backtest_job.status, "completed")
        self.assertEqual(backtest_job.result_summary["symbol"], "AAPL")
        self.assertEqual(backtest_job.result_summary["start_date"], "2021-01-01")
        self.assertEqual(backtest_job.result_summary["end_date"], "2025-12-31")

    def test_job_detail_returns_saved_backtest_result(self) -> None:
        result = run_single_stock_backtest(
            self.account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
            asset_gateway=StaticAlpacaAssetGateway(),
            gateway=StaticAlpacaHistoricalBarsGateway(),
        )

        with (
            patch("app.operations.get_platform_account"),
            patch("app.operations.is_demo_mode_enabled", return_value=False),
            patch("app.operations.get_backtest_result", return_value=result),
        ):
            detail = get_job(
                self.account_id,
                result.backtest_id,
                store=MemoryOperationsStore(),
            )

        self.assertEqual(detail.status, "completed")
        self.assertEqual(detail.result["backtest_id"], result.backtest_id)
        self.assertEqual(detail.result["market_data_snapshot"]["timeframe"], "1Day")

    def test_non_demo_operations_do_not_return_fixture_jobs_or_deployments(
        self,
    ) -> None:
        with (
            patch.dict(
                "os.environ",
                {
                    "STAKES_AUTH_MODE": "supabase",
                    "STAKES_ENVIRONMENT": "production",
                    "STAKES_DEMO_MODE": "true",
                },
                clear=True,
            ),
            patch("app.operations.get_platform_account"),
            patch(
                "app.operations.default_operations_store",
                return_value=MemoryOperationsStore(),
            ),
            patch("app.operations.list_persisted_backtest_results", return_value=[]),
        ):
            self.assertEqual(list_jobs(self.account_id), [])
            self.assertEqual(list_deployments(self.account_id), [])

    def test_postgres_job_list_maps_worker_status_and_sanitizes_result(self) -> None:
        updated_at = datetime(2026, 12, 9, 12, 30, tzinfo=UTC)
        cursor = _WorkerJobsCursor(
            [
                (
                    "job-backtest-1",
                    self.account_id,
                    "backtest",
                    "succeeded",
                    updated_at,
                    {
                        "backtest_id": "bt-1",
                        "progress_pct": 100,
                        "api_key": "do-not-return",
                    },
                )
            ]
        )
        store = PostgresOperationsStore("postgresql://db/stakes")

        with patch.object(
            store,
            "_connect",
            return_value=_WorkerJobsConnection(cursor),
        ):
            jobs = store.list_worker_jobs(self.account_id)

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].status, "completed")
        self.assertEqual(jobs[0].name, "Backtest")
        self.assertEqual(jobs[0].progress_pct, 100)
        self.assertEqual(jobs[0].result_summary["backtest_id"], "bt-1")
        self.assertNotIn("do-not-return", str(jobs[0].result_summary))
        self.assertIn("where platform_account_id = %s", cursor.query.lower())
        self.assertEqual(cursor.params, (self.account_id,))

    def test_postgres_job_detail_returns_result_with_account_scope(self) -> None:
        updated_at = datetime(2026, 12, 9, 12, 30, tzinfo=UTC)
        cursor = _WorkerJobsCursor(
            [
                (
                    "job-backtest-1",
                    self.account_id,
                    "backtest",
                    "succeeded",
                    updated_at,
                    {"report": {"bars": 123}, "progress_pct": 100},
                )
            ]
        )
        store = PostgresOperationsStore("postgresql://db/stakes")

        with patch.object(
            store,
            "_connect",
            return_value=_WorkerJobsConnection(cursor),
        ):
            job = store.get_worker_job(self.account_id, "job-backtest-1")

        self.assertIsNotNone(job)
        assert job is not None
        self.assertEqual(job.status, "completed")
        self.assertEqual(job.result["report"], {"bars": 123})
        self.assertIn(
            "where platform_account_id = %s and id = %s", cursor.query.lower()
        )
        self.assertEqual(cursor.params, (self.account_id, "job-backtest-1"))

    def test_jobs_include_polymarket_worker_failure_summary(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(f"/accounts/{self.account_id}/jobs")

        self.assertEqual(response.status_code, 200)
        polymarket_jobs = [
            job for job in response.json() if job["id"].startswith("job-polymarket")
        ]
        self.assertEqual(len(polymarket_jobs), 1)
        job = polymarket_jobs[0]
        self.assertEqual(job["status"], "failed")
        self.assertEqual(job["progress_pct"], 100)
        self.assertIn("provider request", " ".join(job["log_lines"]).lower())
        self.assertEqual(job["result_summary"]["provider"], "POLYMARKET")
        self.assertEqual(job["result_summary"]["retry_count"], "0")
        self.assertEqual(job["result_summary"]["max_retries"], "0")
        self.assertEqual(
            job["result_summary"]["final_failure_reason"],
            "POLYMARKET_SYNC_DISABLED",
        )
        self.assertIn("idempotency_key", job["result_summary"])

    def test_risk_settings_and_retention_are_account_scoped(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        risk_response = client.get(f"/accounts/{self.account_id}/risk-policy")
        settings_response = client.get(f"/accounts/{self.account_id}/settings")
        retention_response = client.get(
            f"/accounts/{self.account_id}/retention-policy"
        )

        self.assertEqual(risk_response.status_code, 200)
        self.assertEqual(settings_response.status_code, 200)
        self.assertEqual(retention_response.status_code, 200)
        self.assertTrue(risk_response.json()["paper_only"])
        self.assertFalse(settings_response.json()["raw_debug_payloads_enabled"])
        self.assertTrue(retention_response.json()["full_historical_ohlcv_persisted"])

    def test_connected_account_positions_do_not_include_cash(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            f"/accounts/{self.account_id}/connected-accounts/cfa-paper-lab/positions"
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertGreater(len(body), 0)
        self.assertNotIn("CASH", [position["symbol"] for position in body])

    def test_provider_requests_do_not_expose_raw_payloads(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(f"/accounts/{self.account_id}/provider-requests")

        self.assertEqual(response.status_code, 200)
        self.assertGreater(len(response.json()), 0)
        self.assertTrue(
            all(not request["raw_payload_stored"] for request in response.json())
        )

    def test_backtest_provider_request_uses_snapshot_evidence(self) -> None:
        result = run_single_stock_backtest(
            self.account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
            asset_gateway=StaticAlpacaAssetGateway(),
            gateway=StaticAlpacaHistoricalBarsGateway(),
        )
        assert result.market_data_snapshot is not None

        with (
            patch(
                "app.operations.get_current_portfolio",
                return_value=sample_current_portfolio(self.account_id),
            ),
            patch("app.operations.list_backtest_results", return_value=[result]),
            patch("app.operations.list_audit_events", return_value=[]),
        ):
            requests = list_provider_requests(self.account_id)

        backtest_request = next(
            request for request in requests if request.endpoint_family == "market_data"
        )
        self.assertEqual(backtest_request.timeframe, result.timeframe)
        self.assertEqual(backtest_request.adjustment, result.adjustment)
        self.assertEqual(
            backtest_request.response_hash,
            result.market_data_snapshot.content_hash,
        )
        self.assertEqual(backtest_request.source, "static_fixture")

    def test_provider_requests_allow_account_without_portfolio(self) -> None:
        with (
            patch(
                "app.operations.get_current_portfolio",
                side_effect=HTTPException(
                    status_code=404,
                    detail="CONNECTED_ACCOUNT_NOT_FOUND",
                ),
            ),
            patch("app.operations.list_backtest_results", return_value=[]),
            patch("app.operations.list_audit_events", return_value=[]),
        ):
            requests = list_provider_requests(self.account_id)

        self.assertFalse(
            [request for request in requests if request.endpoint_family == "portfolio"]
        )

    def test_risk_checks_block_incomplete_portfolio(self) -> None:
        portfolio = sample_current_portfolio(self.account_id).model_copy(
            update={
                "freshness_status": "incomplete",
                "reconciliation_status": "unreconciled",
                "sync_status": "partial",
            }
        )

        with (
            patch("app.operations.get_current_portfolio", return_value=portfolio),
            patch("app.operations.list_portfolio_snapshots", return_value=[]),
        ):
            checks = list_risk_checks(self.account_id)

        portfolio_check = checks[0]
        self.assertEqual(portfolio_check.status, "blocked")
        self.assertEqual(
            portfolio_check.reason_codes,
            [
                "PORTFOLIO_DATA_NOT_FRESH",
                "PORTFOLIO_UNRECONCILED",
                "PORTFOLIO_SYNC_NOT_COMPLETE",
            ],
        )

    def test_provider_requests_include_polymarket_metadata_only_rows(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(f"/accounts/{self.account_id}/provider-requests")

        self.assertEqual(response.status_code, 200)
        polymarket_requests = [
            request
            for request in response.json()
            if request["provider"] == "POLYMARKET"
        ]
        self.assertEqual(len(polymarket_requests), 3)
        self.assertEqual(
            {request["endpoint_family"] for request in polymarket_requests},
            {
                "prediction_market_data",
                "prediction_market_orderbook",
                "prediction_market_real_execution",
            },
        )
        self.assertTrue(
            all(
                "PROVIDER_REQUEST_NOT_ATTEMPTED"
                in request["missing_data_flags"]
                for request in polymarket_requests
            )
        )
        self.assertTrue(
            all(not request["raw_payload_stored"] for request in polymarket_requests)
        )
        blocked_requests = [
            request
            for request in polymarket_requests
            if request["endpoint_family"] == "prediction_market_real_execution"
        ]
        self.assertEqual(len(blocked_requests), 1)
        self.assertEqual(blocked_requests[0]["error"], "REAL_EXECUTION_DISABLED")
        self.assertIn(
            "GEOBLOCK_NOT_CHECKED",
            blocked_requests[0]["missing_data_flags"],
        )
        self.assertIn(
            "POLYMARKET_FAILURE_CATEGORY_EXECUTION_BLOCKED",
            blocked_requests[0]["missing_data_flags"],
        )
        static_fallback_requests = [
            request
            for request in polymarket_requests
            if request["endpoint_family"]
            in {"prediction_market_data", "prediction_market_orderbook"}
        ]
        self.assertEqual(len(static_fallback_requests), 2)
        self.assertTrue(
            all(
                "POLYMARKET_FAILURE_CATEGORY_STATIC_FALLBACK"
                in request["missing_data_flags"]
                for request in static_fallback_requests
            )
        )

    def test_deployments_show_paused_when_kill_switch_is_armed(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            "/accounts/7e15af42-8e5c-471f-bb25-8ef38cdd6887/deployments"
        )

        self.assertEqual(response.status_code, 200)
        deployment = response.json()[0]
        self.assertEqual(deployment["status"], "paused")
        self.assertEqual(deployment["next_run"], "blocked by kill switch")
        self.assertIn("KILL_SWITCH_ACTIVE", deployment["rejection_reasons"])

    def test_deployments_include_automation_controls(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(f"/accounts/{self.account_id}/deployments")

        self.assertEqual(response.status_code, 200)
        deployment = response.json()[0]
        self.assertEqual(deployment["strategy_version_id"], "strat-aapl-cash-v1")
        self.assertEqual(deployment["environment"], "paper")
        self.assertEqual(deployment["mode"], "supervised")
        self.assertEqual(deployment["schedule"], "manual")
        self.assertEqual(deployment["caps"]["max_daily_orders"], 1)

    def test_create_deployment_persists_schedule_mode_status_caps(self) -> None:
        store = MemoryOperationsStore()
        request = CreateDeploymentRequest(
            strategy_version_id="strat-aapl-cash-v1",
            strategy_name="AAPL vs Cash Momentum",
            strategy_version="v1",
            mode="automatic",
            schedule="daily market open",
            caps=DeploymentCapsResponse(
                max_notional_per_order=25_000,
                max_daily_notional=50_000,
                max_daily_orders=2,
            ),
        )

        created = create_automation_deployment(
            self.account_id,
            request,
            account_context=self._account_context(),
            approved_by_user_id="usr-admin",
            store=store,
        )
        listed = store.list_deployments(self.account_id)

        self.assertEqual(created.status, "ready")
        self.assertEqual(listed[0].strategy_version_id, "strat-aapl-cash-v1")
        self.assertEqual(listed[0].mode, "automatic")
        self.assertEqual(listed[0].schedule, "daily market open")
        self.assertEqual(listed[0].caps.max_notional_per_order, 25_000)
        self.assertEqual(listed[0].approved_by_user_id, "usr-admin")

    def test_create_deployment_endpoint_persists_controls(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/7e15af42-8e5c-471f-bb25-8ef38cdd6887/deployments",
            json={
                "strategy_version_id": "strat-spy-cash-v2",
                "strategy_name": "SPY Cash Defense",
                "strategy_version": "v2",
                "mode": "automatic",
                "schedule": "daily market open",
                "caps": {
                    "max_notional_per_order": 20_000,
                    "max_daily_notional": 40_000,
                    "max_daily_orders": 2,
                },
            },
        )

        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body["strategy_version_id"], "strat-spy-cash-v2")
        self.assertEqual(body["mode"], "automatic")
        self.assertEqual(body["schedule"], "daily market open")
        self.assertEqual(body["status"], "paused")
        self.assertEqual(body["next_run"], "blocked by kill switch")
        self.assertEqual(body["caps"]["max_notional_per_order"], 20_000)
        self.assertEqual(body["approved_by_user_id"], "usr-admin")

    def test_live_running_deployment_requires_pilot_enrollment(self) -> None:
        reset_pilot_enrollment_store()

        connected_account = ConnectedAccountResponse(
            id="cfa-live-1",
            platform_account_id=self.account_id,
            provider="Alpaca",
            nickname="Live Alpaca",
            kind="live_executable",
            equity=100_000,
            cash=100_000,
            buying_power=100_000,
            freshness="fresh",
            reconciliation_status="reconciled",
            sync_status="synced",
            request_metadata=[],
        )

        with patch(
            "app.operations.list_connected_account_summaries",
            return_value=[connected_account],
        ):
            with self.assertRaisesRegex(HTTPException, "PILOT_ACTION_BLOCKED"):
                create_automation_deployment(
                    self.account_id,
                    CreateDeploymentRequest(
                        strategy_version_id="strat-aapl-cash-v1",
                        strategy_name="AAPL vs Cash Momentum",
                        connected_financial_account_id="cfa-live-1",
                        environment="live",
                        status="running",
                    ),
                    account_context=self._account_context(),
                    store=MemoryOperationsStore(),
                )

    def test_deployment_rejects_connected_account_environment_mismatch(self) -> None:
        connected_account = ConnectedAccountResponse(
            id="cfa-live-read-only",
            platform_account_id=self.account_id,
            provider="Charles Schwab",
            nickname="Schwab Read Only",
            kind="live_read_only",
            equity=100_000,
            cash=100_000,
            buying_power=100_000,
            freshness="fresh",
            reconciliation_status="reconciled",
            sync_status="synced",
            request_metadata=[],
        )
        store = MemoryOperationsStore()

        with patch(
            "app.operations.list_connected_account_summaries",
            return_value=[connected_account],
        ):
            with self.assertRaisesRegex(
                HTTPException,
                "DEPLOYMENT_CONNECTED_ACCOUNT_ENVIRONMENT_MISMATCH",
            ):
                create_automation_deployment(
                    self.account_id,
                    CreateDeploymentRequest(
                        strategy_version_id="strat-aapl-cash-v1",
                        strategy_name="AAPL vs Cash Momentum",
                        connected_financial_account_id=connected_account.id,
                    ),
                    account_context=self._account_context(),
                    store=store,
                )

        self.assertEqual(store.list_deployments(self.account_id), [])

    def test_live_running_implicit_paper_account_rejected_before_pilot(self) -> None:
        paper_account = ConnectedAccountResponse(
            id="cfa-paper-default",
            platform_account_id=self.account_id,
            provider="Alpaca",
            nickname="Paper Alpaca",
            kind="paper",
            equity=100_000,
            cash=100_000,
            buying_power=100_000,
            freshness="fresh",
            reconciliation_status="reconciled",
            sync_status="synced",
            request_metadata=[],
        )

        with patch(
            "app.operations.list_connected_account_summaries",
            return_value=[paper_account],
        ):
            with self.assertRaisesRegex(
                HTTPException,
                "DEPLOYMENT_CONNECTED_ACCOUNT_ENVIRONMENT_MISMATCH",
            ):
                create_automation_deployment(
                    self.account_id,
                    CreateDeploymentRequest(
                        strategy_version_id="strat-aapl-cash-v1",
                        strategy_name="AAPL vs Cash Momentum",
                        connected_account_name="Paper Alpaca",
                        environment="live",
                        status="running",
                    ),
                    account_context=self._account_context(),
                    store=MemoryOperationsStore(),
                )

    def test_settings_patch_persists_and_updates_risk_policy(self) -> None:
        store = MemoryOperationsStore()

        updated = update_account_settings(
            self.account_id,
            AccountSettingsUpdateRequest(
                risk_settings={
                    "maxStrategyAllocation": "18%",
                    "minCashBuffer": "7%",
                },
                confidence_thresholds={"paperPreview": "55"},
                cache_ttls={"marketData": "10 minutes"},
                raw_debug_payloads_enabled=True,
            ),
            store=store,
        )
        fetched = get_account_settings(self.account_id, store=store)
        risk_policy = get_risk_policy(self.account_id, store=store)

        self.assertEqual(updated.risk_settings["maxStrategyAllocation"], "10%")
        self.assertEqual(fetched.cache_ttls["marketData"], "10 minutes")
        self.assertTrue(fetched.raw_debug_payloads_enabled)
        self.assertEqual(risk_policy.max_strategy_allocation_pct, 10)
        self.assertEqual(risk_policy.cash_buffer_pct, 7)
        self.assertEqual(risk_policy.confidence_threshold, 55)

    def test_supported_strategy_symbols_patch_normalizes_and_persists(self) -> None:
        store = MemoryOperationsStore()

        updated = update_supported_strategy_symbols(
            self.account_id,
            SupportedStrategySymbolsUpdateRequest(
                symbols=["tqqq", "SQQQ", "tqqq"],
            ),
            store=store,
        )
        fetched = get_supported_strategy_symbols(self.account_id, store=store)
        settings = get_account_settings(self.account_id, store=store)

        self.assertEqual(updated.symbols, ["TQQQ", "SQQQ"])
        self.assertEqual(fetched.symbols, ["TQQQ", "SQQQ"])
        self.assertIn("AAPL", fetched.fallback_symbols)
        self.assertEqual(settings.supported_strategy_symbols, ["TQQQ", "SQQQ"])

    def test_supported_strategy_symbols_patch_rejects_invalid_symbols(self) -> None:
        store = MemoryOperationsStore()

        with self.assertRaises(HTTPException) as context:
            update_supported_strategy_symbols(
                self.account_id,
                SupportedStrategySymbolsUpdateRequest(
                    symbols=["TQQQ", "BTC/USD"],
                ),
                store=store,
            )

        self.assertEqual(context.exception.status_code, 422)
        self.assertEqual(
            context.exception.detail["code"],
            "SUPPORTED_STRATEGY_SYMBOL_INVALID",
        )
        self.assertEqual(
            get_account_settings(
                self.account_id,
                store=store,
            ).supported_strategy_symbols,
            [],
        )

    def test_supported_strategy_symbols_patch_rejects_provider_invalid_symbol(
        self,
    ) -> None:
        store = MemoryOperationsStore()
        gateway = object()

        with (
            patch("app.operations.default_alpaca_asset_gateway", return_value=gateway),
            patch(
                "app.operations.validate_tradable_alpaca_asset",
                side_effect=HTTPException(
                    status_code=422,
                    detail={
                        "code": "ASSET_NOT_FOUND",
                        "provider": "ALPACA",
                        "symbol": "ZZZZZ",
                        "message": (
                            "ZZZZZ was not found as a tradable Alpaca paper "
                            "equity or ETF."
                        ),
                    },
                ),
            ),
        ):
            with self.assertRaises(HTTPException) as context:
                update_supported_strategy_symbols(
                    self.account_id,
                    SupportedStrategySymbolsUpdateRequest(symbols=["ZZZZZ"]),
                    store=store,
                )

        self.assertEqual(context.exception.status_code, 422)
        self.assertEqual(context.exception.detail["code"], "ASSET_NOT_FOUND")
        self.assertEqual(
            get_account_settings(
                self.account_id,
                store=store,
            ).supported_strategy_symbols,
            [],
        )

    def test_supported_strategy_symbols_endpoint(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})
        account_id = "7e15af42-8e5c-471f-bb25-8ef38cdd6887"

        response = client.patch(
            f"/accounts/{account_id}/supported-strategy-symbols",
            json={"symbols": ["TQQQ", "SQQQ"]},
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["symbols"], ["TQQQ", "SQQQ"])
        self.assertIn("AAPL", body["fallback_symbols"])

    def test_supported_strategy_symbols_endpoint_rejects_invalid_symbols(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})
        account_id = "7e15af42-8e5c-471f-bb25-8ef38cdd6887"

        response = client.patch(
            f"/accounts/{account_id}/supported-strategy-symbols",
            json={"symbols": ["TQQQ", "BTC/USD"]},
        )

        self.assertEqual(response.status_code, 422)
        body = response.json()
        self.assertEqual(body["detail"]["code"], "SUPPORTED_STRATEGY_SYMBOL_INVALID")
        self.assertIn("Invalid symbol: BTC/USD", body["detail"]["message"])

    def test_retention_patch_persists_updated_policy(self) -> None:
        store = MemoryOperationsStore()

        updated = update_retention_policy(
            self.account_id,
            RetentionPolicyUpdateRequest(
                audit_events_days=730,
                raw_debug_payloads_enabled=True,
            ),
            store=store,
        )
        fetched = get_retention_policy(self.account_id, store=store)

        self.assertEqual(updated.audit_events_days, 730)
        self.assertTrue(fetched.raw_debug_payloads_enabled)
        self.assertEqual(fetched.decision_runs_days, 90)

    def test_postgres_store_writes_settings_risk_and_retention(self) -> None:
        state: dict[str, object] = {
            "deployments": {},
            "settings": {},
            "risk": {},
            "retention": {},
        }
        store = PostgresOperationsStore("postgresql://db/stakes")
        deployment = create_automation_deployment(
            self.account_id,
            CreateDeploymentRequest(
                strategy_version_id="strat-aapl-cash-v1",
                strategy_name="AAPL vs Cash Momentum",
            ),
            account_context=self._account_context(),
            store=MemoryOperationsStore(),
        )
        settings_response = get_account_settings(
            self.account_id,
            store=MemoryOperationsStore(),
        )
        risk_response = get_risk_policy(self.account_id, store=MemoryOperationsStore())
        retention_response = get_retention_policy(
            self.account_id,
            store=MemoryOperationsStore(),
        )

        with patch("app.operations.psycopg.connect", _connect_stub(state)):
            store.upsert_deployment(deployment)
            store.upsert_account_settings(settings_response)
            store.upsert_risk_policy(risk_response)
            store.upsert_retention_policy(retention_response)

            self.assertEqual(
                store.list_deployments(self.account_id)[0].strategy_version_id,
                "strat-aapl-cash-v1",
            )
            self.assertEqual(
                store.get_account_settings(self.account_id).platform_account_id,
                self.account_id,
            )
            self.assertEqual(
                store.get_risk_policy(self.account_id).platform_account_id,
                self.account_id,
            )
            self.assertEqual(
                store.get_retention_policy(self.account_id).platform_account_id,
                self.account_id,
            )
            self.assertEqual(
                state["retention"][(self.account_id, "portfolio_snapshot_history")][
                    "portfolio_snapshot_history_days"
                ],
                730,
            )


class _AutomationCycleCursor:
    def __init__(self, rows: list[tuple[object, ...]]) -> None:
        self.rows = rows
        self.query = ""
        self.params: object = None

    def __enter__(self) -> "_AutomationCycleCursor":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, query: str, params: object = None) -> None:
        self.query = query
        self.params = params

    def fetchall(self) -> list[tuple[object, ...]]:
        return self.rows

    def fetchone(self) -> tuple[object, ...] | None:
        return self.rows[0] if self.rows else None


class _AutomationCycleConnection:
    def __init__(self, cursor: _AutomationCycleCursor) -> None:
        self._cursor = cursor

    def __enter__(self) -> "_AutomationCycleConnection":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def cursor(self) -> _AutomationCycleCursor:
        return self._cursor


class _WorkerJobsCursor:
    def __init__(self, rows: list[tuple[object, ...]]) -> None:
        self.rows = rows
        self.query = ""
        self.params: object = None

    def __enter__(self) -> "_WorkerJobsCursor":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, query: str, params: object = None) -> None:
        self.query = query
        self.params = params

    def fetchone(self) -> tuple[object, ...] | None:
        return self.rows[0] if self.rows else None

    def fetchall(self) -> list[tuple[object, ...]]:
        return self.rows


class _WorkerJobsConnection:
    def __init__(self, cursor: _WorkerJobsCursor) -> None:
        self._cursor = cursor

    def __enter__(self) -> "_WorkerJobsConnection":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def cursor(self) -> _WorkerJobsCursor:
        return self._cursor


class _CursorStub:
    def __init__(self, state: dict[str, object]) -> None:
        self.state = state
        self._row: tuple[dict[str, object]] | None = None
        self._rows: list[tuple[dict[str, object]]] = []

    def __enter__(self) -> "_CursorStub":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, query: str, params: object = None) -> None:
        normalized = " ".join(query.lower().split())
        if normalized.startswith("insert into automation_deployments"):
            self.state["deployments"][params["id"]] = params["deployment_config"].obj
            self._row = None
            self._rows = []
            return

        if normalized.startswith("insert into account_settings"):
            self.state["settings"][params[1]] = params[4].obj
            self._row = None
            self._rows = []
            return

        if normalized.startswith("insert into risk_policy_versions"):
            self.state["risk"][params[1]] = params[6].obj
            self._row = None
            self._rows = []
            return

        if normalized.startswith("insert into retention_policies"):
            self.state["retention"][(params[1], params[4])] = params[7].obj
            self._row = None
            self._rows = []
            return

        if normalized.startswith(
            "select connected_broker_account_id, deployment_config"
        ):
            self._rows = [
                (payload.get("connected_financial_account_id"), payload)
                for payload in self.state["deployments"].values()
                if payload["platform_account_id"] == params[0]
            ]
            self._row = None
            return

        if normalized.startswith("select settings"):
            payload = self.state["settings"].get(params[0])
            self._row = (payload,) if payload is not None else None
            self._rows = []
            return

        if (
            normalized.startswith("select policy")
            and "risk_policy_versions" in normalized
        ):
            payload = self.state["risk"].get(params[0])
            self._row = (payload,) if payload is not None else None
            self._rows = []
            return

        if (
            normalized.startswith("select policy")
            and "retention_policies" in normalized
        ):
            payload = self.state["retention"].get((params[0], "account_retention"))
            self._row = (payload,) if payload is not None else None
            self._rows = []

    def fetchone(self) -> tuple[dict[str, object]] | None:
        return self._row

    def fetchall(self) -> list[tuple[dict[str, object]]]:
        return self._rows


class _ConnectionStub:
    def __init__(self, state: dict[str, object]) -> None:
        self.state = state

    def __enter__(self) -> "_ConnectionStub":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def cursor(self) -> _CursorStub:
        return _CursorStub(self.state)


def _connect_stub(state: dict[str, object]):
    def connect(*_args: object, **_kwargs: object) -> _ConnectionStub:
        return _ConnectionStub(state)

    return connect
