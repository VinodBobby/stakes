from __future__ import annotations

from app.schemas import (
    CreatePredictionMarketWatchlistItemRequest,
    PredictionMarketDetailResponse,
    PredictionMarketOrderbookLevelResponse,
    PredictionMarketOrderbookResponse,
    PredictionMarketOutcomeOrderbookResponse,
    PredictionMarketOutcomeResponse,
    PredictionMarketPriceHistoryPointResponse,
    PredictionMarketSearchResponse,
    PredictionMarketSearchResultResponse,
    PredictionMarketStatus,
    PredictionMarketWatchlistItemResponse,
    PredictionMarketWatchlistResponse,
    UpdatePredictionMarketWatchlistItemRequest,
)

SAMPLE_MARKET_SYNCED_AT = "2026-06-22T12:00:00Z"


_SAMPLE_MARKETS: list[PredictionMarketSearchResultResponse] = [
    PredictionMarketSearchResultResponse(
        provider="polymarket",
        event_id="evt-fed-september-2026",
        event_slug="fed-september-2026",
        event_title="Federal Reserve policy path",
        market_id="mkt-fed-cut-september-2026",
        market_slug="fed-cut-september-2026",
        market_question="Will the Fed cut rates by September 2026?",
        condition_id="cond-fed-cut-september-2026",
        status="open",
        category="Macro",
        tags=["rates", "federal-reserve", "macro"],
        volume_usd=2450000.0,
        liquidity_usd=185000.0,
        close_time="2026-09-16T20:00:00Z",
        resolution_source="Federal Reserve target rate announcement",
        outcomes=[
            PredictionMarketOutcomeResponse(
                outcome_token_id="yes-fed-cut-september-2026",
                label="Yes",
                price=0.42,
            ),
            PredictionMarketOutcomeResponse(
                outcome_token_id="no-fed-cut-september-2026",
                label="No",
                price=0.58,
            ),
        ],
        data_status="fresh",
        last_synced_at=SAMPLE_MARKET_SYNCED_AT,
    ),
    PredictionMarketSearchResultResponse(
        provider="polymarket",
        event_id="evt-ai-chip-exports-2026",
        event_slug="ai-chip-exports-2026",
        event_title="AI chip export restrictions",
        market_id="mkt-new-ai-chip-export-rule-2026",
        market_slug="new-ai-chip-export-rule-2026",
        market_question="Will the US announce new AI chip export restrictions in 2026?",
        condition_id="cond-new-ai-chip-export-rule-2026",
        status="open",
        category="Technology",
        tags=["ai", "semiconductors", "policy"],
        volume_usd=980000.0,
        liquidity_usd=76000.0,
        close_time="2026-12-31T23:59:59Z",
        resolution_source="Official US government publication",
        outcomes=[
            PredictionMarketOutcomeResponse(
                outcome_token_id="yes-ai-chip-export-rule-2026",
                label="Yes",
                price=0.36,
            ),
            PredictionMarketOutcomeResponse(
                outcome_token_id="no-ai-chip-export-rule-2026",
                label="No",
                price=0.64,
            ),
        ],
        data_status="fresh",
        last_synced_at=SAMPLE_MARKET_SYNCED_AT,
    ),
    PredictionMarketSearchResultResponse(
        provider="polymarket",
        event_id="evt-eth-etf-flows-2026",
        event_slug="eth-etf-flows-2026",
        event_title="Ethereum ETF flows",
        market_id="mkt-eth-etf-10b-inflows-2026",
        market_slug="eth-etf-10b-inflows-2026",
        market_question="Will spot ETH ETFs see at least $10B net inflows in 2026?",
        condition_id="cond-eth-etf-10b-inflows-2026",
        status="open",
        category="Crypto",
        tags=["ethereum", "etf", "flows"],
        volume_usd=1320000.0,
        liquidity_usd=92000.0,
        close_time="2026-12-31T23:59:59Z",
        resolution_source="Issuer and exchange-reported ETF flow data",
        outcomes=[
            PredictionMarketOutcomeResponse(
                outcome_token_id="yes-eth-etf-10b-inflows-2026",
                label="Yes",
                price=0.51,
            ),
            PredictionMarketOutcomeResponse(
                outcome_token_id="no-eth-etf-10b-inflows-2026",
                label="No",
                price=0.49,
            ),
        ],
        data_status="fresh",
        last_synced_at=SAMPLE_MARKET_SYNCED_AT,
    ),
    PredictionMarketSearchResultResponse(
        provider="polymarket",
        event_id="evt-cpi-may-2026",
        event_slug="cpi-may-2026",
        event_title="US CPI inflation",
        market_id="mkt-may-2026-cpi-above-3",
        market_slug="may-2026-cpi-above-3",
        market_question=(
            "Will US headline CPI for May 2026 be above 3.0% year over year?"
        ),
        condition_id="cond-may-2026-cpi-above-3",
        status="resolved",
        category="Macro",
        tags=["inflation", "cpi", "macro"],
        volume_usd=710000.0,
        liquidity_usd=0.0,
        close_time="2026-06-10T12:30:00Z",
        resolution_source="Bureau of Labor Statistics CPI release",
        outcomes=[
            PredictionMarketOutcomeResponse(
                outcome_token_id="yes-may-2026-cpi-above-3",
                label="Yes",
                price=1.0,
            ),
            PredictionMarketOutcomeResponse(
                outcome_token_id="no-may-2026-cpi-above-3",
                label="No",
                price=0.0,
            ),
        ],
        data_status="stale",
        last_synced_at=SAMPLE_MARKET_SYNCED_AT,
    ),
]

