from __future__ import annotations

import json
import os
import unittest
from datetime import UTC, datetime
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse

from app.polymarket_adapter import (
    POLYMARKET_GAMMA_API_URL_DEFAULT,
    POLYMARKET_REQUEST_TIMEOUT_SECONDS_DEFAULT,
    PolymarketAdapterError,
    PolymarketAdapterSettings,
    PolymarketGammaAdapter,
    load_polymarket_adapter_settings,
)


class _MockPolymarketResponse:
    def __init__(self, payload: dict | list | None) -> None:
        self.payload = payload

    def __enter__(self) -> _MockPolymarketResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def read(self) -> bytes:
        return json.dumps(self.payload).encode("utf-8")


class PolymarketAdapterSettingsTests(unittest.TestCase):
    def test_uses_gamma_env_configuration(self) -> None:
        with patch.dict(
            os.environ,
            {
                "POLYMARKET_GAMMA_API_URL": "https://gamma.example.test",
                "POLYMARKET_REQUEST_TIMEOUT_SECONDS": "4.5",
            },
            clear=True,
        ):
            settings = load_polymarket_adapter_settings()

        self.assertEqual(settings.gamma_api_url, "https://gamma.example.test")
        self.assertEqual(settings.request_timeout_seconds, 4.5)

    def test_uses_defaults_when_env_is_missing_or_invalid(self) -> None:
        with patch.dict(
            os.environ,
            {"POLYMARKET_REQUEST_TIMEOUT_SECONDS": "invalid"},
            clear=True,
        ):
            settings = load_polymarket_adapter_settings()

        self.assertEqual(settings.gamma_api_url, POLYMARKET_GAMMA_API_URL_DEFAULT)
        self.assertEqual(
            settings.request_timeout_seconds,
            POLYMARKET_REQUEST_TIMEOUT_SECONDS_DEFAULT,
        )


