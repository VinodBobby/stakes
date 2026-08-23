import unittest
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import patch

from app.alpaca import StaticAlpacaPaperOrdersGateway
from app.audit_events import list_audit_events, reset_audit_event_store
from app.execution_controls import (
    _expected_position_quantities,
    _reconciliation_for_account,
    cancel_paper_order,
    create_manual_paper_order,
    replace_paper_order,
    update_emergency_stop,
)
from app.identity import reset_platform_account_kill_switch_overrides
from app.main import app
from app.paper_orders import (
    MemoryPaperOrderRecoveryStore,
    PaperOrderStore,
    list_paper_order_recoveries,
)
from app.portfolio import sample_current_portfolio
from app.schemas import (
    EmergencyStopRequest,
    ManualPaperOrderRequest,
    PaperOrderActionRequest,
    PaperOrderFillResponse,
    PaperOrderReplaceRequest,
)
from fastapi import HTTPException
from fastapi.testclient import TestClient

ACCOUNT_ID = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"


def _manual_request(
    *,
    symbol: str = "AAPL",
    idempotency_key: str = "manual-test-1",
) -> ManualPaperOrderRequest:
    return ManualPaperOrderRequest(
        connected_financial_account_id="cfa-paper-lab",
        symbol=symbol,
        side="buy",
        notional=1000,
        reason="Reduce drift after operator review",
        confirmed=True,
        idempotency_key=idempotency_key,
    )


