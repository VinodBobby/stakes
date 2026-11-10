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
    parse_latest_quote,
    parse_timestamp,
    reject_trade_call,
    session_clock,
    trade_call_run_id,
    trade_call_session_date,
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


class QuoteParserTests(unittest.TestCase):
    def payload(self, **quote: object) -> dict[str, object]:
        return {"quotes": {"AAA": {"bp": 10.0, "ap": 10.1, **quote}}}

    def test_parses_quote_with_request_id(self) -> None:
        quote = parse_latest_quote(
            self.payload(t="2026-11-09T20:59:59.123456789Z"),
            symbol="AAA",
            feed="sip",
            request_id="req-1",
        )

        self.assertEqual((quote.bid, quote.ask, quote.feed), (10.0, 10.1, "sip"))
        self.assertEqual(quote.request_id, "req-1")

    def test_rejects_missing_timestamp_and_invalid_shapes(self) -> None:
        cases = [
            (self.payload(), "ALPACA_QUOTE_TIMESTAMP_MISSING"),
            (self.payload(t="yesterday"), "ALPACA_QUOTE_TIMESTAMP_INVALID"),
            ({"quotes": {}}, "ALPACA_QUOTE_NOT_FOUND"),
            ([], "ALPACA_QUOTE_RESPONSE_INVALID"),
            (
                {"quotes": {"AAA": {"bp": True, "ap": 1, "t": "2026-11-09T20:00:00Z"}}},
                "ALPACA_QUOTE_BID_ASK_MISSING",
            ),
        ]
        for payload, code in cases:
            with self.subTest(code=code), self.assertRaisesRegex(ValueError, code):
                parse_latest_quote(payload, symbol="AAA", feed="iex", request_id="r")

    def test_missing_request_id_fails_traceability_with_endpoint_fallback(
        self,
    ) -> None:
        row, snapshots = stored()
        quote = parse_latest_quote(
            {
                "quotes": {
                    "AAA": {
                        "bp": row.close - 0.05,
                        "ap": row.close + 0.05,
                        "t": NOW.isoformat(),
                    }
                }
            },
            symbol="AAA",
            feed="iex",
            request_id=None,
        )

        result = compute_trade_call(inputs(row, snapshots, quote=quote))

        bid_ask = next(
            source
            for source in result.payload["sources"]
            if source["field"] == "bid_ask"
        )
        self.assertEqual(bid_ask["url_or_feed_id"], "alpaca:/v2/stocks/quotes/latest")
        self.assertEqual(bid_ask["provider_request_ids"], [])
        self.assertEqual(result.payload["verification"]["source_traceability"], "FAIL")


class RunIdTests(unittest.TestCase):
    def test_run_id_uses_session_date_and_nonce_within_column_limit(self) -> None:
        account = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"

        run_id = trade_call_run_id(
            account, "GOOGL", session_date="2026-11-09", nonce="a1b2c3d4"
        )
        long_id = trade_call_run_id(
            "x" * 64, "GOOGL", session_date="2026-11-09", nonce="a1b2c3d4"
        )

        self.assertEqual(run_id, f"tc-{account}-googl-20261109-a1b2c3d4")
        self.assertLessEqual(len(run_id), 64)
        self.assertLessEqual(len(long_id), 64)
        self.assertTrue(long_id.endswith("-googl-20261109-a1b2c3d4"))

    def test_session_date_falls_back_to_eastern_date(self) -> None:
        late_evening = datetime(2026, 11, 11, 2, 0, tzinfo=UTC)

        self.assertEqual(
            trade_call_session_date(SessionClock(None, None, False), late_evening),
            "2026-11-10",
        )
        self.assertEqual(
            trade_call_session_date(SessionClock("2026-11-09", None, False), NOW),
            "2026-11-09",
        )


class LiquidityDataTests(unittest.TestCase):
    def test_missing_dollar_volume_fails_risk_rules(self) -> None:
        row, snapshots = build_stored_inputs(
            symbol="AAA",
            bars=bars(15),
            provider="ALPACA",
            feed="iex",
            provider_request_ids=["bars-req"],
            request_fingerprint="fp",
            computed_at=NOW,
        )

        result = compute_trade_call(inputs(row, snapshots))

        verification = result.payload["verification"]
        self.assertIsNone(row.value("avg_dollar_volume_20"))
        self.assertIn(
            "LIQUIDITY_DATA_UNAVAILABLE", verification["blocked_reason_codes"]
        )
        self.assertEqual(verification["risk_rules"], "FAIL")
        risk = next(
            output
            for output in result.payload["agent_outputs"]
            if output["role"] == "risk"
        )
        self.assertIn("LIQUIDITY_DATA_UNAVAILABLE", risk["reason_codes"])
        self.assertEqual(result.payload["final_call"], "NO_TRADE")


class RejectionTests(unittest.TestCase):
    def test_reject_trade_call_names_the_reason(self) -> None:
        row, snapshots = stored()

        result = reject_trade_call(
            inputs(row, snapshots), reason="DEMO_QUEUED_UNSUPPORTED", issue="demo"
        )

        self.assertEqual(result.payload["final_call"], "DATA_REJECTED")
        self.assertEqual(
            result.payload["verification"]["blocked_reason_codes"],
            ["DEMO_QUEUED_UNSUPPORTED"],
        )
        self.assertEqual(
            result.payload["verification"]["failed_items"][0]["issue"], "demo"
        )


if __name__ == "__main__":
    unittest.main()
