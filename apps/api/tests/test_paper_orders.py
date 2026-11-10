import unittest
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

from app.alpaca import (
    AlpacaOrderRecord,
    StaticAlpacaPaperOrdersGateway,
)
from app.audit_events import list_audit_events, reset_audit_event_store
from app.decisions import build_single_stock_decision, demo_single_stock_signal
from app.identity import get_platform_account
from app.main import app
from app.operations import _paper_order_rows
from app.order_previews import build_paper_order_preview
from app.paper_orders import (
    MemoryPaperOrderRecoveryStore,
    PaperOrderStore,
    PostgresPaperOrderStore,
    _account_scoped_order_token,
    cancel_paper_order_recovery,
    confirm_paper_order_recovery,
    create_paper_order_recovery,
    get_paper_order,
    get_paper_order_recovery,
    list_paper_order_recoveries,
    list_paper_orders,
    reconcile_paper_order,
    retry_paper_order_recovery,
    submit_paper_order,
)
from app.portfolio import PortfolioPosition, build_portfolio_snapshot
from app.schemas import (
    PaperOrderActionRequest,
    PaperOrderApprovalRequest,
    PaperOrderApprovalResponse,
)
from app.strategies import sample_strategy_versions
from fastapi import HTTPException
from fastapi.testclient import TestClient


def _approved_preview(
    platform_account_id: str = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
):
    strategy = sample_strategy_versions(platform_account_id)[0].model_copy(
        update={
            "target_stock_allocation_pct": 10,
            "target_cash_allocation_pct": 90,
            "max_stock_allocation_pct": 30,
        }
    )
    portfolio = build_portfolio_snapshot(
        platform_account_id=platform_account_id,
        connected_financial_account_id="cfa-paper-lab",
        provider_environment="paper",
        total_equity=200000,
        cash_balance=190000,
        positions=[PortfolioPosition("AAPL", 20, 10000, 500)],
        broker_capabilities=["order_submit", "paper_trading"],
        as_of=datetime(2026, 5, 13, 15, 30, tzinfo=UTC),
    )
    decision = build_single_stock_decision(
        platform_account_id=platform_account_id,
        strategy=strategy,
        portfolio=portfolio,
        signal=demo_single_stock_signal(),
    )
    return build_paper_order_preview(
        platform_account_id=platform_account_id,
        connected_financial_account_id="cfa-paper-lab",
        strategy=strategy,
        decision=decision,
        portfolio=portfolio,
    )


def _approval(preview_id: str) -> PaperOrderApprovalRequest:
    return PaperOrderApprovalRequest(
        preview_id=preview_id,
        approver_user_id="user-admin-operator",
        approved_at="2026-05-13T15:35:00Z",
    )


class FailingAuditStore:
    def upsert(self, _event) -> None:
        raise RuntimeError("audit store unavailable")

    def list_for_account(self, _platform_account_id: str) -> list:
        return []


class FailingSubmittedAuditStore:
    def __init__(self) -> None:
        self.events = []

    def upsert(self, event) -> None:
        if len(self.events) == 1:
            raise RuntimeError("submitted audit store unavailable")
        self.events.append(event)

    def list_for_account(self, _platform_account_id: str) -> list:
        return list(self.events)


class FailsOnceAuditStore:
    def __init__(self) -> None:
        self.events = []
        self.failures_remaining = 1

    def upsert(self, event) -> None:
        if self.failures_remaining:
            self.failures_remaining -= 1
            raise RuntimeError("recovery audit store unavailable")
        self.events.append(event)

    def list_for_account(self, _platform_account_id: str) -> list:
        return list(self.events)


class FailsOnSecondAuditStore:
    def __init__(self) -> None:
        self.events = []
        self.failed = False

    def upsert(self, event) -> None:
        if len(self.events) == 1 and not self.failed:
            self.failed = True
            raise RuntimeError("recovery completion audit unavailable")
        self.events.append(event)

    def list_for_account(self, _platform_account_id: str) -> list:
        return list(self.events)


class FailsOnceRecoveryStore(MemoryPaperOrderRecoveryStore):
    def __init__(self) -> None:
        super().__init__()
        self.failures_remaining = 1

    def append(self, recovery) -> None:
        if self.failures_remaining:
            self.failures_remaining -= 1
            raise RuntimeError("recovery store unavailable")
        super().append(recovery)


class FailingCancelGateway(StaticAlpacaPaperOrdersGateway):
    def cancel_order(self, _client_order_id: str, _mode: str = "paper"):
        raise RuntimeError("provider cancellation unavailable")


class RetryableFailingCancelGateway(FailingCancelGateway):
    def __init__(self) -> None:
        super().__init__()
        self.failures_remaining = 1

    def cancel_order(self, client_order_id: str, mode: str = "paper"):
        if self.failures_remaining:
            self.failures_remaining -= 1
            raise RuntimeError("provider cancellation unavailable")
        return StaticAlpacaPaperOrdersGateway.cancel_order(
            self,
            client_order_id,
            mode,
        )


class FailingFetchGateway(FailingCancelGateway):
    def fetch_order(self, _client_order_id: str, _mode: str = "paper"):
        raise TimeoutError("provider request timed out")


class TimeoutThenFetchGateway(FailingCancelGateway):
    def __init__(self) -> None:
        super().__init__()
        self.failures_remaining = 1

    def fetch_order(self, client_order_id: str, mode: str = "paper"):
        if self.failures_remaining:
            self.failures_remaining -= 1
            raise TimeoutError("provider request timed out")
        return StaticAlpacaPaperOrdersGateway.fetch_order(
            self,
            client_order_id,
            mode,
        )


def _client_order_id(preview) -> str:
    token = _account_scoped_order_token(
        preview.platform_account_id,
        preview.preview_id,
    )
    return f"co-{token}"


def _paper_order_id(preview) -> str:
    token = _account_scoped_order_token(
        preview.platform_account_id,
        preview.preview_id,
    )
    return f"po-{token}"


