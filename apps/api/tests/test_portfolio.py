import unittest
from datetime import UTC, datetime, timedelta
from threading import Event, Thread
from unittest.mock import patch

from app.alpaca import (
    AlpacaAccountActivityRecord,
    AlpacaAccountRecord,
    AlpacaOrderRecord,
    AlpacaPositionRecord,
    StaticAlpacaPortfolioGateway,
)
from app.main import app
from app.portfolio import (
    MemoryPortfolioSnapshotStore,
    PortfolioPosition,
    PostgresPortfolioSnapshotStore,
    build_portfolio_snapshot,
    get_current_portfolio,
    maintain_portfolio_snapshot_history,
    refresh_alpaca_portfolio,
    refresh_broker_credential_portfolio,
    refresh_schwab_portfolio,
)
from app.schemas import (
    PortfolioSnapshotHistoryPageResponse,
    PortfolioSnapshotMaintenanceResponse,
    PortfolioSnapshotResponse,
    ProviderRequestMetadataResponse,
    RetentionPolicyResponse,
    UserProfileResponse,
)
from app.schwab import SchwabAccountRecord, SchwabOAuthTokens, SchwabPositionRecord
from app.supabase_broker_credentials import BrokerCredentialSecretMaterial
from fastapi import HTTPException
from fastapi.testclient import TestClient

PROFILE = UserProfileResponse(
    user_id="00000000-0000-0000-0000-000000000001",
    email="operator@example.com",
    display_name="Operator",
    profile_type="admin",
    status="active",
    assigned_platform_account_id=None,
    accessible_platform_account_ids=["6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"],
    allowed_actions=[],
    restricted_actions=[],
    last_login_at="2026-05-27T04:00:00Z",
)