class PolymarketGammaAdapterTests(unittest.TestCase):
    def test_fetch_active_markets_reads_events_and_normalizes_payload(self) -> None:
        requests = []

        def fake_urlopen(request, timeout=10):  # type: ignore[no-untyped-def]
            requests.append((request, timeout))
            return _MockPolymarketResponse(
                [
                    {
                        "id": "evt-fed",
                        "slug": "fed-decision",
                        "title": "Federal Reserve decision",
                        "category": "Macro",
                        "tags": [{"label": "Rates"}, {"slug": "fed"}],
                        "markets": [
                            {
                                "id": "mkt-fed-cut",
                                "slug": "fed-cut",
                                "question": "Will the Fed cut rates?",
                                "conditionId": "cond-fed-cut",
                                "active": True,
                                "closed": False,
                                "volumeNum": "1250.5",
                                "liquidityNum": "400.25",
                                "endDate": "2026-09-16T20:00:00Z",
                                "outcomes": '["Yes","No"]',
                                "outcomePrices": '["0.42","0.58"]',
                                "clobTokenIds": '["yes-token","no-token"]',
                            }
                        ],
                    }
                ]
            )

        adapter = PolymarketGammaAdapter(
            PolymarketAdapterSettings(
                gamma_api_url="https://gamma.example.test",
                request_timeout_seconds=3,
            ),
            now=lambda: datetime(2026, 6, 23, 12, 0, tzinfo=UTC),
        )
        with patch("app.polymarket_adapter.urlopen", side_effect=fake_urlopen):
            discovery = adapter.fetch_active_markets(limit=2, offset=5)

        request, timeout = requests[0]
        parsed_url = urlparse(request.full_url)
        query = parse_qs(parsed_url.query)
        self.assertEqual(
            f"{parsed_url.scheme}://{parsed_url.netloc}{parsed_url.path}",
            "https://gamma.example.test/events",
        )
        self.assertEqual(query["active"], ["true"])
        self.assertEqual(query["closed"], ["false"])
        self.assertEqual(query["order"], ["volume_24hr"])
        self.assertEqual(query["ascending"], ["false"])
        self.assertEqual(query["limit"], ["2"])
        self.assertEqual(query["offset"], ["5"])
        self.assertEqual(request.headers["Accept"], "application/json")
        self.assertEqual(timeout, 3)

        self.assertEqual(discovery.request_metadata.provider, "POLYMARKET")
        self.assertEqual(discovery.request_metadata.provider_environment, "live")
        self.assertEqual(
            discovery.request_metadata.requested_at,
            "2026-06-23T12:00:00Z",
        )
        self.assertEqual(discovery.request_metadata.endpoint, request.selector)
        self.assertFalse(discovery.request_metadata.raw_payload_stored)

        self.assertEqual(len(discovery.markets), 1)
        market = discovery.markets[0]
        self.assertEqual(market.market_id, "mkt-fed-cut")
        self.assertEqual(market.market_slug, "fed-cut")
        self.assertEqual(market.market_question, "Will the Fed cut rates?")
        self.assertEqual(market.condition_id, "cond-fed-cut")
        self.assertEqual(market.status, "open")
        self.assertEqual(market.event_id, "evt-fed")
        self.assertEqual(market.event_slug, "fed-decision")
        self.assertEqual(market.event_title, "Federal Reserve decision")
        self.assertEqual(market.category, "Macro")
        self.assertEqual(market.tags, ("Rates", "fed"))
        self.assertEqual(market.volume_usd, 1250.5)
        self.assertEqual(market.liquidity_usd, 400.25)
        self.assertEqual(market.close_time, "2026-09-16T20:00:00Z")
        self.assertEqual(market.outcomes[0].outcome_token_id, "yes-token")
        self.assertEqual(market.outcomes[0].label, "Yes")
        self.assertEqual(market.outcomes[0].price, 0.42)
        self.assertEqual(market.outcomes[1].outcome_token_id, "no-token")
        self.assertEqual(market.outcomes[1].price, 0.58)

    def test_fetch_active_markets_bounds_pagination(self) -> None:
        requests = []

        def fake_urlopen(request, timeout=10):  # type: ignore[no-untyped-def]
            requests.append(request)
            return _MockPolymarketResponse([])

        adapter = PolymarketGammaAdapter(
            PolymarketAdapterSettings(
                gamma_api_url="https://gamma.example.test",
                request_timeout_seconds=3,
            ),
            now=lambda: datetime(2026, 6, 23, 12, 0, tzinfo=UTC),
        )
        with patch("app.polymarket_adapter.urlopen", side_effect=fake_urlopen):
            discovery = adapter.fetch_active_markets(limit=999, offset=-10)

        query = parse_qs(urlparse(requests[0].full_url).query)
        self.assertEqual(query["limit"], ["500"])
        self.assertEqual(query["offset"], ["0"])
        self.assertEqual(discovery.markets, [])

    def test_fetch_markets_by_slug_reads_market_endpoint(self) -> None:
        requests = []

        def fake_urlopen(request, timeout=10):  # type: ignore[no-untyped-def]
            requests.append(request)
            return _MockPolymarketResponse(
                {
                    "markets": [
                        {
                            "id": "mkt-slug",
                            "slug": "fed-decision",
                            "question": "Will rates change?",
                            "closed": True,
                            "outcomes": [
                                {"label": "Yes"},
                                {"label": "No"},
                            ],
                        }
                    ]
                }
            )

        adapter = PolymarketGammaAdapter(
            PolymarketAdapterSettings(
                gamma_api_url="https://gamma.example.test",
                request_timeout_seconds=3,
            ),
            now=lambda: datetime(2026, 6, 23, 12, 0, tzinfo=UTC),
        )
        with patch("app.polymarket_adapter.urlopen", side_effect=fake_urlopen):
            discovery = adapter.fetch_markets_by_slug(" fed-decision ")

        parsed_url = urlparse(requests[0].full_url)
        self.assertEqual(parsed_url.path, "/markets")
        self.assertEqual(parse_qs(parsed_url.query)["slug"], ["fed-decision"])
        self.assertEqual(discovery.markets[0].status, "closed")
        self.assertEqual(discovery.markets[0].outcomes[0].label, "Yes")

    def test_http_error_raises_adapter_error_without_raw_payload(self) -> None:
        def fake_urlopen(_request, timeout=10):  # type: ignore[no-untyped-def]
            raise HTTPError(
                url="https://gamma.example.test/events",
                code=429,
                msg="Too Many Requests",
                hdrs=None,
                fp=None,
            )

        adapter = PolymarketGammaAdapter(
            PolymarketAdapterSettings(
                gamma_api_url="https://gamma.example.test",
                request_timeout_seconds=3,
            )
        )
        with patch("app.polymarket_adapter.urlopen", side_effect=fake_urlopen):
            with self.assertRaises(PolymarketAdapterError) as error_context:
                adapter.fetch_active_markets()

        self.assertEqual(error_context.exception.status_code, 502)
        self.assertEqual(error_context.exception.code, "POLYMARKET_REQUEST_FAILED")
        self.assertEqual(error_context.exception.provider_status_code, 429)
        self.assertTrue(error_context.exception.endpoint.startswith("/events?"))


if __name__ == "__main__":
    unittest.main()
