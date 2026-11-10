import json
import logging
import unittest
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

from app.consumer import default_job_handlers
from app.holdings_review import (
    HoldingsReviewError,
    HoldingsReviewHandler,
    HoldingsReviewInputs,
    MemoryHoldingsReviewRepository,
    PolicyTarget,
    StoredTrailingStop,
    build_holdings_review_job,
    policy_targets,
)
from app.jobs import WorkerJobEnvelope, parse_worker_job
from app.market_calendar import MarketCalendar
from stakes_portfolio_rules import HoldingMarketData

ACCOUNT_ID = "account-1"
BROKER_A = "cfa-a"
BROKER_B = "cfa-b"


def _envelope(
    *,
    connected_account_id: str | None = BROKER_A,
    session_date: str | None = "2026-11-10",
) -> WorkerJobEnvelope:
    payload: dict[str, object] = {}
    if connected_account_id is not None:
        payload["connected_financial_account_id"] = connected_account_id
    if session_date is not None:
        payload["session_date"] = session_date
    return WorkerJobEnvelope(
        job_id="job-review-1",
        job_name="holdings_review",
        queue_name="stakes:holdings_review",
        platform_account_id=ACCOUNT_ID,
        requested_by_user_id="user-1",
        trace_id="trace-1",
        request_key="review-1",
        payload=payload,
        connected_financial_account_id=connected_account_id,
    )


def _fill(
    source_id: str,
    side: str,
    quantity: float,
    price: float,
    day: str,
    *,
    symbol: str = "AAPL",
) -> dict[str, object]:
    return {
        "source_id": source_id,
        "evidence_type": "fill",
        "provider_activity_type": "FILL",
        "connected_financial_account_id": "ignored",
        "source_timestamp": f"{day}T15:00:00Z",
        "symbol": symbol,
        "side": side,
        "quantity": quantity,
        "unit_price": price,
        "data_status": "fresh",
    }


def _snapshot(
    *,
    market_value: float,
    quantity: float,
    evidence: list[dict[str, object]] | None = None,
    evidence_status: str = "complete",
    freshness_status: str = "fresh",
    symbol: str = "AAPL",
) -> dict[str, object]:
    return {
        "as_of": "2026-11-10T21:30:00+00:00",
        "freshness_status": freshness_status,
        "reconciliation_status": "reconciled",
        "sync_status": "succeeded",
        "total_equity": 100_000,
        "cash_balance": 100_000 - market_value,
        "holdings": [
            {
                "holding_type": "stock",
                "symbol": symbol,
                "quantity": quantity,
                "market_value": market_value,
                "allocation_pct": market_value / 1_000,
                "data_status": "fresh",
            }
        ],
        "transaction_evidence_status": evidence_status,
        "transaction_evidence": evidence or [],
    }


def _market(**overrides: object) -> HoldingMarketData:
    values: dict[str, object] = {
        "session_date": "2026-11-10",
        "close": 100.0,
        "sma_20": 98.0,
        "sma_50": 95.0,
        "atr_14": 2.0,
        "relative_strength_percentile": 60.0,
        "data_status": "fresh",
    }
    values.update(overrides)
    return HoldingMarketData(**values)  # type: ignore[arg-type]


def _inputs(
    snapshot: dict[str, object],
    *,
    market: HoldingMarketData | None = None,
    household: dict[str, dict[str, object]] | None = None,
    target_pct: float | None = 10,
) -> HoldingsReviewInputs:
    return HoldingsReviewInputs(
        snapshot=snapshot,
        household_snapshots={BROKER_A: snapshot, **(household or {})},
        targets=(
            {"AAPL": PolicyTarget(target_pct, 5, ("strat-aapl-cash",))}
            if target_pct is not None
            else {}
        ),
        features={"AAPL": market or _market()},
        trailing_stops={},
    )


def _handler(
    repository: MemoryHoldingsReviewRepository,
    *,
    now: datetime = datetime(2026, 11, 10, 22, tzinfo=UTC),
) -> HoldingsReviewHandler:
    return HoldingsReviewHandler(repository=repository, now=lambda: now)


def _closes(
    start: str,
    end: str,
    value: float = 100.0,
    overrides: dict[str, float] | None = None,
) -> dict[str, dict[date, float]]:
    rows = {
        session.session_date: value
        for session in MarketCalendar().sessions_between(
            date.fromisoformat(start), date.fromisoformat(end)
        )
    }
    for day, close in (overrides or {}).items():
        rows[date.fromisoformat(day)] = close
    return {"AAPL": rows}