class PaperOrderSubmitTests(unittest.TestCase):
    def test_approval_timestamps_require_iso_datetime(self) -> None:
        with self.assertRaises(ValueError):
            PaperOrderApprovalRequest(
                preview_id="preview-1",
                approver_user_id="user-1",
                approved_at="not-a-datetime",
            )
        with self.assertRaises(ValueError):
            PaperOrderApprovalResponse(
                approval_id="approval-1",
                approver_user_id="user-1",
                approved_at="not-a-datetime",
            )

    def setUp(self) -> None:
        reset_audit_event_store()

    def test_submits_paper_order_with_deterministic_client_order_id(self) -> None:
        preview = _approved_preview()
        store = PaperOrderStore()
        gateway = StaticAlpacaPaperOrdersGateway()

        order = submit_paper_order(
            platform_account_id=preview.platform_account_id,
            strategy_id=preview.strategy_id,
            request=_approval(preview.preview_id),
            actor_user_id="usr-admin",
            preview_builder=lambda *_a, **_k: preview,
            store=store,
            gateway=gateway,
        )

        self.assertEqual(order.client_order_id, _client_order_id(preview))
        self.assertEqual(order.paper_order_id, _paper_order_id(preview))
        self.assertEqual(order.provider_order_id, f"alpaca-{_client_order_id(preview)}")
        self.assertEqual(order.status, "accepted")
        self.assertEqual(order.side, preview.side)
        self.assertEqual(order.symbol, preview.symbol)
        self.assertEqual(order.decision_id, preview.decision_id)
        self.assertEqual(order.strategy_version_id, preview.strategy_version_id)
        self.assertEqual(order.preview_id, preview.preview_id)
        self.assertEqual(order.approval.approver_user_id, "usr-admin")
        self.assertNotEqual(
            order.approval.approved_at,
            _approval(preview.preview_id).approved_at,
        )
        self.assertEqual(order.approval.approval_id, f"appr-{preview.preview_id}")
        self.assertEqual(order.risk_check_status, "passed")
        self.assertEqual(len(order.gate_summary), len(preview.gates))
        self.assertEqual(len(order.provider_request_metadata), 1)
        self.assertIsNone(order.reconciled_at)
        audit_events = list_audit_events(
            preview.platform_account_id,
            action="paper_order.submitted",
        )
        self.assertEqual(
            [event.object_id for event in audit_events],
            [order.paper_order_id],
        )
        approval_events = list_audit_events(
            preview.platform_account_id,
            action="paper_order.approved",
        )
        self.assertEqual(approval_events[0].actor_id, "usr-admin")
        self.assertIn("RISK_CHECK_PASSED", approval_events[0].reason_codes)
        self.assertEqual(approval_events[0].policy_version, 1)
        self.assertIsNotNone(approval_events[0].policy_evaluated_inputs)
        self.assertIsNotNone(approval_events[0].policy_audit_evidence)

    def test_audit_failure_prevents_local_order_persistence(self) -> None:
        preview = _approved_preview()
        store = PaperOrderStore()
        gateway = StaticAlpacaPaperOrdersGateway()

        with self.assertRaisesRegex(RuntimeError, "audit store unavailable"):
            submit_paper_order(
                platform_account_id=preview.platform_account_id,
                strategy_id=preview.strategy_id,
                request=_approval(preview.preview_id),
                actor_user_id="usr-admin",
                preview_builder=lambda *_a, **_k: preview,
                store=store,
                audit_store=FailingAuditStore(),
                gateway=gateway,
            )

        self.assertEqual(gateway.submitted_orders, {})
        self.assertEqual(
            list_paper_orders(preview.platform_account_id, store=store),
            [],
        )

    def test_submitted_audit_failure_cancels_provider_order(self) -> None:
        preview = _approved_preview()
        store = PaperOrderStore()
        gateway = StaticAlpacaPaperOrdersGateway()

        with self.assertRaisesRegex(RuntimeError, "submitted audit store unavailable"):
            submit_paper_order(
                platform_account_id=preview.platform_account_id,
                strategy_id=preview.strategy_id,
                request=_approval(preview.preview_id),
                actor_user_id="usr-admin",
                preview_builder=lambda *_a, **_k: preview,
                store=store,
                audit_store=FailingSubmittedAuditStore(),
                gateway=gateway,
            )

        self.assertEqual(
            gateway.submitted_orders[_client_order_id(preview)].status,
            "cancelled",
        )
        self.assertEqual(
            list_paper_orders(preview.platform_account_id, store=store),
            [],
        )

    def test_failed_cancellation_keeps_local_order_for_recovery(self) -> None:
        preview = _approved_preview()
        store = PaperOrderStore()

        with self.assertRaisesRegex(RuntimeError, "provider cancellation failed"):
            submit_paper_order(
                platform_account_id=preview.platform_account_id,
                strategy_id=preview.strategy_id,
                request=_approval(preview.preview_id),
                actor_user_id="usr-admin",
                preview_builder=lambda *_a, **_k: preview,
                store=store,
                audit_store=FailingSubmittedAuditStore(),
                gateway=FailingCancelGateway(),
            )

        recovered = list_paper_orders(preview.platform_account_id, store=store)
        self.assertEqual(len(recovered), 1)
        self.assertEqual(recovered[0].paper_order_id, _paper_order_id(preview))

    def test_failed_cancellation_creates_append_only_recovery_record(self) -> None:
        preview = _approved_preview()
        store = PaperOrderStore()
        recovery_store = MemoryPaperOrderRecoveryStore()

        with self.assertRaisesRegex(RuntimeError, "provider cancellation failed"):
            submit_paper_order(
                platform_account_id=preview.platform_account_id,
                strategy_id=preview.strategy_id,
                request=_approval(preview.preview_id),
                actor_user_id="usr-admin",
                preview_builder=lambda *_a, **_k: preview,
                store=store,
                recovery_store=recovery_store,
                audit_store=FailingSubmittedAuditStore(),
                gateway=FailingCancelGateway(),
            )

        recoveries = list_paper_order_recoveries(
            preview.platform_account_id,
            recovery_store=recovery_store,
        )
        self.assertEqual(len(recoveries), 1)
        recovery = recoveries[0]
        self.assertEqual(recovery.status, "open")
        self.assertEqual(recovery.client_order_id, _client_order_id(preview))
        self.assertIn("PAPER_ORDER_CANCELLATION_FAILED", recovery.reason_codes)
        self.assertEqual(recovery.source_timestamp, recovery.submitted_at)
        self.assertEqual(recovery_store.event_count, 1)

    def test_transient_recovery_store_failure_is_retried(self) -> None:
        preview = _approved_preview()
        store = PaperOrderStore()
        recovery_store = FailsOnceRecoveryStore()

        with self.assertRaisesRegex(RuntimeError, "provider cancellation failed"):
            submit_paper_order(
                platform_account_id=preview.platform_account_id,
                strategy_id=preview.strategy_id,
                request=_approval(preview.preview_id),
                actor_user_id="usr-admin",
                preview_builder=lambda *_a, **_k: preview,
                store=store,
                recovery_store=recovery_store,
                audit_store=FailingSubmittedAuditStore(),
                gateway=FailingCancelGateway(),
            )

        recoveries = list_paper_order_recoveries(
            preview.platform_account_id,
            recovery_store=recovery_store,
        )
        self.assertEqual(len(recoveries), 1)
        self.assertEqual(recoveries[0].status, "open")
        self.assertEqual(recovery_store.event_count, 1)

    def test_recovery_retry_missing_order_records_audit_transition(self) -> None:
        preview = _approved_preview()
        store = PaperOrderStore()
        gateway = StaticAlpacaPaperOrdersGateway()
        recovery_store = MemoryPaperOrderRecoveryStore()
        order = submit_paper_order(
            platform_account_id=preview.platform_account_id,
            strategy_id=preview.strategy_id,
            request=_approval(preview.preview_id),
            actor_user_id="usr-admin",
            preview_builder=lambda *_a, **_k: preview,
            store=store,
            gateway=gateway,
        )
        recovery = create_paper_order_recovery(
            order,
            failure_reason="PAPER_ORDER_NOT_FOUND",
            reason_codes=["PAPER_ORDER_NOT_FOUND"],
            source_id="audit-recovery",
            source_timestamp=order.submitted_at,
            recovery_store=recovery_store,
        )

        failed = retry_paper_order_recovery(
            platform_account_id=preview.platform_account_id,
            recovery_id=recovery.recovery_id,
            request=PaperOrderActionRequest(
                reason="Retry missing paper order",
                confirmed=True,
                idempotency_key="recovery-missing-order-1",
            ),
            actor_user_id="usr-operator",
            store=PaperOrderStore(),
            recovery_store=recovery_store,
            gateway=gateway,
        )

        self.assertEqual(failed.action_history[-1].phase, "failed")
        audits = list_audit_events(
            preview.platform_account_id,
            action="paper_order.recovery_retried",
        )
        self.assertEqual(audits[-1].outcome, "failed")
        self.assertIn("PAPER_ORDER_NOT_FOUND", audits[-1].reason_codes)

    def test_recovery_cancel_filled_order_records_audit_transition(self) -> None:
        preview = _approved_preview()
        store = PaperOrderStore()
        recovery_store = MemoryPaperOrderRecoveryStore()
        gateway = StaticAlpacaPaperOrdersGateway()
        order = submit_paper_order(
            platform_account_id=preview.platform_account_id,
            strategy_id=preview.strategy_id,
            request=_approval(preview.preview_id),
            actor_user_id="usr-admin",
            preview_builder=lambda *_a, **_k: preview,
            store=store,
            gateway=gateway,
        )
        recovery = create_paper_order_recovery(
            order,
            failure_reason="AUDIT_PERSISTENCE_FAILED",
            reason_codes=["AUDIT_PERSISTENCE_FAILED"],
            source_id="audit-recovery",
            source_timestamp=order.submitted_at,
            recovery_store=recovery_store,
        )
        gateway.reconciliation_steps[order.client_order_id] = [
            replace(
                gateway.submitted_orders[order.client_order_id],
                status="filled",
                filled_quantity=1.0,
                filled_average_price=100.0,
                filled_at="2026-05-13T15:31:00Z",
            )
        ]

        failed = cancel_paper_order_recovery(
            platform_account_id=preview.platform_account_id,
            recovery_id=recovery.recovery_id,
            request=PaperOrderActionRequest(
                reason="Cancel filled provider order",
                confirmed=True,
                idempotency_key="recovery-filled-cancel-1",
            ),
            actor_user_id="usr-operator",
            store=store,
            recovery_store=recovery_store,
            gateway=gateway,
        )

        self.assertEqual(failed.action_history[-1].phase, "failed")
        audits = list_audit_events(
            preview.platform_account_id,
            action="paper_order.recovery_cancelled",
        )
        self.assertEqual(audits[-1].outcome, "failed")
        self.assertIn("PAPER_ORDER_NOT_CANCELLABLE", audits[-1].reason_codes)

    def test_recovery_cancel_rechecks_kill_switch_before_provider_cancel(self) -> None:
        for kill_switch in ("armed", "unknown"):
            with self.subTest(kill_switch=kill_switch):
                preview = _approved_preview()
                store = PaperOrderStore()
                recovery_store = MemoryPaperOrderRecoveryStore()
                gateway = StaticAlpacaPaperOrdersGateway()
                order = submit_paper_order(
                    platform_account_id=preview.platform_account_id,
                    strategy_id=preview.strategy_id,
                    request=_approval(preview.preview_id),
                    actor_user_id="usr-admin",
                    preview_builder=lambda *_a, _preview=preview, **_k: _preview,
                    store=store,
                    gateway=gateway,
                )
                recovery = create_paper_order_recovery(
                    order,
                    failure_reason="AUDIT_PERSISTENCE_FAILED",
                    reason_codes=["AUDIT_PERSISTENCE_FAILED"],
                    source_id="audit-recovery",
                    source_timestamp=order.submitted_at,
                    recovery_store=recovery_store,
                )

                with (
                    patch(
                        "app.paper_orders.get_platform_account",
                        return_value=SimpleNamespace(kill_switch=kill_switch),
                    ),
                    self.assertRaises(HTTPException) as ctx,
                ):
                    cancel_paper_order_recovery(
                        platform_account_id=preview.platform_account_id,
                        recovery_id=recovery.recovery_id,
                        request=PaperOrderActionRequest(
                            reason="Cancel unresolved provider order",
                            confirmed=True,
                            idempotency_key=f"recovery-cancel-{kill_switch}",
                        ),
                        actor_user_id="usr-operator",
                        store=store,
                        recovery_store=recovery_store,
                        gateway=gateway,
                    )

                self.assertEqual(ctx.exception.status_code, 423)
                self.assertEqual(
                    ctx.exception.detail["code"],
                    (
                        "KILL_SWITCH_ACTIVE"
                        if kill_switch == "armed"
                        else "KILL_SWITCH_STATE_INVALID"
                    ),
                )
                self.assertEqual(
                    gateway.submitted_orders[order.client_order_id].status,
                    "accepted",
                )

    def test_recovery_audit_failure_is_repaired_by_idempotent_replay(self) -> None:
        preview = _approved_preview()
        store = PaperOrderStore()
        recovery_store = MemoryPaperOrderRecoveryStore()
        gateway = StaticAlpacaPaperOrdersGateway()
        audit_store = FailsOnSecondAuditStore()
        order = submit_paper_order(
            platform_account_id=preview.platform_account_id,
            strategy_id=preview.strategy_id,
            request=_approval(preview.preview_id),
            actor_user_id="usr-admin",
            preview_builder=lambda *_a, **_k: preview,
            store=store,
            gateway=gateway,
        )
        recovery = create_paper_order_recovery(
            order,
            failure_reason="AUDIT_PERSISTENCE_FAILED",
            reason_codes=["AUDIT_PERSISTENCE_FAILED"],
            source_id="audit-recovery",
            source_timestamp=order.submitted_at,
            recovery_store=recovery_store,
        )
        request = PaperOrderActionRequest(
            reason="Retry after audit failure",
            confirmed=True,
            idempotency_key="recovery-audit-replay-1",
        )

        with self.assertRaisesRegex(
            RuntimeError,
            "recovery completion audit unavailable",
        ):
            retry_paper_order_recovery(
                platform_account_id=preview.platform_account_id,
                recovery_id=recovery.recovery_id,
                request=request,
                actor_user_id="usr-operator",
                store=store,
                recovery_store=recovery_store,
                audit_store=audit_store,
                gateway=gateway,
            )

        replayed = retry_paper_order_recovery(
            platform_account_id=preview.platform_account_id,
            recovery_id=recovery.recovery_id,
            request=request,
            actor_user_id="usr-operator",
            store=store,
            recovery_store=recovery_store,
            audit_store=audit_store,
            gateway=gateway,
        )

        self.assertEqual(replayed.action_history[-1].phase, "completed")
        self.assertEqual(len(audit_store.events), 2)
        self.assertEqual(
            audit_store.events[1].action,
            "paper_order.recovery_retried",
        )

    def test_recovery_action_start_is_audited_and_repaired_on_replay(self) -> None:
        preview = _approved_preview()
        store = PaperOrderStore()
        recovery_store = MemoryPaperOrderRecoveryStore()
        gateway = StaticAlpacaPaperOrdersGateway()
        audit_store = FailsOnceAuditStore()
        order = submit_paper_order(
            platform_account_id=preview.platform_account_id,
            strategy_id=preview.strategy_id,
            request=_approval(preview.preview_id),
            actor_user_id="usr-admin",
            preview_builder=lambda *_a, **_k: preview,
            store=store,
            gateway=gateway,
        )
        recovery = create_paper_order_recovery(
            order,
            failure_reason="AUDIT_PERSISTENCE_FAILED",
            reason_codes=["AUDIT_PERSISTENCE_FAILED"],
            source_id="audit-recovery",
            source_timestamp=order.submitted_at,
            recovery_store=recovery_store,
        )
        request = PaperOrderActionRequest(
            reason="Retry after action-start crash",
            confirmed=True,
            idempotency_key="recovery-start-replay-1",
        )

        with self.assertRaisesRegex(RuntimeError, "recovery audit store unavailable"):
            retry_paper_order_recovery(
                platform_account_id=preview.platform_account_id,
                recovery_id=recovery.recovery_id,
                request=request,
                actor_user_id="usr-operator",
                store=store,
                recovery_store=recovery_store,
                audit_store=audit_store,
                gateway=gateway,
            )

        started = get_paper_order_recovery(
            preview.platform_account_id,
            recovery.recovery_id,
            recovery_store=recovery_store,
        )
        self.assertEqual(started.action_history[-1].phase, "started")

        retried = retry_paper_order_recovery(
            platform_account_id=preview.platform_account_id,
            recovery_id=recovery.recovery_id,
            request=request,
            actor_user_id="usr-operator",
            store=store,
            recovery_store=recovery_store,
            audit_store=audit_store,
            gateway=gateway,
        )

        self.assertEqual(retried.action_history[-1].phase, "completed")
        self.assertEqual(len(audit_store.events), 2)
        self.assertEqual(
            audit_store.events[0].reason_codes,
            ["RECOVERY_ACTION_STARTED"],
        )

    def test_reconcile_retries_provider_timeout_with_a_new_attempt(self) -> None:
        preview = _approved_preview()
        store = PaperOrderStore()
        recovery_store = MemoryPaperOrderRecoveryStore()
        gateway = TimeoutThenFetchGateway()

        with self.assertRaisesRegex(RuntimeError, "provider cancellation failed"):
            submit_paper_order(
                platform_account_id=preview.platform_account_id,
                strategy_id=preview.strategy_id,
                request=_approval(preview.preview_id),
                actor_user_id="usr-admin",
                preview_builder=lambda *_a, **_k: preview,
                store=store,
                recovery_store=recovery_store,
                audit_store=FailingSubmittedAuditStore(),
                gateway=gateway,
            )

        first = reconcile_paper_order(
            platform_account_id=preview.platform_account_id,
            paper_order_id=_paper_order_id(preview),
            store=store,
            recovery_store=recovery_store,
            gateway=gateway,
        )
        second = reconcile_paper_order(
            platform_account_id=preview.platform_account_id,
            paper_order_id=_paper_order_id(preview),
            store=store,
            recovery_store=recovery_store,
            gateway=gateway,
        )

        self.assertEqual(first.status, "accepted")
        self.assertEqual(second.status, "accepted")
        self.assertEqual(len(second.provider_request_metadata), 2)
        latest = get_paper_order_recovery(
            preview.platform_account_id,
            list_paper_order_recoveries(
                preview.platform_account_id,
                recovery_store=recovery_store,
            )[0].recovery_id,
            recovery_store=recovery_store,
        )
        self.assertEqual(latest.action_history[-1].phase, "completed")
        confirmed = confirm_paper_order_recovery(
            platform_account_id=preview.platform_account_id,
            recovery_id=latest.recovery_id,
            request=PaperOrderActionRequest(
                reason="Confirm recovered provider state",
                confirmed=True,
                idempotency_key="recovery-reconcile-confirm-1",
            ),
            actor_user_id="usr-operator",
            recovery_store=recovery_store,
        )
        self.assertEqual(confirmed.status, "confirmed")

    def test_recovery_retry_is_idempotent_and_requires_operator_confirmation(
        self,
    ) -> None:
        preview = _approved_preview()
        store = PaperOrderStore()
        recovery_store = MemoryPaperOrderRecoveryStore()
        gateway = FailingCancelGateway()

        with self.assertRaisesRegex(RuntimeError, "provider cancellation failed"):
            submit_paper_order(
                platform_account_id=preview.platform_account_id,
                strategy_id=preview.strategy_id,
                request=_approval(preview.preview_id),
                actor_user_id="usr-admin",
                preview_builder=lambda *_a, **_k: preview,
                store=store,
                recovery_store=recovery_store,
                audit_store=FailingSubmittedAuditStore(),
                gateway=gateway,
            )

        recovery = list_paper_order_recoveries(
            preview.platform_account_id,
            recovery_store=recovery_store,
        )[0]
        retry_request = PaperOrderActionRequest(
            reason="Reconcile provider state",
            confirmed=True,
            idempotency_key="recovery-retry-1",
        )
        retried = retry_paper_order_recovery(
            platform_account_id=preview.platform_account_id,
            recovery_id=recovery.recovery_id,
            request=retry_request,
            actor_user_id="usr-operator",
            store=store,
            recovery_store=recovery_store,
            gateway=gateway,
        )
        self.assertEqual(retried.status, "open")
        self.assertEqual(retried.provider_status, "accepted")
        self.assertEqual(len(gateway.submitted_orders), 1)
        self.assertEqual(recovery_store.event_count, 3)
        self.assertEqual(
            retry_paper_order_recovery(
                platform_account_id=preview.platform_account_id,
                recovery_id=recovery.recovery_id,
                request=retry_request,
                actor_user_id="usr-operator",
                store=store,
                recovery_store=recovery_store,
                gateway=gateway,
            ).updated_at,
            retried.updated_at,
        )

        confirmed = confirm_paper_order_recovery(
            platform_account_id=preview.platform_account_id,
            recovery_id=recovery.recovery_id,
            request=PaperOrderActionRequest(
                reason="Confirm provider state",
                confirmed=True,
                idempotency_key="recovery-confirm-1",
            ),
            actor_user_id="usr-operator",
            recovery_store=recovery_store,
        )
        self.assertEqual(confirmed.status, "confirmed")
        self.assertEqual(
            get_paper_order_recovery(
                preview.platform_account_id,
                recovery.recovery_id,
                recovery_store=recovery_store,
            ).status,
            "confirmed",
        )

    def test_recovery_cancel_retry_and_account_isolation(self) -> None:
        preview = _approved_preview()
        store = PaperOrderStore()
        recovery_store = MemoryPaperOrderRecoveryStore()
        gateway = RetryableFailingCancelGateway()

        with self.assertRaisesRegex(RuntimeError, "provider cancellation failed"):
            submit_paper_order(
                platform_account_id=preview.platform_account_id,
                strategy_id=preview.strategy_id,
                request=_approval(preview.preview_id),
                actor_user_id="usr-admin",
                preview_builder=lambda *_a, **_k: preview,
                store=store,
                recovery_store=recovery_store,
                audit_store=FailingSubmittedAuditStore(),
                gateway=gateway,
            )

        recovery = list_paper_order_recoveries(
            preview.platform_account_id,
            recovery_store=recovery_store,
        )[0]
        cancelled = cancel_paper_order_recovery(
            platform_account_id=preview.platform_account_id,
            recovery_id=recovery.recovery_id,
            request=PaperOrderActionRequest(
                reason="Cancel unresolved provider order",
                confirmed=True,
                idempotency_key="recovery-cancel-1",
            ),
            actor_user_id="usr-operator",
            store=store,
            recovery_store=recovery_store,
            gateway=gateway,
        )
        self.assertEqual(cancelled.status, "cancelled")
        self.assertEqual(
            store.get_by_paper_order_id(
                preview.platform_account_id,
                recovery.paper_order_id,
            ).status,
            "cancelled",
        )
        self.assertEqual(
            list_paper_order_recoveries("other-account", recovery_store=recovery_store),
            [],
        )
        with self.assertRaises(HTTPException):
            get_paper_order_recovery(
                "other-account",
                recovery.recovery_id,
                recovery_store=recovery_store,
            )

    def test_recovery_retry_records_provider_timeout_and_is_replay_safe(self) -> None:
        preview = _approved_preview()
        store = PaperOrderStore()
        recovery_store = MemoryPaperOrderRecoveryStore()
        gateway = FailingFetchGateway()

        with self.assertRaisesRegex(RuntimeError, "provider cancellation failed"):
            submit_paper_order(
                platform_account_id=preview.platform_account_id,
                strategy_id=preview.strategy_id,
                request=_approval(preview.preview_id),
                actor_user_id="usr-admin",
                preview_builder=lambda *_a, **_k: preview,
                store=store,
                recovery_store=recovery_store,
                audit_store=FailingSubmittedAuditStore(),
                gateway=gateway,
            )

        recovery = list_paper_order_recoveries(
            preview.platform_account_id,
            recovery_store=recovery_store,
        )[0]
        request = PaperOrderActionRequest(
            reason="Retry after provider timeout",
            confirmed=True,
            idempotency_key="recovery-timeout-1",
        )
        failed = retry_paper_order_recovery(
            platform_account_id=preview.platform_account_id,
            recovery_id=recovery.recovery_id,
            request=request,
            actor_user_id="usr-operator",
            store=store,
            recovery_store=recovery_store,
            gateway=gateway,
        )
        self.assertEqual(failed.status, "open")
        self.assertEqual(failed.action_history[-1].phase, "failed")
        recovery_audits = list_audit_events(
            preview.platform_account_id,
            action="paper_order.recovery_retried",
        )
        self.assertEqual(recovery_audits[-1].outcome, "failed")
        event_count = recovery_store.event_count
        replay = retry_paper_order_recovery(
            platform_account_id=preview.platform_account_id,
            recovery_id=recovery.recovery_id,
            request=request,
            actor_user_id="usr-operator",
            store=store,
            recovery_store=recovery_store,
            gateway=gateway,
        )
        self.assertEqual(replay.updated_at, failed.updated_at)
        self.assertEqual(recovery_store.event_count, event_count)

    def test_recovery_mismatch_fails_closed_until_resolved(self) -> None:
        preview = _approved_preview()
        store = PaperOrderStore()
        recovery_store = MemoryPaperOrderRecoveryStore()
        client_order_id = _client_order_id(preview)
        gateway = FailingCancelGateway()

        with self.assertRaisesRegex(RuntimeError, "provider cancellation failed"):
            submit_paper_order(
                platform_account_id=preview.platform_account_id,
                strategy_id=preview.strategy_id,
                request=_approval(preview.preview_id),
                actor_user_id="usr-admin",
                preview_builder=lambda *_a, **_k: preview,
                store=store,
                recovery_store=recovery_store,
                audit_store=FailingSubmittedAuditStore(),
                gateway=gateway,
            )
        gateway.reconciliation_steps[client_order_id] = [
            replace(gateway.submitted_orders[client_order_id], symbol="MSFT")
        ]
        recovery = list_paper_order_recoveries(
            preview.platform_account_id,
            recovery_store=recovery_store,
        )[0]
        retried = retry_paper_order_recovery(
            platform_account_id=preview.platform_account_id,
            recovery_id=recovery.recovery_id,
            request=PaperOrderActionRequest(
                reason="Check provider mismatch",
                confirmed=True,
                idempotency_key="recovery-retry-mismatch-1",
            ),
            actor_user_id="usr-operator",
            store=store,
            recovery_store=recovery_store,
            gateway=gateway,
        )
        self.assertIn("PROVIDER_SYMBOL_MISMATCHED", retried.reason_codes)
        with self.assertRaises(HTTPException) as ctx:
            confirm_paper_order_recovery(
                platform_account_id=preview.platform_account_id,
                recovery_id=recovery.recovery_id,
                request=PaperOrderActionRequest(
                    reason="Confirm mismatch",
                    confirmed=True,
                    idempotency_key="recovery-confirm-mismatch-1",
                ),
                actor_user_id="usr-operator",
                recovery_store=recovery_store,
            )
        self.assertEqual(ctx.exception.detail["code"], "PROVIDER_ORDER_MISMATCHED")

        gateway.reconciliation_steps[client_order_id] = [
            replace(gateway.submitted_orders[client_order_id], symbol=preview.symbol)
        ]
        reconciled = retry_paper_order_recovery(
            platform_account_id=preview.platform_account_id,
            recovery_id=recovery.recovery_id,
            request=PaperOrderActionRequest(
                reason="Reconcile provider after mismatch review",
                confirmed=True,
                idempotency_key="recovery-retry-mismatch-2",
            ),
            actor_user_id="usr-operator",
            store=store,
            recovery_store=recovery_store,
            gateway=gateway,
        )
        self.assertNotIn("PROVIDER_ORDER_MISMATCHED", reconciled.reason_codes)
        self.assertNotIn("PROVIDER_SYMBOL_MISMATCHED", reconciled.reason_codes)
        confirmed = confirm_paper_order_recovery(
            platform_account_id=preview.platform_account_id,
            recovery_id=recovery.recovery_id,
            request=PaperOrderActionRequest(
                reason="Confirm reconciled provider order",
                confirmed=True,
                idempotency_key="recovery-confirm-mismatch-2",
            ),
            actor_user_id="usr-operator",
            recovery_store=recovery_store,
        )
        self.assertEqual(confirmed.status, "confirmed")

    def test_submit_is_idempotent_for_same_preview(self) -> None:
        preview = _approved_preview()
        store = PaperOrderStore()
        gateway = StaticAlpacaPaperOrdersGateway()
        builder = lambda *_a, **_k: preview  # noqa: E731

        first = submit_paper_order(
            platform_account_id=preview.platform_account_id,
            strategy_id=preview.strategy_id,
            request=_approval(preview.preview_id),
            actor_user_id="usr-admin",
            preview_builder=builder,
            store=store,
            gateway=gateway,
        )
        second = submit_paper_order(
            platform_account_id=preview.platform_account_id,
            strategy_id=preview.strategy_id,
            request=_approval(preview.preview_id),
            actor_user_id="usr-admin",
            preview_builder=builder,
            store=store,
            gateway=gateway,
        )

        self.assertEqual(first.paper_order_id, second.paper_order_id)
        self.assertEqual(first.client_order_id, second.client_order_id)
        self.assertEqual(
            len(list_paper_orders(preview.platform_account_id, store=store)),
            1,
        )
        self.assertEqual(len(gateway.submitted_orders), 1)

    def test_submit_reuses_legacy_preview_order_identity(self) -> None:
        preview = _approved_preview()
        source_store = PaperOrderStore()
        source = submit_paper_order(
            platform_account_id=preview.platform_account_id,
            strategy_id=preview.strategy_id,
            request=_approval(preview.preview_id),
            actor_user_id="usr-admin",
            preview_builder=lambda *_a, **_k: preview,
            store=source_store,
            gateway=StaticAlpacaPaperOrdersGateway(),
        )
        legacy_store = PaperOrderStore()
        legacy = source.model_copy(
            update={
                "paper_order_id": f"po-{preview.preview_id}",
                "client_order_id": f"co-{preview.preview_id}",
                "provider_order_id": f"alpaca-co-{preview.preview_id}",
            }
        )
        legacy_store.upsert(legacy)
        gateway = StaticAlpacaPaperOrdersGateway()

        result = submit_paper_order(
            platform_account_id=preview.platform_account_id,
            strategy_id=preview.strategy_id,
            request=_approval(preview.preview_id),
            actor_user_id="usr-admin",
            preview_builder=lambda *_a, **_k: preview,
            store=legacy_store,
            gateway=gateway,
        )

        self.assertEqual(result, legacy)
        self.assertEqual(gateway.submitted_orders, {})

    def test_idempotency_is_scoped_to_platform_account(self) -> None:
        account_a = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        account_b = "7e15af42-8e5c-471f-bb25-8ef38cdd6887"
        preview_a = _approved_preview(account_a)
        preview_b = preview_a.model_copy(update={"platform_account_id": account_b})
        store = PaperOrderStore()

        first = submit_paper_order(
            platform_account_id=account_a,
            strategy_id=preview_a.strategy_id,
            request=_approval(preview_a.preview_id),
            actor_user_id="usr-admin",
            preview_builder=lambda *_a, **_k: preview_a,
            store=store,
            gateway=StaticAlpacaPaperOrdersGateway(),
        )
        with patch(
            "app.paper_orders.get_platform_account",
            return_value=get_platform_account(account_a),
        ):
            second = submit_paper_order(
                platform_account_id=account_b,
                strategy_id=preview_b.strategy_id,
                request=_approval(preview_b.preview_id),
                actor_user_id="usr-admin",
                preview_builder=lambda *_a, **_k: preview_b,
                store=store,
                gateway=StaticAlpacaPaperOrdersGateway(),
            )

        self.assertEqual(first.platform_account_id, account_a)
        self.assertEqual(second.platform_account_id, account_b)
        self.assertNotEqual(first.paper_order_id, second.paper_order_id)
        self.assertNotEqual(first.client_order_id, second.client_order_id)
        self.assertEqual(len(list_paper_orders(account_a, store=store)), 1)
        self.assertEqual(len(list_paper_orders(account_b, store=store)), 1)
        self.assertEqual(
            get_paper_order(account_a, first.paper_order_id, store=store),
            first,
        )
        self.assertEqual(
            get_paper_order(account_b, second.paper_order_id, store=store),
            second,
        )

    def test_rejects_submit_when_preview_id_mismatches_current_state(self) -> None:
        preview = _approved_preview()
        store = PaperOrderStore()
        gateway = StaticAlpacaPaperOrdersGateway()

        with self.assertRaises(HTTPException) as ctx:
            submit_paper_order(
                platform_account_id=preview.platform_account_id,
                strategy_id=preview.strategy_id,
                request=_approval("op-stale-preview-id"),
                actor_user_id="usr-admin",
                preview_builder=lambda *_a, **_k: preview,
                store=store,
                gateway=gateway,
            )

        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(ctx.exception.detail["code"], "PREVIEW_STALE_OR_MISMATCHED")

    def test_rejects_submit_when_kill_switch_is_armed_before_gateway_call(
        self,
    ) -> None:
        store = PaperOrderStore()
        gateway = StaticAlpacaPaperOrdersGateway()

        def fail_if_called(_platform_account_id: str, _strategy_id: str):
            self.fail("preview builder should not run when kill switch is armed")

        with self.assertRaises(HTTPException) as ctx:
            submit_paper_order(
                platform_account_id="7e15af42-8e5c-471f-bb25-8ef38cdd6887",
                strategy_id="strat-aapl-cash",
                request=_approval("op-dec-strat-aapl-cash-v1"),
                actor_user_id="usr-admin",
                preview_builder=fail_if_called,
                store=store,
                gateway=gateway,
            )

        self.assertEqual(ctx.exception.status_code, 423)
        self.assertEqual(ctx.exception.detail["code"], "KILL_SWITCH_ACTIVE")
        self.assertEqual(gateway.submitted_orders, {})

    def test_approval_kill_switch_lookup_failure_is_policy_evidenced(self) -> None:
        gateway = StaticAlpacaPaperOrdersGateway()

        with (
            patch(
                "app.paper_orders.get_platform_account",
                side_effect=HTTPException(
                    status_code=404,
                    detail="ACCOUNT_NOT_FOUND",
                ),
            ),
            self.assertRaises(HTTPException) as ctx,
        ):
            submit_paper_order(
                platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                strategy_id="strat-aapl-cash",
                request=_approval("op-account-lookup-fails"),
                actor_user_id="usr-admin",
                preview_builder=lambda *_a, **_k: self.fail(
                    "preview builder should not run"
                ),
                store=PaperOrderStore(),
                gateway=gateway,
            )

        self.assertEqual(ctx.exception.status_code, 423)
        self.assertEqual(ctx.exception.detail["code"], "KILL_SWITCH_STATE_INVALID")
        self.assertEqual(
            ctx.exception.detail["audit_evidence"][0]["check"],
            "kill_switch",
        )
        self.assertEqual(gateway.submitted_orders, {})

    def test_approval_kill_switch_audit_failure_is_policy_evidenced(self) -> None:
        gateway = StaticAlpacaPaperOrdersGateway()

        with (
            patch(
                "app.paper_orders.get_platform_account",
                return_value=SimpleNamespace(kill_switch="armed"),
            ),
            self.assertRaises(HTTPException) as ctx,
        ):
            submit_paper_order(
                platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                strategy_id="strat-aapl-cash",
                request=_approval("op-audit-fails"),
                actor_user_id="usr-admin",
                store=PaperOrderStore(),
                audit_store=FailingAuditStore(),
                gateway=gateway,
            )

        self.assertEqual(ctx.exception.status_code, 503)
        self.assertEqual(
            ctx.exception.detail["code"],
            "AUDIT_PERSISTENCE_FAILED",
        )
        self.assertIn(
            "KILL_SWITCH_ACTIVE",
            ctx.exception.detail["reason_codes"],
        )
        self.assertEqual(gateway.submitted_orders, {})

    def test_submits_when_current_policy_preview_is_approved(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/strategies/strat-aapl-cash/paper-orders",
            json={
                "preview_id": "op-dec-strat-aapl-cash-v1",
                "approver_user_id": "user-admin-operator",
                "approved_at": "2026-05-13T15:35:00Z",
            },
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["strategy_version_id"], "strat-aapl-cash-v1")
        self.assertEqual(response.json()["approval"]["approver_user_id"], "usr-admin")


