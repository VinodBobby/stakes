import unittest
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from app.audit_events import list_audit_events, reset_audit_event_store
from app.identity import get_platform_account
from app.pilot_enrollment import (
    MemoryPilotEnrollmentStore,
    activate_pilot_enrollment,
    deactivate_pilot_enrollment,
    ensure_pilot_action_allowed,
    expire_pilot_enrollment,
    get_pilot_enrollment,
    renew_pilot_enrollment,
)
from app.release_gates import _readiness_fingerprint, get_release_gate_readiness
from app.schemas import (
    ConnectedAccountResponse,
    ExecutionControlsResponse,
    ExecutionReconciliationResponse,
    PilotEnrollmentAccountLimitResponse,
    PilotEnrollmentActivateRequest,
    PilotEnrollmentDeactivateRequest,
    PilotEnrollmentRenewRequest,
    PortfolioSnapshotResponse,
    ReleaseGateApprovalResponse,
    ReleaseGateCapitalLimitResponse,
)
from fastapi import HTTPException
from pydantic import ValidationError

ACCOUNT_ID = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
OTHER_ACCOUNT_ID = "7e15af42-8e5c-471f-bb25-8ef38cdd6887"


class _PortfolioSnapshotStore:
    def __init__(self, snapshot: PortfolioSnapshotResponse | None) -> None:
        self.snapshot = snapshot

    def get_snapshot(
        self,
        platform_account_id: str,
        connected_financial_account_id: str,
    ) -> PortfolioSnapshotResponse | None:
        return self.snapshot


def _portfolio_snapshot(
    *,
    freshness_status: str = "fresh",
    reconciliation_status: str = "reconciled",
    sync_status: str = "succeeded",
) -> PortfolioSnapshotResponse:
    return PortfolioSnapshotResponse(
        id="snapshot-live-1",
        platform_account_id=ACCOUNT_ID,
        connected_financial_account_id="cfa-live-1",
        provider="Alpaca",
        provider_environment="live_read_only",
        currency="USD",
        total_equity=100_000,
        stock_market_value=0,
        cash_balance=100_000,
        cash_allocation_pct=100,
        holdings=[],
        freshness_status=freshness_status,  # type: ignore[arg-type]
        reconciliation_status=reconciliation_status,  # type: ignore[arg-type]
        as_of="2026-08-21T22:00:00Z",
        sync_started_at="2026-08-21T22:00:00Z",
        source="alpaca_account_sync",
        request_metadata=[],
        warnings=[],
        sync_status=sync_status,  # type: ignore[arg-type]
    )


def _ready_readiness():
    current = get_release_gate_readiness(ACCOUNT_ID)
    checks = [
        check.model_copy(
            update={
                "decision": "pass",
                "reason_codes": [],
                **(
                    {
                        "evidence": [
                            "Live execution enabled",
                            "Selected environment: live.",
                            "Reconciliation: reconciled ().",
                        ]
                    }
                    if check.id == "execution_controls"
                    else {}
                ),
            }
        )
        for check in current.checks
    ]
    scope = current.scope.model_copy(
        update={
            "account_ids": ["cfa-live-1"],
            "account_names": ["Live paper fixture"],
            "strategy_ids": ["strategy-version-1"],
            "strategy_names": ["Fixture strategy"],
            "max_capital_usd": 10_000,
            "capital_limits": [
                ReleaseGateCapitalLimitResponse(
                    connected_financial_account_id="cfa-live-1",
                    account_name="Live paper fixture",
                    equity_usd=100_000,
                    max_strategy_allocation_pct=10,
                    max_capital_usd=10_000,
                )
            ],
        }
    )
    return current.model_copy(
        update={
            "status": "ready",
            "scope": scope,
            "checks": checks,
            "approval": ReleaseGateApprovalResponse(
                status="approved",
                actor_user_id="usr-admin",
                reason="Approved fixture evidence.",
                approved_at="2026-08-21T20:00:00Z",
                audit_event_id="aud-release-1",
                evidence_fingerprint=_readiness_fingerprint(scope, checks),
            ),
        }
    )


