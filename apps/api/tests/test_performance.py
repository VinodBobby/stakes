import unittest
from datetime import UTC, datetime

from app.audit_events import MemoryAuditEventStore, record_audit_event
from app.main import app
from app.paper_orders import PaperOrderStore
from app.performance import get_performance_attribution
from app.portfolio import (
    MemoryPortfolioSnapshotStore,
    PortfolioPosition,
    build_portfolio_snapshot,
)
from app.schemas import (
    PaperOrderApprovalResponse,
    PaperOrderFillResponse,
    PaperOrderResponse,
    PortfolioSnapshotResponse,
    ProviderTransactionEvidenceResponse,
)
from fastapi.testclient import TestClient

ACCOUNT_ID = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"


def _snapshot(
    connected_account_id: str,
    *,
    equity: float,
    baseline_equity: float | None,
    cash_flows: float | None = None,
    fees: float | None = None,
    other_adjustments: float | None = None,
    positions: list[PortfolioPosition] | None = None,
) -> PortfolioSnapshotResponse:
    return build_portfolio_snapshot(
        platform_account_id=ACCOUNT_ID,
        connected_financial_account_id=connected_account_id,
        provider_environment="paper",
        total_equity=equity,
        cash_balance=equity - 60,
        positions=(
            positions
            if positions is not None
            else [PortfolioPosition("AAPL", 1, 60, 50)]
        ),
        as_of=datetime(2026, 8, 20, 14, 5, tzinfo=UTC),
        period_baseline_equity=baseline_equity,
        period_start="2026-08-19T14:00:00Z" if baseline_equity else None,
        period_cash_flows=cash_flows,
        period_fees=fees,
        period_other_adjustments=other_adjustments,
    )


def _order(account_id: str, order_id: str) -> PaperOrderResponse:
    return PaperOrderResponse(
        paper_order_id=order_id,
        client_order_id=f"client-{order_id}",
        provider_order_id=f"provider-{order_id}",
        platform_account_id=ACCOUNT_ID,
        strategy_id="strategy-shared",
        strategy_version_id="strategy-shared-v1",
        decision_id=f"decision-{order_id}",
        preview_id=f"preview-{order_id}",
        confidence_id=f"confidence-{order_id}",
        connected_financial_account_id=account_id,
        symbol="AAPL",
        side="buy",
        notional=15,
        status="filled",
        filled=PaperOrderFillResponse(
            filled_quantity=1,
            average_fill_price=15,
            filled_at="2026-08-20T14:01:00Z",
        ),
        risk_check_status="passed",
        gate_summary=[],
        approval=PaperOrderApprovalResponse(
            approval_id=f"approval-{order_id}",
            approver_user_id="operator-1",
            approved_at="2026-08-20T14:00:30Z",
        ),
        provider_request_metadata=[],
        submitted_at="2026-08-20T14:00:45Z",
        reconciled_at="2026-08-20T14:01:00Z",
    )