class PaperOrderReconcileTests(unittest.TestCase):
    def test_reconcile_transitions_accepted_to_filled(self) -> None:
        preview = _approved_preview()
        store = PaperOrderStore()
        client_order_id = _client_order_id(preview)
        filled_record = AlpacaOrderRecord(
            provider_order_id=f"alpaca-{client_order_id}",
            client_order_id=client_order_id,
            symbol=preview.symbol,
            side="buy",
            notional=preview.estimated_notional,
            quantity=100.0,
            filled_quantity=100.0,
            filled_average_price=600.0,
            status="filled",
            submitted_at="2026-05-13T15:30:00Z",
            filled_at="2026-05-13T15:31:00Z",
        )
        gateway = StaticAlpacaPaperOrdersGateway(
            reconciliation_steps={client_order_id: [filled_record]},
        )

        order = submit_paper_order(
            platform_account_id=preview.platform_account_id,
            strategy_id=preview.strategy_id,
            request=_approval(preview.preview_id),
            actor_user_id="usr-admin",
            preview_builder=lambda *_a, **_k: preview,
            store=store,
            gateway=gateway,
        )
        reconciled = reconcile_paper_order(
            platform_account_id=preview.platform_account_id,
            paper_order_id=order.paper_order_id,
            store=store,
            gateway=gateway,
        )

        self.assertEqual(reconciled.status, "filled")
        self.assertEqual(reconciled.filled.filled_quantity, 100.0)
        self.assertEqual(reconciled.filled.average_fill_price, 600.0)
        self.assertEqual(reconciled.filled.filled_at, "2026-05-13T15:31:00Z")
        self.assertEqual(len(reconciled.provider_request_metadata), 2)
        self.assertIsNotNone(reconciled.reconciled_at)

    def test_list_and_get_paper_orders_return_submitted_records(self) -> None:
        preview = _approved_preview()
        store = PaperOrderStore()
        gateway = StaticAlpacaPaperOrdersGateway()

        order = submit_paper_order(
            platform_account_id=preview.platform_account_id,
            strategy_id=preview.strategy_id,
            request=_approval(preview.preview_id),
            actor_user_id="usr-admin",
            preview_builder=lambda *_a, **_k: preview,
            store=store,
            gateway=gateway,
        )

        listed = list_paper_orders(preview.platform_account_id, store=store)
        fetched = get_paper_order(
            preview.platform_account_id, order.paper_order_id, store=store
        )

        self.assertEqual(
            [item.paper_order_id for item in listed],
            [order.paper_order_id],
        )
        self.assertEqual(fetched.paper_order_id, order.paper_order_id)

        deployment_rows = _paper_order_rows([order])
        self.assertEqual(deployment_rows[0].symbol, preview.symbol)
        self.assertEqual(deployment_rows[0].paper_order_id, order.paper_order_id)
        self.assertEqual(deployment_rows[0].strategy_id, order.strategy_id)
        self.assertEqual(
            deployment_rows[0].strategy_version_id,
            order.strategy_version_id,
        )
        self.assertEqual(deployment_rows[0].decision_id, order.decision_id)
        self.assertEqual(deployment_rows[0].preview_id, order.preview_id)
        self.assertEqual(deployment_rows[0].confidence_id, order.confidence_id)
        self.assertEqual(
            deployment_rows[0].connected_financial_account_id,
            order.connected_financial_account_id,
        )
        self.assertEqual(
            deployment_rows[0].provider_request_metadata,
            order.provider_request_metadata,
        )

    def test_get_paper_order_404_for_unknown_id(self) -> None:
        store = PaperOrderStore()

        with self.assertRaises(HTTPException) as ctx:
            get_paper_order(
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1", "po-missing", store=store
            )

        self.assertEqual(ctx.exception.status_code, 404)
        self.assertEqual(ctx.exception.detail, "PAPER_ORDER_NOT_FOUND")