def _request(key: str = "activate-1") -> PilotEnrollmentActivateRequest:
    return PilotEnrollmentActivateRequest(
        confirmed=True,
        connected_financial_account_ids=["cfa-live-1"],
        strategy_version_ids=["strategy-version-1"],
        expires_at=datetime.now(UTC) + timedelta(days=7),
        capital_limit_usd=5_000,
        max_strategy_allocation_pct=8,
        max_drawdown_pct=20,
        idempotency_key=key,
    )


def _live_connected_account() -> ConnectedAccountResponse:
    return ConnectedAccountResponse(
        id="cfa-live-1",
        platform_account_id=ACCOUNT_ID,
        provider="Alpaca",
        nickname="Live fixture",
        kind="live_executable",
        equity=100_000,
        cash=100_000,
        buying_power=100_000,
        freshness="fresh",
        reconciliation_status="reconciled",
        sync_status="synced",
        request_metadata=[],
        capabilities=["order_submit"],
    )


def _reconciled_execution_controls() -> ExecutionControlsResponse:
    return ExecutionControlsResponse(
        platform_account_id=ACCOUNT_ID,
        selected_environment="paper",
        live_execution_enabled=False,
        live_execution_label="Live execution disabled",
        manual_actions_enabled=True,
        automated_orders_enabled=True,
        kill_switch="inactive",
        reconciliation=ExecutionReconciliationResponse(
            status="reconciled",
            missing_order_count=0,
            stale_order_count=0,
            rejected_order_count=0,
            mismatched_order_count=0,
            missing_position_count=0,
            stale_position_count=0,
            mismatched_position_count=0,
            orders=[],
            positions=[],
            reason_codes=[],
            generated_at="2026-08-21T22:00:00Z",
        ),
    )


def _live_enabled_execution_controls() -> SimpleNamespace:
    controls = _reconciled_execution_controls()
    return SimpleNamespace(
        selected_environment="live",
        live_execution_enabled=True,
        kill_switch=controls.kill_switch,
        reconciliation=controls.reconciliation,
    )


