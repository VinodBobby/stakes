from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app.schemas import ProviderRequestMetadataResponse

POLYMARKET_GAMMA_API_URL_DEFAULT = "https://gamma-api.polymarket.com"
POLYMARKET_REQUEST_TIMEOUT_SECONDS_DEFAULT = 10.0

PolymarketMarketStatus = Literal["open", "closed", "resolved"]


@dataclass(frozen=True)
class PolymarketAdapterSettings:
    gamma_api_url: str
    request_timeout_seconds: float


@dataclass(frozen=True)
class PolymarketOutcomeRecord:
    outcome_token_id: str | None
    label: str
    price: float | None


@dataclass(frozen=True)
class PolymarketMarketRecord:
    market_id: str
    market_slug: str | None
    market_question: str
    condition_id: str | None
    status: PolymarketMarketStatus
    event_id: str | None
    event_slug: str | None
    event_title: str | None
    category: str | None
    tags: tuple[str, ...]
    volume_usd: float
    liquidity_usd: float
    close_time: str | None
    outcomes: tuple[PolymarketOutcomeRecord, ...]


@dataclass(frozen=True)
class PolymarketMarketDiscovery:
    markets: list[PolymarketMarketRecord]
    request_metadata: ProviderRequestMetadataResponse


class PolymarketAdapterError(Exception):
    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        endpoint: str,
        provider_status_code: int | None = None,
    ) -> None:
        super().__init__(code)
        self.status_code = status_code
        self.code = code
        self.endpoint = endpoint
        self.provider_status_code = provider_status_code