class PostgresPaperOrderStoreTests(unittest.TestCase):
    def test_account_lock_checkpoint_keeps_session_lock_until_exit(self) -> None:
        state: dict[str, object] = {"orders": {}, "executed": []}
        store = PostgresPaperOrderStore("postgresql://db/stakes")

        with patch("app.paper_orders.psycopg.connect", _connect_stub(state)):
            with store.account_lock("account-a"):
                store.checkpoint()

        queries = [query.lower() for query, _params in state["executed"]]
        self.assertIn("pg_advisory_lock", " ".join(queries))
        self.assertIn("pg_advisory_unlock", " ".join(queries))

    def test_submit_uses_postgres_store_for_idempotent_paper_orders(self) -> None:
        preview = _approved_preview()
        state: dict[str, object] = {"orders": {}, "executed": []}
        store = PostgresPaperOrderStore("postgresql://db/stakes")
        gateway = StaticAlpacaPaperOrdersGateway()
        builder = lambda *_a, **_k: preview  # noqa: E731

        with patch("app.paper_orders.psycopg.connect", _connect_stub(state)):
            first = submit_paper_order(
                platform_account_id=preview.platform_account_id,
                strategy_id=preview.strategy_id,
                request=_approval(preview.preview_id),
                actor_user_id="usr-admin",
                preview_builder=builder,
                store=store,
                gateway=gateway,
            )
            second = submit_paper_order(
                platform_account_id=preview.platform_account_id,
                strategy_id=preview.strategy_id,
                request=_approval(preview.preview_id),
                actor_user_id="usr-admin",
                preview_builder=builder,
                store=store,
                gateway=gateway,
            )
            listed = list_paper_orders(preview.platform_account_id, store=store)
            fetched = get_paper_order(
                preview.platform_account_id,
                first.paper_order_id,
                store=store,
            )

        self.assertEqual(first.paper_order_id, second.paper_order_id)
        self.assertEqual(fetched.paper_order_id, first.paper_order_id)
        self.assertEqual(
            [order.paper_order_id for order in listed],
            [first.paper_order_id],
        )
        self.assertEqual(len(gateway.submitted_orders), 1)

        insert_params = [
            params
            for query, params in state["executed"]
            if "insert into paper_orders" in query.lower()
        ][0]
        self.assertEqual(insert_params["client_order_id"], first.client_order_id)
        self.assertEqual(insert_params["credential_source"], "none")
        self.assertIsNone(insert_params["broker_credential_id"])
        self.assertEqual(
            insert_params["order_payload"].obj["paper_order_id"],
            first.paper_order_id,
        )