_WATCHLISTS: dict[str, dict[str, PredictionMarketWatchlistItemResponse]] = {}


def search_prediction_markets(
    platform_account_id: str,
    query: str = "",
    status: PredictionMarketStatus | None = None,
    limit: int = 10,
) -> PredictionMarketSearchResponse:
    normalized_query = query.strip()
    markets = _filter_markets(normalized_query, status)
    bounded_limit = max(1, min(limit, 25))
    return PredictionMarketSearchResponse(
        platform_account_id=platform_account_id,
        provider="polymarket",
        query=normalized_query,
        status=status,
        source="static_sample",
        raw_payload_stored=False,
        generated_at=SAMPLE_MARKET_SYNCED_AT,
        markets=markets[:bounded_limit],
    )


def get_prediction_market_detail(
    platform_account_id: str,
    market_id: str,
) -> PredictionMarketDetailResponse | None:
    market = _find_market(market_id)
    if market is None:
        return None
    return PredictionMarketDetailResponse(
        platform_account_id=platform_account_id,
        provider="polymarket",
        source="static_sample",
        raw_payload_stored=False,
        generated_at=SAMPLE_MARKET_SYNCED_AT,
        market=market,
    )


def get_prediction_market_orderbook(
    platform_account_id: str,
    market_id: str,
) -> PredictionMarketOrderbookResponse | None:
    market = _find_market(market_id)
    if market is None:
        return None
    return PredictionMarketOrderbookResponse(
        platform_account_id=platform_account_id,
        provider="polymarket",
        market_id=market.market_id,
        source="static_sample",
        raw_payload_stored=False,
        generated_at=SAMPLE_MARKET_SYNCED_AT,
        outcomes=[
            _build_outcome_orderbook(market, outcome)
            for outcome in market.outcomes
        ],
    )


def list_prediction_market_watchlist(
    platform_account_id: str,
) -> PredictionMarketWatchlistResponse:
    return _watchlist_response(platform_account_id)


def add_prediction_market_watchlist_item(
    platform_account_id: str,
    request: CreatePredictionMarketWatchlistItemRequest,
) -> PredictionMarketWatchlistResponse | None:
    market = _find_market(request.market_id)
    if market is None:
        return None

    account_watchlist = _WATCHLISTS.setdefault(platform_account_id, {})
    existing_item = account_watchlist.get(market.market_id)
    account_watchlist[market.market_id] = PredictionMarketWatchlistItemResponse(
        id=f"{platform_account_id}:{market.market_id}",
        platform_account_id=platform_account_id,
        provider="polymarket",
        market_id=market.market_id,
        market=market,
        note=_blank_to_none(request.note),
        tags=_normalize_research_tags(request.tags),
        thesis=_blank_to_none(request.thesis),
        probability_estimate=request.probability_estimate,
        confidence=request.confidence,
        created_at=(
            existing_item.created_at
            if existing_item
            else SAMPLE_MARKET_SYNCED_AT
        ),
        updated_at=SAMPLE_MARKET_SYNCED_AT,
    )
    return _watchlist_response(platform_account_id)


def update_prediction_market_watchlist_item(
    platform_account_id: str,
    market_id: str,
    request: UpdatePredictionMarketWatchlistItemRequest,
) -> PredictionMarketWatchlistResponse | None:
    account_watchlist = _WATCHLISTS.get(platform_account_id)
    if account_watchlist is None or market_id not in account_watchlist:
        return None

    item = account_watchlist[market_id]
    updates: dict[str, object] = {"updated_at": SAMPLE_MARKET_SYNCED_AT}
    if "note" in request.model_fields_set:
        updates["note"] = _blank_to_none(request.note)
    if "tags" in request.model_fields_set:
        updates["tags"] = _normalize_research_tags(request.tags or [])
    if "thesis" in request.model_fields_set:
        updates["thesis"] = _blank_to_none(request.thesis)
    if "probability_estimate" in request.model_fields_set:
        updates["probability_estimate"] = request.probability_estimate
    if "confidence" in request.model_fields_set:
        updates["confidence"] = request.confidence

    account_watchlist[market_id] = item.model_copy(update=updates)
    return _watchlist_response(platform_account_id)


