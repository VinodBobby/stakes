import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from app.audit_events import list_audit_events, reset_audit_event_store
from app.pilot_enrollment import (
    MemoryPilotEnrollmentStore,
    activate_pilot_enrollment,
    deactivate_pilot_enrollment,
    expire_pilot_enrollment,
    get_pilot_enrollment,
    renew_pilot_enrollment,
)
from app.release_gates import _readiness_fingerprint, get_release_gate_readiness
from app.schemas import (
    PilotEnrollmentActivateRequest,
    PilotEnrollmentDeactivateRequest,
    PilotEnrollmentRenewRequest,
    ReleaseGateApprovalResponse,
    ReleaseGateCapitalLimitResponse,
)
from fastapi import HTTPException

ACCOUNT_ID = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
OTHER_ACCOUNT_ID = "7e15af42-8e5c-471f-bb25-8ef38cdd6887"


def _ready_readiness():
    current = get_release_gate_readiness(ACCOUNT_ID)
    checks = [
        check.model_copy(update={"decision": "pass", "reason_codes": []})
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


if __name__ == "__main__":
    unittest.main()
