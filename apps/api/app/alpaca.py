import json
import math
import re
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlparse
from urllib.request import Request, urlopen

from fastapi import HTTPException
from stakes_runtime.config import (
    BrokerRuntimeSettings,
    EnvReader,
    read_broker_settings,
)

from app.demo import is_process_demo_mode_enabled
from app.provider_adapters import (
    ProviderRequestPolicy,
    ProviderTransport,
    ProviderTransportError,
    ProviderTransportResponse,
    decode_provider_json,
)
from app.schemas import (
    AlpacaRequestMetadataResponse,
    AssetValidationResponse,
    ProviderRequestMetadataResponse,
)

AlpacaMode = Literal["paper", "real"]

ALPACA_PAPER_API_URL_DEFAULT = "https://paper-api.alpaca.markets"
ALPACA_REAL_API_URL_DEFAULT = "https://api.alpaca.markets"
ALPACA_MARKET_DATA_API_URL_DEFAULT = "https://data.alpaca.markets"
ALPACA_ALLOWED_MARKET_DATA_HOSTS = frozenset({"data.alpaca.markets"})
SUPPORTED_US_SYMBOL_PATTERN = re.compile(r"^[A-Z]{1,5}$")

_alpaca_request_id_context: ContextVar[str | None] = ContextVar(
    "alpaca_request_id_context",
    default=None,
)
_alpaca_environment_context: ContextVar[Literal["paper", "live"] | None] = ContextVar(
    "alpaca_environment_context",
    default=None,
)


@dataclass(frozen=True)
class AlpacaCredentials:
    api_key: str
    api_secret: str
    api_url: str
    request_timeout_seconds: float = 10.0

    def is_configured(self) -> bool:
        return bool(self.api_key and self.api_secret)

    def auth_headers(self) -> dict[str, str]:
        return {
            "APCA-API-KEY-ID": self.api_key,
            "APCA-API-SECRET-KEY": self.api_secret,
        }


@dataclass(frozen=True)
class AlpacaSettings:
    paper: AlpacaCredentials
    real: AlpacaCredentials
    market_data: AlpacaCredentials

    @property
    def market_data_api_url(self) -> str:
        return self.market_data.api_url

    def credentials_for(self, mode: AlpacaMode) -> AlpacaCredentials:
        if mode == "paper":
            return self.paper
        return self.real


def load_alpaca_settings(
    broker_settings: BrokerRuntimeSettings | None = None,
) -> AlpacaSettings:
    broker = broker_settings or read_broker_settings(EnvReader())
    return AlpacaSettings(
        paper=AlpacaCredentials(
            api_key=broker.alpaca_paper_api_key,
            api_secret=broker.alpaca_paper_api_secret,
            api_url=broker.alpaca_paper_api_url,
            request_timeout_seconds=broker.alpaca_request_timeout_seconds,
        ),
        real=AlpacaCredentials(
            api_key=broker.alpaca_real_api_key,
            api_secret=broker.alpaca_real_api_secret,
            api_url=broker.alpaca_real_api_url,
            request_timeout_seconds=broker.alpaca_request_timeout_seconds,
        ),
        market_data=AlpacaCredentials(
            api_key=broker.alpaca_market_data_api_key,
            api_secret=broker.alpaca_market_data_api_secret,
            api_url=broker.alpaca_market_data_api_url,
            request_timeout_seconds=broker.alpaca_request_timeout_seconds,
        ),
    )


def alpaca_base_url(api_url: str) -> str:
    """Base URL without the ``/v2`` suffix Alpaca's dashboard shows.

    Request paths already start with ``/v2``; a configured
    ``https://paper-api.alpaca.markets/v2`` would otherwise produce ``/v2/v2``.
    """

    base_url = api_url.rstrip("/")
    return base_url.removesuffix("/v2")


def is_allowed_alpaca_market_data_url(api_url: str) -> bool:
    """Return whether a market-data URL is safe to use with trading credentials."""

    try:
        parsed = urlparse(api_url)
        return (
            parsed.scheme == "https"
            and parsed.hostname in ALPACA_ALLOWED_MARKET_DATA_HOSTS
            and parsed.port is None
            and parsed.username is None
            and parsed.password is None
            and parsed.path in {"", "/"}
            and not parsed.query
            and not parsed.fragment
        )
    except ValueError:
        return False


@dataclass(frozen=True)
class AlpacaAssetRecord:
    provider_asset_id: str
    symbol: str
    name: str
    asset_class: str
    exchange: str
    active: bool
    tradable: bool
    fractional_tradable: bool
    marginable: bool
    shortable: bool
    easy_to_borrow: bool


@dataclass(frozen=True)
class AlpacaAccountRecord:
    account_id: str
    currency: str
    equity: float
    cash: float
    buying_power: float
    status: str
    last_equity: float | None = None
    trading_blocked: bool = False
    transfers_blocked: bool = False
    account_blocked: bool = False


@dataclass(frozen=True)
class AlpacaPositionRecord:
    symbol: str
    quantity: float
    market_value: float
    average_entry_price: float | None = None
    data_status: str = "fresh"


@dataclass(frozen=True)
class AlpacaBarRecord:
    symbol: str
    timestamp: str
    close: float
    open: float | None = None
    high: float | None = None
    low: float | None = None
    volume: int = 0


@dataclass(frozen=True)
class AlpacaQuoteRecord:
    symbol: str
    bid_price: float
    ask_price: float
    timestamp: str


@dataclass(frozen=True)
class AlpacaOrderRecord:
    provider_order_id: str
    client_order_id: str
    symbol: str
    side: Literal["buy", "sell"]
    notional: float
    quantity: float | None
    filled_quantity: float
    filled_average_price: float | None
    status: Literal[
        "accepted",
        "filled",
        "partially_filled",
        "rejected",
        "cancelled",
    ]
    submitted_at: str
    filled_at: str | None
    provider_status: str | None = None


@dataclass(frozen=True)
class AlpacaAccountActivityRecord:
    source_id: str
    evidence_type: Literal["fill", "fee", "cash_flow", "other_adjustment"]
    provider_activity_type: str
    source_timestamp: str
    provider_created_at: str | None = None
    symbol: str | None = None
    side: Literal["buy", "sell"] | None = None
    quantity: float | None = None
    unit_price: float | None = None
    amount: float | None = None
    order_id: str | None = None
    data_status: Literal["fresh", "stale", "incomplete", "missing"] = "fresh"
    limitations: tuple[str, ...] = ()


class AlpacaRequestError(Exception):
    def __init__(
        self,
        *,
        status_code: int,
        detail: str,
        provider_status_code: int | None = None,
        request_id: str | None = None,
        request_metadata: ProviderRequestMetadataResponse | None = None,
    ) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.provider_status_code = provider_status_code
        self.request_id = request_id
        self.request_metadata = request_metadata


def _to_float(value: Any, fallback: float = 0) -> float:
    if value is None or value == "":
        return fallback
    return float(value)


def _to_optional_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    return float(value)


def _now_timestamp() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _configured_paper_credentials() -> AlpacaCredentials | None:
    credentials = load_alpaca_settings().credentials_for("paper")
    if not credentials.is_configured():
        return None
    return credentials


def _configured_market_data_credentials() -> AlpacaCredentials | None:
    credentials = load_alpaca_settings().market_data
    if not credentials.is_configured():
        return None
    return credentials


def validate_alpaca_account_credentials(
    *,
    api_key: str,
    api_secret: str,
    environment: Literal["paper", "live"],
) -> tuple[AlpacaAccountRecord, AlpacaRequestMetadataResponse]:
    mode: AlpacaMode = "paper" if environment == "paper" else "real"
    api_url = (
        ALPACA_PAPER_API_URL_DEFAULT
        if environment == "paper"
        else ALPACA_REAL_API_URL_DEFAULT
    )
    credentials = AlpacaCredentials(
        api_key=api_key,
        api_secret=api_secret,
        api_url=api_url,
    )
    requested_at = _now_timestamp()
    metadata = _account_request_metadata(
        "credential-validation",
        mode,
        requested_at=requested_at,
    )
    payload = _alpaca_http_json_with_context(
        credentials,
        method="GET",
        path="/v2/account",
        environment=environment,
        request_id=metadata.request_id,
    )
    if not isinstance(payload, dict):
        raise AlpacaRequestError(
            status_code=502,
            detail="ALPACA_RESPONSE_INVALID",
            request_id=metadata.request_id,
            request_metadata=metadata,
        )
    account = _account_from_payload(
        payload,
        request_id=metadata.request_id,
        request_metadata=metadata,
    )
    if not account.account_id:
        raise AlpacaRequestError(
            status_code=502,
            detail="ALPACA_ACCOUNT_ID_MISSING",
            request_id=metadata.request_id,
            request_metadata=metadata,
        )
    return (
        account,
        metadata,
    )