def _only_proposal(repository: MemoryHoldingsReviewRepository) -> dict:
    record = repository.records[-1]
    assert len(record.proposals) == 1
    return record.proposals[0]


LOTS = [
    _fill("f1", "buy", 50, 60, "2024-01-05"),
    _fill("f2", "buy", 50, 80, "2026-03-02"),
]


class _CountingCalendar:
    def __init__(self) -> None:
        self.calendar = MarketCalendar()
        self.sessions_between_calls = 0

    def sessions_between(self, start: date, end: date):
        self.sessions_between_calls += 1
        return self.calendar.sessions_between(start, end)

    def latest_completed_session(self, now: datetime, *, delay):
        return self.calendar.latest_completed_session(now, delay=delay)


class HoldingsReviewHandlerTests(unittest.TestCase):
    def test_inside_band_holding_holds_without_a_trade(self) -> None:
        repository = MemoryHoldingsReviewRepository(
            _inputs(_snapshot(market_value=10_000, quantity=100, evidence=LOTS))
        )

        result = _handler(repository)(_envelope())

        proposal = _only_proposal(repository)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["orders_submitted"], 0)
        self.assertEqual(proposal["state"], "HOLD")
        self.assertEqual(proposal["proposed_action"]["action"], "none")
        self.assertIsNone(proposal["tax_gate"])
        self.assertEqual((proposal["band_low"], proposal["band_high"]), (5.0, 15.0))
        self.assertIn("WITHIN_TOLERANCE_BAND", proposal["reason_codes"])
        self.assertEqual(proposal["trailing_stop"], 94.0)
        self.assertEqual(proposal["proposed_action"]["id"], "holdings_review-AAPL")
        self.assertIn("price_history_since_entry", proposal["missing_inputs"])

    def test_trailing_stop_raises_and_never_decreases_across_runs(self) -> None:
        recent_lots = [
            _fill("f1", "buy", 50, 60, "2026-10-01"),
            _fill("f2", "buy", 50, 80, "2026-10-15"),
        ]
        snapshot = _snapshot(market_value=10_000, quantity=100, evidence=recent_lots)
        repository = MemoryHoldingsReviewRepository(
            _inputs(snapshot),
            closes=_closes(
                "2026-10-01",
                "2026-11-12",
                overrides={"2026-11-11": 110.0, "2026-11-12": 101.0},
            ),
        )
        handler = _handler(repository, now=datetime(2026, 11, 13, 22, tzinfo=UTC))
        stops: list[float] = []
        states: list[str] = []
        for session, close, atr in (
            ("2026-11-10", 100.0, 2.0),
            ("2026-11-11", 110.0, 2.0),
            ("2026-11-12", 101.0, 5.0),
        ):
            repository.inputs = _inputs(
                snapshot,
                market=_market(
                    session_date=session, close=close, sma_20=close, atr_14=atr
                ),
            )
            handler(_envelope(session_date=session))
            proposal = _only_proposal(repository)
            stops.append(proposal["trailing_stop"])
            states.append(proposal["state"])

        self.assertEqual(stops, [94.0, 104.0, 104.0])
        self.assertEqual(states, ["HOLD", "RAISE_STOP", "HOLD"])
        stored = repository.trailing_stops[(ACCOUNT_ID, BROKER_A, "AAPL")]
        self.assertEqual(stored.trailing_stop, 104.0)
        self.assertEqual(stored.entry_date, date(2026, 10, 1))
        statuses = sorted(
            proposal["status"] for proposal in repository.proposals.values()
        )
        self.assertEqual(statuses, ["open", "superseded", "superseded"])

    def test_stop_does_not_drop_after_a_partial_sale(self) -> None:
        first_lots = [
            _fill("f1", "buy", 100, 60, "2026-10-01"),
            _fill("f2", "buy", 100, 80, "2026-10-15"),
        ]
        closes = _closes("2026-10-01", "2026-11-12", overrides={"2026-10-08": 120.0})
        repository = MemoryHoldingsReviewRepository(
            _inputs(
                _snapshot(market_value=20_000, quantity=200, evidence=first_lots),
                target_pct=20,
            ),
            closes=closes,
        )
        _handler(repository)(_envelope())
        self.assertEqual(_only_proposal(repository)["trailing_stop"], 114.0)

        after_sale = [*first_lots, _fill("f3", "sell", 100, 100, "2026-11-11")]
        repository.inputs = _inputs(
            _snapshot(market_value=10_500, quantity=100, evidence=after_sale),
            market=_market(session_date="2026-11-12", close=105.0, sma_20=105.0),
            target_pct=20,
        )
        _handler(repository, now=datetime(2026, 11, 12, 22, tzinfo=UTC))(
            _envelope(session_date="2026-11-12")
        )

        proposal = _only_proposal(repository)
        self.assertEqual(proposal["trailing_stop"], 114.0)
        stored = repository.trailing_stops[(ACCOUNT_ID, BROKER_A, "AAPL")]
        self.assertEqual(stored.trailing_stop, 114.0)
        self.assertEqual(stored.entry_date, date(2026, 10, 1))

    def test_reopened_position_restarts_the_stop(self) -> None:
        lots = [_fill("f1", "buy", 100, 60, "2026-10-01")]
        repository = MemoryHoldingsReviewRepository(
            _inputs(_snapshot(market_value=10_000, quantity=100, evidence=lots)),
            closes=_closes("2026-10-01", "2026-11-12", overrides={"2026-10-20": 150.0}),
        )
        _handler(repository)(_envelope())
        self.assertEqual(_only_proposal(repository)["trailing_stop"], 144.0)

        reopened = [
            *lots,
            _fill("f2", "sell", 100, 140, "2026-10-28"),
            _fill("f3", "buy", 100, 100, "2026-11-02"),
        ]
        repository.inputs = _inputs(
            _snapshot(market_value=10_000, quantity=100, evidence=reopened),
            market=_market(session_date="2026-11-12"),
        )
        _handler(repository, now=datetime(2026, 11, 12, 22, tzinfo=UTC))(
            _envelope(session_date="2026-11-12")
        )

        stored = repository.trailing_stops[(ACCOUNT_ID, BROKER_A, "AAPL")]
        self.assertEqual(stored.entry_date, date(2026, 11, 2))
        self.assertEqual(stored.trailing_stop, 94.0)

    def test_incomplete_price_history_reports_missing_and_no_raise(self) -> None:
        lots = [_fill("f1", "buy", 100, 60, "2026-10-01")]
        closes = _closes("2026-10-01", "2026-11-12")
        del closes["AAPL"][date(2026, 10, 15)]
        repository = MemoryHoldingsReviewRepository(
            _inputs(_snapshot(market_value=10_000, quantity=100, evidence=lots)),
            closes=closes,
        )
        repository.trailing_stops[(ACCOUNT_ID, BROKER_A, "AAPL")] = StoredTrailingStop(
            entry_date=date(2026, 10, 1), highest_close=90, trailing_stop=84
        )

        _handler(repository)(_envelope())

        proposal = _only_proposal(repository)
        self.assertEqual(proposal["state"], "HOLD")
        self.assertEqual(proposal["trailing_stop"], 94.0)
        self.assertNotIn("TRAILING_STOP_RAISED", proposal["reason_codes"])
        self.assertIn("price_history_since_entry", proposal["missing_inputs"])

    def test_stale_feature_rows_are_not_used_and_do_not_date_the_review(
        self,
    ) -> None:
        repository = MemoryHoldingsReviewRepository(
            _inputs(
                _snapshot(market_value=9_000, quantity=100, evidence=LOTS),
                market=_market(
                    session_date="2026-11-03",
                    close=90.0,
                    relative_strength_percentile=10.0,
                ),
            )
        )

        _handler(repository)(_envelope(session_date=None))

        record = repository.records[-1]
        proposal = _only_proposal(repository)
        self.assertEqual(record.session_date, date(2026, 11, 10))
        self.assertEqual(proposal["session_date"], "2026-11-10")
        self.assertEqual(proposal["state"], "HOLD")
        self.assertIn("MARKET_DATA_NOT_FRESH", proposal["reason_codes"])
        self.assertIn("market_daily_features", proposal["missing_inputs"])
        self.assertIsNone(proposal["trailing_stop"])
        self.assertEqual(record.trailing_stops, ())

    def test_previous_session_feature_row_is_stale(self) -> None:
        repository = MemoryHoldingsReviewRepository(
            _inputs(
                _snapshot(market_value=10_000, quantity=100, evidence=LOTS),
                market=_market(session_date="2026-11-09"),
            )
        )

        _handler(repository)(_envelope())

        self.assertIn(
            "market_daily_features", _only_proposal(repository)["missing_inputs"]
        )

    def test_future_session_is_skipped(self) -> None:
        repository = MemoryHoldingsReviewRepository(
            _inputs(_snapshot(market_value=10_000, quantity=100))
        )

        result = _handler(repository)(_envelope(session_date="2026-11-11"))

        self.assertEqual(result["reason_code"], "SESSION_NOT_COMPLETED")
        self.assertEqual(repository.records, [])

    def test_older_session_review_does_not_supersede_newer_proposals(self) -> None:
        snapshot = _snapshot(market_value=10_000, quantity=100, evidence=LOTS)
        repository = MemoryHoldingsReviewRepository(
            _inputs(snapshot, market=_market(session_date="2026-11-12"))
        )
        handler = _handler(repository, now=datetime(2026, 11, 12, 22, tzinfo=UTC))
        handler(_envelope(session_date="2026-11-12"))
        repository.inputs = _inputs(snapshot, market=_market(session_date="2026-11-10"))
        handler(_envelope(session_date="2026-11-10"))

        statuses = {
            proposal["session_date"]: proposal["status"]
            for proposal in repository.proposals.values()
        }
        self.assertEqual(statuses, {"2026-11-12": "open", "2026-11-10": "superseded"})

    def test_rerunning_an_older_session_keeps_it_superseded(self) -> None:
        snapshot = _snapshot(market_value=10_000, quantity=100, evidence=LOTS)
        repository = MemoryHoldingsReviewRepository()
        handler = _handler(repository, now=datetime(2026, 11, 12, 22, tzinfo=UTC))
        for session in ("2026-11-10", "2026-11-12", "2026-11-10"):
            repository.inputs = _inputs(snapshot, market=_market(session_date=session))
            handler(_envelope(session_date=session))

        statuses = {
            proposal["session_date"]: proposal["status"]
            for proposal in repository.proposals.values()
        }
        self.assertEqual(statuses, {"2026-11-12": "open", "2026-11-10": "superseded"})

    def test_later_entry_date_without_complete_evidence_keeps_the_stop(
        self,
    ) -> None:
        lots = [_fill("f1", "buy", 100, 60, "2026-10-01")]
        reopened = [
            *lots,
            _fill("f2", "sell", 100, 140, "2026-10-28"),
            _fill("f3", "buy", 100, 100, "2026-11-02"),
        ]
        for name, evidence, status, holding_quantity, missing in (
            ("partial coverage", reopened, "partial", 100, "activity_history"),
            ("quantity mismatch", reopened, "complete", 150, "tax_lots"),
        ):
            with self.subTest(name):
                repository = MemoryHoldingsReviewRepository(
                    _inputs(
                        _snapshot(market_value=10_000, quantity=100, evidence=lots)
                    ),
                    closes=_closes(
                        "2026-10-01", "2026-11-12", overrides={"2026-10-20": 150.0}
                    ),
                )
                _handler(repository)(_envelope())
                self.assertEqual(_only_proposal(repository)["trailing_stop"], 144.0)

                repository.inputs = _inputs(
                    _snapshot(
                        market_value=10_000,
                        quantity=holding_quantity,
                        evidence=evidence,
                        evidence_status=status,
                    ),
                    market=_market(session_date="2026-11-12"),
                )
                _handler(repository, now=datetime(2026, 11, 12, 22, tzinfo=UTC))(
                    _envelope(session_date="2026-11-12")
                )

                proposal = _only_proposal(repository)
                self.assertEqual(proposal["trailing_stop"], 144.0)
                self.assertIn(missing, proposal["missing_inputs"])
                stored = repository.trailing_stops[(ACCOUNT_ID, BROKER_A, "AAPL")]
                self.assertEqual(stored.trailing_stop, 144.0)
                self.assertEqual(stored.entry_date, date(2026, 10, 1))

    def test_calendar_sessions_are_fetched_once_per_review(self) -> None:
        def run(symbols: list[str]) -> int:
            calendar = _CountingCalendar()
            snapshot = _snapshot(market_value=10_000, quantity=100, evidence=[])
            snapshot["holdings"] = [
                {
                    "holding_type": "stock",
                    "symbol": symbol,
                    "quantity": 100,
                    "market_value": 10_000,
                    "allocation_pct": 10,
                    "data_status": "fresh",
                }
                for symbol in symbols
            ]
            snapshot["transaction_evidence"] = [
                _fill(f"f-{symbol}", "buy", 100, 60, "2026-10-01", symbol=symbol)
                for symbol in symbols
            ]
            inputs = _inputs(snapshot)
            repository = MemoryHoldingsReviewRepository(
                replace(
                    inputs,
                    features={symbol: _market() for symbol in symbols},
                )
            )
            HoldingsReviewHandler(
                repository=repository,
                calendar=calendar,  # type: ignore[arg-type]
                now=lambda: datetime(2026, 11, 10, 22, tzinfo=UTC),
            )(_envelope())
            self.assertEqual(len(repository.records[-1].proposals), len(symbols))
            return calendar.sessions_between_calls

        self.assertEqual(run(["AAPL"]), 2)
        self.assertEqual(run(["AAPL", "MSFT", "NVDA"]), 2)

    def test_action_ids_are_stable_per_symbol(self) -> None:
        snapshot = _snapshot(market_value=10_000, quantity=100, evidence=LOTS)
        snapshot["holdings"] = [
            *snapshot["holdings"],  # type: ignore[misc]
            {
                "holding_type": "stock",
                "symbol": "AAA",
                "quantity": 10,
                "market_value": 1_000,
                "allocation_pct": 1,
                "data_status": "fresh",
            },
        ]
        repository = MemoryHoldingsReviewRepository(_inputs(snapshot))

        _handler(repository)(_envelope())

        ids = {
            proposal["symbol"]: proposal["proposed_action"]["id"]
            for proposal in repository.records[-1].proposals
        }
        self.assertEqual(
            ids, {"AAA": "holdings_review-AAA", "AAPL": "holdings_review-AAPL"}
        )

    def test_overweight_holding_trims_to_band_edge_with_complete_tax_gate(
        self,
    ) -> None:
        repository = MemoryHoldingsReviewRepository(
            _inputs(
                _snapshot(
                    market_value=20_000,
                    quantity=200,
                    evidence=[
                        _fill("f1", "buy", 100, 60, "2024-01-05"),
                        _fill("f2", "buy", 100, 80, "2026-03-02"),
                    ],
                ),
                market=_market(sma_20=99.0),
            )
        )

        _handler(repository)(_envelope())

        proposal = _only_proposal(repository)
        self.assertEqual(proposal["state"], "TRIM")
        self.assertEqual(proposal["proposed_action"]["side"], "sell")
        self.assertEqual(proposal["proposed_action"]["notional"], 5_000)
        self.assertEqual(proposal["proposed_action"]["target_weight_pct"], 15.0)
        gate = proposal["tax_gate"]
        self.assertEqual(gate["status"], "complete")
        self.assertEqual(gate["action_id"], proposal["proposed_action"]["id"])
        self.assertEqual(gate["sale_quantity"], 50)
        self.assertEqual(gate["lots"][0]["source_id"], "f1")
        self.assertEqual(gate["lots"][0]["holding_period"], "long_term")
        self.assertEqual(gate["realized_gain_loss"]["long_term"], 2_000)

    def test_exit_with_missing_lot_history_is_conditional(self) -> None:
        repository = MemoryHoldingsReviewRepository(
            _inputs(
                _snapshot(
                    market_value=9_000,
                    quantity=100,
                    evidence=LOTS,
                    evidence_status="partial",
                ),
                market=_market(close=90.0, relative_strength_percentile=20.0),
            )
        )

        _handler(repository)(_envelope())

        proposal = _only_proposal(repository)
        self.assertEqual(proposal["state"], "EXIT")
        self.assertEqual(proposal["proposed_action"]["notional"], 9_000)
        self.assertEqual(proposal["tax_gate"]["status"], "conditional")
        self.assertIn("tax_lots", proposal["tax_gate"]["missing_inputs"])
        self.assertIn("tax_lots", proposal["missing_inputs"])

    def test_exit_flags_wash_sale_purchases_in_another_household_account(
        self,
    ) -> None:
        snapshot = _snapshot(
            market_value=9_000,
            quantity=100,
            evidence=[
                _fill("f1", "buy", 50, 120, "2025-01-05"),
                _fill("f2", "buy", 50, 120, "2025-02-05"),
            ],
        )
        other_account = {
            "transaction_evidence_status": "complete",
            "transaction_evidence": [_fill("b1", "buy", 5, 95, "2026-10-28")],
        }
        repository = MemoryHoldingsReviewRepository(
            _inputs(
                snapshot,
                market=_market(close=90.0, relative_strength_percentile=20.0),
                household={BROKER_B: other_account},
            )
        )

        _handler(repository)(_envelope())

        gate = _only_proposal(repository)["tax_gate"]
        self.assertEqual(gate["status"], "complete")
        self.assertIn("WASH_SALE_RISK", gate["reason_codes"])
        self.assertEqual(
            [
                purchase["connected_financial_account_id"]
                for purchase in gate["wash_sale"]["purchases"]
            ],
            [BROKER_B],
        )

    def test_holding_without_policy_target_reports_missing_target(self) -> None:
        repository = MemoryHoldingsReviewRepository(
            _inputs(
                _snapshot(market_value=10_000, quantity=100, evidence=LOTS),
                target_pct=None,
            )
        )

        _handler(repository)(_envelope())

        proposal = _only_proposal(repository)
        self.assertEqual(proposal["state"], "HOLD")
        self.assertIsNone(proposal["band_low"])
        self.assertIn("target_weight", proposal["missing_inputs"])

    def test_stale_portfolio_is_skipped_without_writing(self) -> None:
        repository = MemoryHoldingsReviewRepository(
            _inputs(
                _snapshot(market_value=10_000, quantity=100, freshness_status="stale")
            )
        )

        result = _handler(repository)(_envelope())

        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason_code"], "PORTFOLIO_DATA_NOT_ELIGIBLE")
        self.assertEqual(repository.records, [])

    def test_connected_account_is_required(self) -> None:
        repository = MemoryHoldingsReviewRepository(
            _inputs(_snapshot(market_value=10_000, quantity=100))
        )
        with self.assertRaises(HoldingsReviewError):
            _handler(repository)(_envelope(connected_account_id=None))

    def test_invalid_session_date_is_rejected(self) -> None:
        repository = MemoryHoldingsReviewRepository(
            _inputs(_snapshot(market_value=10_000, quantity=100))
        )
        with self.assertRaises(HoldingsReviewError):
            _handler(repository)(_envelope(session_date="11/10/2026"))

    def test_review_never_writes_orders(self) -> None:
        source = (
            Path(__file__).resolve().parents[1] / "app" / "holdings_review.py"
        ).read_text()
        self.assertNotIn("paper_orders", source)
        self.assertNotIn("submit", source.lower().replace("orders_submitted", ""))