class PolymarketGammaAdapter:
    def __init__(
        self,
        settings: PolymarketAdapterSettings | None = None,
        *,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings or load_polymarket_adapter_settings()
        self._now = now or (lambda: datetime.now(UTC))

    def fetch_active_markets(
        self,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> PolymarketMarketDiscovery:
        bounded_limit = max(1, min(limit, 500))
        bounded_offset = max(0, offset)
        payload, metadata = self._get_json(
            "/events",
            query={
                "active": "true",
                "closed": "false",
                "order": "volume_24hr",
                "ascending": "false",
                "limit": str(bounded_limit),
                "offset": str(bounded_offset),
            },
        )
        events = _payload_rows(payload, "events")
        markets: list[PolymarketMarketRecord] = []
        for event in events:
            if not isinstance(event, dict):
                continue
            for market in _payload_rows(event.get("markets"), "markets"):
                if isinstance(market, dict):
                    record = _market_from_payload(market, event)
                    if record is not None:
                        markets.append(record)
        return PolymarketMarketDiscovery(
            markets=markets,
            request_metadata=metadata,
        )

    def fetch_markets_by_slug(self, slug: str) -> PolymarketMarketDiscovery:
        normalized_slug = slug.strip()
        payload, metadata = self._get_json(
            "/markets",
            query={"slug": normalized_slug},
        )
        markets = [
            record
            for row in _payload_rows(payload, "markets")
            if isinstance(row, dict)
            for record in [_market_from_payload(row, None)]
            if record is not None
        ]
        return PolymarketMarketDiscovery(
            markets=markets,
            request_metadata=metadata,
        )

    def _get_json(
        self,
        path: str,
        *,
        query: dict[str, str],
    ) -> tuple[Any, ProviderRequestMetadataResponse]:
        endpoint = _endpoint(path, query)
        requested_at = self._now()
        request = Request(
            f"{self.settings.gamma_api_url.rstrip('/')}{endpoint}",
            headers={"Accept": "application/json"},
            method="GET",
        )
        try:
            with urlopen(
                request,
                timeout=self.settings.request_timeout_seconds,
            ) as response:
                body = response.read().decode("utf-8")
        except HTTPError as error:
            raise PolymarketAdapterError(
                status_code=502,
                code="POLYMARKET_REQUEST_FAILED",
                endpoint=endpoint,
                provider_status_code=error.code,
            ) from error
        except (TimeoutError, URLError, OSError) as error:
            raise PolymarketAdapterError(
                status_code=503,
                code="POLYMARKET_REQUEST_UNAVAILABLE",
                endpoint=endpoint,
            ) from error

        try:
            payload = json.loads(body) if body else None
        except json.JSONDecodeError as error:
            raise PolymarketAdapterError(
                status_code=502,
                code="POLYMARKET_RESPONSE_INVALID",
                endpoint=endpoint,
            ) from error
        return payload, _request_metadata(endpoint, requested_at)


def load_polymarket_adapter_settings() -> PolymarketAdapterSettings:
    return PolymarketAdapterSettings(
        gamma_api_url=os.getenv(
            "POLYMARKET_GAMMA_API_URL",
            POLYMARKET_GAMMA_API_URL_DEFAULT,
        ),
        request_timeout_seconds=_request_timeout_seconds(),
    )


def _request_timeout_seconds() -> float:
    value = os.getenv("POLYMARKET_REQUEST_TIMEOUT_SECONDS")
    if value is None:
        return POLYMARKET_REQUEST_TIMEOUT_SECONDS_DEFAULT
    try:
        parsed = float(value)
    except ValueError:
        return POLYMARKET_REQUEST_TIMEOUT_SECONDS_DEFAULT
    return parsed if parsed > 0 else POLYMARKET_REQUEST_TIMEOUT_SECONDS_DEFAULT


def _endpoint(path: str, query: dict[str, str]) -> str:
    if not query:
        return path
    return f"{path}?{urlencode(query)}"


def _request_metadata(
    endpoint: str,
    requested_at: datetime,
) -> ProviderRequestMetadataResponse:
    normalized_requested_at = _with_timezone(requested_at)
    timestamp = normalized_requested_at.isoformat().replace("+00:00", "Z")
    request_hash = hashlib.sha256(f"GET:{endpoint}:{timestamp}".encode()).hexdigest()[
        :12
    ]
    return ProviderRequestMetadataResponse(
        provider="POLYMARKET",
        provider_environment="live",
        request_id=f"polymarket-gamma-live-get-{request_hash}",
        endpoint=endpoint,
        requested_at=timestamp,
        raw_payload_stored=False,
    )


def _payload_rows(payload: Any, key: str) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        rows = payload.get(key) or payload.get("data") or payload.get("results")
        if isinstance(rows, list):
            return rows
    return []


def _market_from_payload(
    market: dict[str, Any],
    event: dict[str, Any] | None,
) -> PolymarketMarketRecord | None:
    market_id = _string_or_none(
        market.get("id")
        or market.get("marketId")
        or market.get("market_id")
        or market.get("conditionId")
        or market.get("condition_id")
    )
    if market_id is None:
        return None
    question = (
        _string_or_none(market.get("question"))
        or _string_or_none(market.get("title"))
        or market_id
    )
    event_payload = event or {}
    return PolymarketMarketRecord(
        market_id=market_id,
        market_slug=_string_or_none(market.get("slug")),
        market_question=question,
        condition_id=_string_or_none(
            market.get("conditionId") or market.get("condition_id")
        ),
        status=_market_status(market),
        event_id=_string_or_none(event_payload.get("id") or market.get("eventId")),
        event_slug=_string_or_none(
            event_payload.get("slug") or market.get("eventSlug")
        ),
        event_title=_string_or_none(
            event_payload.get("title")
            or event_payload.get("name")
            or market.get("eventTitle")
        ),
        category=_string_or_none(
            event_payload.get("category") or market.get("category")
        ),
        tags=_tags_from_event(event_payload),
        volume_usd=_float_or_zero(
            market.get("volumeNum")
            or market.get("volume_num")
            or market.get("volume")
        ),
        liquidity_usd=_float_or_zero(
            market.get("liquidityNum")
            or market.get("liquidity_num")
            or market.get("liquidity")
        ),
        close_time=_string_or_none(
            market.get("endDate")
            or market.get("end_date")
            or market.get("close_time")
        ),
        outcomes=_outcomes_from_market(market),
    )


def _market_status(market: dict[str, Any]) -> PolymarketMarketStatus:
    if _bool_value(market.get("resolved")):
        return "resolved"
    if _bool_value(market.get("closed")):
        return "closed"
    return "open"


def _outcomes_from_market(
    market: dict[str, Any],
) -> tuple[PolymarketOutcomeRecord, ...]:
    labels = _list_value(market.get("outcomes"))
    prices = _list_value(
        market.get("outcomePrices") or market.get("outcome_prices")
    )
    token_ids = _list_value(
        market.get("clobTokenIds")
        or market.get("clob_token_ids")
        or market.get("tokenIds")
        or market.get("tokens")
    )
    outcomes: list[PolymarketOutcomeRecord] = []
    for index, label_value in enumerate(labels):
        label = _outcome_label(label_value)
        if label is None:
            continue
        outcomes.append(
            PolymarketOutcomeRecord(
                outcome_token_id=_outcome_token_id(token_ids, index),
                label=label,
                price=_indexed_float(prices, index),
            )
        )
    return tuple(outcomes)


def _tags_from_event(event: dict[str, Any]) -> tuple[str, ...]:
    tags = []
    for row in _list_value(event.get("tags")):
        value = None
        if isinstance(row, dict):
            value = _string_or_none(
                row.get("label") or row.get("slug") or row.get("name")
            )
        else:
            value = _string_or_none(row)
        if value is not None:
            tags.append(value)
    return tuple(tags)


def _list_value(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return []
        return parsed if isinstance(parsed, list) else []
    return []


def _outcome_label(value: Any) -> str | None:
    if isinstance(value, dict):
        return _string_or_none(
            value.get("label") or value.get("name") or value.get("outcome")
        )
    return _string_or_none(value)


def _outcome_token_id(values: list[Any], index: int) -> str | None:
    if index >= len(values):
        return None
    value = values[index]
    if isinstance(value, dict):
        return _string_or_none(
            value.get("token_id")
            or value.get("tokenId")
            or value.get("id")
        )
    return _string_or_none(value)


def _indexed_float(values: list[Any], index: int) -> float | None:
    if index >= len(values):
        return None
    return _float_or_none(values[index])


def _float_or_zero(value: Any) -> float:
    return _float_or_none(value) or 0.0


def _float_or_none(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _bool_value(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes"}
    return False


def _string_or_none(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        return text or None
    if isinstance(value, int | float):
        return str(value)
    return None


def _with_timezone(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