def _alpaca_http_json(
    credentials: AlpacaCredentials,
    *,
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    query: dict[str, str] | None = None,
    environment: Literal["paper", "live"] | None = None,
) -> Any:
    url = f"{alpaca_base_url(credentials.api_url)}{path}"
    if query:
        url = f"{url}?{urlencode(query)}"

    payload = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {
        **credentials.auth_headers(),
        "Accept": "application/json",
    }
    if payload is not None:
        headers["Content-Type"] = "application/json"

    request_environment = environment or _alpaca_environment_context.get() or "paper"

    def send(request_context) -> ProviderTransportResponse:
        request = Request(
            url,
            data=payload,
            headers={**headers, **request_context.headers},
            method=request_context.method,
        )
        try:
            with urlopen(request, timeout=request_context.timeout_seconds) as response:
                return ProviderTransportResponse(
                    status_code=getattr(response, "status", 200),
                    body=response.read(),
                    headers=dict(getattr(response, "headers", {}) or {}),
                )
        except HTTPError as error:
            return ProviderTransportResponse(
                status_code=error.code,
                headers=dict(error.headers or {}),
            )

    try:
        result = ProviderTransport(
            ProviderRequestPolicy(
                timeout_seconds=credentials.request_timeout_seconds,
            )
        ).execute(
            provider="alpaca",
            environment=request_environment,
            method=method,
            endpoint=path,
            send=send,
            request_id=_alpaca_request_id_context.get(),
            metadata_environment=(
                "real" if request_environment == "live" else "paper"
            ),
            failed_code="ALPACA_REQUEST_FAILED",
            unavailable_code="ALPACA_REQUEST_UNAVAILABLE",
        )
        return decode_provider_json(
            result.response,
            invalid_response_code="ALPACA_RESPONSE_INVALID",
            request_id=result.request_metadata.request_id,
        )
    except ProviderTransportError as error:
        raise AlpacaRequestError(
            status_code=error.http_status,
            detail=error.code,
            provider_status_code=error.provider_status_code,
            request_id=error.request_id,
            request_metadata=error.request_metadata,
        ) from error


def _alpaca_http_json_with_context(
    credentials: AlpacaCredentials,
    *,
    method: str,
    path: str,
    request_id: str,
    environment: Literal["paper", "live"],
    body: dict[str, Any] | None = None,
    query: dict[str, str] | None = None,
) -> Any:
    request_id_token = _alpaca_request_id_context.set(request_id)
    environment_token = _alpaca_environment_context.set(environment)
    try:
        return _alpaca_http_json(
            credentials,
            method=method,
            path=path,
            body=body,
            query=query,
        )
    finally:
        _alpaca_request_id_context.reset(request_id_token)
        _alpaca_environment_context.reset(environment_token)


def _provider_error(error: AlpacaRequestError) -> HTTPException:
    detail: dict[str, str | int] = {"code": error.detail}
    if error.provider_status_code is not None:
        detail["provider_status_code"] = error.provider_status_code
    if error.request_id is not None:
        detail["request_id"] = error.request_id
    return HTTPException(status_code=error.status_code, detail=detail)


def _response_error(
    code: str,
    request_id: str | None,
    *,
    status_code: int = 502,
    **fields: str | int,
) -> HTTPException:
    detail: dict[str, str | int] = {"code": code, **fields}
    if request_id is not None:
        detail["request_id"] = request_id
    return HTTPException(status_code=status_code, detail=detail)


def _with_request_id(error: HTTPException, request_id: str) -> HTTPException:
    if isinstance(error.detail, dict):
        detail: dict[str, Any] = {**error.detail, "request_id": request_id}
    else:
        detail = {"code": str(error.detail), "request_id": request_id}
    return HTTPException(status_code=error.status_code, detail=detail)


def _map_order_status(
    status: str,
) -> Literal["accepted", "filled", "partially_filled", "rejected", "cancelled"]:
    normalized = status.lower()
    if normalized == "filled":
        return "filled"
    if normalized == "partially_filled":
        return "partially_filled"
    if normalized == "rejected":
        return "rejected"
    if normalized in {"canceled", "cancelled", "expired"}:
        return "cancelled"
    return "accepted"


def _asset_from_payload(payload: dict[str, Any], symbol: str) -> AlpacaAssetRecord:
    return AlpacaAssetRecord(
        provider_asset_id=str(payload.get("id") or f"alpaca-{symbol.lower()}"),
        symbol=str(payload.get("symbol") or symbol),
        name=str(payload.get("name") or symbol),
        asset_class=str(payload.get("class") or payload.get("asset_class") or ""),
        exchange=str(payload.get("exchange") or ""),
        active=bool(payload.get("status") == "active" or payload.get("active")),
        tradable=bool(payload.get("tradable")),
        fractional_tradable=bool(
            payload.get("fractionable") or payload.get("fractional_tradable")
        ),
        marginable=bool(payload.get("marginable")),
        shortable=bool(payload.get("shortable")),
        easy_to_borrow=bool(payload.get("easy_to_borrow")),
    )


def _account_from_payload(
    payload: dict[str, Any],
    *,
    request_id: str | None = None,
    request_metadata: ProviderRequestMetadataResponse | None = None,
) -> AlpacaAccountRecord:
    try:
        return AlpacaAccountRecord(
            account_id=str(payload.get("id") or payload.get("account_number") or ""),
            currency=str(payload.get("currency") or "USD"),
            equity=_to_float(payload.get("equity") or payload.get("portfolio_value")),
            cash=_to_float(payload.get("cash")),
            buying_power=_to_float(payload.get("buying_power")),
            status=str(payload.get("status") or "UNKNOWN"),
            last_equity=_to_optional_float(payload.get("last_equity")),
            trading_blocked=bool(payload.get("trading_blocked")),
            transfers_blocked=bool(payload.get("transfers_blocked")),
            account_blocked=bool(payload.get("account_blocked")),
        )
    except (TypeError, ValueError) as error:
        raise AlpacaRequestError(
            status_code=502,
            detail="ALPACA_ACCOUNT_RESPONSE_INVALID",
            request_id=request_id or (
                request_metadata.request_id if request_metadata else None
            ),
            request_metadata=request_metadata,
        ) from error


def _position_from_payload(
    payload: dict[str, Any], *, request_id: str | None = None
) -> AlpacaPositionRecord:
    try:
        return AlpacaPositionRecord(
            symbol=str(payload.get("symbol") or ""),
            quantity=_to_float(payload.get("qty")),
            market_value=_to_float(payload.get("market_value")),
            average_entry_price=_to_optional_float(payload.get("avg_entry_price")),
            data_status="fresh",
        )
    except (TypeError, ValueError) as error:
        raise _response_error(
            "ALPACA_POSITION_RECORD_INVALID",
            request_id,
        ) from error


def _required_order_string(
    payload: dict[str, Any],
    key: str,
    *,
    request_id: str | None = None,
) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise _response_error(
            "ALPACA_ORDER_RECORD_INVALID",
            request_id,
            field=key,
        )
    return value


def _required_order_timestamp(
    payload: dict[str, Any],
    key: str,
    *,
    request_id: str | None = None,
) -> str:
    value = _required_order_string(payload, key, request_id=request_id)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise _response_error(
            "ALPACA_ORDER_RECORD_INVALID",
            request_id,
            field=key,
        ) from error
    if parsed.tzinfo is None or "T" not in value:
        raise _response_error(
            "ALPACA_ORDER_RECORD_INVALID",
            request_id,
            field=key,
        )
    return value


def _activity_timestamp(
    payload: dict[str, Any], *, request_id: str | None = None
) -> str:
    value = payload.get("transaction_time") or payload.get("date")
    if not isinstance(value, str) or not value.strip():
        raise _response_error(
            "ALPACA_ACTIVITY_TIMESTAMP_MISSING",
            request_id,
        )
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise _response_error(
            "ALPACA_ACTIVITY_TIMESTAMP_INVALID",
            request_id,
        ) from error
    if parsed.tzinfo is None:
        if "T" in value:
            raise _response_error(
                "ALPACA_ACTIVITY_TIMESTAMP_INVALID",
                request_id,
            )
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _activity_created_at(source_id: str, payload: dict[str, Any]) -> str | None:
    value = payload.get("created_at") or payload.get("created_at_timestamp")
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            parsed = None
        if parsed is not None:
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")

    timestamp_prefix = source_id.split("::", 1)[0]
    if len(timestamp_prefix) != 17 or not timestamp_prefix.isdigit():
        return None
    try:
        parsed = datetime.strptime(timestamp_prefix, "%Y%m%d%H%M%S%f")
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC).isoformat().replace("+00:00", "Z")