class PortfolioTests(unittest.TestCase):
    def test_current_portfolio_includes_cash_as_holding(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/portfolio/current"
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(
            body["platform_account_id"], "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        )
        self.assertEqual(body["stock_market_value"], 195220)
        self.assertEqual(body["cash_balance"], 53400)
        self.assertEqual(body["reconciliation_status"], "reconciled")
        self.assertEqual(
            [metadata["endpoint"] for metadata in body["request_metadata"]],
            [
                "/v2/account",
                "/v2/positions",
                "/v2/orders",
                "/v2/account/activities",
            ],
        )
        self.assertFalse(body["request_metadata"][0]["raw_payload_stored"])
        self.assertIn(
            {
                "holding_type": "cash",
                "symbol": "CASH",
                "quantity": None,
                "market_value": 53400,
                "allocation_pct": 21.48,
                "average_entry_price": None,
                "data_status": "fresh",
            },
            body["holdings"],
        )
        allocation_total = sum(
            holding["allocation_pct"] for holding in body["holdings"]
        )
        self.assertAlmostEqual(allocation_total, 100, places=2)

    def test_portfolio_snapshot_flags_unreconciled_totals(self) -> None:
        snapshot = build_portfolio_snapshot(
            platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            connected_financial_account_id="connected-account-id",
            provider_environment="paper",
            total_equity=100000,
            cash_balance=25000,
            positions=[PortfolioPosition("SPY", 100, 60000)],
            as_of=datetime(2026, 5, 13, 14, 0, tzinfo=UTC),
        )

        self.assertEqual(snapshot.reconciliation_status, "unreconciled")
        self.assertEqual(snapshot.warnings, ["PORTFOLIO_TOTAL_UNRECONCILED"])

    def test_refresh_alpaca_portfolio_normalizes_paper_account(self) -> None:
        snapshot = refresh_alpaca_portfolio(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            "cfa-paper-lab",
        )

        self.assertEqual(snapshot.provider, "Alpaca")
        self.assertEqual(snapshot.provider_environment, "paper")
        self.assertEqual(snapshot.source, "alpaca_account_sync")
        self.assertEqual(snapshot.total_equity, 248620)
        self.assertEqual(snapshot.stock_market_value, 195220)
        self.assertEqual(snapshot.cash_balance, 53400)
        self.assertEqual(snapshot.freshness_status, "fresh")
        self.assertEqual(snapshot.reconciliation_status, "reconciled")
        self.assertEqual(
            [metadata.request_id for metadata in snapshot.request_metadata],
            [
                "alpaca-account-paper-cfa-paper-lab",
                "alpaca-positions-paper-cfa-paper-lab",
                "alpaca-orders-paper-cfa-paper-lab",
                "alpaca-activities-paper-cfa-paper-lab",
            ],
        )
        self.assertNotIn("secret", snapshot.model_dump_json().lower())

    def test_refresh_endpoint_returns_normalized_snapshot(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/connected-accounts/cfa-paper-lab/sync",
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["connected_financial_account_id"], "cfa-paper-lab")
        self.assertEqual(body["freshness_status"], "fresh")
        self.assertEqual(body["reconciliation_status"], "reconciled")
        self.assertIn(
            {
                "holding_type": "cash",
                "symbol": "CASH",
                "quantity": None,
                "market_value": 53400,
                "allocation_pct": 21.48,
                "average_entry_price": None,
                "data_status": "fresh",
            },
            body["holdings"],
        )

    def test_refresh_endpoint_rejects_unknown_connected_account(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/connected-accounts/unknown/sync",
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"], "CONNECTED_ACCOUNT_NOT_FOUND")

    def test_current_portfolio_rejects_unknown_explicit_connected_account(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/portfolio/current",
            params={"connected_financial_account_id": "unknown"},
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"], "CONNECTED_ACCOUNT_NOT_FOUND")

    def test_refresh_marks_stale_and_unreconciled_state(self) -> None:
        gateway = StaticAlpacaPortfolioGateway(
            accounts={
                "cfa-stale": AlpacaAccountRecord(
                    account_id="cfa-stale",
                    currency="USD",
                    equity=100000,
                    cash=25000,
                    buying_power=50000,
                    status="ACTIVE",
                )
            },
            positions={
                "cfa-stale": [
                    AlpacaPositionRecord(
                        symbol="SPY",
                        quantity=100,
                        market_value=60000,
                        average_entry_price=600,
                        data_status="stale",
                    )
                ]
            },
        )

        snapshot = refresh_alpaca_portfolio(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            "cfa-stale",
            gateway=gateway,
        )

        self.assertEqual(snapshot.freshness_status, "stale")
        self.assertEqual(snapshot.reconciliation_status, "unreconciled")
        self.assertEqual(
            snapshot.warnings,
            [
                "PORTFOLIO_TOTAL_UNRECONCILED",
                "LOCAL_DEMO_DATA",
                "PORTFOLIO_DATA_NOT_FRESH",
            ],
        )

    def test_refresh_persists_orders_and_is_idempotent(self) -> None:
        store = MemoryPortfolioSnapshotStore()
        order = AlpacaOrderRecord(
            provider_order_id="order-001",
            client_order_id="client-001",
            symbol="SPY",
            side="buy",
            notional=2500,
            quantity=4,
            filled_quantity=4,
            filled_average_price=625,
            status="filled",
            submitted_at="2026-08-18T15:00:00Z",
            filled_at="2026-08-18T15:00:02Z",
        )
        gateway = StaticAlpacaPortfolioGateway(
            accounts={
                "cfa-durable": AlpacaAccountRecord(
                    account_id="cfa-durable",
                    currency="USD",
                    equity=248620,
                    cash=53400,
                    buying_power=106800,
                    status="ACTIVE",
                )
            },
            orders={"cfa-durable": [order]},
            activities={
                "cfa-durable": [
                    AlpacaAccountActivityRecord(
                        source_id="fee-001",
                        evidence_type="fee",
                        provider_activity_type="FEE",
                        source_timestamp="2026-08-18T15:00:03Z",
                        amount=1.25,
                    )
                ]
            },
        )

        first = refresh_alpaca_portfolio(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            "cfa-durable",
            gateway=gateway,
            store=store,
        )
        second = refresh_alpaca_portfolio(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            "cfa-durable",
            gateway=gateway,
            store=store,
        )

        self.assertEqual(first.id, second.id)
        self.assertEqual(len(store.list_snapshots(first.platform_account_id)), 1)
        self.assertEqual(second.orders[0].provider_order_id, "order-001")
        self.assertEqual(second.orders[0].filled.filled_quantity, 4)
        self.assertEqual(first.transaction_evidence_status, "complete")
        self.assertEqual(first.transaction_evidence[0].source_id, "fee-001")
        self.assertEqual(first.transaction_evidence[0].amount, 1.25)
        account = store.list_connected_accounts(first.platform_account_id)[0]
        self.assertEqual(account.provider_account_id, "cfa-durable")
        self.assertIn("orders_read", account.capabilities)
        self.assertIsNotNone(account.last_successful_refresh_at)

    def test_refresh_reuses_last_successful_activity_watermark_after_failure(
        self,
    ) -> None:
        class ActivityRecoveryGateway(StaticAlpacaPortfolioGateway):
            def __init__(self) -> None:
                super().__init__(
                    accounts={
                        "cfa-watermark": AlpacaAccountRecord(
                            account_id="cfa-watermark",
                            currency="USD",
                            equity=100,
                            cash=100,
                            buying_power=100,
                            status="ACTIVE",
                        )
                    },
                    positions={"cfa-watermark": []},
                    orders={"cfa-watermark": []},
                    activities={"cfa-watermark": []},
                )
                self.activity_afters: list[str | None] = []
                self.fail_activities = False

            def fetch_activities(
                self,
                connected_financial_account_id: str,
                *,
                after: str | None = None,
                until: str | None = None,
                mode: str = "paper",
            ):
                self.activity_afters.append(after)
                if self.fail_activities:
                    raise RuntimeError("activity provider unavailable")
                return super().fetch_activities(
                    connected_financial_account_id,
                    after=after,
                    until=until,
                    mode=mode,
                )

        store = MemoryPortfolioSnapshotStore()
        gateway = ActivityRecoveryGateway()
        first = refresh_alpaca_portfolio(
            PROFILE.accessible_platform_account_ids[0],
            "cfa-watermark",
            gateway=gateway,
            store=store,
        )
        gateway.fail_activities = True
        failed = refresh_alpaca_portfolio(
            PROFILE.accessible_platform_account_ids[0],
            "cfa-watermark",
            gateway=gateway,
            store=store,
        )
        gateway.fail_activities = False
        recovered = refresh_alpaca_portfolio(
            PROFILE.accessible_platform_account_ids[0],
            "cfa-watermark",
            gateway=gateway,
            store=store,
        )

        self.assertEqual(gateway.activity_afters[0], None)
        self.assertEqual(
            datetime.fromisoformat(gateway.activity_afters[1].replace("Z", "+00:00")),
            datetime.fromisoformat(
                first.transaction_evidence_watermark.replace("Z", "+00:00")
            ) - timedelta(days=1),
        )
        self.assertEqual(
            failed.transaction_evidence_watermark,
            first.transaction_evidence_watermark,
        )
        self.assertEqual(
            datetime.fromisoformat(gateway.activity_afters[2].replace("Z", "+00:00")),
            datetime.fromisoformat(
                first.transaction_evidence_watermark.replace("Z", "+00:00")
            ) - timedelta(days=1),
        )
        self.assertNotEqual(
            recovered.transaction_evidence_watermark,
            failed.transaction_evidence_watermark,
        )

    def test_refresh_merges_cumulative_provider_transaction_evidence(self) -> None:
        first_activity = AlpacaAccountActivityRecord(
            source_id="fill-cumulative-001",
            evidence_type="fill",
            provider_activity_type="FILL",
            source_timestamp="2026-08-20T15:00:00Z",
            symbol="SPY",
            side="buy",
            quantity=1,
            unit_price=600,
            order_id="provider-order-001",
        )
        second_activity = AlpacaAccountActivityRecord(
            source_id="fill-cumulative-002",
            evidence_type="fill",
            provider_activity_type="FILL",
            source_timestamp="2026-08-21T15:00:00Z",
            symbol="SPY",
            side="sell",
            quantity=1,
            unit_price=610,
            order_id="provider-order-002",
        )

        class CumulativeActivityGateway(StaticAlpacaPortfolioGateway):
            def __init__(self) -> None:
                super().__init__(
                    accounts={
                        "cfa-cumulative": AlpacaAccountRecord(
                            account_id="cfa-cumulative",
                            currency="USD",
                            equity=100,
                            cash=100,
                            buying_power=100,
                            status="ACTIVE",
                        )
                    },
                    positions={"cfa-cumulative": []},
                    orders={"cfa-cumulative": []},
                )
                self.responses = [[first_activity], [second_activity]]
                self.activity_afters: list[str | None] = []

            def fetch_activities(
                self,
                connected_financial_account_id: str,
                *,
                after: str | None = None,
                until: str | None = None,
                mode: str = "paper",
            ):
                self.activity_afters.append(after)
                _, metadata = super().fetch_activities(
                    connected_financial_account_id,
                    after=after,
                    until=until,
                    mode=mode,
                )
                return self.responses.pop(0), metadata

        store = MemoryPortfolioSnapshotStore()
        gateway = CumulativeActivityGateway()
        first = refresh_alpaca_portfolio(
            PROFILE.accessible_platform_account_ids[0],
            "cfa-cumulative",
            gateway=gateway,
            store=store,
        )
        second = refresh_alpaca_portfolio(
            PROFILE.accessible_platform_account_ids[0],
            "cfa-cumulative",
            gateway=gateway,
            store=store,
        )

        self.assertEqual(gateway.activity_afters[0], None)
        self.assertEqual(
            datetime.fromisoformat(gateway.activity_afters[1].replace("Z", "+00:00")),
            datetime.fromisoformat(
                first.transaction_evidence_watermark.replace("Z", "+00:00")
            ) - timedelta(days=1),
        )
        self.assertEqual(
            [entry.source_id for entry in second.transaction_evidence],
            ["fill-cumulative-001", "fill-cumulative-002"],
        )
        self.assertEqual(second.transaction_evidence_status, "complete")

    def test_refresh_retries_incomplete_activity_before_advancing_watermark(
        self,
    ) -> None:
        incomplete_activity = AlpacaAccountActivityRecord(
            source_id="fee-retry-001",
            evidence_type="fee",
            provider_activity_type="FEE",
            source_timestamp="2026-08-20T15:00:00Z",
            amount=None,
            data_status="incomplete",
            limitations=("ALPACA_ACTIVITY_AMOUNT_MISSING",),
        )
        complete_activity = AlpacaAccountActivityRecord(
            source_id="fee-retry-001",
            evidence_type="fee",
            provider_activity_type="FEE",
            source_timestamp="2026-08-20T15:00:00Z",
            amount=1.25,
        )

        class IncompleteActivityGateway(StaticAlpacaPortfolioGateway):
            def __init__(self) -> None:
                super().__init__(
                    accounts={
                        "cfa-retry": AlpacaAccountRecord(
                            account_id="cfa-retry",
                            currency="USD",
                            equity=100,
                            cash=100,
                            buying_power=100,
                            status="ACTIVE",
                        )
                    },
                    positions={"cfa-retry": []},
                    orders={"cfa-retry": []},
                )
                self.responses = [[incomplete_activity], [complete_activity]]
                self.activity_afters: list[str | None] = []

            def fetch_activities(
                self,
                connected_financial_account_id: str,
                *,
                after: str | None = None,
                until: str | None = None,
                mode: str = "paper",
            ):
                self.activity_afters.append(after)
                _, metadata = super().fetch_activities(
                    connected_financial_account_id,
                    after=after,
                    until=until,
                    mode=mode,
                )
                return self.responses.pop(0), metadata

        store = MemoryPortfolioSnapshotStore()
        gateway = IncompleteActivityGateway()
        first = refresh_alpaca_portfolio(
            PROFILE.accessible_platform_account_ids[0],
            "cfa-retry",
            gateway=gateway,
            store=store,
        )
        second = refresh_alpaca_portfolio(
            PROFILE.accessible_platform_account_ids[0],
            "cfa-retry",
            gateway=gateway,
            store=store,
        )

        self.assertIsNone(first.transaction_evidence_watermark)
        self.assertEqual(first.transaction_evidence_status, "partial")
        self.assertEqual(gateway.activity_afters, [None, None])
        self.assertEqual(second.transaction_evidence_status, "complete")
        self.assertEqual(second.transaction_evidence[0].amount, 1.25)
        self.assertIsNotNone(second.transaction_evidence_watermark)

    def test_refresh_marks_late_activity_for_historical_recomputation(self) -> None:
        late_activity = AlpacaAccountActivityRecord(
            source_id="late-activity-001",
            evidence_type="cash_flow",
            provider_activity_type="JNLC",
            source_timestamp="2026-08-01T00:00:00Z",
            provider_created_at="2099-01-01T00:00:00Z",
            amount=250,
        )

        class LateActivityGateway(StaticAlpacaPortfolioGateway):
            def __init__(self) -> None:
                super().__init__(
                    accounts={
                        "cfa-late": AlpacaAccountRecord(
                            account_id="cfa-late",
                            currency="USD",
                            equity=100,
                            cash=100,
                            buying_power=100,
                            status="ACTIVE",
                        )
                    },
                    positions={"cfa-late": []},
                    orders={"cfa-late": []},
                )
                self.responses = [[], [late_activity]]

            def fetch_activities(
                self,
                connected_financial_account_id: str,
                *,
                after: str | None = None,
                until: str | None = None,
                mode: str = "paper",
            ):
                _, metadata = super().fetch_activities(
                    connected_financial_account_id,
                    after=after,
                    until=until,
                    mode=mode,
                )
                return self.responses.pop(0), metadata

        store = MemoryPortfolioSnapshotStore()
        gateway = LateActivityGateway()
        refresh_alpaca_portfolio(
            PROFILE.accessible_platform_account_ids[0],
            "cfa-late",
            gateway=gateway,
            store=store,
        )
        second = refresh_alpaca_portfolio(
            PROFILE.accessible_platform_account_ids[0],
            "cfa-late",
            gateway=gateway,
            store=store,
        )

        self.assertEqual(second.transaction_evidence[0].source_id, "late-activity-001")
        self.assertIn(
            "PROVIDER_TRANSACTION_LATE_ACTIVITY_REQUIRES_RECOMPUTATION",
            second.transaction_evidence_limitations,
        )
        self.assertEqual(second.transaction_evidence_status, "partial")

    def test_refresh_preserves_evidence_when_activities_are_unsupported(self) -> None:
        fee = AlpacaAccountActivityRecord(
            source_id="fee-unsupported-001",
            evidence_type="fee",
            provider_activity_type="FEE",
            source_timestamp="2026-08-20T15:00:00Z",
            amount=1.25,
        )
        seed_gateway = StaticAlpacaPortfolioGateway(
            accounts={
                "cfa-unsupported": AlpacaAccountRecord(
                    account_id="cfa-unsupported",
                    currency="USD",
                    equity=100,
                    cash=100,
                    buying_power=100,
                    status="ACTIVE",
                )
            },
            positions={"cfa-unsupported": []},
            orders={"cfa-unsupported": []},
            activities={"cfa-unsupported": [fee]},
        )
        store = MemoryPortfolioSnapshotStore()
        refresh_alpaca_portfolio(
            PROFILE.accessible_platform_account_ids[0],
            "cfa-unsupported",
            gateway=seed_gateway,
            store=store,
        )

        class UnsupportedActivityGateway(StaticAlpacaPortfolioGateway):
            fetch_activities = None

        snapshot = refresh_alpaca_portfolio(
            PROFILE.accessible_platform_account_ids[0],
            "cfa-unsupported",
            gateway=UnsupportedActivityGateway(
                accounts=seed_gateway.accounts,
                positions=seed_gateway.positions,
                orders=seed_gateway.orders,
            ),
            store=store,
        )

        self.assertEqual(
            [entry.source_id for entry in snapshot.transaction_evidence],
            ["fee-unsupported-001"],
        )
        self.assertEqual(snapshot.transaction_evidence_status, "partial")
        self.assertIn(
            "ALPACA_ACTIVITIES_NOT_SUPPORTED",
            snapshot.transaction_evidence_limitations,
        )

    def test_refresh_reports_day_and_period_performance(self) -> None:
        store = MemoryPortfolioSnapshotStore()
        first_gateway = StaticAlpacaPortfolioGateway(
            accounts={
                "cfa-performance": AlpacaAccountRecord(
                    account_id="cfa-performance",
                    currency="USD",
                    equity=100000,
                    cash=100000,
                    buying_power=100000,
                    status="ACTIVE",
                    last_equity=99000,
                )
            }
        )
        second_gateway = StaticAlpacaPortfolioGateway(
            accounts={
                "cfa-performance": AlpacaAccountRecord(
                    account_id="cfa-performance",
                    currency="USD",
                    equity=110000,
                    cash=110000,
                    buying_power=110000,
                    status="ACTIVE",
                    last_equity=108000,
                )
            }
        )

        first = refresh_alpaca_portfolio(
            PROFILE.accessible_platform_account_ids[0],
            "cfa-performance",
            gateway=first_gateway,
            store=store,
        )
        second = refresh_alpaca_portfolio(
            PROFILE.accessible_platform_account_ids[0],
            "cfa-performance",
            gateway=second_gateway,
            store=store,
        )

        self.assertEqual(first.performance.day_change, 1000)
        self.assertIsNone(first.performance.period_change)
        self.assertEqual(second.performance.day_change, 2000)
        self.assertEqual(second.performance.period_change, 10000)
        self.assertEqual(second.performance.day_source, "provider_account")
        self.assertEqual(second.performance.period_source, "snapshot_history")
        self.assertEqual(second.performance.period_start, first.as_of)

        failed = refresh_alpaca_portfolio(
            PROFILE.accessible_platform_account_ids[0],
            "cfa-performance",
            gateway=StaticAlpacaPortfolioGateway(accounts={}),
            store=store,
        )

        self.assertEqual(failed.sync_status, "failed")
        self.assertIsNone(failed.performance.period_change)
        self.assertEqual(failed.performance.day_source, "unavailable")
        self.assertEqual(failed.performance.period_source, "unavailable")
        self.assertIsNone(failed.performance.period_start)

    def test_current_portfolio_uses_latest_durable_account_snapshot(self) -> None:
        store = MemoryPortfolioSnapshotStore()
        snapshot = refresh_alpaca_portfolio(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            "cfa-durable-current",
            store=store,
        )

        current = get_current_portfolio(snapshot.platform_account_id, store=store)

        self.assertEqual(
            current.connected_financial_account_id,
            "cfa-durable-current",
        )

    def test_memory_store_does_not_overwrite_newer_snapshot(self) -> None:
        store = MemoryPortfolioSnapshotStore()
        newer = refresh_alpaca_portfolio(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            "cfa-monotonic",
        ).model_copy(update={"as_of": "2026-08-19T04:00:00Z"})
        older = newer.model_copy(update={"as_of": "2026-08-19T03:00:00Z"})

        store.upsert(
            newer.model_copy(update={"sync_started_at": "2026-08-19T04:00:00Z"}),
            nickname="Alpaca Paper",
            last_attempted_refresh_at=newer.as_of,
            sync_error=None,
        )
        store.upsert(
            older.model_copy(update={"sync_started_at": "2026-08-19T03:00:00Z"}),
            nickname="Alpaca Paper",
            last_attempted_refresh_at=older.as_of,
            sync_error="OLDER_RETRY",
        )

        current = store.get_snapshot(
            newer.platform_account_id,
            newer.connected_financial_account_id,
        )
        self.assertIsNotNone(current)
        self.assertEqual(current.as_of, "2026-08-19T04:00:00Z")

    def test_memory_store_preserves_history_for_corrections_and_point_in_time_reads(
        self,
    ) -> None:
        store = MemoryPortfolioSnapshotStore()
        platform_account_id = PROFILE.accessible_platform_account_ids[0]

        def snapshot(
            *,
            observed_at: datetime,
            sync_started_at: datetime,
            total_equity: float,
        ) -> PortfolioSnapshotResponse:
            return build_portfolio_snapshot(
                platform_account_id=platform_account_id,
                connected_financial_account_id="cfa-history",
                provider_environment="paper",
                total_equity=total_equity,
                cash_balance=100,
                positions=[PortfolioPosition("SPY", 1, total_equity - 100)],
                as_of=observed_at,
                sync_started_at=sync_started_at,
            )

        first = snapshot(
            observed_at=datetime(2026, 8, 19, 3, tzinfo=UTC),
            sync_started_at=datetime(2026, 8, 19, 3, tzinfo=UTC),
            total_equity=1000,
        )
        second = snapshot(
            observed_at=datetime(2026, 8, 19, 4, tzinfo=UTC),
            sync_started_at=datetime(2026, 8, 19, 4, tzinfo=UTC),
            total_equity=1100,
        )
        correction = snapshot(
            observed_at=datetime(2026, 8, 19, 4, tzinfo=UTC),
            sync_started_at=datetime(2026, 8, 19, 5, tzinfo=UTC),
            total_equity=1200,
        )

        for item in (second, first, correction, correction):
            store.upsert(
                item,
                nickname="Alpaca Paper",
                last_attempted_refresh_at=item.sync_started_at or item.as_of,
                sync_error=None,
            )
        other_platform_snapshot = first.model_copy(
            update={"platform_account_id": "other-platform-account"}
        )
        store.upsert(
            other_platform_snapshot,
            nickname="Other Platform",
            last_attempted_refresh_at=other_platform_snapshot.as_of,
            sync_error=None,
        )

        history = store.list_snapshot_history(
            platform_account_id,
            "cfa-history",
        )
        self.assertEqual([item.total_equity for item in history], [1200, 1100, 1000])
        self.assertEqual(
            len(store.list_snapshot_history("other-platform-account")),
            1,
        )
        self.assertEqual(
            store.get_snapshot_at(
                platform_account_id,
                "cfa-history",
                datetime(2026, 8, 19, 3, 30, tzinfo=UTC),
            ).total_equity,
            1000,
        )
        self.assertEqual(
            store.get_snapshot_at(
                platform_account_id,
                "cfa-history",
                datetime(2026, 8, 19, 4, tzinfo=UTC),
            ).total_equity,
            1200,
        )
        self.assertEqual(
            store.get_snapshot(
                platform_account_id,
                "cfa-history",
            ).total_equity,
            1200,
        )

    def test_memory_store_deduplicates_capture_time_only_changes(self) -> None:
        store = MemoryPortfolioSnapshotStore()
        platform_account_id = PROFILE.accessible_platform_account_ids[0]
        first = build_portfolio_snapshot(
            platform_account_id=platform_account_id,
            connected_financial_account_id="cfa-dedup",
            provider_environment="paper",
            total_equity=1000,
            cash_balance=100,
            positions=[PortfolioPosition("SPY", 1, 900)],
            as_of=datetime(2026, 8, 19, 3, tzinfo=UTC),
            sync_started_at=datetime(2026, 8, 19, 3, tzinfo=UTC),
            provider_observation_id="provider-observation-1",
        )
        duplicate = build_portfolio_snapshot(
            platform_account_id=platform_account_id,
            connected_financial_account_id="cfa-dedup",
            provider_environment="paper",
            total_equity=1000,
            cash_balance=100,
            positions=[PortfolioPosition("SPY", 1, 900)],
            as_of=datetime(2026, 8, 19, 4, tzinfo=UTC),
            sync_started_at=datetime(2026, 8, 19, 4, tzinfo=UTC),
            provider_observation_id="provider-observation-1",
        )

        for item in (first, duplicate):
            store.upsert(
                item,
                nickname="Alpaca Paper",
                last_attempted_refresh_at=item.sync_started_at or item.as_of,
                sync_error=None,
            )

        self.assertEqual(
            len(store.list_snapshot_history(platform_account_id, "cfa-dedup")),
            1,
        )
        self.assertEqual(
            store.get_snapshot(platform_account_id, "cfa-dedup").as_of,
            duplicate.as_of,
        )

    def test_memory_store_preserves_equal_state_at_distinct_observations(self) -> None:
        store = MemoryPortfolioSnapshotStore()
        platform_account_id = PROFILE.accessible_platform_account_ids[0]
        snapshots = [
            build_portfolio_snapshot(
                platform_account_id=platform_account_id,
                connected_financial_account_id="cfa-observation-history",
                provider_environment="paper",
                total_equity=1000,
                cash_balance=100,
                positions=[PortfolioPosition("SPY", 1, 900)],
                as_of=datetime(2026, 8, 19, hour, tzinfo=UTC),
                sync_started_at=datetime(2026, 8, 19, hour, tzinfo=UTC),
            )
            for hour in (3, 4)
        ]

        for snapshot in snapshots:
            store.upsert(
                snapshot,
                nickname="Alpaca Paper",
                last_attempted_refresh_at=snapshot.as_of,
                sync_error=None,
            )

        first_page = store.list_snapshot_history_page(
            platform_account_id,
            "cfa-observation-history",
            limit=1,
        )
        self.assertEqual(len(first_page.items), 1)
        self.assertTrue(first_page.has_more)
        self.assertEqual(first_page.items[0].as_of, "2026-08-19T04:00:00Z")
        second_page = store.list_snapshot_history_page(
            platform_account_id,
            "cfa-observation-history",
            limit=1,
            cursor=first_page.next_cursor,
        )
        self.assertEqual(
            second_page.items[0].as_of,
            "2026-08-19T03:00:00Z",
        )
        self.assertFalse(second_page.has_more)
        self.assertEqual(
            store.get_snapshot_at(
                platform_account_id,
                "cfa-observation-history",
                datetime(2026, 8, 19, 4, tzinfo=UTC),
            ).as_of,
            "2026-08-19T04:00:00Z",
        )

    def test_memory_history_cursor_keeps_same_time_provider_corrections(self) -> None:
        store = MemoryPortfolioSnapshotStore()
        platform_account_id = PROFILE.accessible_platform_account_ids[0]
        observation_at = datetime(2026, 8, 19, 4, tzinfo=UTC)
        snapshots = [
            build_portfolio_snapshot(
                platform_account_id=platform_account_id,
                connected_financial_account_id="cfa-same-time-corrections",
                provider_environment="paper",
                total_equity=equity,
                cash_balance=100,
                positions=[PortfolioPosition("SPY", 1, equity - 100)],
                as_of=observation_at,
                sync_started_at=observation_at,
                provider_observation_id="provider-correction-1",
            )
            for equity in (1000, 1100)
        ]
        for snapshot in snapshots:
            store.upsert(
                snapshot,
                nickname="Alpaca Paper",
                last_attempted_refresh_at=snapshot.as_of,
                sync_error=None,
            )

        first_page = store.list_snapshot_history_page(
            platform_account_id,
            "cfa-same-time-corrections",
            limit=1,
        )
        second_page = store.list_snapshot_history_page(
            platform_account_id,
            "cfa-same-time-corrections",
            limit=1,
            cursor=first_page.next_cursor,
        )

        self.assertTrue(first_page.has_more)
        self.assertFalse(second_page.has_more)
        self.assertEqual(
            {first_page.items[0].total_equity, second_page.items[0].total_equity},
            {1000, 1100},
        )

    def test_memory_history_cursor_rejects_malformed_values(self) -> None:
        store = MemoryPortfolioSnapshotStore()

        with self.assertRaises(HTTPException) as error:
            store.list_snapshot_history_page(
                PROFILE.accessible_platform_account_ids[0],
                cursor="not-a-cursor",
            )

        self.assertEqual(error.exception.status_code, 400)
        self.assertEqual(
            error.exception.detail["code"],
            "PORTFOLIO_SNAPSHOT_HISTORY_CURSOR_INVALID",
        )

    def test_memory_maintenance_uses_configured_retention_policy(self) -> None:
        store = MemoryPortfolioSnapshotStore()
        platform_account_id = PROFILE.accessible_platform_account_ids[0]
        old = build_portfolio_snapshot(
            platform_account_id=platform_account_id,
            connected_financial_account_id="cfa-configured-retention",
            provider_environment="paper",
            total_equity=1000,
            cash_balance=100,
            positions=[PortfolioPosition("SPY", 1, 900)],
            as_of=datetime(2026, 8, 1, tzinfo=UTC),
            sync_started_at=datetime(2026, 8, 1, tzinfo=UTC),
        )
        current = old.model_copy(
            update={
                "as_of": "2026-08-29T00:00:00Z",
                "sync_started_at": "2026-08-29T00:00:00Z",
                "total_equity": 1200,
                "stock_market_value": 1100,
            }
        )
        for snapshot in (old, current):
            store.upsert(
                snapshot,
                nickname="Alpaca Paper",
                last_attempted_refresh_at=snapshot.as_of,
                sync_error=None,
            )
        policy = RetentionPolicyResponse(
            platform_account_id=platform_account_id,
            decision_runs_days=90,
            backtest_results_days=180,
            audit_events_days=365,
            provider_request_metadata_days=365,
            raw_debug_payload_days=7,
            portfolio_snapshot_history_days=10,
            raw_debug_payloads_enabled=False,
            full_historical_ohlcv_persisted=True,
        )

        with patch("app.operations.get_retention_policy", return_value=policy):
            result = maintain_portfolio_snapshot_history(
                platform_account_id,
                now=datetime(2026, 8, 30, tzinfo=UTC),
                store=store,
            )

        self.assertEqual(result.retention_days, 10)
        self.assertEqual(result.pruned_rows, 1)

    def test_memory_store_retains_performance_only_corrections(self) -> None:
        store = MemoryPortfolioSnapshotStore()
        platform_account_id = PROFILE.accessible_platform_account_ids[0]
        first = build_portfolio_snapshot(
            platform_account_id=platform_account_id,
            connected_financial_account_id="cfa-performance-correction",
            provider_environment="paper",
            total_equity=1000,
            cash_balance=100,
            positions=[PortfolioPosition("SPY", 1, 900)],
            as_of=datetime(2026, 8, 19, 3, tzinfo=UTC),
            sync_started_at=datetime(2026, 8, 19, 3, tzinfo=UTC),
            day_equity=950,
        )
        correction = first.model_copy(
            update={
                "performance": first.performance.model_copy(
                    update={"day_change": 75}
                )
            }
        )

        for item in (first, correction):
            store.upsert(
                item,
                nickname="Alpaca Paper",
                last_attempted_refresh_at=item.sync_started_at or item.as_of,
                sync_error=None,
            )

        self.assertEqual(
            len(
                store.list_snapshot_history(
                    platform_account_id,
                    "cfa-performance-correction",
                )
            ),
            2,
        )

    def test_memory_store_rebuilds_current_projection_from_history(self) -> None:
        store = MemoryPortfolioSnapshotStore()
        platform_account_id = PROFILE.accessible_platform_account_ids[0]
        older = build_portfolio_snapshot(
            platform_account_id=platform_account_id,
            connected_financial_account_id="cfa-rebuild-a",
            provider_environment="paper",
            total_equity=1000,
            cash_balance=100,
            positions=[PortfolioPosition("SPY", 1, 900)],
            as_of=datetime(2026, 8, 19, 3, tzinfo=UTC),
            sync_started_at=datetime(2026, 8, 19, 3, tzinfo=UTC),
        )
        newer = older.model_copy(
            update={
                "as_of": "2026-08-19T04:00:00Z",
                "sync_started_at": "2026-08-19T04:00:00Z",
                "total_equity": 1100,
                "stock_market_value": 1000,
                "cash_balance": 100,
            }
        )
        other_account = build_portfolio_snapshot(
            platform_account_id=platform_account_id,
            connected_financial_account_id="cfa-rebuild-b",
            provider_environment="paper",
            total_equity=500,
            cash_balance=100,
            positions=[PortfolioPosition("SPY", 1, 400)],
            as_of=datetime(2026, 8, 19, 3, tzinfo=UTC),
            sync_started_at=datetime(2026, 8, 19, 3, tzinfo=UTC),
        )
        for item in (older, newer, other_account):
            store.upsert(
                item,
                nickname=f"{item.connected_financial_account_id} nickname",
                last_attempted_refresh_at=item.sync_started_at or item.as_of,
                sync_error=None,
            )

        store.snapshots.clear()
        store.connected_accounts.clear()
        store.rebuild_current_projection(platform_account_id)

        self.assertEqual(
            store.get_snapshot(platform_account_id, "cfa-rebuild-a").total_equity,
            1100,
        )
        self.assertEqual(
            store.get_snapshot(platform_account_id, "cfa-rebuild-b").total_equity,
            500,
        )
        accounts = store.list_connected_accounts(platform_account_id)
        self.assertEqual(
            {account.nickname for account in accounts},
            {"cfa-rebuild-a nickname", "cfa-rebuild-b nickname"},
        )

    def test_memory_store_prunes_history_without_removing_current_projection(
        self,
    ) -> None:
        store = MemoryPortfolioSnapshotStore()
        platform_account_id = PROFILE.accessible_platform_account_ids[0]
        old = build_portfolio_snapshot(
            platform_account_id=platform_account_id,
            connected_financial_account_id="cfa-retention",
            provider_environment="paper",
            total_equity=1000,
            cash_balance=100,
            positions=[PortfolioPosition("SPY", 1, 900)],
            as_of=datetime(2026, 8, 1, tzinfo=UTC),
            sync_started_at=datetime(2026, 8, 1, tzinfo=UTC),
        )
        current = old.model_copy(
            update={
                "as_of": "2026-08-29T00:00:00Z",
                "sync_started_at": "2026-08-29T00:00:00Z",
                "total_equity": 1200,
                "stock_market_value": 1100,
            }
        )
        store.upsert(
            old,
            nickname="Alpaca Paper",
            last_attempted_refresh_at=old.as_of,
            sync_error=None,
        )
        store.upsert(
            current,
            nickname="Alpaca Paper",
            last_attempted_refresh_at=current.as_of,
            sync_error=None,
        )
        other_platform_snapshot = old.model_copy(
            update={"platform_account_id": "other-platform-account"}
        )
        store.upsert(
            other_platform_snapshot,
            nickname="Other Platform",
            last_attempted_refresh_at=other_platform_snapshot.as_of,
            sync_error=None,
        )

        removed = store.prune_snapshot_history(
            platform_account_id,
            retention_days=10,
            now=datetime(2026, 8, 30, tzinfo=UTC),
        )

        self.assertEqual(removed, 1)
        self.assertEqual(
            [
                item.total_equity
                for item in store.list_snapshot_history(platform_account_id)
            ],
            [1200],
        )
        self.assertEqual(
            store.get_snapshot(platform_account_id, "cfa-retention").total_equity,
            1200,
        )
        self.assertEqual(
            len(store.list_snapshot_history("other-platform-account")),
            1,
        )

    def test_memory_retention_preserves_current_history_anchor_for_rebuild(
        self,
    ) -> None:
        store = MemoryPortfolioSnapshotStore()
        platform_account_id = PROFILE.accessible_platform_account_ids[0]
        current = build_portfolio_snapshot(
            platform_account_id=platform_account_id,
            connected_financial_account_id="cfa-retention-anchor",
            provider_environment="paper",
            total_equity=1000,
            cash_balance=100,
            positions=[PortfolioPosition("SPY", 1, 900)],
            as_of=datetime(2026, 8, 1, tzinfo=UTC),
            sync_started_at=datetime(2026, 8, 1, tzinfo=UTC),
        )
        store.upsert(
            current,
            nickname="Alpaca Paper",
            last_attempted_refresh_at=current.as_of,
            sync_error=None,
        )

        self.assertEqual(
            store.prune_snapshot_history(
                platform_account_id,
                retention_days=10,
                now=datetime(2026, 8, 30, tzinfo=UTC),
            ),
            0,
        )
        store.snapshots.clear()
        store.connected_accounts.clear()
        store.rebuild_current_projection(platform_account_id)

        self.assertEqual(
            store.get_snapshot(
                platform_account_id,
                "cfa-retention-anchor",
            ).total_equity,
            1000,
        )

    def test_refresh_rejects_provider_account_mismatch_before_persisting(self) -> None:
        store = MemoryPortfolioSnapshotStore()
        gateway = StaticAlpacaPortfolioGateway(
            accounts={
                "connected-account": AlpacaAccountRecord(
                    account_id="provider-account-a",
                    currency="USD",
                    equity=100,
                    cash=100,
                    buying_power=100,
                    status="ACTIVE",
                )
            }
        )

        with self.assertRaises(HTTPException) as error:
            refresh_alpaca_portfolio(
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                "connected-account",
                gateway=gateway,
                store=store,
                expected_provider_account_id="provider-account-b",
            )

        self.assertEqual(error.exception.status_code, 502)
        self.assertEqual(error.exception.detail["code"], "ALPACA_ACCOUNT_ID_MISMATCH")
        self.assertIsNone(
            store.get_snapshot(
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                "connected-account",
            )
        )

    def test_postgres_upsert_uses_sync_start_for_conflict_ordering(self) -> None:
        class CursorStub:
            def __init__(self) -> None:
                self.executions: list[tuple[str, object]] = []

            def __enter__(self):
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def execute(self, statement: str, parameters: object = None) -> None:
                self.executions.append((statement, parameters))

            def fetchone(self):
                statement = self.executions[-1][0].lower()
                if "portfolio_snapshot_history_identities" in statement:
                    return ("inserted",)
                return None

        class ConnectionStub:
            def __init__(self, cursor: CursorStub) -> None:
                self.cursor_stub = cursor

            def __enter__(self):
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def cursor(self) -> CursorStub:
                return self.cursor_stub

        cursor = CursorStub()
        connection = ConnectionStub(cursor)

        class Store(PostgresPortfolioSnapshotStore):
            def _connect(self):
                return connection

        snapshot = refresh_alpaca_portfolio(
            PROFILE.accessible_platform_account_ids[0],
            "cfa-postgres-ordering",
        )
        Store("postgres://unused").upsert(
            snapshot,
            nickname="Alpaca Paper",
            last_attempted_refresh_at=snapshot.sync_started_at or snapshot.as_of,
            sync_error=None,
        )

        history_statement, history_parameters = next(
            execution
            for execution in cursor.executions
            if "insert into portfolio_snapshot_history (" in execution[0]
        )
        self.assertIn("snapshot_hash", history_statement)
        self.assertIn("provider_evidence", history_statement)
        self.assertIn("recorded_at", history_statement)
        self.assertTrue(history_parameters["request_hash"])
        self.assertEqual(history_parameters["snapshot_hash"], "inserted")
        self.assertIsInstance(history_parameters["recorded_at"], datetime)
        self.assertIn("portfolio_snapshot_history_identities", cursor.executions[1][0])

        snapshot_statement, snapshot_parameters = next(
            execution
            for execution in cursor.executions
            if "insert into portfolio_snapshots (" in execution[0]
        )
        self.assertIn("sync_started_at", snapshot_statement)
        self.assertIn("portfolio_snapshots.sync_started_at", snapshot_statement)
        self.assertIn("excluded.sync_started_at", snapshot_statement)
        self.assertIn("portfolio_snapshots.as_of", snapshot_statement)
        self.assertIn("excluded.as_of", snapshot_statement)
        self.assertIn("portfolio_snapshots.updated_at", snapshot_statement)
        self.assertIn("excluded.updated_at", snapshot_statement)
        self.assertNotIn(
            "where portfolio_snapshots.sync_started_at is null",
            snapshot_statement,
        )
        self.assertIsInstance(snapshot_parameters["recorded_at"], datetime)
        self.assertEqual(snapshot_parameters["snapshot_hash"], "inserted")
        self.assertEqual(
            snapshot_parameters["sync_started_at"],
            datetime.fromisoformat(snapshot.sync_started_at.replace("Z", "+00:00")),
        )

    def test_postgres_duplicate_history_uses_database_snapshot_hash(self) -> None:
        class CursorStub:
            def __init__(self) -> None:
                self.executions: list[tuple[str, object]] = []

            def __enter__(self):
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def execute(self, statement: str, parameters: object = None) -> None:
                self.executions.append((statement, parameters))

            def fetchone(self):
                statement = self.executions[-1][0].lower()
                if "portfolio_snapshot_history_identities" in statement:
                    return None
                if "select recorded_at, snapshot_hash" in statement:
                    return (datetime(2026, 8, 19, 12, tzinfo=UTC), "db-hash")
                return None

        class ConnectionStub:
            def __init__(self, cursor: CursorStub) -> None:
                self.cursor_stub = cursor

            def __enter__(self):
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def cursor(self) -> CursorStub:
                return self.cursor_stub

        cursor = CursorStub()
        connection = ConnectionStub(cursor)

        class Store(PostgresPortfolioSnapshotStore):
            def _connect(self):
                return connection

        snapshot = refresh_alpaca_portfolio(
            PROFILE.accessible_platform_account_ids[0],
            "cfa-postgres-duplicate",
        )
        Store("postgres://unused").upsert(
            snapshot,
            nickname="Alpaca Paper",
            last_attempted_refresh_at=snapshot.sync_started_at or snapshot.as_of,
            sync_error=None,
        )

        duplicate_statement, duplicate_parameters = cursor.executions[2]
        self.assertIn(
            "snapshot_hash = portfolio_snapshot_content_hash(%s)",
            duplicate_statement,
        )
        self.assertEqual(len(duplicate_parameters), 6)
        self.assertFalse(
            any(
                "insert into portfolio_snapshot_history (" in statement
                for statement, _ in cursor.executions
            )
        )
        snapshot_statement, snapshot_parameters = next(
            execution
            for execution in cursor.executions
            if "insert into portfolio_snapshots (" in execution[0]
        )
        self.assertEqual(snapshot_parameters["snapshot_hash"], "db-hash")

    def test_postgres_history_reads_use_bounded_cursor_queries(self) -> None:
        class CursorStub:
            def __init__(self) -> None:
                self.statement = ""
                self.parameters: tuple[object, ...] = ()

            def execute(self, statement: str, parameters: object = None) -> None:
                self.statement = statement
                self.parameters = tuple(parameters or ())

            def fetchall(self) -> list[tuple[object, ...]]:
                return []

        cursor = CursorStub()
        observed_at = datetime(2026, 8, 25, tzinfo=UTC)
        memory_store = MemoryPortfolioSnapshotStore()
        for hour in (3, 4):
            snapshot = build_portfolio_snapshot(
                platform_account_id="platform-account",
                connected_financial_account_id="connected-account",
                provider_environment="paper",
                total_equity=1000 + hour,
                cash_balance=100,
                positions=[PortfolioPosition("SPY", 1, 900 + hour)],
                as_of=datetime(2026, 8, 19, hour, tzinfo=UTC),
                sync_started_at=datetime(2026, 8, 19, hour, tzinfo=UTC),
            )
            memory_store.upsert(
                snapshot,
                nickname="Alpaca Paper",
                last_attempted_refresh_at=snapshot.as_of,
                sync_error=None,
            )
        first_page = memory_store.list_snapshot_history_page(
            "platform-account",
            "connected-account",
            limit=1,
        )
        cursor_record = next(
            record
            for record in memory_store.history.values()
            if record.snapshot.as_of == first_page.items[-1].as_of
        )

        PostgresPortfolioSnapshotStore("postgres://unused")._fetch_history_records(
            cursor,
            "platform-account",
            "connected-account",
            observed_at,
            limit=1,
            history_cursor=first_page.next_cursor,
        )

        self.assertIn("observation_at <= %s", cursor.statement)
        self.assertIn("coalesce(sync_started_at", cursor.statement)
        self.assertIn("id desc", cursor.statement.lower())
        self.assertNotIn("recorded_at desc", cursor.statement.lower())
        self.assertIn("limit %s", cursor.statement.lower())
        self.assertEqual(
            cursor.parameters,
            (
                "platform-account",
                "connected-account",
                observed_at,
                datetime(2026, 8, 19, 4, tzinfo=UTC),
                datetime(2026, 8, 19, 4, tzinfo=UTC),
                cursor_record.history_id,
                1,
            ),
        )

    def test_postgres_partition_maintenance_uses_restricted_function(self) -> None:
        class CursorStub:
            def __init__(self) -> None:
                self.executions: list[tuple[str, object]] = []

            def __enter__(self):
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def execute(self, statement: str, parameters: object = None) -> None:
                self.executions.append((statement, parameters))

            def fetchone(self):
                if "ensure_partitions" in self.executions[-1][0]:
                    return (3,)
                return None

        class ConnectionStub:
            def __init__(self, cursor: CursorStub) -> None:
                self.cursor_stub = cursor

            def __enter__(self):
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def cursor(self) -> CursorStub:
                return self.cursor_stub

        cursor = CursorStub()
        store = PostgresPortfolioSnapshotStore("postgres://unused")
        store._connect = lambda: ConnectionStub(cursor)

        created = store.ensure_snapshot_history_partitions(
            now=datetime(2026, 8, 19, 12, tzinfo=UTC),
        )

        self.assertEqual(created, 3)
        statement, parameters = cursor.executions[-1]
        self.assertIn("portfolio_snapshot_history_ensure_partitions", statement)
        self.assertEqual(parameters, (datetime(2026, 8, 1, tzinfo=UTC),))

    def test_slower_refresh_cannot_overwrite_newer_started_refresh(self) -> None:
        store = MemoryPortfolioSnapshotStore()
        slow_started = Event()
        release_slow = Event()

        class DelayedGateway(StaticAlpacaPortfolioGateway):
            calls = 0

            def fetch_account(self, connected_financial_account_id: str, mode="paper"):
                type(self).calls += 1
                if type(self).calls == 1:
                    slow_started.set()
                    release_slow.wait(timeout=2)
                    equity = 100
                else:
                    equity = 200
                return (
                    AlpacaAccountRecord(
                        account_id=connected_financial_account_id,
                        currency="USD",
                        equity=equity,
                        cash=equity,
                        buying_power=equity,
                        status="ACTIVE",
                    ),
                    self._metadata(connected_financial_account_id),
                )

            @staticmethod
            def _metadata(connected_financial_account_id: str):
                return ProviderRequestMetadataResponse(
                    provider="ALPACA",
                    provider_environment="paper",
                    request_id=f"alpaca-account-paper-{connected_financial_account_id}",
                    endpoint="/v2/account",
                    requested_at="2026-08-19T05:00:00Z",
                    raw_payload_stored=False,
                )

        gateway = DelayedGateway()
        results: list[PortfolioSnapshotResponse] = []

        slow = Thread(
            target=lambda: results.append(
                refresh_alpaca_portfolio(
                    "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                    "cfa-concurrent",
                    gateway=gateway,
                    store=store,
                )
            )
        )
        slow.start()
        self.assertTrue(slow_started.wait(timeout=2))

        fast = Thread(
            target=lambda: results.append(
                refresh_alpaca_portfolio(
                    "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                    "cfa-concurrent",
                    gateway=gateway,
                    store=store,
                )
            )
        )
        fast.start()
        fast.join(timeout=2)
        release_slow.set()
        slow.join(timeout=2)

        current = store.get_snapshot(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            "cfa-concurrent",
        )
        self.assertIsNotNone(current)
        self.assertEqual(current.total_equity, 200)

    def test_refresh_exposes_partial_failures_and_preserves_stale_state(self) -> None:
        store = MemoryPortfolioSnapshotStore()
        order = AlpacaOrderRecord(
            provider_order_id="order-stale",
            client_order_id="client-stale",
            symbol="QQQ",
            side="sell",
            notional=1000,
            quantity=2,
            filled_quantity=0,
            filled_average_price=None,
            status="accepted",
            submitted_at="2026-08-18T15:00:00Z",
            filled_at=None,
        )
        seed_gateway = StaticAlpacaPortfolioGateway(
            accounts={
                "cfa-partial": AlpacaAccountRecord(
                    account_id="cfa-partial",
                    currency="USD",
                    equity=248620,
                    cash=53400,
                    buying_power=106800,
                    status="ACTIVE",
                )
            },
            positions={
                "cfa-partial": [
                    AlpacaPositionRecord(
                        symbol="SPY",
                        quantity=4,
                        market_value=2500,
                        average_entry_price=625,
                    )
                ]
            },
            orders={"cfa-partial": [order]},
        )
        previous = refresh_alpaca_portfolio(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            "cfa-partial",
            gateway=seed_gateway,
            store=store,
        )

        class PartialGateway(StaticAlpacaPortfolioGateway):
            def fetch_positions(
                self,
                connected_financial_account_id: str,
                mode="paper",
            ):
                raise HTTPException(
                    status_code=502,
                    detail={"code": "ALPACA_POSITIONS_UNAVAILABLE"},
                )

            def fetch_orders(self, connected_financial_account_id: str, mode="paper"):
                raise HTTPException(
                    status_code=502,
                    detail={"code": "ALPACA_ORDERS_UNAVAILABLE"},
                )

        partial = refresh_alpaca_portfolio(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            "cfa-partial",
            gateway=PartialGateway(accounts=seed_gateway.accounts),
            store=store,
        )

        self.assertEqual(partial.sync_status, "partial")
        self.assertEqual(
            partial.last_successful_refresh_at,
            previous.last_successful_refresh_at,
        )
        self.assertEqual(
            partial.sync_errors,
            ["ALPACA_POSITIONS_UNAVAILABLE", "ALPACA_ORDERS_UNAVAILABLE"],
        )
        self.assertEqual(partial.holdings[0].data_status, "stale")
        self.assertEqual(partial.orders[0].data_status, "stale")
        self.assertIn("ALPACA_POSITIONS_UNAVAILABLE", partial.warnings)
        self.assertIn("ALPACA_ORDERS_UNAVAILABLE", partial.warnings)

    def test_first_sync_failure_is_persisted_as_missing_failed_snapshot(self) -> None:
        store = MemoryPortfolioSnapshotStore()

        class FailedGateway(StaticAlpacaPortfolioGateway):
            def fetch_account(
                self,
                connected_financial_account_id: str,
                mode="paper",
            ):
                raise HTTPException(
                    status_code=503,
                    detail={"code": "ALPACA_ACCOUNT_UNAVAILABLE"},
                )

            def fetch_positions(
                self,
                connected_financial_account_id: str,
                mode="paper",
            ):
                raise HTTPException(
                    status_code=502,
                    detail={"code": "ALPACA_POSITIONS_UNAVAILABLE"},
                )

            def fetch_orders(self, connected_financial_account_id: str, mode="paper"):
                raise HTTPException(
                    status_code=502,
                    detail={"code": "ALPACA_ORDERS_UNAVAILABLE"},
                )

        snapshot = refresh_alpaca_portfolio(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            "cfa-failed",
            gateway=FailedGateway(),
            store=store,
        )

        self.assertEqual(snapshot.sync_status, "failed")
        self.assertEqual(snapshot.freshness_status, "missing")
        self.assertEqual(
            snapshot.sync_errors,
            [
                "ALPACA_ACCOUNT_UNAVAILABLE",
                "ALPACA_POSITIONS_UNAVAILABLE",
                "ALPACA_ORDERS_UNAVAILABLE",
            ],
        )
        self.assertIsNone(snapshot.last_successful_refresh_at)
        self.assertIsNotNone(
            store.get_snapshot(
                snapshot.platform_account_id,
                snapshot.connected_financial_account_id,
            )
        )

    def test_refresh_schwab_portfolio_normalizes_live_read_only_account(self) -> None:
        class SchwabGatewayStub:
            def fetch_account_positions(
                self,
                *,
                access_token: str,
                account_hash: str,
            ):
                self.access_token = access_token
                self.account_hash = account_hash
                return (
                    SchwabAccountRecord(
                        account_id="123456789",
                        currency="USD",
                        equity=250000,
                        cash=50000,
                        buying_power=100000,
                        status="MARGIN",
                    ),
                    [
                        SchwabPositionRecord(
                            symbol="AAPL",
                            quantity=10,
                            market_value=1852.5,
                            average_entry_price=150,
                        ),
                        SchwabPositionRecord(
                            symbol="TSLA",
                            quantity=-2,
                            market_value=-800,
                            average_entry_price=400,
                        ),
                    ],
                    ProviderRequestMetadataResponse(
                        provider="SCHWAB",
                        provider_environment="live",
                        request_id="schwab-account-live-hash-ira",
                        endpoint="/accounts/hash-ira",
                        requested_at="2026-06-07T14:00:00Z",
                        raw_payload_stored=False,
                    ),
                    ["SCHWAB_POSITION_ASSET_UNSUPPORTED:OPTION"],
                )

        gateway = SchwabGatewayStub()
        snapshot = refresh_schwab_portfolio(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            "cba-schwab-ira",
            access_token="access-token",
            account_hash="hash-ira",
            gateway=gateway,
        )

        self.assertEqual(gateway.access_token, "access-token")
        self.assertEqual(gateway.account_hash, "hash-ira")
        self.assertEqual(snapshot.provider, "Charles Schwab")
        self.assertEqual(snapshot.provider_environment, "live_read_only")
        self.assertEqual(snapshot.source, "schwab_account_sync")
        self.assertEqual(snapshot.total_equity, 250000)
        self.assertEqual(snapshot.stock_market_value, 1052.5)
        self.assertEqual(snapshot.cash_balance, 50000)
        self.assertEqual(snapshot.freshness_status, "fresh")
        self.assertEqual(snapshot.reconciliation_status, "unreconciled")
        self.assertEqual(snapshot.request_metadata[0].provider, "SCHWAB")
        self.assertIn(
            "SCHWAB_POSITION_ASSET_UNSUPPORTED:OPTION",
            snapshot.warnings,
        )
        self.assertNotIn("access-token", snapshot.model_dump_json())

    def test_refresh_broker_credential_portfolio_uses_stored_schwab_route(
        self,
    ) -> None:
        class SchwabGatewayStub:
            def fetch_account_positions(
                self,
                *,
                access_token: str,
                account_hash: str,
            ):
                self.access_token = access_token
                self.account_hash = account_hash
                return (
                    SchwabAccountRecord(
                        account_id="123456789",
                        currency="USD",
                        equity=250000,
                        cash=50000,
                        buying_power=100000,
                        status="MARGIN",
                    ),
                    [
                        SchwabPositionRecord(
                            symbol="AAPL",
                            quantity=10,
                            market_value=1852.5,
                            average_entry_price=150,
                        )
                    ],
                    ProviderRequestMetadataResponse(
                        provider="SCHWAB",
                        provider_environment="live",
                        request_id="schwab-account-live-hash-ira",
                        endpoint="/accounts/hash-ira",
                        requested_at="2026-06-07T14:00:00Z",
                        raw_payload_stored=False,
                    ),
                    [],
                )

        def fake_material(
            profile: UserProfileResponse,
            platform_account_id: str,
            *,
            broker_credential_id: str | None = None,
        ) -> BrokerCredentialSecretMaterial:
            self.assertEqual(profile.user_id, PROFILE.user_id)
            self.assertEqual(
                platform_account_id,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            )
            self.assertEqual(
                broker_credential_id,
                "11111111-1111-1111-1111-111111111111",
            )
            return BrokerCredentialSecretMaterial(
                broker_credential_id="11111111-1111-1111-1111-111111111111",
                connected_broker_account_id="22222222-2222-2222-2222-222222222222",
                provider="schwab",
                environment="live",
                provider_account_id="hash-ira",
                status="pending_validation",
                is_default=True,
                primary_key="schwab-app-key",
                secondary_secret=(
                    '{"app_secret":"schwab-app-secret",'
                    '"refresh_token":"schwab-refresh-token"}'
                ),
            )

        def fake_refresh(
            *,
            app_key: str,
            app_secret: str,
            refresh_token: str,
        ) -> SchwabOAuthTokens:
            self.assertEqual(app_key, "schwab-app-key")
            self.assertEqual(app_secret, "schwab-app-secret")
            self.assertEqual(refresh_token, "schwab-refresh-token")
            return SchwabOAuthTokens(
                access_token="new-access-token",
                refresh_token="schwab-refresh-token",
                token_type="Bearer",
                expires_in=1800,
                refresh_token_expires_in=None,
                scope=None,
            )

        gateway = SchwabGatewayStub()
        with (
            patch("app.portfolio.get_broker_credential_secret_material", fake_material),
            patch("app.portfolio.refresh_schwab_access_token", fake_refresh),
        ):
            snapshot = refresh_broker_credential_portfolio(
                PROFILE,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                "11111111-1111-1111-1111-111111111111",
                schwab_gateway=gateway,
            )

        self.assertEqual(gateway.access_token, "new-access-token")
        self.assertEqual(gateway.account_hash, "hash-ira")
        self.assertEqual(
            snapshot.connected_financial_account_id,
            "22222222-2222-2222-2222-222222222222",
        )
        self.assertEqual(snapshot.provider, "Charles Schwab")
        self.assertEqual(snapshot.source, "schwab_account_sync")
        self.assertNotIn("schwab-refresh-token", snapshot.model_dump_json())
        self.assertNotIn("new-access-token", snapshot.model_dump_json())

    def test_refresh_broker_credential_portfolio_binds_alpaca_account(self) -> None:
        material = BrokerCredentialSecretMaterial(
            broker_credential_id="11111111-1111-1111-1111-111111111111",
            connected_broker_account_id="cfa-scoped-alpaca",
            provider="alpaca",
            environment="paper",
            provider_account_id="provider-account-a",
            status="active",
            is_default=True,
            primary_key="paper-key",
            secondary_secret="paper-secret",
        )
        gateway = StaticAlpacaPortfolioGateway(
            accounts={
                "cfa-scoped-alpaca": AlpacaAccountRecord(
                    account_id="provider-account-a",
                    currency="USD",
                    equity=100,
                    cash=100,
                    buying_power=100,
                    status="ACTIVE",
                )
            }
        )

        with (
            patch(
                "app.portfolio.get_broker_credential_secret_material",
                return_value=material,
            ),
            patch(
                "app.portfolio.build_alpaca_portfolio_gateway",
                return_value=gateway,
            ) as build_gateway,
        ):
            snapshot = refresh_broker_credential_portfolio(
                PROFILE,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                material.broker_credential_id,
                store=MemoryPortfolioSnapshotStore(),
            )

        build_gateway.assert_called_once_with(material)
        self.assertEqual(snapshot.provider_account_id, "provider-account-a")

    def test_refresh_broker_credential_portfolio_preserves_alpaca_stale_data(
        self,
    ) -> None:
        store = MemoryPortfolioSnapshotStore()
        material = BrokerCredentialSecretMaterial(
            broker_credential_id="11111111-1111-1111-1111-111111111111",
            connected_broker_account_id="cfa-scoped-alpaca",
            provider="alpaca",
            environment="paper",
            provider_account_id="provider-account-a",
            status="active",
            is_default=True,
            primary_key="paper-key",
            secondary_secret="paper-secret",
        )
        seed_gateway = StaticAlpacaPortfolioGateway(
            accounts={
                "cfa-scoped-alpaca": AlpacaAccountRecord(
                    account_id="provider-account-a",
                    currency="USD",
                    equity=100,
                    cash=50,
                    buying_power=50,
                    status="ACTIVE",
                )
            },
            positions={
                "cfa-scoped-alpaca": [
                    AlpacaPositionRecord(
                        symbol="SPY",
                        quantity=1,
                        market_value=50,
                        average_entry_price=50,
                    )
                ]
            },
        )
        refresh_alpaca_portfolio(
            PROFILE.accessible_platform_account_ids[0],
            material.connected_broker_account_id,
            gateway=seed_gateway,
            store=store,
        )

        class PartialGateway(StaticAlpacaPortfolioGateway):
            def fetch_positions(
                self,
                connected_financial_account_id: str,
                mode="paper",
            ):
                raise HTTPException(
                    status_code=502,
                    detail={"code": "ALPACA_POSITIONS_UNAVAILABLE"},
                )

            def fetch_orders(self, connected_financial_account_id: str, mode="paper"):
                raise HTTPException(
                    status_code=502,
                    detail={"code": "ALPACA_ORDERS_UNAVAILABLE"},
                )

        with (
            patch(
                "app.portfolio.get_broker_credential_secret_material",
                return_value=material,
            ),
            patch(
                "app.portfolio.build_alpaca_portfolio_gateway",
                return_value=PartialGateway(accounts=seed_gateway.accounts),
            ),
        ):
            snapshot = refresh_broker_credential_portfolio(
                PROFILE,
                PROFILE.accessible_platform_account_ids[0],
                material.broker_credential_id,
                store=store,
            )

        self.assertEqual(snapshot.sync_status, "partial")
        self.assertEqual(snapshot.holdings[0].data_status, "stale")
        self.assertEqual(snapshot.sync_errors[0], "ALPACA_POSITIONS_UNAVAILABLE")

    def test_schwab_sync_failure_persists_stale_snapshot(self) -> None:
        store = MemoryPortfolioSnapshotStore()

        class SuccessfulSchwabGateway:
            def fetch_account_positions(self, *, access_token: str, account_hash: str):
                return (
                    SchwabAccountRecord(
                        account_id="123456789",
                        currency="USD",
                        equity=100,
                        cash=50,
                        buying_power=50,
                        status="MARGIN",
                    ),
                    [
                        SchwabPositionRecord(
                            symbol="SPY",
                            quantity=1,
                            market_value=50,
                            average_entry_price=50,
                        )
                    ],
                    ProviderRequestMetadataResponse(
                        provider="SCHWAB",
                        provider_environment="live",
                        request_id="schwab-account-live-hash-ira",
                        endpoint="/accounts/hash-ira",
                        requested_at="2026-08-19T05:00:00Z",
                        raw_payload_stored=False,
                    ),
                    [],
                )

        previous = refresh_schwab_portfolio(
            PROFILE.accessible_platform_account_ids[0],
            "cfa-schwab",
            access_token="access-token",
            account_hash="hash-ira",
            gateway=SuccessfulSchwabGateway(),
            store=store,
        )

        class FailedSchwabGateway:
            def fetch_account_positions(self, *, access_token: str, account_hash: str):
                raise HTTPException(
                    status_code=502,
                    detail={"code": "SCHWAB_PORTFOLIO_UNAVAILABLE"},
                )

        snapshot = refresh_schwab_portfolio(
            PROFILE.accessible_platform_account_ids[0],
            "cfa-schwab",
            access_token="access-token",
            account_hash="hash-ira",
            gateway=FailedSchwabGateway(),
            store=store,
        )

        self.assertEqual(snapshot.sync_status, "failed")
        self.assertEqual(snapshot.freshness_status, "stale")
        self.assertEqual(snapshot.sync_errors, ["SCHWAB_PORTFOLIO_UNAVAILABLE"])
        self.assertEqual(
            snapshot.last_successful_refresh_at,
            previous.last_successful_refresh_at,
        )
        self.assertEqual(
            store.get_snapshot(
                PROFILE.accessible_platform_account_ids[0],
                "cfa-schwab",
            ).sync_status,
            "failed",
        )

    def test_refresh_broker_credential_rejects_provider_without_sync_adapter(
        self,
    ) -> None:
        def fake_material(*_args, **_kwargs) -> BrokerCredentialSecretMaterial:
            return BrokerCredentialSecretMaterial(
                broker_credential_id="11111111-1111-1111-1111-111111111111",
                connected_broker_account_id="22222222-2222-2222-2222-222222222222",
                provider="robinhood",
                environment="live",
                provider_account_id="rh-crypto-account",
                status="pending_validation",
                is_default=True,
                primary_key="rh-api-key",
                secondary_secret="rh-private-key",
            )

        with patch(
            "app.portfolio.get_broker_credential_secret_material",
            fake_material,
        ):
            with self.assertRaises(HTTPException) as error:
                refresh_broker_credential_portfolio(
                    PROFILE,
                    "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                    "11111111-1111-1111-1111-111111111111",
                )

        self.assertEqual(error.exception.status_code, 422)
        self.assertEqual(
            error.exception.detail,
            "BROKER_CREDENTIAL_SYNC_NOT_SUPPORTED",
        )

    def test_refresh_broker_credential_dispatches_to_registered_provider_adapter(
        self,
    ) -> None:
        material = BrokerCredentialSecretMaterial(
            broker_credential_id="11111111-1111-1111-1111-111111111111",
            connected_broker_account_id="22222222-2222-2222-2222-222222222222",
            provider="robinhood",
            environment="live",
            provider_account_id="rh-crypto-account",
            status="pending_validation",
            is_default=True,
            primary_key="rh-api-key",
            secondary_secret="rh-private-key",
        )
        snapshot = build_portfolio_snapshot(
            platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            connected_financial_account_id=material.connected_broker_account_id,
            provider="Robinhood Crypto",
            provider_environment="live_read_only",
            total_equity=1000,
            cash_balance=1000,
            positions=[],
            as_of=datetime(2026, 6, 7, 14, 0, tzinfo=UTC),
            source="robinhood_account_sync",
        )

        class ProviderAdapterStub:
            called_with: tuple[BrokerCredentialSecretMaterial, str] | None = None

            def refresh(
                self,
                *,
                material: BrokerCredentialSecretMaterial,
                platform_account_id: str,
            ):
                self.called_with = (material, platform_account_id)
                return snapshot

        adapter = ProviderAdapterStub()

        def fake_material(*_args, **_kwargs) -> BrokerCredentialSecretMaterial:
            return material

        with patch(
            "app.portfolio.get_broker_credential_secret_material",
            fake_material,
        ):
            response = refresh_broker_credential_portfolio(
                PROFILE,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                "11111111-1111-1111-1111-111111111111",
                sync_adapters={("robinhood", "live"): adapter},
            )

        self.assertEqual(
            adapter.called_with,
            (material, "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"),
        )
        self.assertEqual(response.provider, "Robinhood Crypto")
        self.assertEqual(response.source, "robinhood_account_sync")

    def test_refresh_broker_credential_rejects_invalid_schwab_secret_material(
        self,
    ) -> None:
        store = MemoryPortfolioSnapshotStore()

        def fake_material(*_args, **_kwargs) -> BrokerCredentialSecretMaterial:
            return BrokerCredentialSecretMaterial(
                broker_credential_id="11111111-1111-1111-1111-111111111111",
                connected_broker_account_id="22222222-2222-2222-2222-222222222222",
                provider="schwab",
                environment="live",
                provider_account_id="hash-ira",
                status="pending_validation",
                is_default=True,
                primary_key="schwab-app-key",
                secondary_secret="not-json",
            )

        with patch(
            "app.portfolio.get_broker_credential_secret_material",
            fake_material,
        ):
            with self.assertRaises(HTTPException) as error:
                refresh_broker_credential_portfolio(
                    PROFILE,
                    "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                    "11111111-1111-1111-1111-111111111111",
                    store=store,
                )

        self.assertEqual(error.exception.status_code, 503)
        self.assertEqual(
            error.exception.detail,
            "SCHWAB_CREDENTIAL_MATERIAL_INVALID",
        )
        snapshot = store.get_snapshot(
            PROFILE.accessible_platform_account_ids[0],
            "22222222-2222-2222-2222-222222222222",
        )
        self.assertIsNotNone(snapshot)
        self.assertEqual(snapshot.sync_status, "failed")
        self.assertEqual(
            snapshot.sync_errors,
            ["SCHWAB_CREDENTIAL_MATERIAL_INVALID"],
        )
        self.assertEqual(snapshot.provider_account_id, "hash-ira")

    def test_refresh_broker_credential_persists_schwab_token_refresh_failure(
        self,
    ) -> None:
        material = BrokerCredentialSecretMaterial(
            broker_credential_id="11111111-1111-1111-1111-111111111111",
            connected_broker_account_id="22222222-2222-2222-2222-222222222222",
            provider="schwab",
            environment="live",
            provider_account_id="hash-ira",
            status="active",
            is_default=True,
            primary_key="schwab-app-key",
            secondary_secret='{"app_secret":"schwab-app-secret","refresh_token":"refresh-token"}',
        )
        store = MemoryPortfolioSnapshotStore()

        with (
            patch(
                "app.portfolio.get_broker_credential_secret_material",
                return_value=material,
            ),
            patch(
                "app.portfolio.refresh_schwab_access_token",
                side_effect=HTTPException(
                    status_code=502,
                    detail={"code": "SCHWAB_TOKEN_REFRESH_FAILED"},
                ),
            ),
        ):
            with self.assertRaises(HTTPException) as error:
                refresh_broker_credential_portfolio(
                    PROFILE,
                    PROFILE.accessible_platform_account_ids[0],
                    material.broker_credential_id,
                    store=store,
                )

        self.assertEqual(
            error.exception.detail,
            {"code": "SCHWAB_TOKEN_REFRESH_FAILED"},
        )
        snapshot = store.get_snapshot(
            PROFILE.accessible_platform_account_ids[0],
            material.connected_broker_account_id,
        )
        self.assertIsNotNone(snapshot)
        self.assertEqual(snapshot.sync_status, "failed")
        self.assertEqual(snapshot.sync_errors, ["SCHWAB_TOKEN_REFRESH_FAILED"])
        self.assertEqual(snapshot.provider_account_id, material.provider_account_id)

    def test_refresh_broker_credential_rejects_malformed_schwab_oauth_material(
        self,
    ) -> None:
        malformed_materials = (
            "[]",
            "null",
            '"scalar"',
            '{"app_secret":"","refresh_token":"refresh-token"}',
            '{"app_secret":"app-secret","refresh_token":""}',
        )

        for secondary_secret in malformed_materials:
            with self.subTest(secondary_secret=secondary_secret):
                material = BrokerCredentialSecretMaterial(
                    broker_credential_id="11111111-1111-1111-1111-111111111111",
                    connected_broker_account_id="22222222-2222-2222-2222-222222222222",
                    provider="schwab",
                    environment="live",
                    provider_account_id="hash-ira",
                    status="active",
                    is_default=True,
                    primary_key="schwab-app-key",
                    secondary_secret=secondary_secret,
                )
                with patch(
                    "app.portfolio.get_broker_credential_secret_material",
                    return_value=material,
                ):
                    with self.assertRaises(HTTPException) as error:
                        refresh_broker_credential_portfolio(
                            PROFILE,
                            PROFILE.accessible_platform_account_ids[0],
                            material.broker_credential_id,
                            store=MemoryPortfolioSnapshotStore(),
                        )

                self.assertEqual(error.exception.status_code, 503)
                self.assertEqual(
                    error.exception.detail,
                    "SCHWAB_CREDENTIAL_MATERIAL_INVALID",
                )

    def test_history_routes_are_authorized_and_reach_durable_operations(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})
        platform_account_id = PROFILE.accessible_platform_account_ids[0]
        snapshot = build_portfolio_snapshot(
            platform_account_id=platform_account_id,
            connected_financial_account_id="cfa-paper-lab",
            provider_environment="paper",
            total_equity=1000,
            cash_balance=100,
            positions=[PortfolioPosition("SPY", 1, 900)],
            as_of=datetime(2026, 8, 19, 3, tzinfo=UTC),
        )
        maintenance = PortfolioSnapshotMaintenanceResponse(
            platform_account_id=platform_account_id,
            retention_days=730,
            pruned_rows=0,
            partitions_created=1,
        )
        with (
            patch("app.main.list_portfolio_snapshot_history", return_value=[snapshot]),
            patch("app.main.get_portfolio_snapshot_at", return_value=snapshot),
            patch(
                "app.main.rebuild_current_portfolio_projection",
                return_value=None,
            ) as rebuild_operation,
            patch(
                "app.main.maintain_portfolio_snapshot_history",
                return_value=maintenance,
            ),
        ):
            history_response = client.get(
                f"/accounts/{platform_account_id}/portfolio/snapshot-history"
                "?connected_financial_account_id=cfa-paper-lab"
            )
            point_in_time_response = client.get(
                f"/accounts/{platform_account_id}/portfolio/snapshot-history/at"
                "?connected_financial_account_id=cfa-paper-lab"
                "&observed_at=2026-08-19T04:00:00Z"
            )
            rebuild_response = client.post(
                f"/accounts/{platform_account_id}/portfolio/snapshot-history/rebuild"
                "?connected_financial_account_id=cfa-paper-lab"
            )
            maintenance_response = client.post(
                f"/accounts/{platform_account_id}/portfolio/snapshot-history/maintenance"
            )

        self.assertEqual(history_response.status_code, 200)
        self.assertEqual(point_in_time_response.status_code, 200)
        self.assertEqual(rebuild_response.status_code, 200)
        self.assertEqual(maintenance_response.status_code, 200)
        rebuild_operation.assert_called_once_with(
            platform_account_id,
            "cfa-paper-lab",
        )

    def test_history_route_returns_cursor_page_when_requested(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})
        platform_account_id = PROFILE.accessible_platform_account_ids[0]
        snapshot = build_portfolio_snapshot(
            platform_account_id=platform_account_id,
            connected_financial_account_id="cfa-paper-lab",
            provider_environment="paper",
            total_equity=1000,
            cash_balance=100,
            positions=[PortfolioPosition("SPY", 1, 900)],
            as_of=datetime(2026, 8, 19, 3, tzinfo=UTC),
        )
        page = PortfolioSnapshotHistoryPageResponse(
            items=[snapshot],
            next_cursor="cursor-1",
            has_more=True,
        )
        with patch("app.main.list_portfolio_snapshot_history", return_value=page):
            response = client.get(
                f"/accounts/{platform_account_id}/portfolio/snapshot-history"
                "?connected_financial_account_id=cfa-paper-lab&limit=1"
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["items"][0]["id"], snapshot.id)
        self.assertEqual(response.json()["next_cursor"], "cursor-1")
        self.assertTrue(response.json()["has_more"])

    def test_history_route_rejects_a_connected_account_outside_context(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})
        response = client.get(
            f"/accounts/{PROFILE.accessible_platform_account_ids[0]}"
            "/portfolio/snapshot-history"
            "?connected_financial_account_id=not-authorized"
        )

        self.assertIn(response.status_code, {403, 404})

    def test_sync_broker_credential_endpoint_returns_portfolio_snapshot(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})
        snapshot = build_portfolio_snapshot(
            platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            connected_financial_account_id="22222222-2222-2222-2222-222222222222",
            provider="Charles Schwab",
            provider_environment="live_read_only",
            total_equity=250000,
            cash_balance=50000,
            positions=[PortfolioPosition("AAPL", 10, 1852.5, 150)],
            as_of=datetime(2026, 6, 7, 14, 0, tzinfo=UTC),
            source="schwab_account_sync",
        )
        calls: list[tuple[str, str]] = []

        def fake_sync(profile, platform_account_id, broker_credential_id):
            calls.append((platform_account_id, broker_credential_id))
            return snapshot

        with patch("app.main.refresh_broker_credential_portfolio", fake_sync):
            response = client.post(
                "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/"
                "broker-credentials/11111111-1111-1111-1111-111111111111/sync"
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            calls,
            [
                (
                    "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                    "11111111-1111-1111-1111-111111111111",
                )
            ],
        )
        self.assertEqual(response.json()["provider"], "Charles Schwab")
