"""Public and account-admin subscription routes."""

from collections.abc import Callable
from urllib.parse import parse_qs

from fastapi import APIRouter, Query, Request, Response, status
from pydantic import EmailStr

from app.route_compat import resolve_service
from app.routes.dependencies import ACCOUNT_ADMIN_DEPENDENCIES
from app.schemas import (
    ContactDetailResponse,
    PublicSubscriptionAcceptedResponse,
    PublicSubscriptionRequest,
    SubscriptionConfirmationResponse,
    SubscriptionContactResponse,
    SubscriptionListCreateRequest,
    SubscriptionListResponse,
    SubscriptionListUpdateRequest,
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
    create_account_subscription_list as _create_account_subscription_list,
)
from app.subscriptions import (
    erase_account_contact as _erase_account_contact,
)
from app.subscriptions import (
    find_account_contacts_by_email as _find_account_contacts_by_email,
)
from app.subscriptions import (
    get_account_contact as _get_account_contact,
)
from app.subscriptions import (
    get_account_subscription_list as _get_account_subscription_list,
)
from app.subscriptions import (
    list_account_subscription_lists as _list_account_subscription_lists,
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
    update_account_subscription_list as _update_account_subscription_list,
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
list_account_subscription_lists = _proxy(
    "list_account_subscription_lists", _list_account_subscription_lists
)
get_account_subscription_list = _proxy(
    "get_account_subscription_list", _get_account_subscription_list
)
create_account_subscription_list = _proxy(
    "create_account_subscription_list", _create_account_subscription_list
)
update_account_subscription_list = _proxy(
    "update_account_subscription_list", _update_account_subscription_list
)
find_account_contacts_by_email = _proxy(
    "find_account_contacts_by_email", _find_account_contacts_by_email
)
get_account_contact = _proxy("get_account_contact", _get_account_contact)
erase_account_contact = _proxy("erase_account_contact", _erase_account_contact)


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


@router.get(
    "/accounts/{platform_account_id}/lists",
    response_model=list[SubscriptionListResponse],
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def account_subscription_lists(
    platform_account_id: str,
    http_request: Request,
) -> list[SubscriptionListResponse]:
    return list_account_subscription_lists(
        platform_account_id,
        account_context=http_request.state.account_context,
    )


@router.post(
    "/accounts/{platform_account_id}/lists",
    response_model=SubscriptionListResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def create_subscription_list(
    platform_account_id: str,
    payload: SubscriptionListCreateRequest,
    http_request: Request,
) -> SubscriptionListResponse:
    return create_account_subscription_list(
        platform_account_id,
        payload,
        account_context=http_request.state.account_context,
    )


@router.get(
    "/accounts/{platform_account_id}/lists/{list_id}",
    response_model=SubscriptionListResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def account_subscription_list(
    platform_account_id: str,
    list_id: str,
    http_request: Request,
) -> SubscriptionListResponse:
    return get_account_subscription_list(
        platform_account_id,
        list_id,
        account_context=http_request.state.account_context,
    )


@router.patch(
    "/accounts/{platform_account_id}/lists/{list_id}",
    response_model=SubscriptionListResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def update_subscription_list(
    platform_account_id: str,
    list_id: str,
    payload: SubscriptionListUpdateRequest,
    http_request: Request,
) -> SubscriptionListResponse:
    return update_account_subscription_list(
        platform_account_id,
        list_id,
        payload,
        account_context=http_request.state.account_context,
    )


@router.get(
    "/accounts/{platform_account_id}/contacts",
    response_model=list[SubscriptionContactResponse],
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def account_contacts(
    platform_account_id: str,
    http_request: Request,
    email: EmailStr,
) -> list[SubscriptionContactResponse]:
    return find_account_contacts_by_email(
        platform_account_id,
        str(email),
        account_context=http_request.state.account_context,
    )


@router.get(
    "/accounts/{platform_account_id}/contacts/{contact_id}",
    response_model=ContactDetailResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def account_contact(
    platform_account_id: str,
    contact_id: str,
    http_request: Request,
) -> ContactDetailResponse:
    return get_account_contact(
        platform_account_id,
        contact_id,
        account_context=http_request.state.account_context,
    )


@router.delete(
    "/accounts/{platform_account_id}/contacts/{contact_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def erase_contact(
    platform_account_id: str,
    contact_id: str,
    http_request: Request,
) -> Response:
    erase_account_contact(
        platform_account_id,
        contact_id,
        account_context=http_request.state.account_context,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _client_ip(request: Request) -> str | None:
    cloudflare_ip = request.headers.get("cf-connecting-ip")
    if cloudflare_ip:
        return cloudflare_ip
    return request.client.host if request.client is not None else None


def _is_one_click(body: str) -> bool:
    values = parse_qs(body, keep_blank_values=True)
    return values.get("List-Unsubscribe") == ["One-Click"]
