from collections.abc import Callable

from fastapi import APIRouter

from app.identity import (
    current_user_profile as _current_user_profile,
)
from app.pilot_enrollment import (
    activate_pilot_enrollment as _activate_pilot_enrollment,
)
from app.pilot_enrollment import (
    deactivate_pilot_enrollment as _deactivate_pilot_enrollment,
)
from app.pilot_enrollment import (
    expire_pilot_enrollment as _expire_pilot_enrollment,
)
from app.pilot_enrollment import (
    get_pilot_enrollment as _get_pilot_enrollment,
)
from app.pilot_enrollment import (
    list_pilot_enrollments as _list_pilot_enrollments,
)
from app.pilot_enrollment import (
    renew_pilot_enrollment as _renew_pilot_enrollment,
)
from app.release_gates import (
    get_release_gate_readiness as _get_release_gate_readiness,
)
from app.release_gates import (
    sign_off_release_gates as _sign_off_release_gates,
)
from app.route_compat import resolve_service
from app.routes.dependencies import (
    ACCOUNT_ADMIN_DEPENDENCIES,
    ACCOUNT_READ_DEPENDENCIES,
)
from app.schemas import (
    PilotEnrollmentActivateRequest,
    PilotEnrollmentDeactivateRequest,
    PilotEnrollmentRenewRequest,
    PilotEnrollmentResponse,
    ReleaseGateReadinessResponse,
    ReleaseGateSignoffRequest,
)

router = APIRouter()


def _proxy(name: str, fallback: Callable[..., object]) -> Callable[..., object]:
    def call(*args: object, **kwargs: object) -> object:
        return resolve_service(name, fallback)(*args, **kwargs)

    return call


activate_pilot_enrollment = _proxy(
    "activate_pilot_enrollment", _activate_pilot_enrollment
)
current_user_profile = _proxy("current_user_profile", _current_user_profile)
deactivate_pilot_enrollment = _proxy(
    "deactivate_pilot_enrollment", _deactivate_pilot_enrollment
)
expire_pilot_enrollment = _proxy("expire_pilot_enrollment", _expire_pilot_enrollment)
get_pilot_enrollment = _proxy("get_pilot_enrollment", _get_pilot_enrollment)
get_release_gate_readiness = _proxy(
    "get_release_gate_readiness", _get_release_gate_readiness
)
list_pilot_enrollments = _proxy("list_pilot_enrollments", _list_pilot_enrollments)
renew_pilot_enrollment = _proxy("renew_pilot_enrollment", _renew_pilot_enrollment)
sign_off_release_gates = _proxy("sign_off_release_gates", _sign_off_release_gates)


@router.get(
    "/accounts/{platform_account_id}/release-gates",
    response_model=ReleaseGateReadinessResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def release_gates(platform_account_id: str) -> ReleaseGateReadinessResponse:
    return get_release_gate_readiness(
        platform_account_id,
        refresh_paper_portfolios=False,
    )


@router.post(
    "/accounts/{platform_account_id}/release-gates/sign-off",
    response_model=ReleaseGateReadinessResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def release_gates_sign_off(
    platform_account_id: str,
    request: ReleaseGateSignoffRequest,
) -> ReleaseGateReadinessResponse:
    return sign_off_release_gates(
        platform_account_id,
        request,
        actor_user_id=current_user_profile().user_id,
    )


@router.get(
    "/accounts/{platform_account_id}/pilot-enrollment",
    response_model=list[PilotEnrollmentResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def pilot_enrollments(platform_account_id: str) -> list[PilotEnrollmentResponse]:
    return list_pilot_enrollments(platform_account_id)


@router.get(
    "/accounts/{platform_account_id}/pilot-enrollment/{enrollment_id}",
    response_model=PilotEnrollmentResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def pilot_enrollment(
    platform_account_id: str,
    enrollment_id: str,
) -> PilotEnrollmentResponse:
    return get_pilot_enrollment(platform_account_id, enrollment_id)


@router.post(
    "/accounts/{platform_account_id}/pilot-enrollment/activate",
    response_model=PilotEnrollmentResponse,
    status_code=201,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def activate_pilot_enrollment_route(
    platform_account_id: str,
    request: PilotEnrollmentActivateRequest,
) -> PilotEnrollmentResponse:
    return activate_pilot_enrollment(
        platform_account_id,
        request,
        actor_user_id=current_user_profile().user_id,
    )


@router.post(
    "/accounts/{platform_account_id}/pilot-enrollment/{enrollment_id}/deactivate",
    response_model=PilotEnrollmentResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def deactivate_pilot_enrollment_route(
    platform_account_id: str,
    enrollment_id: str,
    request: PilotEnrollmentDeactivateRequest,
) -> PilotEnrollmentResponse:
    return deactivate_pilot_enrollment(
        platform_account_id,
        enrollment_id,
        request,
        actor_user_id=current_user_profile().user_id,
    )


@router.post(
    "/accounts/{platform_account_id}/pilot-enrollment/{enrollment_id}/expire",
    response_model=PilotEnrollmentResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def expire_pilot_enrollment_route(
    platform_account_id: str,
    enrollment_id: str,
) -> PilotEnrollmentResponse:
    return expire_pilot_enrollment(platform_account_id, enrollment_id)


@router.post(
    "/accounts/{platform_account_id}/pilot-enrollment/{enrollment_id}/renew",
    response_model=PilotEnrollmentResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def renew_pilot_enrollment_route(
    platform_account_id: str,
    enrollment_id: str,
    request: PilotEnrollmentRenewRequest,
) -> PilotEnrollmentResponse:
    return renew_pilot_enrollment(
        platform_account_id,
        enrollment_id,
        request,
        actor_user_id=current_user_profile().user_id,
    )
