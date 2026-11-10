import unittest
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import patch

import psycopg
from app.audit_events import list_audit_events
from app.main import app
from app.portfolio import PortfolioPosition, build_portfolio_snapshot
from app.reposition_proposals import (
    MemoryHoldingsReviewQueueProducer,
    PostgresRepositionProposalStore,
    _memory_reposition_proposal_store,
    latest_ingested_session,
)
from app.schemas import RepositionProposalResponse
from fastapi import HTTPException
from fastapi.testclient import TestClient

ACCOUNT_ID = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
OTHER_ACCOUNT_ID = "7e15af42-8e5c-471f-bb25-8ef38cdd6887"
MIGRATION = (
    Path(__file__).resolve().parents[1]
    / "migrations/versions/202611110001_add_reposition_proposals.py"
)


def _tax_gate(status: str = "complete", reason_codes: list[str] | None = None):
    return {
        "action_id": "holdings_review-1",
        "status": status,
        "method": "FIFO",
        "symbol": "AAPL",
        "connected_financial_account_id": "cfa-paper-lab",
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
            "loss_possible": True,
            "purchases": [],
        },
        "reason_codes": reason_codes or [],
        "missing_inputs": ["tax_lots"] if status == "conditional" else [],
        "open_questions": [],
    }


def _proposal(
    proposal_id: str,
    *,
    state: str = "TRIM",
    platform_account_id: str = ACCOUNT_ID,
    side: str | None = "sell",
    target_weight_pct: float | None = 15.0,
    tax_gate: dict | None = None,
    status: str = "open",
) -> RepositionProposalResponse:
    sale = state in {"EXIT", "TRIM"}
    return RepositionProposalResponse.model_validate(
        {
            "proposal_id": proposal_id,
            "platform_account_id": platform_account_id,
            "connected_financial_account_id": "cfa-paper-lab",
            "review_id": "hr-1",
            "session_date": "2026-11-10",
            "symbol": "AAPL",
            "state": state,
            "current_weight": 20.0,
            "target_weight": 10.0,
            "band_low": 5.0,
            "band_high": 15.0,
            "proposed_action": {
                "id": "holdings_review-1",
                "role": "holdings_review",
                "security": "AAPL",
                "action": side or "none",
                "side": side,
                "notional": 5_000 if side else None,
                "target_weight_pct": target_weight_pct,
                "basis": "band_edge" if side else "no_trade",
                "reason_codes": [],
                "requires_user_preview": True,
            },
            "trailing_stop": 94.0,
            "tax_gate": (tax_gate or _tax_gate()) if sale else None,
            "reason_codes": ["WEIGHT_ABOVE_BAND"]
            if sale
            else ["WITHIN_TOLERANCE_BAND"],
            "missing_inputs": [],
            "status": status,
            "created_at": "2026-11-10T22:00:00Z",
            "updated_at": "2026-11-10T22:00:00Z",
        }
    )


def _portfolio(aapl_value: float = 20_000):
    return build_portfolio_snapshot(
        platform_account_id=ACCOUNT_ID,
        connected_financial_account_id="cfa-paper-lab",
        provider_environment="paper",
        total_equity=100_000,
        cash_balance=100_000 - aapl_value,
        positions=[PortfolioPosition("AAPL", aapl_value / 100, aapl_value, 80)],
        broker_capabilities=["order_submit", "paper_trading"],
        as_of=datetime(2026, 11, 10, 21, 30, tzinfo=UTC),
    )


class RepositionProposalMigrationTests(unittest.TestCase):
    def test_migration_defines_account_scoped_tables_and_stop_guard(self) -> None:
        migration = MIGRATION.read_text()
        for expected in (
            'revision: str = "202611110001"',
            'down_revision: str | Sequence[str] | None = "202611100001"',
            '"reposition_proposals"',
            '"holding_trailing_stops"',
            '"platform_account_id", sa.String(length=64), nullable=False',
            "state in ('EXIT', 'TRIM', 'RAISE_STOP', 'ADD', 'HOLD')",
            "state not in ('EXIT', 'TRIM') or tax_gate is not null",
            "status in ('open', 'superseded', 'converted')",
            "trailing_stop cannot decrease",
            'op.drop_table("reposition_proposals")',
            'op.drop_table("holding_trailing_stops")',
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, migration)


