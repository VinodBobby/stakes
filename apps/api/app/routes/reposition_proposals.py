from collections.abc import Callable
from typing import Literal

from fastapi import APIRouter, Query, Request

from app.reposition_proposals import (
    create_reposition_paper_preview as _create_reposition_paper_preview,
)
from app.reposition_proposals import (
    enqueue_holdings_review as _enqueue_holdings_review,
)
from app.reposition_proposals import (
    get_reposition_proposal as _get_reposition_proposal,
)
from app.reposition_proposals import (
    list_reposition_proposals as _list_reposition_proposals,
)
from app.route_compat import resolve_service
from app.routes.dependencies import (
    ACCOUNT_READ_DEPENDENCIES,
    ACCOUNT_STRATEGY_AUTHOR_DEPENDENCIES,
)
from app.schemas import (
    CreateHoldingsReviewRequest,
    HoldingsReviewQueuedResponse,
    RepositionPaperPreviewResponse,
    RepositionProposalResponse,
)

router = APIRouter()


def _proxy(name: str, fallback: Callable[..., object]) -> Callable[..., object]:
    def call(*args: object, **kwargs: object) -> object:
        return resolve_service(name, fallback)(*args, **kwargs)

    return call


create_reposition_paper_preview = _proxy(
    "create_reposition_paper_preview", _create_reposition_paper_preview
)
enqueue_holdings_review = _proxy("enqueue_holdings_review", _enqueue_holdings_review)
get_reposition_proposal = _proxy("get_reposition_proposal", _get_reposition_proposal)
list_reposition_proposals = _proxy(
    "list_reposition_proposals", _list_reposition_proposals
)


@router.post(
    "/accounts/{platform_account_id}/holdings-reviews",
    response_model=HoldingsReviewQueuedResponse,
    status_code=202,
    dependencies=ACCOUNT_STRATEGY_AUTHOR_DEPENDENCIES,
)
def request_holdings_review(
    platform_account_id: str,
    http_request: Request,
    request: CreateHoldingsReviewRequest,
) -> HoldingsReviewQueuedResponse:
    return enqueue_holdings_review(
        platform_account_id,
        request,
        account_context=getattr(http_request.state, "account_context", None),
    )


@router.get(
    "/accounts/{platform_account_id}/reposition-proposals",
    response_model=list[RepositionProposalResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def account_reposition_proposals(
    platform_account_id: str,
    connected_financial_account_id: str | None = Query(default=None),
    status: Literal["open", "superseded", "converted"] | None = Query(default=None),
) -> list[RepositionProposalResponse]:
    return list_reposition_proposals(
        platform_account_id,
        connected_financial_account_id=connected_financial_account_id,
        status=status,
    )


@router.get(
    "/accounts/{platform_account_id}/reposition-proposals/{proposal_id}",
    response_model=RepositionProposalResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def account_reposition_proposal(
    platform_account_id: str,
    proposal_id: str,
) -> RepositionProposalResponse:
    return get_reposition_proposal(platform_account_id, proposal_id)


@router.post(
    "/accounts/{platform_account_id}/reposition-proposals/{proposal_id}/paper-preview",
    response_model=RepositionPaperPreviewResponse,
    dependencies=ACCOUNT_STRATEGY_AUTHOR_DEPENDENCIES,
)
def reposition_proposal_paper_preview(
    platform_account_id: str,
    proposal_id: str,
) -> RepositionPaperPreviewResponse:
    return create_reposition_paper_preview(platform_account_id, proposal_id)
