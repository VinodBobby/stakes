from collections.abc import Callable

from fastapi import APIRouter, Request

from app.route_compat import resolve_service
from app.routes.dependencies import (
    ACCOUNT_READ_DEPENDENCIES,
    ACCOUNT_STRATEGY_AUTHOR_DEPENDENCIES,
)
from app.scans import create_scan_submission as _create_scan_submission
from app.scans import get_scan_run as _get_scan_run
from app.scans import list_scan_runs as _list_scan_runs
from app.schemas import CreateScanRequest, ScanRunQueuedResponse, ScanRunResponse

router = APIRouter()


def _proxy(name: str, fallback: Callable[..., object]) -> Callable[..., object]:
    def call(*args: object, **kwargs: object) -> object:
        return resolve_service(name, fallback)(*args, **kwargs)

    return call


create_scan_submission = _proxy("create_scan_submission", _create_scan_submission)
get_scan_run = _proxy("get_scan_run", _get_scan_run)
list_scan_runs = _proxy("list_scan_runs", _list_scan_runs)


@router.post(
    "/accounts/{platform_account_id}/scans",
    response_model=ScanRunQueuedResponse,
    status_code=202,
    dependencies=ACCOUNT_STRATEGY_AUTHOR_DEPENDENCIES,
)
def create_account_scan(
    platform_account_id: str,
    http_request: Request,
    request: CreateScanRequest,
) -> ScanRunQueuedResponse:
    return create_scan_submission(
        platform_account_id,
        request,
        account_context=getattr(http_request.state, "account_context", None),
    )


@router.get(
    "/accounts/{platform_account_id}/scans",
    response_model=list[ScanRunResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def account_scans(platform_account_id: str) -> list[ScanRunResponse]:
    return list_scan_runs(platform_account_id)


@router.get(
    "/accounts/{platform_account_id}/scans/{scan_run_id}",
    response_model=ScanRunResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def account_scan(platform_account_id: str, scan_run_id: str) -> ScanRunResponse:
    return get_scan_run(platform_account_id, scan_run_id)
