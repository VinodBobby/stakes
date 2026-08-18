from __future__ import annotations

import argparse
import json
import os

from app.schwab_validation import (
    build_schwab_capability_report,
    run_schwab_read_only_smoke_test,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run safe Schwab capability validation without placing orders."
    )
    parser.add_argument(
        "--target",
        action="store_true",
        help="Run read-only checks against the configured Schwab target environment.",
    )
    parser.add_argument("--symbol", default="AAPL")
    parser.add_argument("--start-date", default="2026-01-01")
    parser.add_argument("--end-date", default="2026-01-31")
    args = parser.parse_args()

    report = build_schwab_capability_report().as_dict()
    if not args.target:
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0

    access_token = os.getenv("SCHWAB_SMOKE_ACCESS_TOKEN")
    account_hash = os.getenv("SCHWAB_SMOKE_ACCOUNT_HASH")
    if not access_token or not account_hash:
        print(
            json.dumps(
                {
                    "error_code": "SCHWAB_SMOKE_TARGET_CREDENTIALS_MISSING",
                    "message": (
                        "Set SCHWAB_SMOKE_ACCESS_TOKEN and "
                        "SCHWAB_SMOKE_ACCOUNT_HASH for target mode."
                    ),
                },
                indent=2,
                sort_keys=True,
            )
        )
        return 2

    smoke_result = run_schwab_read_only_smoke_test(
        access_token=access_token,
        account_hash=account_hash,
        symbol=args.symbol,
        start_date=args.start_date,
        end_date=args.end_date,
    )
    print(
        json.dumps(
            {"capability_report": report, "read_only_smoke": smoke_result.as_dict()},
            indent=2,
            sort_keys=True,
        )
    )
    return 0 if smoke_result.status == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