class _CursorStub:
    def __init__(self, state: dict[str, object]) -> None:
        self.state = state
        self._rows: list[tuple[dict[str, object]]] = []

    def __enter__(self) -> "_CursorStub":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, query: str, params: object = None) -> None:
        self.state["executed"].append((query, params))
        normalized = " ".join(query.lower().split())
        orders = self.state["orders"]

        if (
            normalized.startswith("select order_payload")
            and "client_order_id" in normalized
        ):
            platform_account_id, client_order_id = params
            payload = orders.get((platform_account_id, client_order_id))
            self._rows = [(payload,)] if payload is not None else []
            return

        if normalized.startswith("select order_payload") and "where id =" in normalized:
            platform_account_id, paper_order_id = params
            payload = next(
                (
                    order
                    for order in orders.values()
                    if order["platform_account_id"] == platform_account_id
                    and order["paper_order_id"] == paper_order_id
                ),
                None,
            )
            self._rows = [(payload,)] if payload is not None else []
            return

        if (
            normalized.startswith("select order_payload")
            and "platform_account_id" in normalized
        ):
            platform_account_id = params[0]
            self._rows = [
                (order,)
                for order in orders.values()
                if order["platform_account_id"] == platform_account_id
            ]
            return

        if "insert into paper_orders" in normalized:
            assert isinstance(params, dict)
            orders[(params["platform_account_id"], params["client_order_id"])] = params[
                "order_payload"
            ].obj
            self._rows = []

    def fetchone(self) -> tuple[dict[str, object]] | None:
        return self._rows[0] if self._rows else None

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

    def commit(self) -> None:
        self.state["commits"] = self.state.get("commits", 0) + 1

    def rollback(self) -> None:
        self.state["rollbacks"] = self.state.get("rollbacks", 0) + 1


