import sys
import unittest
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stakes_market_signals import DailyBar  # noqa: E402
from stakes_market_signals.trade_call import (  # noqa: E402
    FEATURE_VALUE_FIELDS,
    AccountInputs,
    LatestQuote,
    SessionClock,
    TradeCallInputs,
    TradeCallParameters,
    build_stored_inputs,
    compute_trade_call,
    feature_row_from_mapping,
    feature_row_mapping,
    parse_timestamp,
    session_clock,
)

NOW = datetime(2026, 11, 10, 14, 0, tzinfo=UTC)


def bars(count: int = 60) -> list[DailyBar]:
    start = date(2026, 1, 1)
    result = []
    for index in range(count):
        close = 100 + 0.4 * index
        result.append(
            DailyBar(
                (start + timedelta(days=index)).isoformat(),
                close,
                close + 0.5,
                close - 0.5,
                close,
                100_000,
            )
        )
    return result


def account(**overrides: object) -> AccountInputs:
    values: dict[str, object] = {
        "paper_only": True,
        "no_shorting": True,
        "no_options": True,
        "max_single_position_pct": 10.0,
        "data_freshness_tolerance_minutes": 15,
        "position_quantity": 0.0,
        "position_as_of": None,
        "asset_validated_at": "2026-11-10T13:59:00Z",
        "asset_request_id": "asset-req",
    }
    values.update(overrides)
    return AccountInputs(**values)  # type: ignore[arg-type]


def inputs(row, snapshots, **overrides: object) -> TradeCallInputs:
    values: dict[str, object] = {
        "platform_account_id": "acct",
        "run_id": "run-1",
        "now": NOW,
        "parameters": TradeCallParameters(ticker="AAA"),
        "account": account(),
        "session": SessionClock(row.session_date, None, True),
        "feature_row": row,
        "snapshots": snapshots,
        "quote": LatestQuote(
            bid=row.close - 0.05,
            ask=row.close + 0.05,
            timestamp=NOW.isoformat(),
            request_id="quote-req",
        ),
    }
    values.update(overrides)
    return TradeCallInputs(**values)  # type: ignore[arg-type]


def stored(feed: str = "iex"):
    return build_stored_inputs(
        symbol="AAA",
        bars=bars(),
        provider="ALPACA",
        feed=feed,
        provider_request_ids=["bars-req"],
        request_fingerprint="fp",
        computed_at=NOW,
    )


class SessionClockTests(unittest.TestCase):
    def test_latest_completed_session_respects_delay(self) -> None:
        day = date(2026, 11, 9)
        close = datetime(2026, 11, 9, 21, 0, tzinfo=UTC)
        rows = [(day, close - timedelta(hours=6, minutes=30), close)]

        before = session_clock(close + timedelta(minutes=10), rows)
        after = session_clock(close + timedelta(minutes=31), rows)
        during = session_clock(close - timedelta(hours=1), rows)

        self.assertIsNone(before.expected_session_date)
        self.assertEqual(after.expected_session_date, "2026-11-09")
        self.assertTrue(during.in_session)
        self.assertFalse(after.in_session)

    def test_parse_timestamp_accepts_provider_nanoseconds(self) -> None:
        parsed = parse_timestamp("2026-11-09T20:59:59.123456789Z")

        self.assertEqual(parsed, datetime(2026, 11, 9, 20, 59, 59, 123456, tzinfo=UTC))


class FeatureRowTests(unittest.TestCase):
    def test_database_numerics_round_trip_and_still_reproduce(self) -> None:
        row, snapshots = stored()
        mapping = feature_row_mapping(row)
        for name in FEATURE_VALUE_FIELDS:
            if mapping[name] is not None:
                mapping[name] = Decimal(f"{mapping[name]:.6f}")
        mapping["session_date"] = date.fromisoformat(row.session_date)
        mapping["computed_at"] = NOW

        parsed = feature_row_from_mapping(mapping)
        result = compute_trade_call(inputs(parsed, snapshots))

        self.assertEqual(parsed.session_date, row.session_date)
        self.assertEqual(
            result.payload["verification"]["calculation_reproducibility"], "PASS"
        )


class LiquidityTests(unittest.TestCase):
    def test_feed_default_threshold_and_iex_label(self) -> None:
        row, snapshots = stored("sip")
        result = compute_trade_call(inputs(row, snapshots))

        self.assertIn(
            "LIQUIDITY_BELOW_MINIMUM",
            result.payload["verification"]["blocked_reason_codes"],
        )
        self.assertIn(
            "SIP-derived", result.payload["verification"]["failed_items"][0]["issue"]
        )

        iex_row, iex_snapshots = stored("iex")
        iex = compute_trade_call(inputs(iex_row, iex_snapshots))
        self.assertNotIn(
            "LIQUIDITY_BELOW_MINIMUM",
            iex.payload["verification"]["blocked_reason_codes"],
        )
        risk = next(
            output
            for output in iex.payload["agent_outputs"]
            if output["role"] == "risk"
        )
        self.assertIn("LIQUIDITY_FEED_IEX", risk["reason_codes"])

    def test_explicit_dollar_volume_overrides_deprecated_share_volume(self) -> None:
        row, snapshots = stored("sip")
        parameters = TradeCallParameters(
            ticker="AAA", minimum_dollar_volume=1_000, minimum_liquidity=10**9
        )

        result = compute_trade_call(inputs(row, snapshots, parameters=parameters))

        self.assertNotIn(
            "LIQUIDITY_BELOW_MINIMUM",
            result.payload["verification"]["blocked_reason_codes"],
        )


class VerifierTests(unittest.TestCase):
    def test_missing_session_and_out_of_session_stale_quote(self) -> None:
        row, snapshots = stored()
        close = datetime(2026, 11, 9, 21, 0, tzinfo=UTC)
        stale_quote = LatestQuote(
            bid=row.close - 0.05,
            ask=row.close + 0.05,
            timestamp="2026-11-09T18:00:00Z",
            request_id="quote-req",
        )

        unknown = compute_trade_call(
            inputs(row, snapshots, session=SessionClock(None, None, False))
        )
        stale = compute_trade_call(
            inputs(
                row,
                snapshots,
                session=SessionClock(row.session_date, close, False),
                quote=stale_quote,
            )
        )

        self.assertIn(
            "MARKET_SESSION_UNKNOWN",
            unknown.payload["verification"]["blocked_reason_codes"],
        )
        self.assertIn(
            "QUOTE_STALE", stale.payload["verification"]["blocked_reason_codes"]
        )
        self.assertEqual(stale.retryable_fields, ["data_freshness"])

    def test_account_inputs_round_trip(self) -> None:
        original = account(position_quantity=12.5, position_as_of="2026-11-10T13:00Z")

        self.assertEqual(AccountInputs.from_payload(original.as_payload()), original)
        with self.assertRaises(ValueError):
            AccountInputs.from_payload({"risk_policy": {}})


if __name__ == "__main__":
    unittest.main()
