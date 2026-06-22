import unittest

from app.jobs import WorkerJobEnvelope
from app.trade_calls import (
    RetryableTradeCallVerificationError,
    VerifiedTradeCallPayloadError,
    build_verified_trade_call_job_result,
    is_verified_trade_call_job,
)


class VerifiedTradeCallWorkerTests(unittest.TestCase):
    def test_builds_verified_trade_call_job_result(self) -> None:
        envelope = _envelope(
            {
                "kind": "verified_trade_call",
                "run_id": "tc-platform-account-id-nvda-20260621",
                "ticker": "nvda",
                "timeframe": "swing",
                "strategy_type": "long_only",
                "minimum_rr": 2,
                "risk_per_trade_pct": 0.5,
                "max_spread_pct": 0.5,
                "minimum_liquidity": 1_000_000,
                "require_human_approval": True,
            }
        )

        result = build_verified_trade_call_job_result(envelope)

        self.assertTrue(is_verified_trade_call_job(envelope))
        self.assertEqual(result["kind"], "verified_trade_call")
        self.assertEqual(result["run_id"], "tc-platform-account-id-nvda-20260621")
        self.assertEqual(result["ticker"], "NVDA")
        self.assertEqual(result["status"], "validated")
        self.assertEqual(result["request"]["minimum_rr"], 2.0)
        self.assertEqual(result["result_summary"]["paper_execution"], "disabled")

    def test_rejects_invalid_ticker(self) -> None:
        envelope = _envelope(
            {
                "kind": "verified_trade_call",
                "run_id": "tc-platform-account-id-bad-20260621",
                "ticker": "BAD!",
                "timeframe": "swing",
                "strategy_type": "long_only",
                "minimum_rr": 2,
                "risk_per_trade_pct": 0.5,
                "max_spread_pct": 0.5,
                "minimum_liquidity": 1_000_000,
                "require_human_approval": True,
            }
        )

        with self.assertRaises(VerifiedTradeCallPayloadError):
            build_verified_trade_call_job_result(envelope)

    def test_retryable_verifier_fields_raise_retryable_error(self) -> None:
        envelope = _envelope(
            {
                "kind": "verified_trade_call",
                "run_id": "tc-platform-account-id-nvda-20260621",
                "ticker": "NVDA",
                "timeframe": "swing",
                "strategy_type": "long_only",
                "minimum_rr": 2,
                "risk_per_trade_pct": 0.5,
                "max_spread_pct": 0.5,
                "minimum_liquidity": 1_000_000,
                "require_human_approval": True,
                "retryable_verifier_fields": ["market_data"],
            }
        )

        with self.assertRaises(RetryableTradeCallVerificationError) as ctx:
            build_verified_trade_call_job_result(envelope)

        self.assertEqual(ctx.exception.fields, ["market_data"])

    def test_ignores_other_strategy_validation_jobs(self) -> None:
        envelope = _envelope({"kind": "strategy_schema"})

        self.assertFalse(is_verified_trade_call_job(envelope))


def _envelope(payload: dict[str, object]) -> WorkerJobEnvelope:
    return WorkerJobEnvelope(
        job_id="job-1",
        job_name="strategy_validation",
        queue_name="stakes:strategy_validation",
        platform_account_id="platform-account-id",
        requested_by_user_id="user-id",
        trace_id="trace-id",
        request_key="request-key",
        payload=payload,
    )