class PerformanceAttributionTests(unittest.TestCase):
    def test_completes_fifo_components_and_net_pnl_when_evidence_is_present(
        self,
    ) -> None:
        snapshots = MemoryPortfolioSnapshotStore()
        current = _snapshot(
            "cfa-paper-lab",
            equity=100,
            baseline_equity=71.5,
            cash_flows=2,
            fees=1.5,
            other_adjustments=0,
        )
        snapshots.upsert(
            current,
            nickname="Paper A",
            last_attempted_refresh_at=current.as_of,
            sync_error=None,
        )
        orders = PaperOrderStore()
        orders.upsert(
            _order("cfa-paper-lab", "buy-a").model_copy(
                update={
                    "notional": 100,
                    "submitted_at": "2026-08-19T13:59:00Z",
                    "reconciled_at": "2026-08-19T14:00:00Z",
                    "fees": 0.5,
                    "filled": PaperOrderFillResponse(
                        filled_quantity=2,
                        average_fill_price=50,
                        filled_at="2026-08-19T13:59:00Z",
                    ),
                }
            )
        )
        orders.upsert(
            _order("cfa-paper-lab", "sell-a").model_copy(
                update={
                    "side": "sell",
                    "notional": 70,
                    "submitted_at": "2026-08-20T14:00:45Z",
                    "reconciled_at": "2026-08-20T14:01:00Z",
                    "fees": 1.0,
                    "filled": PaperOrderFillResponse(
                        filled_quantity=1,
                        average_fill_price=70,
                        filled_at="2026-08-20T14:00:45Z",
                    ),
                }
            )
        )

        result = get_performance_attribution(
            ACCOUNT_ID,
            snapshot_store=snapshots,
            order_store=orders,
            audit_store=MemoryAuditEventStore(),
        )

        self.assertEqual(result.realized_pnl, 20)
        self.assertEqual(result.unrealized_pnl, 10)
        self.assertEqual(result.cash_flows, 2)
        self.assertEqual(result.fees, 1.5)
        self.assertEqual(result.net_pnl, 26.5)
        self.assertEqual(result.account_attributions[0].net_pnl, 26.5)
        self.assertEqual(result.strategy_attributions[0].realized_pnl, 20)
        self.assertEqual(result.strategy_attributions[0].unrealized_pnl, 10)
        self.assertEqual(result.other_adjustments, 0)
        self.assertIsNone(result.position_attributions[0].net_pnl)
        self.assertIsNone(result.position_attributions[0].net_pnl_pct)
        self.assertIn("CASH_FLOW_ALLOCATION_UNAVAILABLE", result.limitations)
        self.assertIn("OTHER_ADJUSTMENTS_ALLOCATION_UNAVAILABLE", result.limitations)
        self.assertIsNone(result.strategy_attributions[0].fees)
        self.assertIn("FEES_ALLOCATION_UNAVAILABLE", result.limitations)
        self.assertEqual(
            result.source_data[-1].evaluated_period_start,
            "2026-08-19T14:00:00Z",
        )

    def test_endpoint_exposes_traceable_attribution_and_audit_metadata(self) -> None:
        response = TestClient(
            app,
            headers={"Authorization": "Bearer local-test-token"},
        ).get(f"/accounts/{ACCOUNT_ID}/performance/attribution")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertGreater(len(body["account_attributions"]), 0)
        self.assertGreater(len(body["position_attributions"]), 0)
        self.assertTrue(body["source_data"][0]["source_id"])
        self.assertTrue(body["audit_coverage"]["append_only"])

    def test_uses_provider_evidence_for_component_ledgers(self) -> None:
        snapshots = MemoryPortfolioSnapshotStore()
        current = _snapshot(
            "cfa-paper-lab",
            equity=102,
            baseline_equity=71.5,
            positions=[PortfolioPosition("AAPL", 1, 60, 50)],
        ).model_copy(
            update={
                "transaction_evidence_status": "complete",
                "transaction_evidence": [
                    ProviderTransactionEvidenceResponse(
                        source_id="fill-provider-sell-a",
                        evidence_type="fill",
                        provider_activity_type="FILL",
                        connected_financial_account_id="cfa-paper-lab",
                        source_timestamp="2026-08-20T14:00:45Z",
                        symbol="AAPL",
                        side="sell",
                        quantity=1,
                        unit_price=72,
                        amount=72,
                        order_id="provider-sell-a",
                    ),
                    ProviderTransactionEvidenceResponse(
                        source_id="fee-provider-sell-a",
                        evidence_type="fee",
                        provider_activity_type="FEE",
                        connected_financial_account_id="cfa-paper-lab",
                        source_timestamp="2026-08-20T14:00:46Z",
                        amount=1.5,
                        order_id="provider-sell-a",
                    ),
                    ProviderTransactionEvidenceResponse(
                        source_id="cash-provider-001",
                        evidence_type="cash_flow",
                        provider_activity_type="CSD",
                        connected_financial_account_id="cfa-paper-lab",
                        source_timestamp="2026-08-20T14:00:47Z",
                        amount=2,
                    ),
                    ProviderTransactionEvidenceResponse(
                        source_id="other-provider-001",
                        evidence_type="other_adjustment",
                        provider_activity_type="DIV",
                        connected_financial_account_id="cfa-paper-lab",
                        source_timestamp="2026-08-20T14:00:48Z",
                        symbol="AAPL",
                        amount=0,
                        order_id="provider-sell-a",
                    ),
                ],
            }
        )
        snapshots.upsert(
            current,
            nickname="Paper A",
            last_attempted_refresh_at=current.as_of,
            sync_error=None,
        )
        orders = PaperOrderStore()
        orders.upsert(
            _order("cfa-paper-lab", "buy-a").model_copy(
                update={
                    "notional": 100,
                    "submitted_at": "2026-08-19T13:59:00Z",
                    "reconciled_at": "2026-08-19T14:00:00Z",
                    "fees": 0.5,
                    "filled": PaperOrderFillResponse(
                        filled_quantity=2,
                        average_fill_price=50,
                        filled_at="2026-08-19T13:59:00Z",
                    ),
                }
            )
        )
        orders.upsert(
            _order("cfa-paper-lab", "sell-a").model_copy(
                update={
                    "side": "sell",
                    "notional": 70,
                    "submitted_at": "2026-08-20T14:00:45Z",
                    "reconciled_at": "2026-08-20T14:01:00Z",
                    "fees": 1.0,
                    "filled": PaperOrderFillResponse(
                        filled_quantity=1,
                        average_fill_price=70,
                        filled_at="2026-08-20T14:00:45Z",
                    ),
                }
            )
        )

        result = get_performance_attribution(
            ACCOUNT_ID,
            snapshot_store=snapshots,
            order_store=orders,
            audit_store=MemoryAuditEventStore(),
        )

        self.assertEqual(result.transaction_evidence_status, "complete")
        self.assertEqual(result.cash_flows, 2)
        self.assertEqual(result.fees, 1.5)
        self.assertEqual(result.other_adjustments, 0)
        self.assertEqual(result.realized_pnl, 22)
        self.assertEqual(result.net_pnl, 28.5)
        self.assertEqual(result.account_attributions[0].net_pnl, 28.5)
        self.assertEqual(result.strategy_attributions[0].fees, 1.5)
        self.assertEqual(result.strategy_attributions[0].other_adjustments, 0)
        self.assertEqual(result.position_attributions[0].fees, 1.5)
        self.assertIn("CASH_FLOW_ALLOCATION_UNAVAILABLE", result.limitations)
        self.assertIn("fee-provider-sell-a", {
            source.source_id for source in result.source_data
        })

    def test_cumulative_provider_fills_preserve_historical_fifo_lots(self) -> None:
        snapshots = MemoryPortfolioSnapshotStore()
        current = _snapshot(
            "cfa-paper-lab",
            equity=100,
            baseline_equity=90,
            cash_flows=0,
            fees=0,
            positions=[PortfolioPosition("AAPL", 1, 60, 50)],
        ).model_copy(
            update={
                "transaction_evidence_status": "complete",
                "transaction_evidence": [
                    ProviderTransactionEvidenceResponse(
                        source_id="fill-provider-buy-historical",
                        evidence_type="fill",
                        provider_activity_type="FILL",
                        connected_financial_account_id="cfa-paper-lab",
                        source_timestamp="2026-08-18T14:01:00Z",
                        symbol="AAPL",
                        side="buy",
                        quantity=2,
                        unit_price=50,
                        amount=100,
                        order_id="provider-buy-historical",
                    ),
                    ProviderTransactionEvidenceResponse(
                        source_id="fill-provider-sell-current",
                        evidence_type="fill",
                        provider_activity_type="FILL",
                        connected_financial_account_id="cfa-paper-lab",
                        source_timestamp="2026-08-20T14:01:00Z",
                        symbol="AAPL",
                        side="sell",
                        quantity=1,
                        unit_price=70,
                        amount=70,
                        order_id="provider-sell-current",
                    ),
                ],
            }
        )
        snapshots.upsert(
            current,
            nickname="Paper A",
            last_attempted_refresh_at=current.as_of,
            sync_error=None,
        )
        orders = PaperOrderStore()
        orders.upsert(
            _order("cfa-paper-lab", "buy-historical").model_copy(
                update={
                    "provider_order_id": "provider-buy-historical",
                    "notional": 110,
                    "submitted_at": "2026-08-18T14:00:00Z",
                    "reconciled_at": "2026-08-18T14:01:00Z",
                    "filled": PaperOrderFillResponse(
                        filled_quantity=2,
                        average_fill_price=55,
                        filled_at="2026-08-18T14:01:00Z",
                    ),
                }
            )
        )
        orders.upsert(
            _order("cfa-paper-lab", "sell-current").model_copy(
                update={
                    "provider_order_id": "provider-sell-current",
                    "side": "sell",
                    "notional": 70,
                    "submitted_at": "2026-08-20T14:00:00Z",
                    "reconciled_at": "2026-08-20T14:01:00Z",
                    "filled": PaperOrderFillResponse(
                        filled_quantity=1,
                        average_fill_price=70,
                        filled_at="2026-08-20T14:01:00Z",
                    ),
                }
            )
        )

        result = get_performance_attribution(
            ACCOUNT_ID,
            snapshot_store=snapshots,
            order_store=orders,
            audit_store=MemoryAuditEventStore(),
        )

        self.assertEqual(result.realized_pnl, 20)

    def test_marks_provider_only_fill_unavailable_without_local_ownership(self) -> None:
        snapshots = MemoryPortfolioSnapshotStore()
        current = _snapshot(
            "cfa-paper-lab",
            equity=100,
            baseline_equity=71.5,
        ).model_copy(
            update={
                "transaction_evidence_status": "complete",
                "transaction_evidence": [
                    ProviderTransactionEvidenceResponse(
                        source_id="provider-only-sell",
                        evidence_type="fill",
                        provider_activity_type="FILL",
                        connected_financial_account_id="cfa-paper-lab",
                        source_timestamp="2026-08-20T14:00:45Z",
                        symbol="AAPL",
                        side="sell",
                        quantity=1,
                        unit_price=70,
                        amount=70,
                        order_id="provider-order-not-local",
                    )
                ],
            }
        )
        snapshots.upsert(
            current,
            nickname="Paper A",
            last_attempted_refresh_at=current.as_of,
            sync_error=None,
        )
        orders = PaperOrderStore()
        orders.upsert(
            _order("cfa-paper-lab", "buy-a").model_copy(
                update={
                    "notional": 100,
                    "submitted_at": "2026-08-19T13:59:00Z",
                    "reconciled_at": "2026-08-19T14:00:00Z",
                    "filled": PaperOrderFillResponse(
                        filled_quantity=2,
                        average_fill_price=50,
                        filled_at="2026-08-19T13:59:00Z",
                    ),
                }
            )
        )

        result = get_performance_attribution(
            ACCOUNT_ID,
            snapshot_store=snapshots,
            order_store=orders,
            audit_store=MemoryAuditEventStore(),
        )

        self.assertIsNone(result.realized_pnl)
        self.assertIn(
            "PROVIDER_FILL_OWNERSHIP_UNAVAILABLE",
            result.account_attributions[0].limitations,
        )

    def test_marks_conflicting_provider_fill_unavailable(self) -> None:
        snapshots = MemoryPortfolioSnapshotStore()
        current = _snapshot(
            "cfa-paper-lab",
            equity=100,
            baseline_equity=71.5,
        ).model_copy(
            update={
                "transaction_evidence_status": "complete",
                "transaction_evidence": [
                    ProviderTransactionEvidenceResponse(
                        source_id="conflicting-provider-sell",
                        evidence_type="fill",
                        provider_activity_type="FILL",
                        connected_financial_account_id="cfa-paper-lab",
                        source_timestamp="2026-08-20T14:00:45Z",
                        symbol="MSFT",
                        side="sell",
                        quantity=1,
                        unit_price=70,
                        amount=70,
                        order_id="provider-sell-a",
                    )
                ],
            }
        )
        snapshots.upsert(
            current,
            nickname="Paper A",
            last_attempted_refresh_at=current.as_of,
            sync_error=None,
        )
        orders = PaperOrderStore()
        orders.upsert(
            _order("cfa-paper-lab", "buy-a").model_copy(
                update={
                    "notional": 100,
                    "submitted_at": "2026-08-19T13:59:00Z",
                    "reconciled_at": "2026-08-19T14:00:00Z",
                    "filled": PaperOrderFillResponse(
                        filled_quantity=2,
                        average_fill_price=50,
                        filled_at="2026-08-19T13:59:00Z",
                    ),
                }
            )
        )
        orders.upsert(
            _order("cfa-paper-lab", "sell-a").model_copy(
                update={
                    "side": "sell",
                    "filled": PaperOrderFillResponse(
                        filled_quantity=1,
                        average_fill_price=70,
                        filled_at="2026-08-20T14:00:45Z",
                    ),
                    "reconciled_at": "2026-08-20T14:00:45Z",
                }
            )
        )

        result = get_performance_attribution(
            ACCOUNT_ID,
            snapshot_store=snapshots,
            order_store=orders,
            audit_store=MemoryAuditEventStore(),
        )

        self.assertIsNone(result.realized_pnl)
        self.assertIn(
            "PROVIDER_FILL_CONFLICT",
            result.account_attributions[0].limitations,
        )

    def test_isolates_provider_evidence_to_snapshot_account(self) -> None:
        snapshots = MemoryPortfolioSnapshotStore()
        current = _snapshot(
            "cfa-paper-lab",
            equity=100,
            baseline_equity=90,
        ).model_copy(
            update={
                "transaction_evidence_status": "complete",
                "transaction_evidence": [
                    ProviderTransactionEvidenceResponse(
                        source_id="foreign-fee",
                        evidence_type="fee",
                        provider_activity_type="FEE",
                        connected_financial_account_id="cfa-other",
                        source_timestamp="2026-08-20T14:00:46Z",
                        amount=4,
                    )
                ],
            }
        )
        snapshots.upsert(
            current,
            nickname="Paper A",
            last_attempted_refresh_at=current.as_of,
            sync_error=None,
        )

        result = get_performance_attribution(
            ACCOUNT_ID,
            snapshot_store=snapshots,
            order_store=PaperOrderStore(),
            audit_store=MemoryAuditEventStore(),
        )

        self.assertIsNone(result.fees)
        self.assertIn(
            "PROVIDER_TRANSACTION_ACCOUNT_MISMATCH",
            result.account_attributions[0].limitations,
        )

    def test_marks_stale_provider_evidence_partial(self) -> None:
        snapshots = MemoryPortfolioSnapshotStore()
        current = _snapshot(
            "cfa-paper-lab",
            equity=100,
            baseline_equity=90,
        ).model_copy(
            update={
                "transaction_evidence_status": "partial",
                "transaction_evidence": [
                    ProviderTransactionEvidenceResponse(
                        source_id="stale-fee",
                        evidence_type="fee",
                        provider_activity_type="FEE",
                        connected_financial_account_id="cfa-paper-lab",
                        source_timestamp="2026-08-20T14:00:46Z",
                        data_status="stale",
                        amount=1,
                    )
                ],
                "transaction_evidence_limitations": [
                    "PROVIDER_TRANSACTION_EVIDENCE_STALE"
                ],
            }
        )
        snapshots.upsert(
            current,
            nickname="Paper A",
            last_attempted_refresh_at=current.as_of,
            sync_error=None,
        )

        result = get_performance_attribution(
            ACCOUNT_ID,
            snapshot_store=snapshots,
            order_store=PaperOrderStore(),
            audit_store=MemoryAuditEventStore(),
        )

        self.assertIsNone(result.fees)
        self.assertIn(
            "PROVIDER_TRANSACTION_EVIDENCE_STALE",
            result.limitations,
        )

    def test_marks_equity_change_reconciliation_mismatch(self) -> None:
        snapshots = MemoryPortfolioSnapshotStore()
        current = _snapshot(
            "cfa-paper-lab",
            equity=100,
            baseline_equity=80,
        ).model_copy(
            update={
                "transaction_evidence_status": "complete",
                "transaction_evidence": [],
            }
        )
        snapshots.upsert(
            current,
            nickname="Paper A",
            last_attempted_refresh_at=current.as_of,
            sync_error=None,
        )

        result = get_performance_attribution(
            ACCOUNT_ID,
            snapshot_store=snapshots,
            order_store=PaperOrderStore(),
            audit_store=MemoryAuditEventStore(),
        )

        self.assertIsNone(result.net_pnl)
        self.assertIn(
            "PROVIDER_EQUITY_RECONCILIATION_MISMATCH",
            result.limitations,
        )

    def test_marks_incomplete_provider_evidence_unavailable(self) -> None:
        snapshots = MemoryPortfolioSnapshotStore()
        current = _snapshot(
            "cfa-paper-lab",
            equity=100,
            baseline_equity=90,
        ).model_copy(
            update={
                "transaction_evidence_status": "partial",
                "transaction_evidence": [
                    ProviderTransactionEvidenceResponse(
                        source_id="fee-incomplete",
                        evidence_type="fee",
                        provider_activity_type="FEE",
                        connected_financial_account_id="cfa-paper-lab",
                        source_timestamp="2026-08-20T14:00:46Z",
                        data_status="incomplete",
                        limitations=["ALPACA_ACTIVITY_AMOUNT_MISSING"],
                    )
                ],
                "transaction_evidence_limitations": [
                    "ALPACA_ACTIVITY_AMOUNT_MISSING"
                ],
            }
        )
        snapshots.upsert(
            current,
            nickname="Paper A",
            last_attempted_refresh_at=current.as_of,
            sync_error=None,
        )

        result = get_performance_attribution(
            ACCOUNT_ID,
            snapshot_store=snapshots,
            order_store=PaperOrderStore(),
            audit_store=MemoryAuditEventStore(),
        )

        self.assertEqual(result.transaction_evidence_status, "partial")
        self.assertIsNone(result.fees)
        self.assertIn("ALPACA_ACTIVITY_AMOUNT_MISSING", result.limitations)
        self.assertIn(
            "PROVIDER_TRANSACTION_EVIDENCE_INCOMPLETE",
            result.account_attributions[0].limitations,
        )
        provider_source = next(
            source
            for source in result.source_data
            if source.source_id == "fee-incomplete"
        )
        self.assertIn(
            "ALPACA_ACTIVITY_AMOUNT_MISSING",
            provider_source.limitations,
        )

    def test_keeps_account_and_strategy_attribution_scoped(self) -> None:
        snapshots = MemoryPortfolioSnapshotStore()
        for account_id, equity, nickname in [
            ("cfa-paper-lab", 100, "Paper A"),
            ("cfa-etf-paper", 200, "Paper B"),
        ]:
            current = _snapshot(
                account_id,
                equity=equity,
                baseline_equity=equity - 10,
            )
            snapshots.upsert(
                current,
                nickname=nickname,
                last_attempted_refresh_at=current.as_of,
                sync_error=None,
            )

        orders = PaperOrderStore()
        orders.upsert(_order("cfa-paper-lab", "order-a"))
        orders.upsert(_order("cfa-etf-paper", "order-b"))
        orders.upsert(
            _order("cfa-paper-lab", "order-old").model_copy(
                update={
                    "submitted_at": "2026-08-01T14:00:00Z",
                    "reconciled_at": "2026-08-01T14:01:00Z",
                    "filled": PaperOrderFillResponse(
                        filled_quantity=1,
                        average_fill_price=15,
                        filled_at="2026-08-01T14:01:00Z",
                    ),
                }
            )
        )
        audits = MemoryAuditEventStore()
        for action, object_id in [
            ("paper_order.approved", "order-a"),
            ("paper_order.submitted", "order-a"),
            ("paper_order.reconciled", "order-a"),
            ("risk.override_created", "override-1"),
        ]:
            record_audit_event(
                platform_account_id=ACCOUNT_ID,
                action=action,  # type: ignore[arg-type]
                object_type=(
                    "risk_override"
                    if action == "risk.override_created"
                    else "paper_order"
                ),
                object_id=object_id,
                occurred_at="2026-08-20T14:02:00Z",
                store=audits,
            )

        result = get_performance_attribution(
            ACCOUNT_ID,
            snapshot_store=snapshots,
            order_store=orders,
            audit_store=audits,
        )

        self.assertEqual(result.total_equity, 300)
        self.assertIsNone(result.net_pnl)
        self.assertEqual(result.observed_equity_change, 20)
        self.assertEqual(len(result.account_attributions), 2)
        self.assertEqual(
            {row.connected_financial_account_id for row in result.account_attributions},
            {"cfa-paper-lab", "cfa-etf-paper"},
        )
        self.assertEqual(len(result.strategy_attributions), 1)
        self.assertEqual(
            result.strategy_attributions[0].connected_financial_account_ids,
            ["cfa-etf-paper", "cfa-paper-lab"],
        )
        self.assertEqual(result.strategy_attributions[0].activity_count, 2)
        self.assertEqual(result.account_attributions[0].activity_count, 1)
        self.assertEqual(result.audit_coverage.approval_count, 1)
        self.assertEqual(result.audit_coverage.order_count, 1)
        self.assertEqual(result.audit_coverage.fill_count, 1)
        self.assertEqual(result.audit_coverage.override_count, 1)
        self.assertEqual(
            result.audit_coverage.missing_object_ids,
            [
                "order-b:paper_order.approved",
                "order-b:paper_order.reconciled",
                "order-b:paper_order.submitted",
            ],
        )
        self.assertEqual(
            {source.source_type for source in result.source_data},
            {"portfolio_snapshot", "paper_order"},
        )
        self.assertEqual(
            len(
                [
                    source
                    for source in result.source_data
                    if source.source_type == "portfolio_snapshot"
                ]
            ),
            2,
        )
        self.assertIn("ps-", result.position_attributions[0].source_ids[0])

    def test_reports_missing_baseline_and_unavailable_cost_data(self) -> None:
        snapshots = MemoryPortfolioSnapshotStore()
        current = _snapshot(
            "cfa-paper-lab",
            equity=100,
            baseline_equity=None,
        )
        snapshots.upsert(
            current,
            nickname="Paper A",
            last_attempted_refresh_at=current.as_of,
            sync_error=None,
        )

        orders = PaperOrderStore()
        orders.upsert(
            _order("cfa-paper-lab", "order-old").model_copy(
                update={
                    "submitted_at": "2026-08-01T14:00:00Z",
                    "reconciled_at": "2026-08-01T14:01:00Z",
                }
            )
        )

        result = get_performance_attribution(
            ACCOUNT_ID,
            snapshot_store=snapshots,
            order_store=orders,
            audit_store=MemoryAuditEventStore(),
        )

        self.assertIsNone(result.net_pnl)
        self.assertIn("PERFORMANCE_BASELINE_UNAVAILABLE", result.limitations)
        self.assertIn("ORDER_PERIOD_FILTER_UNAVAILABLE", result.limitations)
        self.assertEqual(result.account_attributions[0].activity_count, 0)
        self.assertNotIn(
            "order-old",
            {source.source_id for source in result.source_data},
        )
        self.assertIsNone(result.realized_pnl)
        self.assertIsNone(result.cash_flows)
        self.assertIsNone(result.fees)

    def test_uses_one_reported_period_for_all_account_orders(self) -> None:
        snapshots = MemoryPortfolioSnapshotStore()
        account_a = _snapshot(
            "cfa-paper-lab",
            equity=100,
            baseline_equity=90,
        )
        account_b = _snapshot(
            "cfa-etf-paper",
            equity=200,
            baseline_equity=190,
        )
        account_b = account_b.model_copy(
            update={
                "performance": account_b.performance.model_copy(
                    update={"period_start": "2026-08-20T14:01:00Z"}
                )
            }
        )
        for snapshot in [account_a, account_b]:
            snapshots.upsert(
                snapshot,
                nickname=snapshot.connected_financial_account_id,
                last_attempted_refresh_at=snapshot.as_of,
                sync_error=None,
            )

        orders = PaperOrderStore()
        orders.upsert(_order("cfa-paper-lab", "order-before-aggregate-period"))

        result = get_performance_attribution(
            ACCOUNT_ID,
            snapshot_store=snapshots,
            order_store=orders,
            audit_store=MemoryAuditEventStore(),
        )

        self.assertEqual(result.period_start, "2026-08-20T14:01:00Z")
        self.assertIn("PERIOD_ALIGNMENT_UNAVAILABLE", result.limitations)
        self.assertEqual(
            next(
                row
                for row in result.account_attributions
                if row.connected_financial_account_id == "cfa-paper-lab"
            ).activity_count,
            1,
        )
        self.assertIsNone(result.net_pnl)
        self.assertEqual(len(result.strategy_attributions), 1)
        self.assertIsNone(result.strategy_attributions[0].net_pnl)

    def test_filters_filled_orders_by_fill_time(self) -> None:
        snapshots = MemoryPortfolioSnapshotStore()
        current = _snapshot(
            "cfa-paper-lab",
            equity=100,
            baseline_equity=90,
        )
        snapshots.upsert(
            current,
            nickname="Paper A",
            last_attempted_refresh_at=current.as_of,
            sync_error=None,
        )
        orders = PaperOrderStore()
        orders.upsert(
            _order("cfa-paper-lab", "order-submitted-in-period").model_copy(
                update={
                    "submitted_at": "2026-08-20T13:59:00Z",
                    "reconciled_at": "2026-08-20T14:01:00Z",
                }
            )
        )

        result = get_performance_attribution(
            ACCOUNT_ID,
            snapshot_store=snapshots,
            order_store=orders,
            audit_store=MemoryAuditEventStore(),
        )

        self.assertEqual(result.account_attributions[0].activity_count, 1)
        self.assertEqual(result.strategy_attributions[0].activity_count, 1)
        order_source = next(
            source
            for source in result.source_data
            if source.source_id == "order-submitted-in-period"
        )
        self.assertEqual(order_source.recorded_at, "2026-08-20T14:01:00Z")

    def test_includes_carried_strategy_lots_and_fifo_sources(self) -> None:
        snapshots = MemoryPortfolioSnapshotStore()
        current = _snapshot(
            "cfa-paper-lab",
            equity=100,
            baseline_equity=90,
            cash_flows=0,
        )
        snapshots.upsert(
            current,
            nickname="Paper A",
            last_attempted_refresh_at=current.as_of,
            sync_error=None,
        )
        orders = PaperOrderStore()
        orders.upsert(
            _order("cfa-paper-lab", "historical-buy").model_copy(
                update={
                    "submitted_at": "2026-08-18T14:00:00Z",
                    "reconciled_at": "2026-08-18T14:01:00Z",
                    "filled": PaperOrderFillResponse(
                        filled_quantity=1,
                        average_fill_price=50,
                        filled_at="2026-08-18T14:01:00Z",
                    ),
                    "fees": 0,
                }
            )
        )

        result = get_performance_attribution(
            ACCOUNT_ID,
            snapshot_store=snapshots,
            order_store=orders,
            audit_store=MemoryAuditEventStore(),
        )

        strategy = result.strategy_attributions[0]
        self.assertEqual(strategy.activity_count, 0)
        self.assertEqual(strategy.unrealized_pnl, 10)
        self.assertIn("historical-buy", strategy.source_ids)
        self.assertIn("ps-", strategy.source_ids[0])

    def test_blocks_strategy_unrealized_pnl_on_cost_basis_mismatch(self) -> None:
        snapshots = MemoryPortfolioSnapshotStore()
        current = _snapshot(
            "cfa-paper-lab",
            equity=100,
            baseline_equity=90,
            cash_flows=0,
        )
        snapshots.upsert(
            current,
            nickname="Paper A",
            last_attempted_refresh_at=current.as_of,
            sync_error=None,
        )
        orders = PaperOrderStore()
        orders.upsert(
            _order("cfa-paper-lab", "cost-basis-mismatch").model_copy(
                update={
                    "submitted_at": "2026-08-18T14:00:00Z",
                    "reconciled_at": "2026-08-18T14:01:00Z",
                    "fees": 0,
                    "filled": PaperOrderFillResponse(
                        filled_quantity=1,
                        average_fill_price=40,
                        filled_at="2026-08-18T14:01:00Z",
                    ),
                }
            )
        )

        result = get_performance_attribution(
            ACCOUNT_ID,
            snapshot_store=snapshots,
            order_store=orders,
            audit_store=MemoryAuditEventStore(),
        )

        strategy = result.strategy_attributions[0]
        self.assertIsNone(strategy.unrealized_pnl)
        self.assertIn("STRATEGY_COST_BASIS_MISMATCH", strategy.limitations)
        self.assertIn("STRATEGY_POSITION_MAPPING_UNAVAILABLE", strategy.limitations)

    def test_missing_snapshot_does_not_crash_carried_strategy_attribution(self) -> None:
        snapshots = MemoryPortfolioSnapshotStore()
        orders = PaperOrderStore()
        orders.upsert(
            _order("cfa-paper-lab", "carried-without-snapshot").model_copy(
                update={
                    "submitted_at": "2026-08-18T14:00:00Z",
                    "reconciled_at": "2026-08-18T14:01:00Z",
                    "fees": 0,
                    "filled": PaperOrderFillResponse(
                        filled_quantity=1,
                        average_fill_price=50,
                        filled_at="2026-08-18T14:01:00Z",
                    ),
                }
            )
        )

        result = get_performance_attribution(
            ACCOUNT_ID,
            snapshot_store=snapshots,
            order_store=orders,
            audit_store=MemoryAuditEventStore(),
        )

        strategy = result.strategy_attributions[0]
        self.assertIsNone(strategy.unrealized_pnl)
        self.assertIsNone(strategy.net_pnl)
        self.assertIn("PORTFOLIO_SNAPSHOT_UNAVAILABLE", strategy.limitations)
        self.assertIn("STRATEGY_POSITION_MAPPING_UNAVAILABLE", strategy.limitations)

    def test_missing_fill_time_marks_financial_components_unavailable(self) -> None:
        snapshots = MemoryPortfolioSnapshotStore()
        current = _snapshot(
            "cfa-paper-lab",
            equity=100,
            baseline_equity=90,
        )
        snapshots.upsert(
            current,
            nickname="Paper A",
            last_attempted_refresh_at=current.as_of,
            sync_error=None,
        )
        orders = PaperOrderStore()
        orders.upsert(
            _order("cfa-paper-lab", "missing-fill-time").model_copy(
                update={
                    "fees": 0,
                    "filled": PaperOrderFillResponse(
                        filled_quantity=1,
                        average_fill_price=50,
                        filled_at=None,
                    ),
                }
            )
        )

        result = get_performance_attribution(
            ACCOUNT_ID,
            snapshot_store=snapshots,
            order_store=orders,
            audit_store=MemoryAuditEventStore(),
        )

        self.assertIsNone(result.net_pnl)
        self.assertIn("ORDER_FILL_TIME_UNAVAILABLE", result.limitations)
        self.assertEqual(result.source_data[-1].data_status, "incomplete")

    def test_missing_snapshot_holding_blocks_account_net_pnl(self) -> None:
        snapshots = MemoryPortfolioSnapshotStore()
        current = _snapshot(
            "cfa-paper-lab",
            equity=100,
            baseline_equity=90,
            cash_flows=0,
            fees=0,
        ).model_copy(update={"holdings": []})
        snapshots.upsert(
            current,
            nickname="Paper A",
            last_attempted_refresh_at=current.as_of,
            sync_error=None,
        )
        orders = PaperOrderStore()
        orders.upsert(
            _order("cfa-paper-lab", "open-lot").model_copy(
                update={
                    "submitted_at": "2026-08-18T14:00:00Z",
                    "reconciled_at": "2026-08-18T14:01:00Z",
                    "fees": 0,
                    "filled": PaperOrderFillResponse(
                        filled_quantity=1,
                        average_fill_price=50,
                        filled_at="2026-08-18T14:01:00Z",
                    ),
                }
            )
        )

        result = get_performance_attribution(
            ACCOUNT_ID,
            snapshot_store=snapshots,
            order_store=orders,
            audit_store=MemoryAuditEventStore(),
        )

        self.assertIsNone(result.account_attributions[0].unrealized_pnl)
        self.assertIsNone(result.account_attributions[0].net_pnl)
        self.assertIsNone(result.unrealized_pnl)
        self.assertIn("POSITION_MARKET_VALUE_UNAVAILABLE", result.limitations)

    def test_fifo_realized_pnl_follows_originating_lot_strategy(self) -> None:
        snapshots = MemoryPortfolioSnapshotStore()
        current = _snapshot(
            "cfa-paper-lab",
            equity=100,
            baseline_equity=90,
            cash_flows=0,
            fees=0,
        )
        snapshots.upsert(
            current,
            nickname="Paper A",
            last_attempted_refresh_at=current.as_of,
            sync_error=None,
        )
        orders = PaperOrderStore()
        orders.upsert(
            _order("cfa-paper-lab", "strategy-a-buy").model_copy(
                update={
                    "strategy_id": "strategy-a",
                    "strategy_version_id": "strategy-a-v1",
                    "submitted_at": "2026-08-18T14:00:00Z",
                    "reconciled_at": "2026-08-18T14:01:00Z",
                    "fees": 0,
                    "filled": PaperOrderFillResponse(
                        filled_quantity=2,
                        average_fill_price=50,
                        filled_at="2026-08-18T14:01:00Z",
                    ),
                }
            )
        )
        orders.upsert(
            _order("cfa-paper-lab", "strategy-b-sell").model_copy(
                update={
                    "strategy_id": "strategy-b",
                    "strategy_version_id": "strategy-b-v1",
                    "side": "sell",
                    "notional": 70,
                    "fees": 0,
                    "filled": PaperOrderFillResponse(
                        filled_quantity=1,
                        average_fill_price=70,
                        filled_at="2026-08-20T14:01:00Z",
                    ),
                }
            )
        )

        result = get_performance_attribution(
            ACCOUNT_ID,
            snapshot_store=snapshots,
            order_store=orders,
            audit_store=MemoryAuditEventStore(),
        )

        realized_by_strategy = {
            row.strategy_id: row.realized_pnl
            for row in result.strategy_attributions
        }
        self.assertEqual(realized_by_strategy["strategy-a"], 20)
        self.assertEqual(realized_by_strategy["strategy-b"], 0)
        self.assertEqual(sum(value or 0 for value in realized_by_strategy.values()), 20)
