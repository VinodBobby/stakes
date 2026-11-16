import unittest
from unittest.mock import patch

from app.alpaca import (
    AlpacaCredentials,
    AlpacaPaperTradingGateway,
    AlpacaSettings,
    alpaca_base_url,
)


def _settings(market_data_url: str) -> AlpacaSettings:
    return AlpacaSettings(
        paper=AlpacaCredentials(
            api_key="PK-PLATFORM",
            api_secret="platform-secret",
            api_url="https://paper-api.alpaca.markets/v2",
        ),
        real=AlpacaCredentials(
            api_key="",
            api_secret="",
            api_url="https://api.alpaca.markets",
        ),
        market_data=AlpacaCredentials(
            api_key="",
            api_secret="",
            api_url=market_data_url,
        ),
    )


class AlpacaUrlTests(unittest.TestCase):
    def test_dashboard_v2_suffix_is_accepted(self) -> None:
        for configured in (
            "https://paper-api.alpaca.markets",
            "https://paper-api.alpaca.markets/",
            "https://paper-api.alpaca.markets/v2",
            "https://paper-api.alpaca.markets/v2/",
        ):
            self.assertEqual(
                alpaca_base_url(configured),
                "https://paper-api.alpaca.markets",
            )

    def test_paper_key_bars_requests_go_to_the_market_data_host(self) -> None:
        calls: list[AlpacaCredentials] = []

        def capture(credentials: AlpacaCredentials, **kwargs: object) -> object:
            calls.append(credentials)
            raise RuntimeError("stop after the first request")

        gateway = AlpacaPaperTradingGateway(
            AlpacaCredentials(
                api_key="PK-USER",
                api_secret="user-secret",
                api_url="https://paper-api.alpaca.markets/v2",
            )
        )
        with (
            patch(
                "app.alpaca.load_alpaca_settings",
                return_value=_settings("https://data.alpaca.markets/v2"),
            ),
            patch("app.alpaca._alpaca_http_json_with_context", side_effect=capture),
        ):
            with self.assertRaises(RuntimeError):
                gateway.fetch_bars(
                    symbol="AAPL",
                    start_date="2026-01-02",
                    end_date="2026-02-02",
                )

        self.assertEqual(calls[0].api_url, "https://data.alpaca.markets")
        self.assertEqual(calls[0].api_key, "PK-USER")


if __name__ == "__main__":
    unittest.main()
