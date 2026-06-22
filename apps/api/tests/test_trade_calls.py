import unittest

from app.main import app
from app.schemas import CreateTradeCallRequest
from app.trade_calls import build_trade_call
from fastapi.testclient import TestClient

PLATFORM_ACCOUNT_ID = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"


class TradeCallTests(unittest.TestCase):
    def test_builds_verified_buy_call(self) -> None:
        result = build_trade_call(
            PLATFORM_ACCOUNT_ID,
            CreateTradeCallRequest(ticker="NVDA"),
        )

        self.assertEqual(result.final_call, "BUY_CALL")
        self.assertEqual(result.direction, "LONG")
        self.assertEqual(result.verification.status, "PASS")
        self.assertEqual(result.verification.failed_items, [])
        self.assertIsNotNone(result.entry_zone)
        self.assertIsNotNone(result.stop_loss)
        self.assertIsNotNone(result.risk_reward)
        self.assertGreaterEqual(result.risk_reward.rr_to_t2, 2)
        self.assertTrue(result.prompt_actions[0].enabled)
        self.assertIn("verifier", {output.role for output in result.agent_outputs})

    def test_sell_call_is_cash_exit_not_shorting(self) -> None:
        result = build_trade_call(
            PLATFORM_ACCOUNT_ID,
            CreateTradeCallRequest(ticker="SPY"),
        )

        self.assertEqual(result.final_call, "SELL_CALL")
        self.assertEqual(result.direction, "CASH")
        self.assertEqual(result.verification.status, "PASS")
        self.assertTrue(
            any(
                "Short exposure is not enabled" in note
                for note in result.contrary_thesis
            )
        )

    def test_no_trade_when_setup_is_not_actionable(self) -> None:
        result = build_trade_call(
            PLATFORM_ACCOUNT_ID,
            CreateTradeCallRequest(ticker="AAPL"),
        )

        self.assertEqual(result.final_call, "NO_TRADE")
        self.assertIsNone(result.direction)
        self.assertIsNone(result.entry_zone)
        self.assertEqual(result.targets, [])
        self.assertFalse(result.prompt_actions[0].enabled)
        self.assertIn(
            "TECHNICAL_SETUP_NOT_ACTIONABLE",
            result.verification.blocked_reason_codes,
        )

    def test_rejects_missing_market_data(self) -> None:
        result = build_trade_call(
            PLATFORM_ACCOUNT_ID,
            CreateTradeCallRequest(ticker="TLT"),
        )

        self.assertEqual(result.final_call, "DATA_REJECTED")
        self.assertEqual(result.verification.status, "FAIL")
        self.assertEqual(result.confidence_score, 0)
        self.assertFalse(result.prompt_actions[0].enabled)
        self.assertEqual(result.verification.failed_items[0].field, "market_data")

    def test_rejects_when_liquidity_threshold_fails(self) -> None:
        result = build_trade_call(
            PLATFORM_ACCOUNT_ID,
            CreateTradeCallRequest(ticker="NVDA", minimum_liquidity=10_000_000),
        )

        self.assertEqual(result.final_call, "DATA_REJECTED")
        self.assertEqual(result.verification.status, "FAIL")
        self.assertIn(
            "LIQUIDITY_BELOW_MINIMUM",
            result.verification.blocked_reason_codes,
        )
        self.assertEqual(result.verification.failed_items[0].field, "volume_today")

    def test_trade_call_api_create_list_and_detail(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        create_response = client.post(
            f"/accounts/{PLATFORM_ACCOUNT_ID}/trade-calls",
            json={"ticker": "NVDA"},
        )

        self.assertEqual(create_response.status_code, 201)
        created = create_response.json()
        self.assertEqual(created["final_call"], "BUY_CALL")
        self.assertEqual(created["verification"]["status"], "PASS")

        detail_response = client.get(
            f"/accounts/{PLATFORM_ACCOUNT_ID}/trade-calls/{created['run_id']}"
        )

        self.assertEqual(detail_response.status_code, 200)
        self.assertEqual(detail_response.json()["run_id"], created["run_id"])

        list_response = client.get(f"/accounts/{PLATFORM_ACCOUNT_ID}/trade-calls")

        self.assertEqual(list_response.status_code, 200)
        self.assertIn(
            created["run_id"],
            {trade_call["run_id"] for trade_call in list_response.json()},
        )
