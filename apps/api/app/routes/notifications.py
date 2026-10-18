"""Notification broadcast and provider feedback routes."""

from collections.abc import Callable, Mapping

from fastapi import APIRouter, HTTPException, Query, Request, Response, status

from app.notifications import (
    cancel_notification_broadcast as _cancel_notification_broadcast,
)
from app.notifications import (
    create_notification_broadcast as _create_notification_broadcast,
)
from app.notifications import (
    get_notification_broadcast as _get_notification_broadcast,
)
from app.notifications import (
    list_notification_broadcasts as _list_notification_broadcasts,
)
from app.notifications import (
    preview_notification as _preview_notification,
)
from app.route_compat import resolve_service
from app.routes.dependencies import (
    ACCOUNT_ADMIN_DEPENDENCIES,
    NOTIFICATION_CANCEL_DEPENDENCIES,
    NOTIFICATION_PREVIEW_DEPENDENCIES,
    NOTIFICATION_READ_DEPENDENCIES,
    NOTIFICATION_SEND_DEPENDENCIES,
)
from app.schemas import (
    NotificationBroadcastPageResponse,
    NotificationBroadcastResponse,
    NotificationPreviewRequest,
    NotificationPreviewResponse,
    NotificationSendRequest,
    ServicePrincipalCreateRequest,
    ServicePrincipalCreateResponse,
    ServicePrincipalResponse,
)
from app.service_principals import (
    create_service_principal as _create_service_principal,
)
from app.service_principals import (
    list_service_principals as _list_service_principals,
)
from app.service_principals import (
    pause_service_principal as _pause_service_principal,
)
from app.service_principals import (
    revoke_service_principal as _revoke_service_principal,
)
from app.service_principals import (
    rotate_service_principal as _rotate_service_principal,
)
from app.ses_webhooks import (
    SesWebhookConfigurationError,
    SesWebhookError,
    SnsConfirmationError,
    SnsSignatureError,
)
from app.ses_webhooks import (
    process_ses_sns_webhook as _process_ses_sns_webhook,
)

router = APIRouter()


def _proxy(name: str, fallback: Callable[..., object]) -> Callable[..., object]:
    def call(*args: object, **kwargs: object) -> object:
        return resolve_service(name, fallback)(*args, **kwargs)

    return call


create_notification_broadcast = _proxy(
    "create_notification_broadcast", _create_notification_broadcast
)
preview_notification = _proxy("preview_notification", _preview_notification)
get_notification_broadcast = _proxy(
    "get_notification_broadcast", _get_notification_broadcast
)
list_notification_broadcasts = _proxy(
    "list_notification_broadcasts", _list_notification_broadcasts
)
cancel_notification_broadcast = _proxy(
    "cancel_notification_broadcast", _cancel_notification_broadcast
)
create_service_principal = _proxy("create_service_principal", _create_service_principal)
list_service_principals = _proxy("list_service_principals", _list_service_principals)
rotate_service_principal = _proxy("rotate_service_principal", _rotate_service_principal)
pause_service_principal = _proxy("pause_service_principal", _pause_service_principal)
revoke_service_principal = _proxy("revoke_service_principal", _revoke_service_principal)
process_ses_sns_webhook = _proxy(
    "process_ses_sns_webhook", _process_ses_sns_webhook
)