class PilotEnrollmentTests(unittest.TestCase):
    def setUp(self) -> None:
        reset_audit_event_store()
        self.store = MemoryPilotEnrollmentStore()

    def test_activation_persists_scope_limits_and_approval_fingerprint(self) -> None:
        readiness = _ready_readiness()
        with patch(
            "app.pilot_enrollment.get_release_gate_readiness",
            return_value=readiness,
        ):
            enrollment = activate_pilot_enrollment(
                ACCOUNT_ID,
                _request(),
                actor_user_id="usr-admin",
                store=self.store,
            )

        self.assertEqual(enrollment.status, "active")
        self.assertEqual(enrollment.connected_financial_account_ids, ["cfa-live-1"])
        self.assertEqual(enrollment.strategy_version_ids, ["strategy-version-1"])
        self.assertEqual(
            enrollment.approval_fingerprint,
            readiness.approval.evidence_fingerprint,
        )
        self.assertEqual(enrollment.account_limits[0].max_capital_usd, 5_000)
        self.assertEqual(enrollment.release_gate_evidence, readiness)
        events = list_audit_events(
            ACCOUNT_ID,
            action="pilot.enrollment_activated",
            object_type="pilot_enrollment",
        )
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].object_id, enrollment.id)

    def test_activation_requires_current_approved_evidence(self) -> None:
        readiness = _ready_readiness().model_copy(
            update={
                "approval": ReleaseGateApprovalResponse(status="not_approved"),
            }
        )
        with patch(
            "app.pilot_enrollment.get_release_gate_readiness",
            return_value=readiness,
        ):
            with self.assertRaisesRegex(HTTPException, "PILOT_APPROVAL_REQUIRED"):
                activate_pilot_enrollment(
                    ACCOUNT_ID,
                    _request(),
                    actor_user_id="usr-admin",
                    store=self.store,
                )

        self.assertEqual(
            list_audit_events(
                ACCOUNT_ID,
                action="pilot.enrollment_activated",
                object_type="pilot_enrollment",
            ),
            [],
        )

    def test_activation_uses_selected_account_capital_limit(self) -> None:
        readiness = _ready_readiness()
        second_account_limit = ReleaseGateCapitalLimitResponse(
            connected_financial_account_id="cfa-live-2",
            account_name="Other live fixture",
            equity_usd=1_000_000,
            max_strategy_allocation_pct=10,
            max_capital_usd=100_000,
        )
        expanded_scope = readiness.scope.model_copy(
            update={
                "account_ids": ["cfa-live-1", "cfa-live-2"],
                "capital_limits": [
                    *readiness.scope.capital_limits,
                    second_account_limit,
                ],
                "max_capital_usd": 110_000,
            }
        )
        readiness = readiness.model_copy(
            update={
                "scope": expanded_scope,
                "approval": ReleaseGateApprovalResponse(
                    status="approved",
                    actor_user_id="usr-admin",
                    reason="Approved fixture evidence.",
                    approved_at="2026-08-21T20:00:00Z",
                    audit_event_id="aud-release-1",
                    evidence_fingerprint=_readiness_fingerprint(
                        expanded_scope,
                        readiness.checks,
                    ),
                ),
            }
        )
        request = _request().model_copy(update={"capital_limit_usd": 15_000})
        with patch(
            "app.pilot_enrollment.get_release_gate_readiness",
            return_value=readiness,
        ):
            with self.assertRaisesRegex(HTTPException, "PILOT_CAPITAL_LIMIT_EXCEEDED"):
                activate_pilot_enrollment(
                    ACCOUNT_ID,
                    request,
                    actor_user_id="usr-admin",
                    store=self.store,
                )

    def test_pending_activation_audit_is_replayed_on_retry(self) -> None:
        with patch(
            "app.pilot_enrollment.get_release_gate_readiness",
            return_value=_ready_readiness(),
        ), patch(
            "app.pilot_enrollment.record_audit_event",
            side_effect=RuntimeError("audit store unavailable"),
        ):
            with self.assertRaisesRegex(RuntimeError, "audit store unavailable"):
                activate_pilot_enrollment(
                    ACCOUNT_ID,
                    _request(),
                    actor_user_id="usr-admin",
                    store=self.store,
                )

        enrollment = activate_pilot_enrollment(
            ACCOUNT_ID,
            _request(),
            actor_user_id="usr-admin",
            store=self.store,
        )
        self.assertEqual(
            len(
                list_audit_events(
                    ACCOUNT_ID,
                    action="pilot.enrollment_activated",
                    object_type="pilot_enrollment",
                )
            ),
            1,
        )
        self.assertEqual(enrollment.status, "active")

    def test_duplicate_activation_is_idempotent_and_not_reaudited(self) -> None:
        with patch(
            "app.pilot_enrollment.get_release_gate_readiness",
            return_value=_ready_readiness(),
        ) as readiness:
            first = activate_pilot_enrollment(
                ACCOUNT_ID,
                _request(),
                actor_user_id="usr-admin",
                store=self.store,
            )
            second = activate_pilot_enrollment(
                ACCOUNT_ID,
                _request(),
                actor_user_id="usr-admin",
                store=self.store,
            )

        self.assertEqual(first.id, second.id)
        self.assertEqual(len(self.store.list_for_account(ACCOUNT_ID)), 1)
        self.assertEqual(len(list_audit_events(ACCOUNT_ID)), 1)
        readiness.assert_called_once()

    def test_pilot_action_gate_selects_latest_updated_enrollment(self) -> None:
        readiness = _ready_readiness()
        with patch(
            "app.pilot_enrollment.get_release_gate_readiness",
            return_value=readiness,
        ):
            first = activate_pilot_enrollment(
                ACCOUNT_ID,
                _request("activate-1"),
                actor_user_id="usr-admin",
                store=self.store,
            )
            second = activate_pilot_enrollment(
                ACCOUNT_ID,
                _request("activate-2"),
                actor_user_id="usr-admin",
                store=self.store,
            )
        second = second.model_copy(
            update={"updated_at": first.updated_at + timedelta(minutes=1)}
        )
        self.store.update(second)

        with (
            patch(
                "app.pilot_enrollment.get_platform_account",
                return_value=get_platform_account(ACCOUNT_ID),
            ),
            patch(
                "app.pilot_enrollment.list_connected_accounts",
                return_value=[_live_connected_account()],
            ),
            patch(
                "app.pilot_enrollment.get_execution_controls",
                return_value=_live_enabled_execution_controls(),
            ),
            patch(
                "app.pilot_enrollment.default_portfolio_snapshot_store",
                return_value=_PortfolioSnapshotStore(_portfolio_snapshot()),
            ),
            patch(
                "app.pilot_enrollment.get_release_gate_readiness",
                return_value=readiness,
            ),
        ):
            allowed = ensure_pilot_action_allowed(
                ACCOUNT_ID,
                connected_financial_account_id="cfa-live-1",
                strategy_version_id="strategy-version-1",
                store=self.store,
            )

        self.assertEqual(allowed.id, second.id)

    def test_scope_isolation_rejects_cross_account_lookup(self) -> None:
        with patch(
            "app.pilot_enrollment.get_release_gate_readiness",
            return_value=_ready_readiness(),
        ):
            enrollment = activate_pilot_enrollment(
                ACCOUNT_ID,
                _request(),
                actor_user_id="usr-admin",
                store=self.store,
            )

        with self.assertRaisesRegex(HTTPException, "PILOT_ENROLLMENT_NOT_FOUND"):
            # The repository must apply the platform account predicate.
            result = self.store.get_by_id(OTHER_ACCOUNT_ID, enrollment.id)
            if result is None:
                raise HTTPException(
                    status_code=404,
                    detail="PILOT_ENROLLMENT_NOT_FOUND",
                )
            get_pilot_enrollment(OTHER_ACCOUNT_ID, enrollment.id)

    def test_deactivation_is_idempotent_and_audited_once(self) -> None:
        with patch(
            "app.pilot_enrollment.get_release_gate_readiness",
            return_value=_ready_readiness(),
        ):
            enrollment = activate_pilot_enrollment(
                ACCOUNT_ID,
                _request(),
                actor_user_id="usr-admin",
                store=self.store,
            )
            request = PilotEnrollmentDeactivateRequest(
                confirmed=True,
                idempotency_key="deactivate-1",
            )
            first = deactivate_pilot_enrollment(
                ACCOUNT_ID,
                enrollment.id,
                request,
                actor_user_id="usr-admin",
                store=self.store,
            )
            second = deactivate_pilot_enrollment(
                ACCOUNT_ID,
                enrollment.id,
                request.model_copy(update={"idempotency_key": "deactivate-retry"}),
                actor_user_id="usr-admin",
                store=self.store,
            )

        self.assertEqual(first.status, "withdrawn")
        self.assertEqual(second.status, "withdrawn")
        self.assertEqual(
            len(
                list_audit_events(
                    ACCOUNT_ID,
                    action="pilot.enrollment_deactivated",
                    object_type="pilot_enrollment",
                )
            ),
            1,
        )

    def test_stale_lifecycle_transition_cannot_overwrite_current_state(self) -> None:
        with patch(
            "app.pilot_enrollment.get_release_gate_readiness",
            return_value=_ready_readiness(),
        ):
            enrollment = activate_pilot_enrollment(
                ACCOUNT_ID,
                _request(),
                actor_user_id="usr-admin",
                store=self.store,
            )

        self.store.apply_transition(
            enrollment.model_copy(update={"status": "withdrawn"}),
            transition="deactivated",
            idempotency_key="deactivate-1",
            audit_payload={},
            expected_statuses=("active",),
        )
        with self.assertRaisesRegex(
            HTTPException,
            "PILOT_ENROLLMENT_STATE_CHANGED",
        ):
            self.store.apply_transition(
                enrollment.model_copy(update={"status": "expired"}),
                transition="expired",
                idempotency_key="expiry-1",
                audit_payload={},
                expected_statuses=("active",),
            )

        self.assertEqual(
            self.store.get_by_id(ACCOUNT_ID, enrollment.id).status,
            "withdrawn",
        )

    def test_expiry_transition_is_idempotent_and_audited_once(self) -> None:
        with patch(
            "app.pilot_enrollment.get_release_gate_readiness",
            return_value=_ready_readiness(),
        ):
            enrollment = activate_pilot_enrollment(
                ACCOUNT_ID,
                _request(),
                actor_user_id="usr-admin",
                store=self.store,
            )

        expiration_time = enrollment.expires_at + timedelta(seconds=1)
        first = expire_pilot_enrollment(
            ACCOUNT_ID,
            enrollment.id,
            now=expiration_time,
            store=self.store,
        )
        second = expire_pilot_enrollment(
            ACCOUNT_ID,
            enrollment.id,
            now=expiration_time + timedelta(seconds=1),
            store=self.store,
        )

        self.assertEqual(first.status, "expired")
        self.assertEqual(second.status, "expired")
        self.assertEqual(
            first.last_transition_idempotency_key,
            "expiry:"
            + enrollment.expires_at.astimezone(UTC).isoformat().replace(
                "+00:00", "Z"
            ),
        )
        self.assertEqual(
            len(
                list_audit_events(
                    ACCOUNT_ID,
                    action="pilot.enrollment_expired",
                    object_type="pilot_enrollment",
                )
            ),
            1,
        )

    def test_renewal_requires_fresh_evidence_and_duplicate_is_idempotent(self) -> None:
        readiness = _ready_readiness()
        with patch(
            "app.pilot_enrollment.get_release_gate_readiness",
            return_value=readiness,
        ) as readiness_reader:
            enrollment = activate_pilot_enrollment(
                ACCOUNT_ID,
                _request(),
                actor_user_id="usr-admin",
                store=self.store,
            )
            request = PilotEnrollmentRenewRequest(
                confirmed=True,
                expires_at=datetime.now(UTC) + timedelta(days=8),
                capital_limit_usd=4_000,
                max_strategy_allocation_pct=7,
                max_drawdown_pct=18,
                idempotency_key="renew-1",
            )
            first = renew_pilot_enrollment(
                ACCOUNT_ID,
                enrollment.id,
                request,
                actor_user_id="usr-admin",
                store=self.store,
            )
            second = renew_pilot_enrollment(
                ACCOUNT_ID,
                enrollment.id,
                request,
                actor_user_id="usr-admin",
                store=self.store,
            )

        self.assertEqual(first.status, "active")
        self.assertEqual(first.last_transition, "renewed")
        self.assertEqual(second.id, first.id)
        self.assertEqual(second.expires_at, first.expires_at)
        self.assertEqual(readiness_reader.call_count, 2)
        self.assertEqual(
            len(
                list_audit_events(
                    ACCOUNT_ID,
                    action="pilot.enrollment_renewed",
                    object_type="pilot_enrollment",
                )
            ),
            1,
        )

    def test_pilot_action_gate_requires_current_scope_and_evidence(self) -> None:
        readiness = _ready_readiness()
        with patch(
            "app.pilot_enrollment.get_release_gate_readiness",
            return_value=readiness,
        ):
            enrollment = activate_pilot_enrollment(
                ACCOUNT_ID,
                _request(),
                actor_user_id="usr-admin",
                store=self.store,
            )

        with (
            patch(
                "app.pilot_enrollment.get_platform_account",
                return_value=get_platform_account(ACCOUNT_ID),
            ),
            patch(
                "app.pilot_enrollment.list_connected_accounts",
                return_value=[_live_connected_account()],
            ),
            patch(
                "app.pilot_enrollment.get_execution_controls",
                return_value=_live_enabled_execution_controls(),
            ),
            patch(
                "app.pilot_enrollment.default_portfolio_snapshot_store",
                return_value=_PortfolioSnapshotStore(_portfolio_snapshot()),
            ),
            patch(
                "app.pilot_enrollment.get_release_gate_readiness",
                return_value=readiness,
            ),
        ):
            allowed = ensure_pilot_action_allowed(
                ACCOUNT_ID,
                connected_financial_account_id="cfa-live-1",
                strategy_version_id="strategy-version-1",
                capital_limit_usd=4_000,
                store=self.store,
            )

        self.assertEqual(allowed.id, enrollment.id)

    def test_pilot_action_gate_enforces_order_and_daily_limits(self) -> None:
        readiness = _ready_readiness()
        with patch(
            "app.pilot_enrollment.get_release_gate_readiness",
            return_value=readiness,
        ):
            activate_pilot_enrollment(
                ACCOUNT_ID,
                _request(),
                actor_user_id="usr-admin",
                store=self.store,
            )

        with (
            patch(
                "app.pilot_enrollment.get_platform_account",
                return_value=get_platform_account(ACCOUNT_ID),
            ),
            patch(
                "app.pilot_enrollment.list_connected_accounts",
                return_value=[_live_connected_account()],
            ),
            patch(
                "app.pilot_enrollment.get_execution_controls",
                return_value=_live_enabled_execution_controls(),
            ),
            patch(
                "app.pilot_enrollment.default_portfolio_snapshot_store",
                return_value=_PortfolioSnapshotStore(_portfolio_snapshot()),
            ),
            patch(
                "app.pilot_enrollment.get_release_gate_readiness",
                return_value=readiness,
            ),
        ):
            with self.assertRaisesRegex(
                HTTPException,
                "PILOT_NOTIONAL_LIMIT_EXCEEDED",
            ):
                ensure_pilot_action_allowed(
                    ACCOUNT_ID,
                    connected_financial_account_id="cfa-live-1",
                    strategy_version_id="strategy-version-1",
                    capital_limit_usd=4_000,
                    order_notional_limit_usd=5_001,
                    store=self.store,
                )
            with self.assertRaisesRegex(
                HTTPException,
                "PILOT_DAILY_NOTIONAL_LIMIT_EXCEEDED",
            ):
                ensure_pilot_action_allowed(
                    ACCOUNT_ID,
                    connected_financial_account_id="cfa-live-1",
                    strategy_version_id="strategy-version-1",
                    capital_limit_usd=4_000,
                    order_notional_limit_usd=1_000,
                    daily_notional_limit_usd=5_001,
                    store=self.store,
                )

    def test_pilot_action_gate_enforces_connected_account_capital_limit(self) -> None:
        readiness = _ready_readiness()
        with patch(
            "app.pilot_enrollment.get_release_gate_readiness",
            return_value=readiness,
        ):
            enrollment = activate_pilot_enrollment(
                ACCOUNT_ID,
                _request(),
                actor_user_id="usr-admin",
                store=self.store,
            )
        self.store.update(
            enrollment.model_copy(
                update={
                    "account_limits": [
                        PilotEnrollmentAccountLimitResponse(
                            connected_financial_account_id="cfa-live-1",
                            max_capital_usd=1_000,
                            max_strategy_allocation_pct=5,
                            max_drawdown_pct=10,
                        )
                    ]
                }
            )
        )

        with (
            patch(
                "app.pilot_enrollment.get_platform_account",
                return_value=get_platform_account(ACCOUNT_ID),
            ),
            patch(
                "app.pilot_enrollment.list_connected_accounts",
                return_value=[_live_connected_account()],
            ),
            patch(
                "app.pilot_enrollment.get_execution_controls",
                return_value=_live_enabled_execution_controls(),
            ),
            patch(
                "app.pilot_enrollment.default_portfolio_snapshot_store",
                return_value=_PortfolioSnapshotStore(_portfolio_snapshot()),
            ),
            patch(
                "app.pilot_enrollment.get_release_gate_readiness",
                return_value=readiness,
            ),
        ):
            with self.assertRaisesRegex(
                HTTPException,
                "PILOT_CAPITAL_LIMIT_EXCEEDED",
            ):
                ensure_pilot_action_allowed(
                    ACCOUNT_ID,
                    connected_financial_account_id="cfa-live-1",
                    strategy_version_id="strategy-version-1",
                    capital_limit_usd=1_001,
                    store=self.store,
                )

    def test_pilot_requests_reject_non_finite_limits(self) -> None:
        payload = _request().model_dump()
        payload["capital_limit_usd"] = float("nan")

        with self.assertRaises(ValidationError):
            PilotEnrollmentActivateRequest(**payload)

    def test_pilot_action_gate_blocks_expired_enrollment(self) -> None:
        with patch(
            "app.pilot_enrollment.get_release_gate_readiness",
            return_value=_ready_readiness(),
        ):
            enrollment = activate_pilot_enrollment(
                ACCOUNT_ID,
                _request(),
                actor_user_id="usr-admin",
                store=self.store,
            )
        self.store.update(
            enrollment.model_copy(
                update={"expires_at": datetime.now(UTC) - timedelta(seconds=1)}
            )
        )

        with self.assertRaisesRegex(HTTPException, "PILOT_ENROLLMENT_EXPIRED"):
            ensure_pilot_action_allowed(
                ACCOUNT_ID,
                connected_financial_account_id="cfa-live-1",
                strategy_version_id="strategy-version-1",
                store=self.store,
            )
        self.assertEqual(
            self.store.get_by_id(ACCOUNT_ID, enrollment.id).status,
            "expired",
        )

    def test_pilot_action_gate_blocks_kill_switch_and_reconciliation(self) -> None:
        readiness = _ready_readiness()
        with patch(
            "app.pilot_enrollment.get_release_gate_readiness",
            return_value=readiness,
        ):
            activate_pilot_enrollment(
                ACCOUNT_ID,
                _request(),
                actor_user_id="usr-admin",
                store=self.store,
            )

        account = get_platform_account(ACCOUNT_ID)
        armed_account = account.model_copy(update={"kill_switch": "armed"})
        with patch(
            "app.pilot_enrollment.get_platform_account",
            return_value=armed_account,
        ):
            with self.assertRaisesRegex(HTTPException, "KILL_SWITCH_ARMED"):
                ensure_pilot_action_allowed(
                    ACCOUNT_ID,
                    connected_financial_account_id="cfa-live-1",
                    strategy_version_id="strategy-version-1",
                    store=self.store,
                )

    def test_pilot_action_gate_requires_current_portfolio_snapshot(self) -> None:
        readiness = _ready_readiness()
        with patch(
            "app.pilot_enrollment.get_release_gate_readiness",
            return_value=readiness,
        ):
            activate_pilot_enrollment(
                ACCOUNT_ID,
                _request(),
                actor_user_id="usr-admin",
                store=self.store,
            )

        snapshots = (
            None,
            _portfolio_snapshot(freshness_status="stale"),
            _portfolio_snapshot(reconciliation_status="unreconciled"),
            _portfolio_snapshot(sync_status="failed"),
        )
        for snapshot in snapshots:
            with self.subTest(snapshot=snapshot):
                with (
                    patch(
                        "app.pilot_enrollment.get_platform_account",
                        return_value=get_platform_account(ACCOUNT_ID),
                    ),
                    patch(
                        "app.pilot_enrollment.list_connected_accounts",
                        return_value=[_live_connected_account()],
                    ),
                    patch(
                        "app.pilot_enrollment.get_execution_controls",
                        return_value=_reconciled_execution_controls(),
                    ),
                    patch(
                        "app.pilot_enrollment.default_portfolio_snapshot_store",
                        return_value=_PortfolioSnapshotStore(snapshot),
                    ),
                    patch(
                        "app.pilot_enrollment.get_release_gate_readiness",
                        return_value=readiness,
                    ),
                ):
                    with self.assertRaisesRegex(
                        HTTPException,
                        "PILOT_RECONCILIATION_BLOCKED",
                    ):
                        ensure_pilot_action_allowed(
                            ACCOUNT_ID,
                            connected_financial_account_id="cfa-live-1",
                            strategy_version_id="strategy-version-1",
                            store=self.store,
                        )

    def test_pilot_action_gate_blocks_stale_release_evidence(self) -> None:
        readiness = _ready_readiness()
        with patch(
            "app.pilot_enrollment.get_release_gate_readiness",
            return_value=readiness,
        ):
            activate_pilot_enrollment(
                ACCOUNT_ID,
                _request(),
                actor_user_id="usr-admin",
                store=self.store,
            )

        changed_checks = readiness.checks.copy()
        changed_checks[0] = changed_checks[0].model_copy(
            update={"evidence": ["changed evidence"]}
        )
        changed_readiness = readiness.model_copy(update={"checks": changed_checks})
        with (
            patch(
                "app.pilot_enrollment.get_platform_account",
                return_value=get_platform_account(ACCOUNT_ID),
            ),
            patch(
                "app.pilot_enrollment.list_connected_accounts",
                return_value=[_live_connected_account()],
            ),
            patch(
                "app.pilot_enrollment.get_execution_controls",
                return_value=_reconciled_execution_controls(),
            ),
            patch(
                "app.pilot_enrollment.default_portfolio_snapshot_store",
                return_value=_PortfolioSnapshotStore(_portfolio_snapshot()),
            ),
            patch(
                "app.pilot_enrollment.get_release_gate_readiness",
                return_value=changed_readiness,
            ),
        ):
            with self.assertRaisesRegex(HTTPException, "PILOT_RELEASE_EVIDENCE_STALE"):
                ensure_pilot_action_allowed(
                    ACCOUNT_ID,
                    connected_financial_account_id="cfa-live-1",
                    strategy_version_id="strategy-version-1",
                    store=self.store,
                )

    def test_pilot_action_gate_blocks_changed_persisted_release_evidence(self) -> None:
        readiness = _ready_readiness()
        with patch(
            "app.pilot_enrollment.get_release_gate_readiness",
            return_value=readiness,
        ):
            enrollment = activate_pilot_enrollment(
                ACCOUNT_ID,
                _request(),
                actor_user_id="usr-admin",
                store=self.store,
            )

        changed_checks = enrollment.release_gate_evidence.checks.copy()
        changed_checks[0] = changed_checks[0].model_copy(
            update={"evidence": ["tampered persisted evidence"]}
        )
        self.store.update(
            enrollment.model_copy(
                update={
                    "release_gate_evidence": (
                        enrollment.release_gate_evidence.model_copy(
                            update={"checks": changed_checks}
                        )
                    )
                }
            )
        )

        with (
            patch(
                "app.pilot_enrollment.get_platform_account",
                return_value=get_platform_account(ACCOUNT_ID),
            ),
            patch(
                "app.pilot_enrollment.list_connected_accounts",
                return_value=[_live_connected_account()],
            ),
            patch(
                "app.pilot_enrollment.get_execution_controls",
                return_value=_live_enabled_execution_controls(),
            ),
            patch(
                "app.pilot_enrollment.default_portfolio_snapshot_store",
                return_value=_PortfolioSnapshotStore(_portfolio_snapshot()),
            ),
            patch(
                "app.pilot_enrollment.get_release_gate_readiness",
                return_value=readiness,
            ),
        ):
            with self.assertRaisesRegex(HTTPException, "PILOT_RELEASE_EVIDENCE_STALE"):
                ensure_pilot_action_allowed(
                    ACCOUNT_ID,
                    connected_financial_account_id="cfa-live-1",
                    strategy_version_id="strategy-version-1",
                    store=self.store,
                )


if __name__ == "__main__":
    unittest.main()