class RepositionStalenessSourceTests(unittest.TestCase):
    def test_postgres_session_read_failure_fails_closed(self) -> None:
        store = PostgresRepositionProposalStore("postgresql://unused")
        with (
            patch.object(
                store,
                "_connect",
                side_effect=psycopg.OperationalError("database unavailable"),
            ),
            self.assertRaises(HTTPException) as raised,
        ):
            latest_ingested_session(store)

        self.assertEqual(raised.exception.status_code, 503)
        self.assertEqual(
            raised.exception.detail, "REPOSITION_STALENESS_CHECK_UNAVAILABLE"
        )

    def test_memory_store_has_no_session_source(self) -> None:
        self.assertIsNone(latest_ingested_session(_memory_reposition_proposal_store))


class RepositionProposalRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        _memory_reposition_proposal_store.clear()
        self.client = TestClient(
            app, headers={"Authorization": "Bearer local-test-token"}
        )
        self.latest_session = date(2026, 11, 10)
        for name, value in (
            ("market_today", lambda: date(2026, 11, 10)),
            ("latest_ingested_session", lambda _store: self.latest_session),
        ):
            patcher = patch(f"app.reposition_proposals.{name}", side_effect=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        _memory_reposition_proposal_store.clear()

    def test_lists_and_reads_proposals_for_the_account_only(self) -> None:
        _memory_reposition_proposal_store.upsert(_proposal("rp-1"))
        _memory_reposition_proposal_store.upsert(
            _proposal("rp-2", state="HOLD", side=None, target_weight_pct=None)
        )
        _memory_reposition_proposal_store.upsert(
            _proposal("rp-other", platform_account_id=OTHER_ACCOUNT_ID)
        )

        listed = self.client.get(f"/accounts/{ACCOUNT_ID}/reposition-proposals")
        detail = self.client.get(f"/accounts/{ACCOUNT_ID}/reposition-proposals/rp-1")
        foreign = self.client.get(
            f"/accounts/{ACCOUNT_ID}/reposition-proposals/rp-other"
        )

        self.assertEqual(listed.status_code, 200)
        self.assertEqual(
            sorted(item["proposal_id"] for item in listed.json()), ["rp-1", "rp-2"]
        )
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["tax_gate"]["method"], "FIFO")
        self.assertEqual(
            detail.json()["proposed_action"]["requires_user_preview"], True
        )
        self.assertEqual(foreign.status_code, 404)

    def test_filters_by_status(self) -> None:
        _memory_reposition_proposal_store.upsert(_proposal("rp-1"))
        _memory_reposition_proposal_store.upsert(
            _proposal("rp-old", status="superseded")
        )

        response = self.client.get(
            f"/accounts/{ACCOUNT_ID}/reposition-proposals",
            params={"status": "open"},
        )

        self.assertEqual([item["proposal_id"] for item in response.json()], ["rp-1"])

    def test_holdings_review_request_only_enqueues_the_job(self) -> None:
        producer = MemoryHoldingsReviewQueueProducer()
        with patch(
            "app.reposition_proposals.default_holdings_review_queue_producer",
            return_value=producer,
        ):
            response = self.client.post(
                f"/accounts/{ACCOUNT_ID}/holdings-reviews",
                json={
                    "connected_financial_account_id": "cfa-paper-lab",
                    "session_date": "2026-11-10",
                },
            )

        self.assertEqual(response.status_code, 202)
        body = response.json()
        self.assertEqual(body["status"], "queued")
        self.assertEqual(body["queue_name"], "stakes:holdings_review")
        self.assertEqual(len(producer.items), 1)
        queue_name, envelope = producer.items[0]
        self.assertEqual(queue_name, "stakes:holdings_review")
        self.assertEqual(envelope["job_name"], "holdings_review")
        self.assertEqual(envelope["platform_account_id"], ACCOUNT_ID)
        self.assertEqual(
            envelope["payload"],
            {
                "connected_financial_account_id": "cfa-paper-lab",
                "session_date": "2026-11-10",
            },
        )
        self.assertEqual(
            envelope["context"]["connected_financial_account_id"], "cfa-paper-lab"
        )
        self.assertEqual(_memory_reposition_proposal_store.proposals, {})

    def test_holdings_review_rejects_unknown_connected_account(self) -> None:
        producer = MemoryHoldingsReviewQueueProducer()
        with patch(
            "app.reposition_proposals.default_holdings_review_queue_producer",
            return_value=producer,
        ):
            response = self.client.post(
                f"/accounts/{ACCOUNT_ID}/holdings-reviews",
                json={"connected_financial_account_id": "cfa-missing"},
            )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(producer.items, [])

    def test_paper_preview_sells_to_band_edge_on_explicit_request(self) -> None:
        _memory_reposition_proposal_store.upsert(
            _proposal("rp-trim", target_weight_pct=8.0)
        )
        portfolio = _portfolio(aapl_value=9_000)
        with (
            patch(
                "app.reposition_proposals.get_current_portfolio",
                return_value=portfolio,
            ),
            patch(
                "app.order_previews.list_portfolio_snapshots",
                return_value=[portfolio],
            ),
        ):
            response = self.client.post(
                f"/accounts/{ACCOUNT_ID}/reposition-proposals/rp-trim/paper-preview"
            )
            again = self.client.post(
                f"/accounts/{ACCOUNT_ID}/reposition-proposals/rp-trim/paper-preview"
            )

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        preview = body["preview"]
        self.assertEqual(preview["side"], "sell")
        self.assertEqual(preview["estimated_notional"], 1_000)
        self.assertEqual(preview["projected_allocation"]["target_allocation_pct"], 8)
        self.assertFalse(preview["submitted"])
        self.assertEqual(preview["status"], "approved", preview["rejection_reasons"])
        self.assertEqual(body["proposal"]["status"], "open")
        self.assertEqual(body["proposal"]["last_preview_id"], preview["preview_id"])
        self.assertEqual(body["tax_gate_status"], "complete")
        audits = list_audit_events(ACCOUNT_ID, action="order_preview.created")
        self.assertIn("REPOSITION_PROPOSAL_PREVIEW", audits[-1].reason_codes)

        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json()["proposal"]["status"], "open")

    def test_superseded_proposal_cannot_be_previewed(self) -> None:
        _memory_reposition_proposal_store.upsert(
            _proposal("rp-old", status="superseded")
        )

        response = self.client.post(
            f"/accounts/{ACCOUNT_ID}/reposition-proposals/rp-old/paper-preview"
        )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"], "REPOSITION_PROPOSAL_NOT_OPEN")

    def test_proposal_from_an_older_session_is_stale(self) -> None:
        _memory_reposition_proposal_store.upsert(_proposal("rp-trim"))
        for latest_session, reason in (
            (date(2026, 11, 11), "newer session ingested"),
            (None, "within age but no session source"),
        ):
            with self.subTest(reason=reason):
                self.latest_session = latest_session
                with patch(
                    "app.reposition_proposals.market_today",
                    return_value=date(2026, 11, 11)
                    if latest_session
                    else date(2026, 11, 20),
                ):
                    response = self.client.post(
                        f"/accounts/{ACCOUNT_ID}/reposition-proposals/rp-trim"
                        "/paper-preview"
                    )

                self.assertEqual(response.status_code, 409)
                self.assertEqual(response.json()["detail"], "REPOSITION_PROPOSAL_STALE")

    def test_paper_preview_exit_sells_whole_position_and_reports_tax_warnings(
        self,
    ) -> None:
        _memory_reposition_proposal_store.upsert(
            _proposal(
                "rp-exit",
                state="EXIT",
                target_weight_pct=0.0,
                tax_gate=_tax_gate("conditional", ["WASH_SALE_RISK"]),
            )
        )
        with patch(
            "app.reposition_proposals.get_current_portfolio",
            return_value=_portfolio(),
        ):
            response = self.client.post(
                f"/accounts/{ACCOUNT_ID}/reposition-proposals/rp-exit/paper-preview"
            )

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["preview"]["side"], "sell")
        self.assertEqual(body["preview"]["estimated_notional"], 20_000)
        self.assertEqual(body["tax_gate_status"], "conditional")
        self.assertEqual(body["warnings"], ["TAX_GATE_CONDITIONAL", "WASH_SALE_RISK"])

    def test_hold_proposal_cannot_become_a_preview(self) -> None:
        _memory_reposition_proposal_store.upsert(
            _proposal("rp-hold", state="HOLD", side=None, target_weight_pct=None)
        )

        response = self.client.post(
            f"/accounts/{ACCOUNT_ID}/reposition-proposals/rp-hold/paper-preview"
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            response.json()["detail"], "REPOSITION_PROPOSAL_NOT_ACTIONABLE"
        )

    def test_stale_proposal_is_rejected_when_the_side_flips(self) -> None:
        _memory_reposition_proposal_store.upsert(_proposal("rp-stale"))
        with patch(
            "app.reposition_proposals.get_current_portfolio",
            return_value=_portfolio(aapl_value=8_000),
        ):
            response = self.client.post(
                f"/accounts/{ACCOUNT_ID}/reposition-proposals/rp-stale/paper-preview"
            )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"], "REPOSITION_PROPOSAL_STALE")
        self.assertEqual(
            _memory_reposition_proposal_store.proposals["rp-stale"].status, "open"
        )


if __name__ == "__main__":
    unittest.main()
