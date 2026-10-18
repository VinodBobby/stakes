"""Public, token-authenticated subscription routes."""

from collections.abc import Callable
from urllib.parse import parse_qs

from fastapi import APIRouter, Query, Request, Response, status

from app.route_compat import resolve_service
from app.schemas import (
    PublicSubscriptionAcceptedResponse,
    PublicSubscriptionRequest,
    SubscriptionConfirmationResponse,
    SubscriptionPreferencesResponse,
    SubscriptionPreferencesUpdateRequest,
    SubscriptionPreviewResponse,
    SubscriptionReasonRequest,
    SubscriptionUnsubscribeResponse,
)
from app.subscriptions import (
    confirm_public_subscription as _confirm_public_subscription,
)
from app.subscriptions import (
    preview_public_unsubscribe as _preview_public_unsubscribe,
)
from app.subscriptions import (
    public_subscription_preferences as _public_subscription_preferences,
)
from app.subscriptions import (
    record_public_unsubscribe_reason as _record_public_unsubscribe_reason,
)
from app.subscriptions import (
    resubscribe_public_subscription as _resubscribe_public_subscription,
)
from app.subscriptions import (
    subscribe_from_public_form as _subscribe_from_public_form,
)
from app.subscriptions import (
    unsubscribe_public_subscription as _unsubscribe_public_subscription,
)
from app.subscriptions import (
    update_public_subscription_preferences as _update_public_subscription_preferences,
)

router = APIRouter()


def _proxy(name: str, fallback: Callable[..., object]) -> Callable[..., object]:
    def call(*args: object, **kwargs: object) -> object:
        return resolve_service(name, fallback)(*args, **kwargs)

    return call


subscribe_from_public_form = _proxy(
    "subscribe_from_public_form", _subscribe_from_public_form
)
confirm_public_subscription = _proxy(
    "confirm_public_subscription", _confirm_public_subscription
)
preview_public_unsubscribe = _proxy(
    "preview_public_unsubscribe", _preview_public_unsubscribe
)
unsubscribe_public_subscription = _proxy(
    "unsubscribe_public_subscription", _unsubscribe_public_subscription
)
public_subscription_preferences = _proxy(
    "public_subscription_preferences", _public_subscription_preferences
)
update_public_subscription_preferences = _proxy(
    "update_public_subscription_preferences", _update_public_subscription_preferences
)
resubscribe_public_subscription = _proxy(
    "resubscribe_public_subscription", _resubscribe_public_subscription
)
record_public_unsubscribe_reason = _proxy(
    "record_public_unsubscribe_reason", _record_public_unsubscribe_reason
)


@router.post(
    "/subscriptions/subscribe",
    response_model=PublicSubscriptionAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def subscribe(
    payload: PublicSubscriptionRequest,
    request: Request,
) -> PublicSubscriptionAcceptedResponse:
    return subscribe_from_public_form(
        payload,
        ip=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
        origin=request.headers.get("origin"),
        country_from_ip=request.headers.get("cf-ipcountry"),
    )


@router.post(
    "/subscriptions/confirm",
    response_model=SubscriptionConfirmationResponse,
)
def confirm(
    token: str = Query(min_length=1, max_length=4096),
) -> SubscriptionConfirmationResponse:
    return confirm_public_subscription(token)


@router.get(
    "/subscriptions/unsubscribe/preview",
    response_model=SubscriptionPreviewResponse,
)
def unsubscribe_preview(
    token: str = Query(min_length=1, max_length=4096),
) -> SubscriptionPreviewResponse:
    return preview_public_unsubscribe(token)


@router.post(
    "/subscriptions/unsubscribe",
    response_model=SubscriptionUnsubscribeResponse,
)
async def unsubscribe(
    request: Request,
    token: str = Query(min_length=1, max_length=4096),
) -> SubscriptionUnsubscribeResponse:
    body = (await request.body()).decode("utf-8", errors="replace")
    source = "one_click" if _is_one_click(body) else "link_click"
    return unsubscribe_public_subscription(
        token,
        source=source,
        ip=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )


@router.post(
    "/subscriptions/resubscribe",
    response_model=SubscriptionConfirmationResponse,
)
def resubscribe(
    token: str = Query(min_length=1, max_length=4096),
) -> SubscriptionConfirmationResponse:
    return resubscribe_public_subscription(token)


@router.get(
    "/subscriptions/preferences",
    response_model=SubscriptionPreferencesResponse,
)
def preferences(
    token: str = Query(min_length=1, max_length=4096),
) -> SubscriptionPreferencesResponse:
    return public_subscription_preferences(token)


@router.post(
    "/subscriptions/preferences",
    response_model=SubscriptionPreferencesResponse,
)
def update_preferences(
    payload: SubscriptionPreferencesUpdateRequest,
    token: str = Query(min_length=1, max_length=4096),
) -> SubscriptionPreferencesResponse:
    return update_public_subscription_preferences(token, payload)


@router.post(
    "/subscriptions/unsubscribe/reason",
    status_code=status.HTTP_204_NO_CONTENT,
)
def unsubscribe_reason(
    payload: SubscriptionReasonRequest,
    token: str = Query(min_length=1, max_length=4096),
) -> Response:
    record_public_unsubscribe_reason(token, payload.reason)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _client_ip(request: Request) -> str | None:
    cloudflare_ip = request.headers.get("cf-connecting-ip")
    if cloudflare_ip:
        return cloudflare_ip
    return request.client.host if request.client is not None else None


def _is_one_click(body: str) -> bool:
    values = parse_qs(body, keep_blank_values=True)
    return values.get("List-Unsubscribe") == ["One-Click"]