class PolicyTargetTests(unittest.TestCase):
    def test_sums_executable_policies_and_keeps_widest_threshold(self) -> None:
        targets = policy_targets(
            [
                (
                    "strat-a",
                    "active",
                    {
                        "position_size_by_symbol": {"aapl": 10},
                        "execution_rules": {"rebalance": {"drift_threshold_pct": 5}},
                    },
                ),
                (
                    "strat-b",
                    "pilot",
                    {
                        "position_size_by_symbol": {"AAPL": 5, "MSFT": 20},
                        "execution_rules": {"rebalance": {"drift_threshold_pct": 8}},
                    },
                ),
                ("strat-c", "draft", {"position_size_by_symbol": {"AAPL": 50}}),
            ]
        )

        self.assertEqual(targets["AAPL"].target_pct, 15)
        self.assertEqual(targets["AAPL"].drift_threshold_pct, 8)
        self.assertEqual(targets["AAPL"].strategy_ids, ("strat-a", "strat-b"))
        self.assertEqual(targets["MSFT"].target_pct, 20)


class HoldingsReviewJobTests(unittest.TestCase):
    def test_job_envelope_parses_on_the_compute_queue(self) -> None:
        job = build_holdings_review_job(
            platform_account_id=ACCOUNT_ID,
            connected_financial_account_id=BROKER_A,
            requested_by_user_id="user-1",
            trace_id="trace-1",
            session_date=date(2026, 11, 10),
        )

        envelope = parse_worker_job(json.dumps(job))

        self.assertEqual(envelope.job_name, "holdings_review")
        self.assertEqual(envelope.connected_financial_account_id, BROKER_A)
        self.assertEqual(envelope.payload["session_date"], "2026-11-10")

    def test_handler_is_registered_only_when_injected(self) -> None:
        logger = logging.getLogger("holdings-review-tests")
        logger.disabled = True
        repository = MemoryHoldingsReviewRepository()

        self.assertNotIn("holdings_review", default_job_handlers(logger))
        handlers = default_job_handlers(
            logger, holdings_review_handler=_handler(repository)
        )
        self.assertIn("holdings_review", handlers)


if __name__ == "__main__":
    unittest.main()