def _connect_stub(state: dict[str, object]):
    def connect(*_args: object, **_kwargs: object) -> _ConnectionStub:
        return _ConnectionStub(state)

    return connect


class StaticAlpacaPaperOrdersGatewayTests(unittest.TestCase):
    def test_submit_blocks_non_paper_mode(self) -> None:
        gateway = StaticAlpacaPaperOrdersGateway()

        with self.assertRaises(HTTPException) as ctx:
            gateway.submit_order(
                client_order_id="co-test",
                symbol="AAPL",
                side="buy",
                notional=1000,
                mode="real",
            )

        self.assertEqual(ctx.exception.status_code, 422)
        self.assertEqual(ctx.exception.detail, "ALPACA_PAPER_REQUIRED")

    def test_submit_is_idempotent_at_gateway_level(self) -> None:
        gateway = StaticAlpacaPaperOrdersGateway()

        record_a, _ = gateway.submit_order(
            client_order_id="co-test",
            symbol="AAPL",
            side="buy",
            notional=1000,
        )
        record_b, _ = gateway.submit_order(
            client_order_id="co-test",
            symbol="AAPL",
            side="buy",
            notional=1000,
        )

        self.assertEqual(record_a.provider_order_id, record_b.provider_order_id)
        self.assertEqual(len(gateway.submitted_orders), 1)
