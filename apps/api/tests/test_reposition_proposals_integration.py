from __future__ import annotations

import os
import unittest
import uuid

import psycopg
from app.reposition_proposals import PostgresRepositionProposalStore
from psycopg.types.json import Jsonb

RUN_INTEGRATION = os.getenv("STAKES_RUN_INTEGRATION") == "1"


@unittest.skipUnless(
    RUN_INTEGRATION,
    "set STAKES_RUN_INTEGRATION=1 to run Postgres integration tests",
)
class PostgresRepositionProposalStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.database_url = os.environ["STAKES_TEST_DATABASE_URL"]
        suffix = uuid.uuid4().hex[:8]
        self.account_id = f"acct-rp-{suffix}"
        self.other_account_id = f"acct-rp-other-{suffix}"
        self.store = PostgresRepositionProposalStore(self.database_url)
        self._insert(f"rp-trim-{suffix}", self.account_id, "TRIM", "2026-11-10")
        self._insert(
            f"rp-old-{suffix}",
            self.account_id,
            "HOLD",
            "2026-11-09",
            status="superseded",
        )
        self._insert(
            f"rp-foreign-{suffix}", self.other_account_id, "TRIM", "2026-11-10"
        )
        self.trim_id = f"rp-trim-{suffix}"
        self.foreign_id = f"rp-foreign-{suffix}"

    def tearDown(self) -> None:
        with psycopg.connect(self.database_url, autocommit=True) as connection:
            connection.execute(
                "delete from reposition_proposals where platform_account_id = any(%s)",
                ([self.account_id, self.other_account_id],),
            )

    def test_list_get_and_status_filter_are_account_scoped(self) -> None:
        proposals = self.store.list(self.account_id)
        open_proposals = self.store.list(self.account_id, status="open")

        self.assertEqual(
            [proposal.session_date for proposal in proposals],
            ["2026-11-10", "2026-11-09"],
        )
        self.assertEqual(
            [proposal.proposal_id for proposal in open_proposals], [self.trim_id]
        )
        trim = self.store.get(self.account_id, self.trim_id)
        assert trim is not None
        self.assertEqual(trim.tax_gate.status if trim.tax_gate else None, "complete")
        self.assertEqual(trim.band_low, 5.0)
        self.assertIsNone(self.store.get(self.account_id, self.foreign_id))

    def test_record_preview_keeps_the_proposal_open(self) -> None:
        first = self.store.record_preview(self.account_id, self.trim_id, "op-1")
        second = self.store.record_preview(self.account_id, self.trim_id, "op-2")

        assert first is not None and second is not None
        self.assertEqual(second.status, "open")
        self.assertEqual(second.last_preview_id, "op-2")
        self.assertIsNone(
            self.store.record_preview(self.account_id, self.foreign_id, "op-x")
        )

    def test_sale_proposals_require_a_tax_gate(self) -> None:
        with self.assertRaises(psycopg.errors.CheckViolation):
            self._insert(
                f"rp-no-gate-{uuid.uuid4().hex[:8]}",
                self.account_id,
                "EXIT",
                "2026-11-10",
                tax_gate=None,
                symbol="MSFT",
            )

    def _insert(
        self,
        proposal_id: str,
        platform_account_id: str,
        state: str,
        session_date: str,
        *,
        status: str = "open",
        tax_gate: dict | None | str = "default",
        symbol: str = "AAPL",
    ) -> None:
        sale = state in {"EXIT", "TRIM"}
        gate = _tax_gate() if tax_gate == "default" and sale else None
        if tax_gate != "default":
            gate = tax_gate  # type: ignore[assignment]
        with psycopg.connect(self.database_url, autocommit=True) as connection:
            connection.execute(
                """
                insert into reposition_proposals (
                  id, platform_account_id, connected_financial_account_id,
                  review_id, session_date, symbol, state, current_weight,
                  target_weight, band_low, band_high, proposed_action,
                  trailing_stop, tax_gate, reason_codes, missing_inputs,
                  input_snapshot, status
                )
                values (
                  %s, %s, 'cfa-a', 'hr-1', %s, %s, %s, 20, 10, 5, 15, %s, 94,
                  %s, '[]', '[]', '{}', %s
                )
                """,
                (
                    proposal_id,
                    platform_account_id,
                    session_date,
                    symbol,
                    state,
                    Jsonb(
                        {
                            "id": f"holdings_review-{symbol}",
                            "role": "holdings_review",
                            "security": symbol,
                            "action": "sell" if sale else "none",
                            "side": "sell" if sale else None,
                            "notional": 5_000 if sale else None,
                            "target_weight_pct": 15 if sale else None,
                            "basis": "band_edge" if sale else "no_trade",
                            "reason_codes": [],
                            "requires_user_preview": True,
                        }
                    ),
                    Jsonb(gate) if gate is not None else None,
                    status,
                ),
            )


def _tax_gate() -> dict:
    return {
        "action_id": "holdings_review-AAPL",
        "status": "complete",
        "method": "FIFO",
        "symbol": "AAPL",
        "connected_financial_account_id": "cfa-a",
        "sale_date": "2026-11-10",
        "sale_quantity": 50,
        "sale_price": 100,
        "lots": [],
        "realized_gain_loss": None,
        "tax_estimate": {
            "status": "NOT_CONFIGURED",
            "amount": None,
            "reason_code": "TAX_RATES_NOT_SUPPLIED",
        },
        "wash_sale": {
            "window_start": "2026-10-11",
            "window_end": "2026-12-10",
            "loss_possible": False,
            "purchases": [],
        },
        "reason_codes": [],
        "missing_inputs": [],
        "open_questions": [],
    }


if __name__ == "__main__":
    unittest.main()