def _activity_from_payload(
    payload: dict[str, Any], *, request_id: str | None = None
) -> AlpacaAccountActivityRecord:
    activity_type = payload.get("activity_type")
    source_id = payload.get("id")
    if (
        not isinstance(activity_type, str)
        or not activity_type.strip()
        or not isinstance(source_id, str)
        or not source_id.strip()
    ):
        raise _response_error(
            "ALPACA_ACTIVITY_RECORD_INVALID",
            request_id,
        )

    normalized_type = activity_type.upper()
    if normalized_type == "FILL":
        evidence_type: Literal[
            "fill", "fee", "cash_flow", "other_adjustment"
        ] = "fill"
    elif normalized_type in {"FEE", "CFEE", "DIVFEE", "PTC"}:
        evidence_type = "fee"
    elif normalized_type in {
        "TRANS",
        "ACATC",
        "ACATS",
        "CSD",
        "CSW",
        "JNLC",
        "MEM",
    }:
        evidence_type = "cash_flow"
    else:
        evidence_type = "other_adjustment"

    source_timestamp = _activity_timestamp(payload, request_id=request_id)
    provider_created_at = _activity_created_at(source_id, payload)
    if evidence_type == "fill":
        side = payload.get("side")
        symbol = payload.get("symbol")
        quantity = _to_optional_float(payload.get("qty"))
        unit_price = _to_optional_float(payload.get("price"))
        order_id = payload.get("order_id")
        if (
            side not in {"buy", "sell"}
            or not isinstance(symbol, str)
            or not symbol.strip()
            or quantity is None
            or quantity <= 0
        ):
            raise _response_error(
                "ALPACA_ACTIVITY_RECORD_INVALID",
                request_id,
            )
        if unit_price is None or unit_price <= 0:
            raise _response_error(
                "ALPACA_ACTIVITY_RECORD_INVALID",
                request_id,
            )
        if not isinstance(order_id, str) or not order_id.strip():
            raise _response_error(
                "ALPACA_ACTIVITY_RECORD_INVALID",
                request_id,
            )
        return AlpacaAccountActivityRecord(
            source_id=source_id,
            evidence_type=evidence_type,
            provider_activity_type=normalized_type,
            source_timestamp=source_timestamp,
            provider_created_at=provider_created_at,
            symbol=symbol.upper(),
            side=side,
            quantity=quantity,
            unit_price=unit_price,
            amount=round(
                quantity * unit_price * (1 if side == "sell" else -1),
                2,
            ),
            order_id=order_id,
        )

    raw_amount = payload.get("net_amount")
    amount = _to_optional_float(raw_amount)
    limitations: tuple[str, ...] = ()
    data_status: Literal["fresh", "stale", "incomplete", "missing"] = "fresh"
    if amount is None:
        data_status = "incomplete"
        limitations = ("ALPACA_ACTIVITY_AMOUNT_MISSING",)
    elif evidence_type == "fee":
        amount = abs(amount)
    return AlpacaAccountActivityRecord(
        source_id=source_id,
        evidence_type=evidence_type,
        provider_activity_type=normalized_type,
        source_timestamp=source_timestamp,
        provider_created_at=provider_created_at,
        symbol=str(payload.get("symbol") or "").upper() or None,
        quantity=_to_optional_float(payload.get("qty")),
        amount=amount,
        data_status=data_status,
        limitations=limitations,
    )


def _bar_from_payload(
    payload: dict[str, Any],
    symbol: str,
    *,
    request_id: str | None = None,
) -> AlpacaBarRecord:
    timestamp = payload.get("t")
    if not isinstance(timestamp, str) or not timestamp.strip():
        raise _response_error(
            "ALPACA_BAR_TIMESTAMP_MISSING",
            request_id,
            symbol=symbol,
        )
    try:
        parsed_timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError as error:
        raise _response_error(
            "ALPACA_BAR_TIMESTAMP_INVALID",
            request_id,
            symbol=symbol,
        ) from error
    if parsed_timestamp.tzinfo is None:
        raise _response_error(
            "ALPACA_BAR_TIMESTAMP_INVALID",
            request_id,
            symbol=symbol,
        )

    try:
        numeric_fields = {
            "open": _to_optional_float(payload.get("o")),
            "high": _to_optional_float(payload.get("h")),
            "low": _to_optional_float(payload.get("l")),
            "close": _to_optional_float(payload.get("c")),
        }
    except (TypeError, ValueError) as error:
        raise _response_error(
            "ALPACA_BAR_OHLC_INVALID",
            request_id,
            symbol=symbol,
        ) from error
    if any(
        value is None or not math.isfinite(value) or value <= 0
        for value in numeric_fields.values()
    ):
        raise _response_error(
            "ALPACA_BAR_OHLC_INVALID",
            request_id,
            symbol=symbol,
        )

    raw_volume = payload.get("v")
    try:
        volume_value = float(raw_volume)
    except (TypeError, ValueError) as error:
        raise _response_error(
            "ALPACA_BAR_VOLUME_INVALID",
            request_id,
            symbol=symbol,
        ) from error
    if (
        not math.isfinite(volume_value)
        or volume_value < 0
        or not volume_value.is_integer()
    ):
        raise _response_error(
            "ALPACA_BAR_VOLUME_INVALID",
            request_id,
            symbol=symbol,
        )

    open_price = numeric_fields["open"]
    high_price = numeric_fields["high"]
    low_price = numeric_fields["low"]
    close = numeric_fields["close"]
    assert open_price is not None
    assert high_price is not None
    assert low_price is not None
    assert close is not None
    if high_price < max(open_price, close) or low_price > min(open_price, close):
        raise _response_error(
            "ALPACA_BAR_OHLC_INVALID",
            request_id,
            symbol=symbol,
        )

    return AlpacaBarRecord(
        symbol=symbol,
        timestamp=parsed_timestamp.astimezone(UTC).isoformat().replace(
            "+00:00", "Z"
        ),
        close=close,
        open=open_price,
        high=high_price,
        low=low_price,
        volume=int(volume_value),
    )


def _us_equity_trading_dates(start: date, end: date) -> set[date]:
    holidays: set[date] = set()
    for year in range(start.year - 1, end.year + 2):
        for month, day in ((1, 1), (7, 4), (12, 25)):
            observed = date(year, month, day)
            if observed.weekday() == 5:
                observed -= timedelta(days=1)
            elif observed.weekday() == 6:
                observed += timedelta(days=1)
            holidays.add(observed)
        if year >= 2022:
            observed = date(year, 6, 19)
            if observed.weekday() == 5:
                observed -= timedelta(days=1)
            elif observed.weekday() == 6:
                observed += timedelta(days=1)
            holidays.add(observed)
        holidays.update(
            {
                _nth_weekday(year, 1, 0, 3),
                _nth_weekday(year, 2, 0, 3),
                _last_weekday(year, 5, 0),
                _nth_weekday(year, 9, 0, 1),
                _nth_weekday(year, 11, 3, 4),
                _easter_sunday(year) - timedelta(days=2),
            }
        )
    return {
        start + timedelta(days=offset)
        for offset in range((end - start).days + 1)
        if (start + timedelta(days=offset)).weekday() < 5
        and (start + timedelta(days=offset)) not in holidays
    }


