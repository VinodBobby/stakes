import os
import unittest
from unittest.mock import Mock, patch

from app.health import check_worker_readiness


class WorkerHealthTests(unittest.TestCase):
    def test_worker_readiness_passes_with_redis_and_paper_credentials(self) -> None:
        redis_client = Mock()
        redis_client.ping.return_value = True

        with patch.dict(
            os.environ,
            {
                "ALPACA_PAPER_API_KEY": "paper-key",
                "ALPACA_PAPER_API_SECRET": "paper-secret",
            },
            clear=True,
        ), patch("app.health.redis.Redis.from_url", return_value=redis_client):
            is_ready, failures = check_worker_readiness()

        self.assertTrue(is_ready)
        self.assertEqual(failures, [])

    def test_worker_readiness_reports_missing_paper_credentials(self) -> None:
        redis_client = Mock()
        redis_client.ping.return_value = True

        with patch.dict(os.environ, {}, clear=True), patch(
            "app.health.redis.Redis.from_url",
            return_value=redis_client,
        ):
            is_ready, failures = check_worker_readiness()

        self.assertFalse(is_ready)
        self.assertEqual(
            failures,
            ["alpaca_paper_missing:ALPACA_PAPER_API_KEY,ALPACA_PAPER_API_SECRET"],
        )

    def test_legacy_static_flag_does_not_bypass_shared_readiness(self) -> None:
        redis_client = Mock()
        redis_client.ping.return_value = True

        with patch.dict(
            os.environ,
            {
                "ALPACA_USE_STATIC_DATA": "true",
                "STAKES_AUTH_MODE": "supabase",
                "STAKES_ENVIRONMENT": "shared",
                "STAKES_DEMO_MODE": "false",
            },
            clear=True,
        ), patch(
            "app.health.redis.Redis.from_url",
            return_value=redis_client,
        ):
            is_ready, failures = check_worker_readiness()

        self.assertFalse(is_ready)
        self.assertEqual(
            failures,
            ["alpaca_paper_missing:ALPACA_PAPER_API_KEY,ALPACA_PAPER_API_SECRET"],
        )