class ExecutionControlsTests(unittest.TestCase):
    def setUp(self) -> None:
        reset_audit_event_store()
        reset_platform_account_kill_switch_overrides()

    def tearDown(self) -> None:
        reset_platform_account_kill_switch_overrides()

    def test_controls_expose_paper_only_mode_and_reconciled_positions(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(f"/accounts/{ACCOUNT_ID}/execution-controls")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertFalse(body["live_execution_enabled"])
        self.assertEqual(body["live_execution_label"], "Live execution disabled")
        self.assertEqual(body["selected_environment"], "paper")
        self.assertEqual(body["reconciliation"]["status"], "blocked")
        self.assertIn(
            "UNEXPECTED_PROVIDER_POSITION",
            body["reconciliation"]["reason_codes"],
        )
        self.assertGreater(len(body["reconciliation"]["positions"]), 0)

    def test_live_manual_action_is_rejected_before_gateway(self) -> None:
        client = TestClient(
            app,
            headers={"Authorization": "Bearer local-test-token"},
        )
        payload = _manual_request(
            idempotency_key="live-rejected"
        ).model_dump(mode="json")
        payload["environment"] = "live"

        response = client.post(
            f"/accounts/{ACCOUNT_ID}/execution-controls/manual-orders",
            json=payload,
        )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json()["detail"]["code"],
            "EXECUTION_POLICY_PRECONDITION_BLOCKED",
        )
        self.assertEqual(
            response.json()["detail"]["legacy_code"],
            "LIVE_EXECUTION_DISABLED",
        )

    def test_live_manual_block_keeps_policy_evidence_when_account_lookup_fails(
        self,
    ) -> None:
        request = _manual_request(
            idempotency_key="live-account-lookup-fails"
        ).model_copy(update={"environment": "live"})
        with (
            patch(
                "app.execution_controls.get_platform_account",
                side_effect=HTTPException(status_code=404, detail="ACCOUNT_NOT_FOUND"),
            ),
            patch("app.execution_controls._enforce_manual_kill_switch"),
            patch("app.execution_controls.record_audit_event") as record_audit,
            self.assertRaises(HTTPException) as context,
        ):
            create_manual_paper_order(
                ACCOUNT_ID,
                request,
                actor_user_id="usr-admin",
                store=PaperOrderStore(),
                gateway=StaticAlpacaPaperOrdersGateway(),
            )

        self.assertEqual(context.exception.status_code, 423)
        detail = context.exception.detail
        self.assertEqual(detail["code"], "KILL_SWITCH_STATE_INVALID")
        self.assertEqual(detail["legacy_code"], "LIVE_EXECUTION_DISABLED")
        self.assertEqual(detail["audit_evidence"][0]["check"], "kill_switch")
        record_audit.assert_called_once()

    def test_kill_switch_precedes_live_manual_legacy_block(self) -> None:
        with (
            patch(
                "app.execution_controls.get_platform_account",
                return_value=SimpleNamespace(kill_switch="armed"),
            ),
            patch("app.execution_controls.record_audit_event"),
            self.assertRaises(HTTPException) as context,
        ):
            create_manual_paper_order(
                ACCOUNT_ID,
                _manual_request(idempotency_key="armed-live").model_copy(
                    update={"environment": "live"}
                ),
                actor_user_id="usr-admin",
                store=PaperOrderStore(),
                gateway=StaticAlpacaPaperOrdersGateway(),
            )

        self.assertEqual(context.exception.status_code, 423)
        self.assertEqual(context.exception.detail["code"], "KILL_SWITCH_ACTIVE")
        self.assertEqual(
            context.exception.detail["legacy_code"],
            "LIVE_EXECUTION_DISABLED",
        )

    def test_manual_order_requires_confirmation_and_records_reason(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})
        payload = _manual_request(idempotency_key="confirmation-required").model_dump(
            mode="json"
        )
        payload["confirmed"] = False

        response = client.post(
            f"/accounts/{ACCOUNT_ID}/execution-controls/manual-orders",
            json=payload,
        )

        self.assertEqual(response.status_code, 422)
        self.assertIn("confirmed", response.text)

        order = create_manual_paper_order(
            ACCOUNT_ID,
            _manual_request(idempotency_key="reason-recorded"),
            actor_user_id="usr-admin",
            store=PaperOrderStore(),
            gateway=StaticAlpacaPaperOrdersGateway(),
        )
        self.assertEqual(order.order_source, "manual_action")
        self.assertEqual(order.manual_reason, "Reduce drift after operator review")
        self.assertEqual(
            {gate.gate: gate.status for gate in order.gate_summary}["decision"],
            "skipped",
        )
        audit = list_audit_events(ACCOUNT_ID, action="paper_order.submitted")
        self.assertEqual(audit[-1].reason, "Reduce drift after operator review")

    def test_manual_order_audit_failure_creates_recovery_when_cancel_fails(
        self,
    ) -> None:
        class FailingCancelGateway(StaticAlpacaPaperOrdersGateway):
            def cancel_order(self, _client_order_id: str, _mode: str = "paper"):
                raise RuntimeError("provider cancellation unavailable")

        recovery_store = MemoryPaperOrderRecoveryStore()
        with (
            patch(
                "app.execution_controls.record_audit_event",
                side_effect=RuntimeError("audit store unavailable"),
            ),
            self.assertRaisesRegex(RuntimeError, "cancellation failed"),
        ):
            create_manual_paper_order(
                ACCOUNT_ID,
                _manual_request(idempotency_key="manual-recovery"),
                actor_user_id="usr-admin",
                store=PaperOrderStore(),
                recovery_store=recovery_store,
                gateway=FailingCancelGateway(),
            )

        recoveries = list_paper_order_recoveries(
            ACCOUNT_ID,
            recovery_store=recovery_store,
        )
        self.assertEqual(len(recoveries), 1)
        self.assertEqual(recoveries[0].status, "open")
        self.assertIn("AUDIT_PERSISTENCE_FAILED", recoveries[0].reason_codes)

    def test_manual_order_is_idempotent_and_cancel_replace_are_paper_only(self) -> None:
        store = PaperOrderStore()
        gateway = StaticAlpacaPaperOrdersGateway()
        request = _manual_request(idempotency_key="same-action")

        first = create_manual_paper_order(
            ACCOUNT_ID,
            request,
            actor_user_id="usr-admin",
            store=store,
            gateway=gateway,
        )
        second = create_manual_paper_order(
            ACCOUNT_ID,
            request,
            actor_user_id="usr-admin",
            store=store,
            gateway=gateway,
        )
        self.assertEqual(first.paper_order_id, second.paper_order_id)
        self.assertEqual(len(gateway.submitted_orders), 1)

        cancelled = cancel_paper_order(
            ACCOUNT_ID,
            first.paper_order_id,
            PaperOrderActionRequest(
                reason="Stop before provider window closes",
                confirmed=True,
                idempotency_key="cancel-action",
            ),
            actor_user_id="usr-admin",
            store=store,
            gateway=gateway,
        )
        self.assertEqual(cancelled.status, "cancelled")
        cancelled_again = cancel_paper_order(
            ACCOUNT_ID,
            first.paper_order_id,
            PaperOrderActionRequest(
                reason="Stop before provider window closes",
                confirmed=True,
                idempotency_key="cancel-action",
            ),
            actor_user_id="usr-admin",
            store=store,
            gateway=gateway,
        )
        self.assertEqual(cancelled_again.paper_order_id, cancelled.paper_order_id)
        cancelled_stored = store.get_by_paper_order_id(
            ACCOUNT_ID,
            first.paper_order_id,
        )
        self.assertIsNotNone(cancelled_stored)
        self.assertEqual(len(cancelled_stored.action_history), 1)

        replace_source = create_manual_paper_order(
            ACCOUNT_ID,
            _manual_request(symbol="MSFT", idempotency_key="replace-source"),
            actor_user_id="usr-admin",
            store=store,
            gateway=gateway,
        )
        replacement = replace_paper_order(
            ACCOUNT_ID,
            replace_source.paper_order_id,
            PaperOrderReplaceRequest(
                symbol="IWM",
                side="buy",
                notional=1000,
                reason="Use the updated allocation target",
                confirmed=True,
                idempotency_key="replace-action",
            ),
            actor_user_id="usr-admin",
            store=store,
            gateway=gateway,
        )
        self.assertEqual(replacement.symbol, "IWM")
        self.assertEqual(replacement.status, "accepted")
        cancelled_source = store.get_by_paper_order_id(
            ACCOUNT_ID,
            replace_source.paper_order_id,
        )
        assert cancelled_source is not None
        self.assertEqual(cancelled_source.status, "cancelled")
        replacement_again = replace_paper_order(
            ACCOUNT_ID,
            replace_source.paper_order_id,
            PaperOrderReplaceRequest(
                symbol="IWM",
                side="buy",
                notional=1000,
                reason="Use the updated allocation target",
                confirmed=True,
                idempotency_key="replace-action",
            ),
            actor_user_id="usr-admin",
            store=store,
            gateway=gateway,
        )
        self.assertEqual(replacement_again.paper_order_id, replacement.paper_order_id)

    def test_cancel_recovers_after_provider_mutation_before_persistence(self) -> None:
        class CrashAfterCancelGateway(StaticAlpacaPaperOrdersGateway):
            crash_once = True

            def cancel_order(self, client_order_id: str, mode: str = "paper"):
                result = super().cancel_order(client_order_id, mode)
                if self.crash_once:
                    self.crash_once = False
                    raise RuntimeError("simulated process crash")
                return result

        store = PaperOrderStore()
        gateway = CrashAfterCancelGateway()
        order = create_manual_paper_order(
            ACCOUNT_ID,
            _manual_request(idempotency_key="crash-safe-cancel"),
            actor_user_id="usr-admin",
            store=store,
            gateway=gateway,
        )
        request = PaperOrderActionRequest(
            reason="Recover cancelled paper order",
            confirmed=True,
            idempotency_key="crash-safe-cancel-action",
        )

        with self.assertRaisesRegex(RuntimeError, "simulated process crash"):
            cancel_paper_order(
                ACCOUNT_ID,
                order.paper_order_id,
                request,
                actor_user_id="usr-admin",
                store=store,
                gateway=gateway,
            )

        recovered = cancel_paper_order(
            ACCOUNT_ID,
            order.paper_order_id,
            request,
            actor_user_id="usr-admin",
            store=store,
            gateway=gateway,
        )
        self.assertEqual(recovered.status, "cancelled")
        action = store.get_by_paper_order_id(
            ACCOUNT_ID,
            order.paper_order_id,
        ).action_history[0]
        self.assertEqual(action.phase, "completed")

    def test_replace_recovers_after_submission_before_persistence(self) -> None:
        class CrashAfterReplacementSubmitGateway(StaticAlpacaPaperOrdersGateway):
            crash_once = False

            def submit_order(self, *, client_order_id: str, **kwargs):
                result = super().submit_order(
                    client_order_id=client_order_id,
                    **kwargs,
                )
                if self.crash_once and client_order_id.startswith("manual-"):
                    self.crash_once = False
                    raise RuntimeError("simulated process crash")
                return result

        store = PaperOrderStore()
        gateway = CrashAfterReplacementSubmitGateway()
        source = create_manual_paper_order(
            ACCOUNT_ID,
            _manual_request(symbol="MSFT", idempotency_key="crash-safe-replace-source"),
            actor_user_id="usr-admin",
            store=store,
            gateway=gateway,
        )
        gateway.crash_once = True
        request = PaperOrderReplaceRequest(
            symbol="IWM",
            side="buy",
            notional=1000,
            reason="Recover replacement paper order",
            confirmed=True,
            idempotency_key="crash-safe-replace-action",
        )

        with self.assertRaisesRegex(RuntimeError, "simulated process crash"):
            replace_paper_order(
                ACCOUNT_ID,
                source.paper_order_id,
                request,
                actor_user_id="usr-admin",
                store=store,
                gateway=gateway,
            )

        recovered = replace_paper_order(
            ACCOUNT_ID,
            source.paper_order_id,
            request,
            actor_user_id="usr-admin",
            store=store,
            gateway=gateway,
        )
        self.assertEqual(recovered.symbol, "IWM")
        self.assertEqual(recovered.status, "accepted")

    def test_live_connected_account_cannot_use_paper_gateway(self) -> None:
        live_account = SimpleNamespace(
            id="cfa-live",
            platform_account_id=ACCOUNT_ID,
            provider="Alpaca",
            kind="live_read_only",
            capabilities=["account_read", "orders_read"],
        )
        with (
            patch(
                "app.execution_controls.list_connected_accounts",
                return_value=[live_account],
            ),
            self.assertRaises(HTTPException) as context,
        ):
            create_manual_paper_order(
                ACCOUNT_ID,
                _manual_request(idempotency_key="live-account").model_copy(
                    update={"connected_financial_account_id": "cfa-live"}
                ),
                actor_user_id="usr-admin",
                store=PaperOrderStore(),
                gateway=StaticAlpacaPaperOrdersGateway(),
            )
        self.assertEqual(context.exception.status_code, 409)
        self.assertEqual(
            context.exception.detail["code"],
            "EXECUTION_POLICY_PRECONDITION_BLOCKED",
        )
        self.assertEqual(
            context.exception.detail["legacy_code"],
            "PAPER_CONNECTED_ACCOUNT_REQUIRED",
        )

    def test_paper_account_block_keeps_policy_evidence_when_account_lookup_fails(
        self,
    ) -> None:
        live_account = SimpleNamespace(
            id="cfa-live",
            platform_account_id=ACCOUNT_ID,
            provider="Alpaca",
            kind="live_read_only",
            capabilities=["account_read", "orders_read"],
        )
        with (
            patch(
                "app.execution_controls.list_connected_accounts",
                return_value=[live_account],
            ),
            patch(
                "app.execution_controls.get_platform_account",
                side_effect=HTTPException(status_code=404, detail="ACCOUNT_NOT_FOUND"),
            ),
            patch("app.execution_controls._enforce_manual_kill_switch"),
            patch("app.execution_controls.record_audit_event") as record_audit,
            self.assertRaises(HTTPException) as context,
        ):
            create_manual_paper_order(
                ACCOUNT_ID,
                _manual_request(idempotency_key="paper-account-lookup-fails").model_copy(
                    update={"connected_financial_account_id": "cfa-live"}
                ),
                actor_user_id="usr-admin",
                store=PaperOrderStore(),
                gateway=StaticAlpacaPaperOrdersGateway(),
            )

        self.assertEqual(context.exception.status_code, 423)
        detail = context.exception.detail
        self.assertEqual(detail["code"], "KILL_SWITCH_STATE_INVALID")
        self.assertEqual(
            detail["legacy_code"],
            "PAPER_CONNECTED_ACCOUNT_REQUIRED",
        )
        self.assertEqual(detail["audit_evidence"][0]["check"], "kill_switch")
        record_audit.assert_called_once()

    def test_manual_order_revalidates_kill_switch_before_gateway(self) -> None:
        gateway = StaticAlpacaPaperOrdersGateway()
        account_states = iter(
            [
                SimpleNamespace(kill_switch="inactive"),
                SimpleNamespace(kill_switch="inactive"),
                SimpleNamespace(kill_switch="armed"),
            ]
        )
        with (
            patch(
                "app.execution_controls.get_platform_account",
                side_effect=lambda _account_id: next(account_states),
            ),
            self.assertRaises(HTTPException) as context,
        ):
            create_manual_paper_order(
                ACCOUNT_ID,
                _manual_request(idempotency_key="armed-before-submit"),
                actor_user_id="usr-admin",
                store=PaperOrderStore(),
                gateway=gateway,
            )

        self.assertEqual(context.exception.status_code, 423)
        self.assertEqual(context.exception.detail["code"], "KILL_SWITCH_ACTIVE")
        self.assertEqual(gateway.submitted_orders, {})

    def test_emergency_stop_blocks_new_manual_orders_and_is_audited(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})
        arm_response = client.patch(
            f"/accounts/{ACCOUNT_ID}/execution-controls/emergency-stop",
            json=EmergencyStopRequest(
                armed=True,
                reason="Provider incident response",
                confirmed=True,
            ).model_dump(mode="json"),
        )
        self.assertEqual(arm_response.status_code, 200)
        self.assertEqual(arm_response.json()["kill_switch"], "armed")

        blocked = client.post(
            f"/accounts/{ACCOUNT_ID}/execution-controls/manual-orders",
            json=_manual_request(idempotency_key="stopped-action").model_dump(mode="json"),
        )
        self.assertEqual(blocked.status_code, 423)
        self.assertEqual(blocked.json()["detail"]["code"], "KILL_SWITCH_ACTIVE")

        events = list_audit_events(
            ACCOUNT_ID,
            action="execution.emergency_stop_armed",
        )
        self.assertEqual(events[-1].reason, "Provider incident response")

        release_response = client.patch(
            f"/accounts/{ACCOUNT_ID}/execution-controls/emergency-stop",
            json=EmergencyStopRequest(
                armed=False,
                reason="Provider incident resolved",
                confirmed=True,
            ).model_dump(mode="json"),
        )
        self.assertEqual(release_response.status_code, 200)
        self.assertEqual(release_response.json()["kill_switch"], "inactive")

    def test_emergency_stop_waits_for_order_account_lock(self) -> None:
        store = PaperOrderStore()
        finished = Event()

        def arm_stop() -> None:
            update_emergency_stop(
                ACCOUNT_ID,
                EmergencyStopRequest(
                    armed=True,
                    reason="Serialize stop with paper execution",
                    confirmed=True,
                ),
                actor_user_id="usr-admin",
                store=store,
            )
            finished.set()

        with store.account_lock(ACCOUNT_ID):
            thread = Thread(target=arm_stop)
            thread.start()
            self.assertFalse(finished.wait(0.05))

        thread.join(timeout=1)
        self.assertTrue(finished.is_set())

    def test_manual_buy_respects_position_limit(self) -> None:
        with self.assertRaises(HTTPException) as context:
            create_manual_paper_order(
                ACCOUNT_ID,
                _manual_request(symbol="SPY", idempotency_key="too-large"),
                actor_user_id="usr-admin",
                store=PaperOrderStore(),
                gateway=StaticAlpacaPaperOrdersGateway(),
            )
        self.assertEqual(context.exception.status_code, 422)
        self.assertEqual(
            context.exception.detail["code"],
            "MAX_SINGLE_POSITION_LIMIT",
        )

    def test_manual_policy_block_returns_stable_error_when_audit_fails(self) -> None:
        with (
            patch(
                "app.execution_controls.record_audit_event",
                side_effect=RuntimeError("audit store unavailable"),
            ),
            self.assertRaises(HTTPException) as context,
        ):
            create_manual_paper_order(
                ACCOUNT_ID,
                _manual_request(symbol="SPY", idempotency_key="audit-down"),
                actor_user_id="usr-admin",
                store=PaperOrderStore(),
                gateway=StaticAlpacaPaperOrdersGateway(),
            )

        self.assertEqual(context.exception.status_code, 503)
        self.assertEqual(
            context.exception.detail["code"],
            "AUDIT_PERSISTENCE_FAILED",
        )
        self.assertEqual(
            context.exception.detail["policy_reason_code"],
            "MAX_SINGLE_POSITION_LIMIT",
        )
        self.assertIn(
            "MAX_SINGLE_POSITION_LIMIT",
            context.exception.detail["reason_codes"],
        )

    def test_kill_switch_block_returns_stable_error_when_audit_fails(self) -> None:
        with (
            patch(
                "app.execution_controls.get_platform_account",
                return_value=SimpleNamespace(kill_switch="armed"),
            ),
            patch(
                "app.execution_controls.record_audit_event",
                side_effect=RuntimeError("audit store unavailable"),
            ),
            self.assertRaises(HTTPException) as context,
        ):
            create_manual_paper_order(
                ACCOUNT_ID,
                _manual_request(idempotency_key="audit-kill-switch"),
                actor_user_id="usr-admin",
                store=PaperOrderStore(),
                gateway=StaticAlpacaPaperOrdersGateway(),
            )

        self.assertEqual(context.exception.status_code, 503)
        self.assertEqual(
            context.exception.detail["code"],
            "AUDIT_PERSISTENCE_FAILED",
        )
        self.assertEqual(
            context.exception.detail["policy_reason_code"],
            "KILL_SWITCH_ACTIVE",
        )
        self.assertIn(
            "KILL_SWITCH_ACTIVE",
            context.exception.detail["reason_codes"],
        )

    def test_manual_order_blocks_provider_account_safety_warning(self) -> None:
        snapshot = sample_current_portfolio(ACCOUNT_ID).model_copy(
            update={"warnings": ["ALPACA_TRADING_BLOCKED"]}
        )
        with (
            patch(
                "app.execution_controls.get_current_portfolio",
                return_value=snapshot,
            ),
            self.assertRaises(HTTPException) as context,
        ):
            create_manual_paper_order(
                ACCOUNT_ID,
                _manual_request(idempotency_key="trading-blocked"),
                actor_user_id="usr-admin",
                store=PaperOrderStore(),
                gateway=StaticAlpacaPaperOrdersGateway(),
            )

        self.assertEqual(context.exception.status_code, 409)
        self.assertEqual(
            context.exception.detail["code"],
            "EXECUTION_PERMISSION_DENIED",
        )
        self.assertEqual(
            context.exception.detail["reason_codes"],
            ["EXECUTION_PERMISSION_DENIED"],
        )
        self.assertEqual(
            context.exception.detail["legacy_code"],
            "PAPER_ACCOUNT_NOT_READY_FOR_MANUAL_ACTION",
        )
        self.assertEqual(
            context.exception.detail["legacy_reason_codes"],
            ["ALPACA_TRADING_BLOCKED"],
        )

    def test_reconciliation_omits_zero_net_positions(self) -> None:
        store = PaperOrderStore()
        order = create_manual_paper_order(
            ACCOUNT_ID,
            _manual_request(idempotency_key="zero-net-source"),
            actor_user_id="usr-admin",
            store=store,
            gateway=StaticAlpacaPaperOrdersGateway(),
        )
        buy = order.model_copy(
            update={
                "status": "filled",
                "side": "buy",
                "filled": PaperOrderFillResponse(
                    filled_quantity=10,
                    average_fill_price=100,
                    filled_at="2026-05-13T15:35:00Z",
                ),
            }
        )
        sell = order.model_copy(
            update={
                "status": "filled",
                "side": "sell",
                "filled": PaperOrderFillResponse(
                    filled_quantity=10,
                    average_fill_price=100,
                    filled_at="2026-05-13T15:36:00Z",
                ),
            }
        )

        self.assertEqual(_expected_position_quantities([buy, sell]), {})

    def test_reconciliation_surfaces_missing_stale_rejected_and_mismatched_orders(
        self,
    ) -> None:
        store = PaperOrderStore()
        gateway = StaticAlpacaPaperOrdersGateway()
        orders = [
            create_manual_paper_order(
                ACCOUNT_ID,
                _manual_request(symbol=symbol, idempotency_key=key),
                actor_user_id="usr-admin",
                store=store,
                gateway=gateway,
            )
            for symbol, key in [
                ("AAPL", "missing"),
                ("MSFT", "stale"),
                ("IWM", "rejected"),
                ("QQQ", "mismatched"),
            ]
        ]
        store.upsert(orders[0].model_copy(update={"provider_order_id": None}))
        store.upsert(orders[1].model_copy(update={"reconciled_at": None}))
        store.upsert(
            orders[2].model_copy(
                update={
                    "status": "rejected",
                    "reconciled_at": "2026-05-13T15:35:00Z",
                }
            )
        )
        store.upsert(
            orders[3].model_copy(
                update={"reconciled_at": "2026-05-13T15:35:00Z"}
            )
        )

        with (
            patch(
                "app.execution_controls.list_paper_orders",
                return_value=store.list_for_account(ACCOUNT_ID),
            ),
            patch(
                "app.execution_controls.list_connected_accounts",
                return_value=[SimpleNamespace(id="cfa-paper-lab")],
            ),
            patch(
                "app.execution_controls.get_current_portfolio",
                return_value=sample_current_portfolio(ACCOUNT_ID),
            ),
        ):
            reconciliation = _reconciliation_for_account(ACCOUNT_ID)

        self.assertEqual(reconciliation.status, "blocked")
        self.assertEqual(reconciliation.missing_order_count, 1)
        self.assertEqual(reconciliation.stale_order_count, 1)
        self.assertEqual(reconciliation.rejected_order_count, 1)
        self.assertEqual(reconciliation.mismatched_order_count, 1)
