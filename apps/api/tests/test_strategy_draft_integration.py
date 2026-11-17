import os
import unittest
import uuid

from app.schemas import CreateSingleStockStrategyRequest
from app.strategies import build_strategy_version
from app.strategy_lifecycle import (
    PostgresStrategyPolicyRepository,
    register_strategy_policy,
    update_strategy_draft,
)
from fastapi import HTTPException


@unittest.skipUnless(os.getenv("STAKES_RUN_INTEGRATION") == "1", "integration only")
class StrategyDraftPersistenceIntegrationTests(unittest.TestCase):
    def test_draft_revision_is_persisted_and_checks_prior_state(self) -> None:
        account_id = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        repository = PostgresStrategyPolicyRepository(
            os.environ["STAKES_TEST_DATABASE_URL"]
        )
        request = CreateSingleStockStrategyRequest(
            name=f"Draft integration {uuid.uuid4().hex[:8]}",
            symbol="AAPL",
            cash_buffer_pct=5,
            max_stock_allocation_pct=90,
            thesis="Original thesis",
        )
        version = build_strategy_version(account_id, request)
        original = register_strategy_policy(
            account_id,
            version,
            request,
            owner_user_id="author",
            repository=repository,
        )
        changed = request.model_copy(
            update={"thesis": "Revised thesis", "entry_moving_average_days": 35}
        )
        updated = update_strategy_draft(
            account_id,
            version.strategy_id,
            changed,
            expected_policy_version=1,
            actor_user_id="editor",
            repository=repository,
        )
        stored = repository.get(account_id, version.strategy_id)
        self.assertEqual(stored.draft_request.thesis, "Revised thesis")
        self.assertEqual(stored.owner_user_id, "author")
        self.assertEqual(stored.execution_rules.entry.moving_average_days, 35)
        self.assertIsNone(repository.get("another-account", version.strategy_id))
        self.assertEqual(
            len(repository.list_events(account_id, version.strategy_id)), 2
        )
        with self.assertRaises(HTTPException) as conflict:
            repository.save(
                updated, updated.approval_history[-1], expected_previous=original
            )
        self.assertEqual(conflict.exception.status_code, 409)
        self.assertEqual(conflict.exception.detail, "STRATEGY_DRAFT_CONFLICT")