@router.post(
    "/notifications/webhooks/ses",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["Notification provider webhooks"],
    summary="Process signed SES delivery feedback from SNS",
)
async def ses_feedback_webhook(request: Request) -> Response:
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="SNS_ENVELOPE_INVALID") from exc
    if not isinstance(payload, Mapping):
        raise HTTPException(status_code=400, detail="SNS_ENVELOPE_INVALID")
    try:
        await process_ses_sns_webhook(payload)
    except SesWebhookConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except SnsConfirmationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except SnsSignatureError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except SesWebhookError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/accounts/{platform_account_id}/notifications/send",
    response_model=NotificationBroadcastResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=NOTIFICATION_SEND_DEPENDENCIES,
    tags=["Notification broadcasts"],
    summary="Queue a notification broadcast to subscribed contacts",
    description=(
        "Requires an idempotency key. Repeating a completed request returns "
        "the existing broadcast."
    ),
)
def send_notification(
    platform_account_id: str,
    request: NotificationSendRequest,
    response: Response,
    http_request: Request,
) -> NotificationBroadcastResponse:
    broadcast, created = create_notification_broadcast(
        platform_account_id,
        request,
        account_context=http_request.state.account_context,
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return broadcast


@router.post(
    "/accounts/{platform_account_id}/notifications/preview",
    response_model=NotificationPreviewResponse,
    dependencies=NOTIFICATION_PREVIEW_DEPENDENCIES,
    tags=["Notification broadcasts"],
    summary="Render a notification without sending it",
)
def notification_preview(
    platform_account_id: str,
    request: NotificationPreviewRequest,
    http_request: Request,
) -> NotificationPreviewResponse:
    return preview_notification(
        platform_account_id,
        list_key=request.list_key,
        content=request.content,
        account_context=http_request.state.account_context,
    )


@router.get(
    "/accounts/{platform_account_id}/notifications/broadcasts",
    response_model=NotificationBroadcastPageResponse,
    dependencies=NOTIFICATION_READ_DEPENDENCIES,
    tags=["Notification broadcasts"],
    summary="List notification broadcasts",
)
def notification_broadcasts(
    platform_account_id: str,
    http_request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    cursor: str | None = Query(default=None, max_length=64),
) -> NotificationBroadcastPageResponse:
    items, next_cursor = list_notification_broadcasts(
        platform_account_id,
        limit=limit,
        cursor=cursor,
        account_context=http_request.state.account_context,
    )
    return NotificationBroadcastPageResponse(items=items, next_cursor=next_cursor)


@router.get(
    "/accounts/{platform_account_id}/notifications/broadcasts/{broadcast_id}",
    response_model=NotificationBroadcastResponse,
    dependencies=NOTIFICATION_READ_DEPENDENCIES,
    tags=["Notification broadcasts"],
    summary="Get one notification broadcast",
)
def notification_broadcast(
    platform_account_id: str, broadcast_id: str, http_request: Request
) -> NotificationBroadcastResponse:
    return get_notification_broadcast(
        platform_account_id,
        broadcast_id,
        account_context=http_request.state.account_context,
    )


@router.post(
    "/accounts/{platform_account_id}/notifications/broadcasts/{broadcast_id}/cancel",
    response_model=NotificationBroadcastResponse,
    dependencies=NOTIFICATION_CANCEL_DEPENDENCIES,
    tags=["Notification broadcasts"],
    summary="Cancel a queued or active notification broadcast",
)
def cancel_notification(
    platform_account_id: str, broadcast_id: str, http_request: Request
) -> NotificationBroadcastResponse:
    return cancel_notification_broadcast(
        platform_account_id,
        broadcast_id,
        account_context=http_request.state.account_context,
    )


@router.post(
    "/accounts/{platform_account_id}/service-principals",
    response_model=ServicePrincipalCreateResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
    tags=["Notification service principals"],
    summary="Create a scoped notification service key",
    description=(
        "The token is returned only from this endpoint. Store it securely "
        "before closing the response."
    ),
)
def create_account_service_principal(
    platform_account_id: str,
    request: ServicePrincipalCreateRequest,
    http_request: Request,
) -> ServicePrincipalCreateResponse:
    return create_service_principal(
        platform_account_id,
        request,
        created_by_user_id=http_request.state.account_context.actor.user_id,
    )


@router.get(
    "/accounts/{platform_account_id}/service-principals",
    response_model=list[ServicePrincipalResponse],
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
    tags=["Notification service principals"],
    summary="List notification service principals",
)
def account_service_principals(
    platform_account_id: str,
) -> list[ServicePrincipalResponse]:
    return list_service_principals(platform_account_id)


@router.post(
    "/accounts/{platform_account_id}/service-principals/{service_principal_id}/rotate",
    response_model=ServicePrincipalCreateResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
    tags=["Notification service principals"],
    summary="Rotate a notification service key",
)
def rotate_account_service_principal(
    platform_account_id: str,
    service_principal_id: str,
    http_request: Request,
) -> ServicePrincipalCreateResponse:
    return rotate_service_principal(
        platform_account_id,
        service_principal_id,
        actor_id=http_request.state.account_context.actor.user_id,
    )


@router.post(
    "/accounts/{platform_account_id}/service-principals/{service_principal_id}/pause",
    response_model=ServicePrincipalResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
    tags=["Notification service principals"],
    summary="Pause a notification service key",
)
def pause_account_service_principal(
    platform_account_id: str,
    service_principal_id: str,
    http_request: Request,
) -> ServicePrincipalResponse:
    return pause_service_principal(
        platform_account_id,
        service_principal_id,
        actor_id=http_request.state.account_context.actor.user_id,
    )


@router.post(
    "/accounts/{platform_account_id}/service-principals/{service_principal_id}/revoke",
    response_model=ServicePrincipalResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
    tags=["Notification service principals"],
    summary="Revoke a notification service key",
)
def revoke_account_service_principal(
    platform_account_id: str,
    service_principal_id: str,
    http_request: Request,
) -> ServicePrincipalResponse:
    return revoke_service_principal(
        platform_account_id,
        service_principal_id,
        actor_id=http_request.state.account_context.actor.user_id,
    )
