from __future__ import annotations

import argparse
import json
import os
from urllib.parse import urlparse

from app.alpaca import (
    ALPACA_MARKET_DATA_API_URL_DEFAULT,
    ALPACA_PAPER_API_URL_DEFAULT,
    is_allowed_alpaca_market_data_url,
)
from app.alpaca_validation import (
    build_alpaca_capability_report,
    run_alpaca_paper_smoke_test,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run safe Alpaca fallback validation without live orders."
    )
    parser.add_argument(
        "--target",
        action="store_true",
        help="Run checks against the configured Alpaca paper environment.",
    )
    parser.add_argument(
        "--paper-order",
        action="store_true",
        help=(
            "Opt in to one idempotent $1 paper order check; never uses live "
            "credentials."
        ),
    )
    parser.add_argument(
        "--account-id",
        default=os.getenv("ALPACA_SMOKE_ACCOUNT_ID", "cfa-paper-lab"),
    )
    parser.add_argument("--symbol", default="AAPL")
    parser.add_argument("--start-date", default="2026-01-01")
    parser.add_argument("--end-date", default="2026-01-31")
    parser.add_argument(
        "--client-order-id",
        default=os.getenv(
            "ALPACA_SMOKE_CLIENT_ORDER_ID",
            "stakes-alpaca-paper-smoke-aapl",
        ),
    )
    args = parser.parse_args()

    report = build_alpaca_capability_report().as_dict()
    if not args.target:
        if args.paper_order:
            parser.error("--paper-order requires --target")
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0

    paper_api_url = os.getenv("ALPACA_PAPER_API_URL", ALPACA_PAPER_API_URL_DEFAULT)
    parsed_paper_api_url = urlparse(paper_api_url)
    if not (
        parsed_paper_api_url.scheme == "https"
        and parsed_paper_api_url.netloc == "paper-api.alpaca.markets"
        and parsed_paper_api_url.path in {"", "/"}
    ):
        print(
            json.dumps(
                {
                    "error_code": "ALPACA_SMOKE_PAPER_ENDPOINT_INVALID",
                    "message": (
                        "Target mode requires the official Alpaca paper endpoint "
                        "https://paper-api.alpaca.markets; live endpoint values "
                        "are rejected."
                    ),
                },
                indent=2,
                sort_keys=True,
            )
        )
        return 2

    market_data_api_url = os.getenv(
        "ALPACA_MARKET_DATA_API_URL", ALPACA_MARKET_DATA_API_URL_DEFAULT
    )
    if not is_allowed_alpaca_market_data_url(market_data_api_url):
        print(
            json.dumps(
                {
                    "error_code": "ALPACA_SMOKE_MARKET_DATA_ENDPOINT_INVALID",
                    "message": (
                        "Target mode requires the official Alpaca market-data "
                        "endpoint https://data.alpaca.markets; arbitrary URLs "
                        "are rejected before any request is made."
                    ),
                },
                indent=2,
                sort_keys=True,
            )
        )
        return 2

    missing = [
        name
        for name in ("ALPACA_PAPER_API_KEY", "ALPACA_PAPER_API_SECRET")
        if not os.getenv(name)
    ]
    if missing:
        print(
            json.dumps(
                {
                    "error_code": "ALPACA_SMOKE_PAPER_CREDENTIALS_MISSING",
                    "missing_environment": missing,
                    "message": (
                        "Target mode requires paper credentials and the official "
                        "paper endpoint; live endpoint values are rejected."
                    ),
                },
                indent=2,
                sort_keys=True,
            )
        )
        return 2

    smoke_result = run_alpaca_paper_smoke_test(
        connected_financial_account_id=args.account_id,
        symbol=args.symbol,
        start_date=args.start_date,
        end_date=args.end_date,
        include_paper_order=args.paper_order,
        client_order_id=args.client_order_id,
    )
    print(
        json.dumps(
            {"capability_report": report, "paper_smoke": smoke_result.as_dict()},
            indent=2,
            sort_keys=True,
        )
    )
    return 0 if smoke_result.status == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