def _nth_weekday(year: int, month: int, weekday: int, ordinal: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (ordinal - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    first_of_next_month = date(year + (month == 12), month % 12 + 1, 1)
    last = first_of_next_month - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _easter_sunday(year: int) -> date:
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    easter_weekday_offset = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * easter_weekday_offset) // 451
    month = (h + easter_weekday_offset - 7 * m + 114) // 31
    day = (h + easter_weekday_offset - 7 * m + 114) % 31 + 1
    return date(year, month, day)


def _validate_historical_bar_coverage(
    bars: list[AlpacaBarRecord],
    *,
    symbol: str,
    timeframe: str,
    start: date,
    end: date,
    request_id: str | None = None,
) -> None:
    if len(bars) < 2:
        raise _response_error(
            "ALPACA_MARKET_DATA_COVERAGE_INCOMPLETE",
            request_id,
            symbol=symbol,
            timeframe=timeframe,
        )

    timestamps = [
        datetime.fromisoformat(bar.timestamp.replace("Z", "+00:00"))
        for bar in bars
    ]
    if timeframe == "1Day":
        bar_dates = [timestamp.date() for timestamp in timestamps]
        expected_business_dates = _us_equity_trading_dates(start, end)
        if set(bar_dates) != expected_business_dates:
            raise _response_error(
                "ALPACA_MARKET_DATA_COVERAGE_INCOMPLETE",
                request_id,
                symbol=symbol,
                timeframe=timeframe,
            )
        if len(bar_dates) != len(set(bar_dates)) or any(
            current - previous < timedelta(hours=20)
            for previous, current in zip(timestamps, timestamps[1:], strict=False)
        ):
            raise _response_error(
                "ALPACA_MARKET_DATA_TIMEFRAME_MISMATCH",
                request_id,
                symbol=symbol,
                timeframe=timeframe,
            )
        if any(
            current - previous > timedelta(days=5)
            for previous, current in zip(bar_dates, bar_dates[1:], strict=False)
        ):
            raise _response_error(
                "ALPACA_MARKET_DATA_COVERAGE_INCOMPLETE",
                request_id,
                symbol=symbol,
                timeframe=timeframe,
            )
        return

    if timeframe != "1Hour":
        raise HTTPException(
            status_code=422,
            detail={"code": "ALPACA_MARKET_DATA_TIMEFRAME_INVALID"},
        )

    bars_by_date: dict[date, list[datetime]] = {}
    for timestamp in timestamps:
        bars_by_date.setdefault(timestamp.date(), []).append(timestamp)
    expected_business_dates = _us_equity_trading_dates(start, end)
    if set(bars_by_date) != expected_business_dates or any(
        len(day_bars) < 6 for day_bars in bars_by_date.values()
    ) or any(
        day_bars[-1] - day_bars[0] < timedelta(hours=5)
        for day_bars in bars_by_date.values()
    ):
        raise _response_error(
            "ALPACA_MARKET_DATA_COVERAGE_INCOMPLETE",
            request_id,
            symbol=symbol,
            timeframe=timeframe,
        )
    if any(
        current - previous < timedelta(minutes=45)
        or current - previous > timedelta(hours=2)
        for day_bars in bars_by_date.values()
        for previous, current in zip(day_bars, day_bars[1:], strict=False)
    ):
        raise _response_error(
            "ALPACA_MARKET_DATA_TIMEFRAME_MISMATCH",
            request_id,
            symbol=symbol,
            timeframe=timeframe,
        )


def _quote_from_payload(
    payload: dict[str, Any],
    symbol: str,
    *,
    request_id: str | None = None,
) -> AlpacaQuoteRecord:
    try:
        bid_price = _to_optional_float(payload.get("bp"))
        ask_price = _to_optional_float(payload.get("ap"))
    except (TypeError, ValueError) as error:
        raise _response_error(
            "ALPACA_QUOTE_RESPONSE_INVALID",
            request_id,
            symbol=symbol,
        ) from error
    if bid_price is None or ask_price is None:
        raise _response_error(
            "ALPACA_QUOTE_BID_ASK_MISSING",
            request_id,
            symbol=symbol,
        )
    return AlpacaQuoteRecord(
        symbol=symbol,
        bid_price=bid_price,
        ask_price=ask_price,
        timestamp=str(payload.get("t") or _now_timestamp()),
    )


def _order_from_payload(
    payload: dict[str, Any], *, request_id: str | None = None
) -> AlpacaOrderRecord:
    try:
        side = payload.get("side")
        if side not in {"buy", "sell"}:
            raise _response_error(
                "ALPACA_ORDER_RECORD_INVALID",
                request_id,
                field="side",
            )
        filled_at = payload.get("filled_at")
        if filled_at is not None:
            if not isinstance(filled_at, str):
                raise _response_error(
                    "ALPACA_ORDER_RECORD_INVALID",
                    request_id,
                    field="filled_at",
                )
            filled_at = _required_order_timestamp(
                payload,
                "filled_at",
                request_id=request_id,
            )
        return AlpacaOrderRecord(
            provider_order_id=_required_order_string(
                payload,
                "id",
                request_id=request_id,
            ),
            client_order_id=str(payload.get("client_order_id") or ""),
            symbol=_required_order_string(
                payload,
                "symbol",
                request_id=request_id,
            ),
            side=side,
            notional=_to_float(payload.get("notional")),
            quantity=_to_optional_float(payload.get("qty")),
            filled_quantity=_to_float(payload.get("filled_qty")),
            filled_average_price=_to_optional_float(
                payload.get("filled_avg_price")
            ),
            status=_map_order_status(
                _required_order_string(
                    payload,
                    "status",
                    request_id=request_id,
                )
            ),
            provider_status=_required_order_string(
                payload,
                "status",
                request_id=request_id,
            ),
            submitted_at=_required_order_timestamp(
                payload,
                "submitted_at",
                request_id=request_id,
            ),
            filled_at=filled_at,
        )
    except HTTPException:
        raise
    except (TypeError, ValueError) as error:
        raise _response_error(
            "ALPACA_ORDER_RECORD_INVALID",
            request_id,
        ) from error


class AlpacaPaperTradingGateway:
    """Authenticated Alpaca paper trading adapter."""

    def __init__(self, credentials: AlpacaCredentials | None = None) -> None:
        self.credentials = credentials

    def _credentials(self) -> AlpacaCredentials:
        credentials = self.credentials or _configured_paper_credentials()
        if credentials is None:
            raise HTTPException(
                status_code=503,
                detail={"code": "ALPACA_PAPER_CREDENTIALS_REQUIRED"},
            )
        return credentials

    def _market_data_credentials(self) -> AlpacaCredentials:
        if self.credentials is not None:
            return self.credentials
        credentials = _configured_market_data_credentials()
        if credentials is None:
            raise HTTPException(
                status_code=503,
                detail={"code": "ALPACA_MARKET_DATA_CREDENTIALS_REQUIRED"},
            )
        return credentials

    def validate_symbol(
        self,
        symbol: str,
        mode: AlpacaMode = "paper",
    ) -> AssetValidationResponse:
        if mode != "paper":
            raise HTTPException(status_code=422, detail="ALPACA_PAPER_REQUIRED")

        normalized_symbol = normalize_alpaca_symbol(symbol)
        requested_at = _now_timestamp()
        request_metadata = _request_metadata(
            normalized_symbol,
            mode,
            requested_at=requested_at,
        )
        try:
            payload = _alpaca_http_json_with_context(
                self._credentials(),
                method="GET",
                path=f"/v2/assets/{quote(normalized_symbol)}",
                environment="paper",
                request_id=request_metadata.request_id,
            )
        except AlpacaRequestError as error:
            if error.provider_status_code == 404:
                return AssetValidationResponse(
                    provider="ALPACA",
                    provider_asset_id=None,
                    symbol=normalized_symbol,
                    name=None,
                    asset_class="us_equity",
                    exchange=None,
                    status="unsupported",
                    active=False,
                    tradable=False,
                    fractional_tradable=False,
                    marginable=False,
                    shortable=False,
                    easy_to_borrow=False,
                    validated_at=requested_at,
                    request_metadata=request_metadata,
                    warnings=["ALPACA_ASSET_NOT_FOUND"],
                )
            raise _provider_error(error) from error

        if not isinstance(payload, dict):
            raise _response_error(
                "ALPACA_RESPONSE_INVALID",
                request_metadata.request_id,
            )

        record = _asset_from_payload(payload, normalized_symbol)
        warnings = _asset_warnings(record)
        return AssetValidationResponse(
            provider="ALPACA",
            provider_asset_id=record.provider_asset_id,
            symbol=record.symbol,
            name=record.name,
            asset_class="us_equity",
            exchange=record.exchange,
            status="validated" if not warnings else "unsupported",
            active=record.active,
            tradable=record.tradable,
            fractional_tradable=record.fractional_tradable,
            marginable=record.marginable,
            shortable=record.shortable,
            easy_to_borrow=record.easy_to_borrow,
            validated_at=requested_at,
            request_metadata=request_metadata,
            warnings=warnings,
        )

    def fetch_account(
        self,
        connected_financial_account_id: str,
        mode: AlpacaMode = "paper",
    ) -> tuple[AlpacaAccountRecord, AlpacaRequestMetadataResponse]:
        if mode != "paper":
            raise HTTPException(status_code=422, detail="ALPACA_PAPER_REQUIRED")

        requested_at = _now_timestamp()
        request_metadata = _account_request_metadata(
            connected_financial_account_id,
            mode,
            requested_at=requested_at,
        )
        try:
            payload = _alpaca_http_json_with_context(
                self._credentials(),
                method="GET",
                path="/v2/account",
                environment="paper",
                request_id=request_metadata.request_id,
            )
        except AlpacaRequestError as error:
            raise _provider_error(error) from error
        if not isinstance(payload, dict):
            raise _response_error(
                "ALPACA_RESPONSE_INVALID",
                request_metadata.request_id,
            )
        try:
            account = _account_from_payload(
                payload,
                request_id=request_metadata.request_id,
                request_metadata=request_metadata,
            )
        except AlpacaRequestError as error:
            raise _provider_error(error) from error
        return account, request_metadata

    def fetch_positions(
        self,
        connected_financial_account_id: str,
        mode: AlpacaMode = "paper",
    ) -> tuple[list[AlpacaPositionRecord], AlpacaRequestMetadataResponse]:
        if mode != "paper":
            raise HTTPException(status_code=422, detail="ALPACA_PAPER_REQUIRED")

        requested_at = _now_timestamp()
        request_metadata = _positions_request_metadata(
            connected_financial_account_id,
            mode,
            requested_at=requested_at,
        )
        try:
            payload = _alpaca_http_json_with_context(
                self._credentials(),
                method="GET",
                path="/v2/positions",
                environment="paper",
                request_id=request_metadata.request_id,
            )
        except AlpacaRequestError as error:
            raise _provider_error(error) from error
        if not isinstance(payload, list):
            raise _response_error(
                "ALPACA_RESPONSE_INVALID",
                request_metadata.request_id,
            )
        if not all(isinstance(position, dict) for position in payload):
            raise _response_error(
                "ALPACA_POSITION_RECORD_INVALID",
                request_metadata.request_id,
            )
        return (
            [
                _position_from_payload(
                    position,
                    request_id=request_metadata.request_id,
                )
                for position in payload
            ],
            request_metadata,
        )

    def fetch_orders(
        self,
        connected_financial_account_id: str,
        mode: AlpacaMode = "paper",
    ) -> tuple[list[AlpacaOrderRecord], AlpacaRequestMetadataResponse]:
        if mode != "paper":
            raise HTTPException(status_code=422, detail="ALPACA_PAPER_REQUIRED")

        requested_at = _now_timestamp()
        request_metadata = _orders_list_request_metadata(
            connected_financial_account_id,
            mode,
            requested_at=requested_at,
        )
        credentials = self._credentials()
        before_order_id: str | None = None
        orders: list[AlpacaOrderRecord] = []
        seen_cursors: set[str] = set()
        for _ in range(10):
            query = {
                "status": "all",
                "limit": "500",
                "direction": "desc",
            }
            if before_order_id:
                query["before_order_id"] = before_order_id
            try:
                payload = _alpaca_http_json_with_context(
                    credentials,
                    method="GET",
                    path="/v2/orders",
                    query=query,
                    environment="paper",
                    request_id=request_metadata.request_id,
                )
            except AlpacaRequestError as error:
                raise _provider_error(error) from error

            if not isinstance(payload, list):
                raise _response_error(
                    "ALPACA_RESPONSE_INVALID",
                    request_metadata.request_id,
                )
            page_orders = payload
            if not all(isinstance(order, dict) for order in page_orders):
                raise _response_error(
                    "ALPACA_ORDER_RECORD_INVALID",
                    request_metadata.request_id,
                )
            page_records = [
                _order_from_payload(order, request_id=request_metadata.request_id)
                for order in page_orders
            ]
            orders.extend(page_records)
            if len(page_records) < 500:
                break
            next_cursor = page_records[-1].provider_order_id
            if next_cursor in seen_cursors:
                raise _response_error(
                    "ALPACA_ORDER_PAGINATION_CURSOR_INVALID",
                    request_metadata.request_id,
                )
            seen_cursors.add(next_cursor)
            before_order_id = next_cursor
        else:
            raise _response_error(
                "ALPACA_ORDER_PAGINATION_LIMIT",
                request_metadata.request_id,
            )
        return (
            orders,
            request_metadata,
        )

    def fetch_activities(
        self,
        connected_financial_account_id: str,
        *,
        after: str | None = None,
        until: str | None = None,
        mode: AlpacaMode = "paper",
    ) -> tuple[list[AlpacaAccountActivityRecord], AlpacaRequestMetadataResponse]:
        if mode != "paper":
            raise HTTPException(status_code=422, detail="ALPACA_PAPER_REQUIRED")

        requested_at = _now_timestamp()
        request_metadata = _activities_request_metadata(
            connected_financial_account_id,
            mode,
            requested_at=requested_at,
        )
        credentials = self._credentials()
        page_token: str | None = None
        seen_page_tokens: set[str] = set()
        activities: list[AlpacaAccountActivityRecord] = []
        for _ in range(100):
            query = {
                "direction": "asc",
                "page_size": "100",
            }
            if after is not None:
                query["after"] = after
            if until is not None:
                query["until"] = until
            if page_token is not None:
                query["page_token"] = page_token
            try:
                payload = _alpaca_http_json_with_context(
                    credentials,
                    method="GET",
                    path="/v2/account/activities",
                    query=query,
                    environment="paper",
                    request_id=request_metadata.request_id,
                )
            except AlpacaRequestError as error:
                raise _provider_error(error) from error
            if not isinstance(payload, list) or not all(
                isinstance(activity, dict) for activity in payload
            ):
                raise _response_error(
                    "ALPACA_ACTIVITY_RESPONSE_INVALID",
                    request_metadata.request_id,
                )
            page_records = [
                _activity_from_payload(
                    activity,
                    request_id=request_metadata.request_id,
                )
                for activity in payload
            ]
            activities.extend(page_records)
            if len(page_records) < 100:
                break
            next_page_token = page_records[-1].source_id
            if next_page_token in seen_page_tokens:
                raise _response_error(
                    "ALPACA_ACTIVITY_PAGINATION_INVALID",
                    request_metadata.request_id,
                )
            seen_page_tokens.add(next_page_token)
            page_token = next_page_token
        else:
            raise _response_error(
                "ALPACA_ACTIVITY_PAGINATION_LIMIT",
                request_metadata.request_id,
            )

        if len({activity.source_id for activity in activities}) != len(activities):
            raise _response_error(
                "ALPACA_ACTIVITY_DUPLICATE",
                request_metadata.request_id,
            )
        return (
            activities,
            request_metadata,
        )

    def fetch_bars(
        self,
        *,
        symbol: str,
        start_date: str,
        end_date: str,
        timeframe: str = "1Day",
        adjustment: str = "all",
        mode: AlpacaMode = "paper",
    ) -> tuple[list[AlpacaBarRecord], AlpacaRequestMetadataResponse]:
        if mode != "paper":
            raise HTTPException(status_code=422, detail="ALPACA_PAPER_REQUIRED")

        normalized_symbol = normalize_alpaca_symbol(symbol)
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
        if end < start:
            raise HTTPException(
                status_code=422,
                detail="MARKET_DATA_DATE_RANGE_INVALID",
            )

        requested_at = _now_timestamp()
        request_metadata = _historical_bars_request_metadata(
            normalized_symbol,
            start_date,
            end_date,
            timeframe,
            adjustment,
            mode,
            requested_at=requested_at,
        )
        market_data_api_url = alpaca_base_url(
            load_alpaca_settings().market_data_api_url
        )
        if not is_allowed_alpaca_market_data_url(market_data_api_url):
            raise HTTPException(
                status_code=503,
                detail={"code": "ALPACA_MARKET_DATA_ENDPOINT_INVALID"},
            )
        # Paper or trading keys also authenticate against the data API, but the
        # request must go to the market-data host, not the credentials' host.
        market_data_credentials = replace(
            self._market_data_credentials(),
            api_url=market_data_api_url,
        )
        bars: list[AlpacaBarRecord] = []
        page_token: str | None = None
        seen_page_tokens: set[str] = set()
        for _ in range(100):
            query = {
                "symbols": normalized_symbol,
                "start": f"{start_date}T00:00:00Z",
                "end": f"{end_date}T23:59:59Z",
                "timeframe": timeframe,
                "adjustment": adjustment,
                "feed": "iex",
                "limit": "1000",
                "sort": "asc",
            }
            if page_token is not None:
                query["page_token"] = page_token
            try:
                payload = _alpaca_http_json_with_context(
                    market_data_credentials,
                    method="GET",
                    path="/v2/stocks/bars",
                    query=query,
                    environment="paper",
                    request_id=request_metadata.request_id,
                )
            except AlpacaRequestError as error:
                raise _provider_error(error) from error

            if not isinstance(payload, dict) or not isinstance(
                payload.get("bars"), dict
            ):
                raise _response_error(
                    "ALPACA_RESPONSE_INVALID",
                    request_metadata.request_id,
                )

            raw_bars = payload["bars"].get(normalized_symbol, [])
            if not isinstance(raw_bars, list):
                raise _response_error(
                    "ALPACA_RESPONSE_INVALID",
                    request_metadata.request_id,
                )
            if any(not isinstance(bar, dict) for bar in raw_bars):
                raise _response_error(
                    "ALPACA_BAR_RECORD_INVALID",
                    request_metadata.request_id,
                    symbol=normalized_symbol,
                )
            normalized_bars = [
                _bar_from_payload(
                    bar,
                    normalized_symbol,
                    request_id=request_metadata.request_id,
                )
                for bar in raw_bars
            ]
            if any(
                not (start <= date.fromisoformat(bar.timestamp[:10]) <= end)
                for bar in normalized_bars
            ):
                raise _response_error(
                    "ALPACA_MARKET_DATA_BAR_OUT_OF_RANGE",
                    request_metadata.request_id,
                    symbol=normalized_symbol,
                )
            bars.extend(normalized_bars)

            next_page_token = payload.get("next_page_token")
            if not next_page_token:
                break
            if (
                not isinstance(next_page_token, str)
                or next_page_token in seen_page_tokens
            ):
                raise _response_error(
                    "ALPACA_MARKET_DATA_PAGINATION_INVALID",
                    request_metadata.request_id,
                )
            seen_page_tokens.add(next_page_token)
            page_token = next_page_token
        else:
            raise _response_error(
                "ALPACA_MARKET_DATA_PAGINATION_LIMIT",
                request_metadata.request_id,
            )

        bars.sort(key=lambda bar: bar.timestamp)
        timestamps = [bar.timestamp for bar in bars]
        if len(timestamps) != len(set(timestamps)):
            raise _response_error(
                "ALPACA_MARKET_DATA_DUPLICATE_BAR",
                request_metadata.request_id,
                symbol=normalized_symbol,
            )
        _validate_historical_bar_coverage(
            bars,
            symbol=normalized_symbol,
            timeframe=timeframe,
            start=start,
            end=end,
            request_id=request_metadata.request_id,
        )

        return (
            bars,
            request_metadata,
        )

    def fetch_latest_quote(
        self,
        symbol: str,
        mode: AlpacaMode = "paper",
    ) -> tuple[AlpacaQuoteRecord, AlpacaRequestMetadataResponse]:
        if mode != "paper":
            raise HTTPException(status_code=422, detail="ALPACA_PAPER_REQUIRED")

        normalized_symbol = normalize_alpaca_symbol(symbol)
        requested_at = _now_timestamp()
        request_metadata = _latest_quote_request_metadata(
            normalized_symbol,
            mode,
            requested_at=requested_at,
        )
        market_data_api_url = alpaca_base_url(
            load_alpaca_settings().market_data_api_url
        )
        if not is_allowed_alpaca_market_data_url(market_data_api_url):
            raise HTTPException(
                status_code=503,
                detail={"code": "ALPACA_MARKET_DATA_ENDPOINT_INVALID"},
            )
        # Paper or trading keys also authenticate against the data API, but the
        # request must go to the market-data host, not the credentials' host.
        market_data_credentials = replace(
            self._market_data_credentials(),
            api_url=market_data_api_url,
        )
        try:
            payload = _alpaca_http_json_with_context(
                market_data_credentials,
                method="GET",
                path="/v2/stocks/quotes/latest",
                query={"symbols": normalized_symbol, "feed": "iex"},
                environment="paper",
                request_id=request_metadata.request_id,
            )
        except AlpacaRequestError as error:
            raise _provider_error(error) from error

        if not isinstance(payload, dict) or not isinstance(
            payload.get("quotes"), dict
        ):
            raise _response_error(
                "ALPACA_RESPONSE_INVALID",
                request_metadata.request_id,
            )


        raw_quote = payload["quotes"].get(normalized_symbol)
        if not isinstance(raw_quote, dict):
            raise _response_error(
                "ALPACA_QUOTE_NOT_FOUND",
                request_metadata.request_id,
                symbol=normalized_symbol,
            )

        return (
            _quote_from_payload(
                raw_quote,
                normalized_symbol,
                request_id=request_metadata.request_id,
            ),
            request_metadata,
        )

    def submit_order(
        self,
        *,
        client_order_id: str,
        symbol: str,
        side: Literal["buy", "sell"],
        notional: float,
        mode: AlpacaMode = "paper",
    ) -> tuple[AlpacaOrderRecord, AlpacaRequestMetadataResponse]:
        if mode != "paper":
            raise HTTPException(status_code=422, detail="ALPACA_PAPER_REQUIRED")

        requested_at = _now_timestamp()
        request_metadata = _orders_submit_request_metadata(
            client_order_id,
            mode,
            requested_at=requested_at,
        )
        credentials = self._credentials()
        existing = self._existing_order(
            credentials,
            client_order_id,
            mode,
            requested_at=requested_at,
        )
        if existing is not None:
            return existing

        try:
            payload = _alpaca_http_json_with_context(
                credentials,
                method="POST",
                path="/v2/orders",
                body={
                    "symbol": normalize_alpaca_symbol(symbol),
                    "notional": str(round(notional, 2)),
                    "side": side,
                    "type": "market",
                    "time_in_force": "day",
                    "client_order_id": client_order_id,
                },
                environment="paper",
                request_id=request_metadata.request_id,
            )
        except AlpacaRequestError as error:
            if error.provider_status_code in {409, 422}:
                existing = self._existing_order(
                    credentials,
                    client_order_id,
                    mode,
                    requested_at=requested_at,
                )
                if existing is not None:
                    return existing
            raise _provider_error(error) from error
        if not isinstance(payload, dict):
            raise _response_error(
                "ALPACA_RESPONSE_INVALID",
                request_metadata.request_id,
            )
        return (
            _order_from_payload(payload, request_id=request_metadata.request_id),
            request_metadata,
        )

    def _existing_order(
        self,
        credentials: AlpacaCredentials,
        client_order_id: str,
        mode: AlpacaMode,
        *,
        requested_at: str,
    ) -> tuple[AlpacaOrderRecord, AlpacaRequestMetadataResponse] | None:
        request_metadata = _orders_fetch_request_metadata(
            client_order_id,
            mode,
            requested_at=requested_at,
        )
        try:
            payload = _alpaca_http_json_with_context(
                credentials,
                method="GET",
                path=f"/v2/orders/by_client_order_id/{quote(client_order_id)}",
                environment="paper",
                request_id=request_metadata.request_id,
            )
        except AlpacaRequestError as error:
            if error.provider_status_code == 404:
                return None
            raise _provider_error(error) from error
        if not isinstance(payload, dict):
            raise _response_error(
                "ALPACA_ORDER_LOOKUP_INVALID",
                request_metadata.request_id,
            )
        return (
            _order_from_payload(payload, request_id=request_metadata.request_id),
            request_metadata,
        )

    def fetch_order(
        self,
        client_order_id: str,
        mode: AlpacaMode = "paper",
    ) -> tuple[AlpacaOrderRecord, AlpacaRequestMetadataResponse]:
        if mode != "paper":
            raise HTTPException(status_code=422, detail="ALPACA_PAPER_REQUIRED")

        requested_at = _now_timestamp()
        request_metadata = _orders_fetch_request_metadata(
            client_order_id,
            mode,
            requested_at=requested_at,
        )
        try:
            payload = _alpaca_http_json_with_context(
                self._credentials(),
                method="GET",
                path=f"/v2/orders/by_client_order_id/{quote(client_order_id)}",
                environment="paper",
                request_id=request_metadata.request_id,
            )
        except AlpacaRequestError as error:
            if error.provider_status_code == 404:
                raise HTTPException(
                    status_code=404,
                    detail={
                        "code": "PROVIDER_ORDER_NOT_FOUND",
                        "request_id": error.request_id or request_metadata.request_id,
                    },
                ) from error
            raise _provider_error(error) from error
        if not isinstance(payload, dict):
            raise _response_error(
                "ALPACA_RESPONSE_INVALID",
                request_metadata.request_id,
            )
        return (
            _order_from_payload(payload, request_id=request_metadata.request_id),
            request_metadata,
        )

    def cancel_order(
        self,
        client_order_id: str,
        mode: AlpacaMode = "paper",
    ) -> tuple[AlpacaOrderRecord, AlpacaRequestMetadataResponse]:
        if mode != "paper":
            raise HTTPException(status_code=422, detail="ALPACA_PAPER_REQUIRED")

        current, _ = self.fetch_order(client_order_id, mode)
        requested_at = _now_timestamp()
        request_metadata = _orders_cancel_request_metadata(
            client_order_id,
            mode,
            requested_at=requested_at,
        )
        try:
            _alpaca_http_json_with_context(
                self._credentials(),
                method="DELETE",
                path=f"/v2/orders/{quote(current.provider_order_id)}",
                environment="paper",
                request_id=request_metadata.request_id,
            )
        except AlpacaRequestError as error:
            raise _provider_error(error) from error
        return (
            replace(current, status="cancelled"),
            request_metadata,
        )


class StaticAlpacaAssetGateway:
    """Local Alpaca asset adapter shape used until authenticated calls are wired."""

    def __init__(self, assets: dict[str, AlpacaAssetRecord] | None = None) -> None:
        self.assets = assets or SAMPLE_ALPACA_ASSETS

    def validate_symbol(
        self,
        symbol: str,
        mode: AlpacaMode = "paper",
    ) -> AssetValidationResponse:
        normalized_symbol = normalize_alpaca_symbol(symbol)
        record = self.assets.get(normalized_symbol)
        request_metadata = _request_metadata(normalized_symbol, mode)
        validated_at = request_metadata.requested_at

        if record is None:
            return AssetValidationResponse(
                provider="ALPACA",
                provider_asset_id=None,
                symbol=normalized_symbol,
                name=None,
                asset_class="us_equity",
                exchange=None,
                status="unsupported",
                active=False,
                tradable=False,
                fractional_tradable=False,
                marginable=False,
                shortable=False,
                easy_to_borrow=False,
                validated_at=validated_at,
                request_metadata=request_metadata,
                warnings=["ALPACA_ASSET_NOT_FOUND"],
            )

        warnings = _asset_warnings(record)
        return AssetValidationResponse(
            provider="ALPACA",
            provider_asset_id=record.provider_asset_id,
            symbol=record.symbol,
            name=record.name,
            asset_class="us_equity",
            exchange=record.exchange,
            status="validated" if not warnings else "unsupported",
            active=record.active,
            tradable=record.tradable,
            fractional_tradable=record.fractional_tradable,
            marginable=record.marginable,
            shortable=record.shortable,
            easy_to_borrow=record.easy_to_borrow,
            validated_at=validated_at,
            request_metadata=request_metadata,
            warnings=warnings,
        )


class StaticAlpacaHistoricalBarsGateway:
    """Local historical bars adapter shape that returns metadata plus safe samples."""

    def __init__(
        self,
        bars: dict[str, list[AlpacaBarRecord]] | None = None,
    ) -> None:
        self.bars = bars or SAMPLE_ALPACA_BARS

    def fetch_bars(
        self,
        *,
        symbol: str,
        start_date: str,
        end_date: str,
        timeframe: str = "1Day",
        adjustment: str = "all",
        mode: AlpacaMode = "paper",
    ) -> tuple[list[AlpacaBarRecord], AlpacaRequestMetadataResponse]:
        normalized_symbol = normalize_alpaca_symbol(symbol)
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
        bars = [
            bar
            for bar in self.bars.get(normalized_symbol, [])
            if start <= date.fromisoformat(bar.timestamp[:10]) <= end
        ]
        return (
            bars,
            _historical_bars_request_metadata(
                normalized_symbol,
                start_date,
                end_date,
                timeframe,
                adjustment,
                mode,
                source="static_fixture",
            ),
        )


class StaticAlpacaPortfolioGateway:
    """Local paper account adapter shape used until authenticated calls are wired."""

    def __init__(
        self,
        accounts: dict[str, AlpacaAccountRecord] | None = None,
        positions: dict[str, list[AlpacaPositionRecord]] | None = None,
        orders: dict[str, list[AlpacaOrderRecord]] | None = None,
        activities: dict[str, list[AlpacaAccountActivityRecord]] | None = None,
    ) -> None:
        self.accounts = accounts if accounts is not None else SAMPLE_ALPACA_ACCOUNTS
        self.positions = (
            positions if positions is not None else SAMPLE_ALPACA_POSITIONS
        )
        self.orders = orders if orders is not None else SAMPLE_ALPACA_ORDERS
        self.activities = activities if activities is not None else {}

    def fetch_account(
        self,
        connected_financial_account_id: str,
        mode: AlpacaMode = "paper",
    ) -> tuple[AlpacaAccountRecord, AlpacaRequestMetadataResponse]:
        if mode != "paper":
            raise HTTPException(status_code=422, detail="ALPACA_PAPER_REQUIRED")

        account = self.accounts.get(connected_financial_account_id)
        if account is None:
            raise HTTPException(status_code=404, detail="ALPACA_ACCOUNT_NOT_FOUND")

        return account, _account_request_metadata(connected_financial_account_id, mode)

    def fetch_positions(
        self,
        connected_financial_account_id: str,
        mode: AlpacaMode = "paper",
    ) -> tuple[list[AlpacaPositionRecord], AlpacaRequestMetadataResponse]:
        if mode != "paper":
            raise HTTPException(status_code=422, detail="ALPACA_PAPER_REQUIRED")

        return (
            self.positions.get(connected_financial_account_id, []),
            _positions_request_metadata(connected_financial_account_id, mode),
        )

    def fetch_orders(
        self,
        connected_financial_account_id: str,
        mode: AlpacaMode = "paper",
    ) -> tuple[list[AlpacaOrderRecord], AlpacaRequestMetadataResponse]:
        if mode != "paper":
            raise HTTPException(status_code=422, detail="ALPACA_PAPER_REQUIRED")
        return (
            self.orders.get(connected_financial_account_id, []),
            _orders_list_request_metadata(connected_financial_account_id, mode),
        )

    def fetch_activities(
        self,
        connected_financial_account_id: str,
        *,
        after: str | None = None,
        until: str | None = None,
        mode: AlpacaMode = "paper",
    ) -> tuple[list[AlpacaAccountActivityRecord], AlpacaRequestMetadataResponse]:
        if mode != "paper":
            raise HTTPException(status_code=422, detail="ALPACA_PAPER_REQUIRED")
        activities = list(self.activities.get(connected_financial_account_id, []))
        if after is not None:
            after_time = datetime.fromisoformat(after.replace("Z", "+00:00"))
            activities = [
                activity
                for activity in activities
                if datetime.fromisoformat(
                    activity.source_timestamp.replace("Z", "+00:00")
                )
                > after_time
            ]
        if until is not None:
            until_time = datetime.fromisoformat(until.replace("Z", "+00:00"))
            activities = [
                activity
                for activity in activities
                if datetime.fromisoformat(
                    activity.source_timestamp.replace("Z", "+00:00")
                ) < until_time
            ]
        return (
            activities,
            _activities_request_metadata(
                connected_financial_account_id,
                mode,
                source="static_fixture",
            ),
        )


class StaticAlpacaPaperOrdersGateway:
    """Local paper-orders adapter shape used until authenticated calls are wired."""

    def __init__(
        self,
        submitted_orders: dict[str, AlpacaOrderRecord] | None = None,
        reconciliation_steps: dict[str, list[AlpacaOrderRecord]] | None = None,
    ) -> None:
        self.submitted_orders: dict[str, AlpacaOrderRecord] = (
            dict(submitted_orders) if submitted_orders else {}
        )
        self.reconciliation_steps: dict[str, list[AlpacaOrderRecord]] = {
            client_order_id: list(steps)
            for client_order_id, steps in (reconciliation_steps or {}).items()
        }

    def submit_order(
        self,
        *,
        client_order_id: str,
        symbol: str,
        side: Literal["buy", "sell"],
        notional: float,
        mode: AlpacaMode = "paper",
    ) -> tuple[AlpacaOrderRecord, AlpacaRequestMetadataResponse]:
        if mode != "paper":
            raise HTTPException(status_code=422, detail="ALPACA_PAPER_REQUIRED")

        existing = self.submitted_orders.get(client_order_id)
        if existing is not None:
            return existing, _orders_submit_request_metadata(client_order_id, mode)

        record = AlpacaOrderRecord(
            provider_order_id=f"alpaca-{client_order_id}",
            client_order_id=client_order_id,
            symbol=symbol,
            side=side,
            notional=notional,
            quantity=None,
            filled_quantity=0,
            filled_average_price=None,
            status="accepted",
            submitted_at=_timestamp(),
            filled_at=None,
        )
        self.submitted_orders[client_order_id] = record
        return record, _orders_submit_request_metadata(client_order_id, mode)

    def fetch_order(
        self,
        client_order_id: str,
        mode: AlpacaMode = "paper",
    ) -> tuple[AlpacaOrderRecord, AlpacaRequestMetadataResponse]:
        if mode != "paper":
            raise HTTPException(status_code=422, detail="ALPACA_PAPER_REQUIRED")

        if client_order_id not in self.submitted_orders:
            raise HTTPException(status_code=404, detail="PROVIDER_ORDER_NOT_FOUND")

        steps = self.reconciliation_steps.get(client_order_id)
        if steps:
            self.submitted_orders[client_order_id] = steps.pop(0)
        return (
            self.submitted_orders[client_order_id],
            _orders_fetch_request_metadata(client_order_id, mode),
        )

    def cancel_order(
        self,
        client_order_id: str,
        mode: AlpacaMode = "paper",
    ) -> tuple[AlpacaOrderRecord, AlpacaRequestMetadataResponse]:
        if mode != "paper":
            raise HTTPException(status_code=422, detail="ALPACA_PAPER_REQUIRED")
        if client_order_id not in self.submitted_orders:
            raise HTTPException(status_code=404, detail="PROVIDER_ORDER_NOT_FOUND")
        current = self.submitted_orders[client_order_id]
        cancelled = replace(current, status="cancelled")
        self.submitted_orders[client_order_id] = cancelled
        return (
            cancelled,
            _orders_cancel_request_metadata(client_order_id, mode),
        )


SAMPLE_ALPACA_ASSETS = {
    symbol: AlpacaAssetRecord(
        provider_asset_id=f"alpaca-{symbol.lower()}",
        symbol=symbol,
        name=name,
        asset_class="us_equity",
        exchange=exchange,
        active=True,
        tradable=True,
        fractional_tradable=True,
        marginable=True,
        shortable=True,
        easy_to_borrow=True,
    )
    for symbol, name, exchange in [
        ("AAPL", "Apple Inc.", "NASDAQ"),
        ("MSFT", "Microsoft Corporation", "NASDAQ"),
        ("SPY", "SPDR S&P 500 ETF Trust", "ARCA"),
        ("QQQ", "Invesco QQQ Trust", "NASDAQ"),
        ("NVDA", "NVIDIA Corporation", "NASDAQ"),
        ("AVGO", "Broadcom Inc.", "NASDAQ"),
        ("TLT", "iShares 20+ Year Treasury Bond ETF", "NASDAQ"),
        ("GLD", "SPDR Gold Shares", "ARCA"),
        ("IWM", "iShares Russell 2000 ETF", "ARCA"),
        ("SHY", "iShares 1-3 Year Treasury Bond ETF", "NASDAQ"),
    ]
}

SAMPLE_ALPACA_ACCOUNTS = {
    "cfa-paper-lab": AlpacaAccountRecord(
        account_id="cfa-paper-lab",
        currency="USD",
        equity=248620,
        cash=53400,
        buying_power=106800,
        status="ACTIVE",
        last_equity=246900,
    ),
    "cfa-etf-paper": AlpacaAccountRecord(
        account_id="cfa-etf-paper",
        currency="USD",
        equity=180250,
        cash=44750,
        buying_power=89500,
        status="ACTIVE",
        last_equity=179100,
    ),
}

SAMPLE_ALPACA_POSITIONS = {
    "cfa-paper-lab": [
        AlpacaPositionRecord("SPY", 210, 105420, 501.52),
        AlpacaPositionRecord("TLT", 540, 49260, 91.22),
        AlpacaPositionRecord("GLD", 150, 40540, 270.27),
    ],
    "cfa-etf-paper": [
        AlpacaPositionRecord("QQQ", 120, 56520, 471),
        AlpacaPositionRecord("IWM", 230, 47720, 207.48),
        AlpacaPositionRecord("SHY", 380, 31260, 82.26),
    ],
}

SAMPLE_ALPACA_ORDERS: dict[str, list[AlpacaOrderRecord]] = {}

SAMPLE_ALPACA_BARS = {
    "AAPL": [
        AlpacaBarRecord("AAPL", "2021-01-04T21:00:00Z", 129.41),
        AlpacaBarRecord("AAPL", "2022-01-03T21:00:00Z", 182.01),
        AlpacaBarRecord("AAPL", "2023-01-03T21:00:00Z", 125.07),
        AlpacaBarRecord("AAPL", "2024-01-02T21:00:00Z", 185.64),
        AlpacaBarRecord("AAPL", "2025-01-02T21:00:00Z", 243.85),
        AlpacaBarRecord("AAPL", "2025-12-31T21:00:00Z", 256.42),
    ],
    "SPY": [
        AlpacaBarRecord("SPY", "2021-01-04T21:00:00Z", 368.79),
        AlpacaBarRecord("SPY", "2022-01-03T21:00:00Z", 477.71),
        AlpacaBarRecord("SPY", "2023-01-03T21:00:00Z", 380.82),
        AlpacaBarRecord("SPY", "2024-01-02T21:00:00Z", 472.65),
        AlpacaBarRecord("SPY", "2025-01-02T21:00:00Z", 584.64),
        AlpacaBarRecord("SPY", "2025-12-31T21:00:00Z", 612.15),
    ],
    "QQQ": [
        AlpacaBarRecord("QQQ", "2021-01-04T21:00:00Z", 309.31),
        AlpacaBarRecord("QQQ", "2022-01-03T21:00:00Z", 401.68),
        AlpacaBarRecord("QQQ", "2023-01-03T21:00:00Z", 264.48),
        AlpacaBarRecord("QQQ", "2024-01-02T21:00:00Z", 396.28),
        AlpacaBarRecord("QQQ", "2025-01-02T21:00:00Z", 510.23),
        AlpacaBarRecord("QQQ", "2025-12-31T21:00:00Z", 544.1),
    ],
}


def normalize_alpaca_symbol(symbol: str) -> str:
    normalized = symbol.strip().upper()
    if not SUPPORTED_US_SYMBOL_PATTERN.fullmatch(normalized) or normalized == "CASH":
        raise HTTPException(
            status_code=422,
            detail="SUPPORTED_US_EQUITY_OR_ETF_SYMBOL_REQUIRED",
        )
    return normalized


def _use_live_paper_gateway() -> bool:
    return not is_static_alpaca_data_enabled()


def is_static_alpaca_data_enabled() -> bool:
    return is_process_demo_mode_enabled()


def default_alpaca_asset_gateway() -> (
    StaticAlpacaAssetGateway | AlpacaPaperTradingGateway
):
    if _use_live_paper_gateway():
        return AlpacaPaperTradingGateway()
    return StaticAlpacaAssetGateway()


def default_alpaca_portfolio_gateway() -> (
    StaticAlpacaPortfolioGateway | AlpacaPaperTradingGateway
):
    if _use_live_paper_gateway():
        return AlpacaPaperTradingGateway()
    return StaticAlpacaPortfolioGateway()


def default_alpaca_paper_orders_gateway() -> (
    StaticAlpacaPaperOrdersGateway | AlpacaPaperTradingGateway
):
    if _use_live_paper_gateway():
        return AlpacaPaperTradingGateway()
    return StaticAlpacaPaperOrdersGateway()


def default_alpaca_historical_bars_gateway() -> (
    StaticAlpacaHistoricalBarsGateway | AlpacaPaperTradingGateway
):
    if is_static_alpaca_data_enabled():
        return StaticAlpacaHistoricalBarsGateway()
    return AlpacaPaperTradingGateway()


def validate_alpaca_assets(
    symbols: list[str],
    *,
    mode: AlpacaMode = "paper",
    gateway: StaticAlpacaAssetGateway | AlpacaPaperTradingGateway | None = None,
) -> list[AssetValidationResponse]:
    adapter = gateway or default_alpaca_asset_gateway()
    return [adapter.validate_symbol(symbol, mode) for symbol in symbols]


def validate_tradable_alpaca_asset(
    symbol: str,
    *,
    mode: AlpacaMode = "paper",
    gateway: StaticAlpacaAssetGateway | AlpacaPaperTradingGateway | None = None,
) -> AssetValidationResponse:
    validation = validate_alpaca_assets([symbol], mode=mode, gateway=gateway)[0]
    if validation.status != "validated":
        warning = validation.warnings[0] if validation.warnings else None
        code = "ASSET_NOT_FOUND" if warning == "ALPACA_ASSET_NOT_FOUND" else (
            warning or "ASSET_UNSUPPORTED"
        )
        detail: dict[str, str | int] = {
            "code": code,
            "provider": "ALPACA",
            "symbol": validation.symbol,
            "message": (
                f"{validation.symbol} was not found as a tradable Alpaca "
                "paper equity or ETF."
            ),
        }
        if warning == "ALPACA_ASSET_NOT_FOUND":
            detail["provider_status_code"] = 404
        raise HTTPException(
            status_code=422,
            detail=detail,
        )
    return validation


def _timestamp() -> str:
    return datetime(2026, 5, 13, 15, 15, tzinfo=UTC).isoformat().replace(
        "+00:00", "Z"
    )


def _request_metadata(
    symbol: str,
    mode: AlpacaMode,
    *,
    requested_at: str | None = None,
) -> AlpacaRequestMetadataResponse:
    return AlpacaRequestMetadataResponse(
        provider="ALPACA",
        provider_environment=mode,
        request_id=f"alpaca-assets-{mode}-{symbol.lower()}",
        endpoint=f"/v2/assets/{symbol}",
        requested_at=requested_at or _timestamp(),
        raw_payload_stored=False,
    )


def _account_request_metadata(
    connected_financial_account_id: str,
    mode: AlpacaMode,
    *,
    requested_at: str | None = None,
) -> AlpacaRequestMetadataResponse:
    return AlpacaRequestMetadataResponse(
        provider="ALPACA",
        provider_environment=mode,
        request_id=f"alpaca-account-{mode}-{connected_financial_account_id}",
        endpoint="/v2/account",
        requested_at=requested_at or _timestamp(),
        raw_payload_stored=False,
    )


def _positions_request_metadata(
    connected_financial_account_id: str,
    mode: AlpacaMode,
    *,
    requested_at: str | None = None,
) -> AlpacaRequestMetadataResponse:
    return AlpacaRequestMetadataResponse(
        provider="ALPACA",
        provider_environment=mode,
        request_id=f"alpaca-positions-{mode}-{connected_financial_account_id}",
        endpoint="/v2/positions",
        requested_at=requested_at or _timestamp(),
        raw_payload_stored=False,
    )


def _orders_list_request_metadata(
    connected_financial_account_id: str,
    mode: AlpacaMode,
    *,
    requested_at: str | None = None,
) -> AlpacaRequestMetadataResponse:
    return AlpacaRequestMetadataResponse(
        provider="ALPACA",
        provider_environment=mode,
        request_id=f"alpaca-orders-{mode}-{connected_financial_account_id}",
        endpoint="/v2/orders",
        requested_at=requested_at or _timestamp(),
        raw_payload_stored=False,
    )


def _activities_request_metadata(
    connected_financial_account_id: str,
    mode: AlpacaMode,
    *,
    requested_at: str | None = None,
    source: Literal["provider", "static_fixture"] = "provider",
) -> AlpacaRequestMetadataResponse:
    return AlpacaRequestMetadataResponse(
        provider="ALPACA",
        provider_environment=mode,
        request_id=f"alpaca-activities-{mode}-{connected_financial_account_id}",
        endpoint="/v2/account/activities",
        requested_at=requested_at or _timestamp(),
        raw_payload_stored=False,
        source=source,
    )


def _orders_submit_request_metadata(
    client_order_id: str,
    mode: AlpacaMode,
    *,
    requested_at: str | None = None,
) -> AlpacaRequestMetadataResponse:
    return AlpacaRequestMetadataResponse(
        provider="ALPACA",
        provider_environment=mode,
        request_id=f"alpaca-orders-submit-{mode}-{client_order_id}",
        endpoint="/v2/orders",
        requested_at=requested_at or _timestamp(),
        raw_payload_stored=False,
    )


def _orders_fetch_request_metadata(
    client_order_id: str,
    mode: AlpacaMode,
    *,
    requested_at: str | None = None,
) -> AlpacaRequestMetadataResponse:
    return AlpacaRequestMetadataResponse(
        provider="ALPACA",
        provider_environment=mode,
        request_id=f"alpaca-orders-fetch-{mode}-{client_order_id}",
        endpoint=f"/v2/orders/by_client_order_id/{client_order_id}",
        requested_at=requested_at or _timestamp(),
        raw_payload_stored=False,
    )


def _orders_cancel_request_metadata(
    client_order_id: str,
    mode: AlpacaMode,
    *,
    requested_at: str | None = None,
) -> AlpacaRequestMetadataResponse:
    return AlpacaRequestMetadataResponse(
        provider="ALPACA",
        provider_environment=mode,
        request_id=f"alpaca-orders-cancel-{mode}-{client_order_id}",
        endpoint="/v2/orders/{order_id}",
        requested_at=requested_at or _timestamp(),
        raw_payload_stored=False,
    )


def _historical_bars_request_metadata(
    symbol: str,
    start_date: str,
    end_date: str,
    timeframe: str,
    adjustment: str,
    mode: AlpacaMode,
    *,
    requested_at: str | None = None,
    source: Literal["provider", "static_fixture"] = "provider",
) -> AlpacaRequestMetadataResponse:
    normalized_start = start_date.replace("-", "")
    normalized_end = end_date.replace("-", "")
    return AlpacaRequestMetadataResponse(
        provider="ALPACA",
        provider_environment=mode,
        request_id=(
            f"alpaca-bars-{mode}-{symbol.lower()}-"
            f"{timeframe.lower()}-{adjustment}-{normalized_start}-{normalized_end}"
        ),
        endpoint="/v2/stocks/bars",
        requested_at=requested_at or _timestamp(),
        raw_payload_stored=False,
        source=source,
        feed="iex" if source == "provider" else None,
    )


def _latest_quote_request_metadata(
    symbol: str,
    mode: AlpacaMode,
    *,
    requested_at: str | None = None,
) -> AlpacaRequestMetadataResponse:
    return AlpacaRequestMetadataResponse(
        provider="ALPACA",
        provider_environment=mode,
        request_id=f"alpaca-quote-{mode}-{symbol.lower()}",
        endpoint="/v2/stocks/quotes/latest",
        requested_at=requested_at or _timestamp(),
        raw_payload_stored=False,
    )


def _asset_warnings(record: AlpacaAssetRecord) -> list[str]:
    warnings: list[str] = []
    if record.asset_class != "us_equity":
        warnings.append("ALPACA_US_EQUITY_REQUIRED")
    if not record.active:
        warnings.append("ALPACA_ASSET_NOT_ACTIVE")
    if not record.tradable:
        warnings.append("ALPACA_ASSET_NOT_TRADABLE")
    return warnings
