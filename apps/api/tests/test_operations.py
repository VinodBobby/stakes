import unittest
from unittest.mock import patch

from app.main import app
from app.operations import (
    MemoryOperationsStore,
    PostgresOperationsStore,
    get_account_settings,
    get_retention_policy,
    get_risk_policy,
    update_account_settings,
    update_retention_policy,
)
from app.schemas import AccountSettingsUpdateRequest, RetentionPolicyUpdateRequest
from fastapi.testclient import TestClient


class OperationsTests(unittest.TestCase):
    account_id = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"

    def test_account_operations_endpoints_are_available(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        for path in [
            f"/accounts/{self.account_id}/jobs",
            f"/accounts/{self.account_id}/alerts",
            f"/accounts/{self.account_id}/deployments",
            f"/accounts/{self.account_id}/risk-checks",
            f"/accounts/{self.account_id}/provider-requests",
        ]:
            response = client.get(path)
            self.assertEqual(response.status_code, 200, path)
            self.assertIsInstance(response.json(), list)

    def test_jobs_include_progress_logs_and_result_summary(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(f"/accounts/{self.account_id}/jobs")

        self.assertEqual(response.status_code, 200)
        job = response.json()[1]
        self.assertEqual(job["status"], "running")
        self.assertGreater(job["progress_pct"], 0)
        self.assertIn("Materialized strategy project", " ".join(job["log_lines"]))
        self.assertEqual(job["result_summary"]["latest_stage"], "parse_results")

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
        self.assertFalse(retention_response.json()["full_historical_ohlcv_persisted"])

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

        self.assertEqual(updated.risk_settings["maxStrategyAllocation"], "18%")
        self.assertEqual(fetched.cache_ttls["marketData"], "10 minutes")
        self.assertTrue(fetched.raw_debug_payloads_enabled)
        self.assertEqual(risk_policy.max_strategy_allocation_pct, 18)
        self.assertEqual(risk_policy.cash_buffer_pct, 7)
        self.assertEqual(risk_policy.confidence_threshold, 55)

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
        state: dict[str, object] = {"settings": {}, "risk": {}, "retention": {}}
        store = PostgresOperationsStore("postgresql://db/stakes")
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
            store.upsert_account_settings(settings_response)
            store.upsert_risk_policy(risk_response)
            store.upsert_retention_policy(retention_response)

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


class _CursorStub:
    def __init__(self, state: dict[str, object]) -> None:
        self.state = state
        self._row: tuple[dict[str, object]] | None = None

    def __enter__(self) -> "_CursorStub":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, query: str, params: object = None) -> None:
        normalized = " ".join(query.lower().split())
        if normalized.startswith("insert into account_settings"):
            self.state["settings"][params[1]] = params[4].obj
            self._row = None
            return

        if normalized.startswith("insert into risk_policy_versions"):
            self.state["risk"][params[1]] = params[6].obj
            self._row = None
            return

        if normalized.startswith("insert into retention_policies"):
            self.state["retention"][params[1]] = params[7].obj
            self._row = None
            return

        if normalized.startswith("select settings"):
            payload = self.state["settings"].get(params[0])
            self._row = (payload,) if payload is not None else None
            return

        if (
            normalized.startswith("select policy")
            and "risk_policy_versions" in normalized
        ):
            payload = self.state["risk"].get(params[0])
            self._row = (payload,) if payload is not None else None
            return

        if (
            normalized.startswith("select policy")
            and "retention_policies" in normalized
        ):
            payload = self.state["retention"].get(params[0])
            self._row = (payload,) if payload is not None else None

    def fetchone(self) -> tuple[dict[str, object]] | None:
        return self._row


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