def remove_prediction_market_watchlist_item(
    platform_account_id: str,
    market_id: str,
) -> PredictionMarketWatchlistResponse:
    account_watchlist = _WATCHLISTS.get(platform_account_id)
    if account_watchlist is not None:
        account_watchlist.pop(market_id, None)
    return _watchlist_response(platform_account_id)


def _filter_markets(
    query: str,
    status: PredictionMarketStatus | None,
) -> list[PredictionMarketSearchResultResponse]:
    query_key = query.lower()
    results = _SAMPLE_MARKETS
    if status:
        results = [market for market in results if market.status == status]
    if query_key:
        results = [
            market
            for market in results
            if query_key in _market_search_text(market)
        ]
    return sorted(
        results,
        key=lambda market: (market.status != "open", -market.liquidity_usd),
    )


def _find_market(market_id: str) -> PredictionMarketSearchResultResponse | None:
    for market in _SAMPLE_MARKETS:
        if market.market_id == market_id:
            return market
    return None


def _build_outcome_orderbook(
    market: PredictionMarketSearchResultResponse,
    outcome: PredictionMarketOutcomeResponse,
) -> PredictionMarketOutcomeOrderbookResponse:
    if market.status != "open" or outcome.price is None:
        return PredictionMarketOutcomeOrderbookResponse(
            outcome_token_id=outcome.outcome_token_id,
            label=outcome.label,
            data_status=market.data_status,
            bids=[],
            asks=[],
            best_bid=None,
            best_ask=None,
            midpoint=None,
            spread=None,
            last_trade_price=outcome.price,
            depth_usd=0.0,
            price_history=_price_history(outcome.price, market.volume_usd),
            last_synced_at=market.last_synced_at,
        )

    best_bid = round(max(0.01, outcome.price - 0.02), 2)
    best_ask = round(min(0.99, outcome.price + 0.02), 2)
    bids = _orderbook_levels(best_bid, -1)
    asks = _orderbook_levels(best_ask, 1)
    return PredictionMarketOutcomeOrderbookResponse(
        outcome_token_id=outcome.outcome_token_id,
        label=outcome.label,
        data_status=market.data_status,
        bids=bids,
        asks=asks,
        best_bid=best_bid,
        best_ask=best_ask,
        midpoint=round((best_bid + best_ask) / 2, 4),
        spread=round(best_ask - best_bid, 4),
        last_trade_price=outcome.price,
        depth_usd=_depth_usd([*bids, *asks]),
        price_history=_price_history(outcome.price, market.volume_usd),
        last_synced_at=market.last_synced_at,
    )


def _orderbook_levels(
    start_price: float,
    direction: int,
) -> list[PredictionMarketOrderbookLevelResponse]:
    sizes = [600.0, 1200.0, 2200.0]
    levels: list[PredictionMarketOrderbookLevelResponse] = []
    for index, size in enumerate(sizes):
        price = round(start_price + direction * 0.02 * index, 2)
        price = max(0.01, min(0.99, price))
        levels.append(
            PredictionMarketOrderbookLevelResponse(price=price, size=size)
        )
    return levels


def _depth_usd(levels: list[PredictionMarketOrderbookLevelResponse]) -> float:
    return round(sum(level.price * level.size for level in levels), 2)


def _price_history(
    price: float | None,
    volume_usd: float,
) -> list[PredictionMarketPriceHistoryPointResponse]:
    if price is None:
        return []
    return [
        PredictionMarketPriceHistoryPointResponse(
            timestamp="2026-06-20T12:00:00Z",
            price=round(max(0.01, min(0.99, price - 0.03)), 2),
            volume_usd=round(volume_usd * 0.08, 2),
        ),
        PredictionMarketPriceHistoryPointResponse(
            timestamp="2026-06-21T12:00:00Z",
            price=round(max(0.01, min(0.99, price - 0.01)), 2),
            volume_usd=round(volume_usd * 0.06, 2),
        ),
        PredictionMarketPriceHistoryPointResponse(
            timestamp=SAMPLE_MARKET_SYNCED_AT,
            price=price,
            volume_usd=round(volume_usd * 0.05, 2),
        ),
    ]


def _watchlist_response(
    platform_account_id: str,
) -> PredictionMarketWatchlistResponse:
    items = list(_WATCHLISTS.get(platform_account_id, {}).values())
    return PredictionMarketWatchlistResponse(
        platform_account_id=platform_account_id,
        provider="polymarket",
        source="memory",
        generated_at=SAMPLE_MARKET_SYNCED_AT,
        items=items,
    )


def _blank_to_none(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _normalize_research_tags(tags: list[str]) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for tag in tags:
        cleaned = tag.strip().lower()[:32]
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        normalized.append(cleaned)
        if len(normalized) == 8:
            break
    return normalized


def _market_search_text(market: PredictionMarketSearchResultResponse) -> str:
    return " ".join(
        [
            market.event_title,
            market.market_question,
            market.category,
            *market.tags,
        ]
    ).lower()
