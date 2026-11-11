import unittest
from dataclasses import replace

from stakes_market_signals.setups import (
    DEFAULT_SETUP_PARAMETERS,
    PLAN_STATES,
    PLAN_TRANSITIONS,
    PRE_OPEN_BELOW_INVALIDATION,
    PRE_OPEN_ENTERED_ENTRY_ZONE,
    PRE_OPEN_GAPPED_ABOVE_ENTRY_ZONE,
    PRE_OPEN_PLAN_EXPIRED,
    PRE_OPEN_REASON_CODES,
    pre_open_transition,
)

SESSION = "2026-11-10"
ENTRY_LOW = 100.0
ENTRY_HIGH = 102.0
INVALIDATION = 96.0
ATR = 2.0
GAP_LIMIT = ENTRY_HIGH + ATR


def transition(
    price: float | None,
    *,
    state: str = "WAITING",
    session_date: str = SESSION,
    valid_until: str = "2026-11-20",
    atr: float | None = ATR,
    **overrides,
):
    return pre_open_transition(
        state=state,
        session_date=session_date,
        entry_low=ENTRY_LOW,
        entry_high=ENTRY_HIGH,
        invalidation_price=INVALIDATION,
        valid_until=valid_until,
        price=price,
        atr=atr,
        **overrides,
    )


class PreOpenTransitionTests(unittest.TestCase):
    def test_closed_states_never_change(self) -> None:
        for state in sorted(set(PLAN_STATES) - {"WAITING", "ARMED"}):
            for price in (90.0, 101.0, 120.0):
                with self.subTest(state=state, price=price):
                    self.assertIsNone(
                        transition(price, state=state, valid_until="2026-11-01")
                    )

    def test_waiting_plan_arms_inside_the_zone_including_both_edges(self) -> None:
        for price in (ENTRY_LOW, 101.0, ENTRY_HIGH):
            with self.subTest(price=price):
                self.assertEqual(
                    transition(price), ("ARMED", PRE_OPEN_ENTERED_ENTRY_ZONE)
                )

    def test_waiting_plan_just_outside_the_zone_keeps_waiting(self) -> None:
        for price in (ENTRY_LOW - 0.01, ENTRY_HIGH + 0.01, GAP_LIMIT):
            with self.subTest(price=price):
                self.assertIsNone(transition(price))

    def test_armed_plan_is_not_moved_back_to_waiting_before_the_open(self) -> None:
        for price in (101.0, ENTRY_HIGH + 0.5, ENTRY_LOW - 0.5, INVALIDATION):
            with self.subTest(price=price):
                self.assertIsNone(transition(price, state="ARMED"))

    def test_gap_rule_abandons_only_strictly_above_one_atr(self) -> None:
        self.assertIsNone(transition(GAP_LIMIT))
        for state in ("WAITING", "ARMED"):
            with self.subTest(state=state):
                self.assertEqual(
                    transition(GAP_LIMIT + 0.01, state=state),
                    ("GAPPED_ABANDON", PRE_OPEN_GAPPED_ABOVE_ENTRY_ZONE),
                )

    def test_gap_rule_follows_the_setup_parameters(self) -> None:
        wide = replace(DEFAULT_SETUP_PARAMETERS, gap_max_atr=2.0)
        self.assertIsNone(transition(GAP_LIMIT + 0.01, parameters=wide))
        self.assertEqual(
            transition(ENTRY_HIGH + 2 * ATR + 0.01, parameters=wide)[0],
            "GAPPED_ABANDON",
        )

    def test_gap_rule_is_skipped_without_a_usable_atr(self) -> None:
        for atr in (None, 0.0):
            with self.subTest(atr=atr):
                self.assertIsNone(transition(GAP_LIMIT + 10, atr=atr))

    def test_invalidation_is_strictly_below_the_level(self) -> None:
        self.assertIsNone(transition(INVALIDATION))
        for state in ("WAITING", "ARMED"):
            with self.subTest(state=state):
                self.assertEqual(
                    transition(INVALIDATION - 0.01, state=state),
                    ("INVALIDATED", PRE_OPEN_BELOW_INVALIDATION),
                )

    def test_plan_expires_only_after_valid_until(self) -> None:
        self.assertIsNone(transition(103.0, valid_until=SESSION))
        self.assertEqual(
            transition(103.0, valid_until=SESSION, session_date="2026-11-11"),
            ("EXPIRED", PRE_OPEN_PLAN_EXPIRED),
        )

    def test_expiry_needs_no_quote(self) -> None:
        for state in ("WAITING", "ARMED"):
            with self.subTest(state=state):
                self.assertEqual(
                    transition(None, state=state, valid_until="2026-11-09"),
                    ("EXPIRED", PRE_OPEN_PLAN_EXPIRED),
                )
        self.assertIsNone(transition(None))
        self.assertIsNone(transition(None, state="ARMED"))

    def test_expired_plan_is_not_armed_inside_the_zone(self) -> None:
        self.assertEqual(
            transition(101.0, valid_until="2026-11-09"),
            ("EXPIRED", PRE_OPEN_PLAN_EXPIRED),
        )

    def test_rule_order_matches_the_session_evaluator(self) -> None:
        self.assertEqual(
            transition(GAP_LIMIT + 1, valid_until="2026-11-09")[0], "GAPPED_ABANDON"
        )
        self.assertEqual(
            transition(INVALIDATION - 1, valid_until="2026-11-09")[0], "INVALIDATED"
        )

    def test_every_result_is_a_documented_transition(self) -> None:
        cases = [
            (state, price, valid_until)
            for state in ("WAITING", "ARMED")
            for price in (None, 90.0, 96.0, 100.0, 103.0, 104.5)
            for valid_until in ("2026-11-09", SESSION)
        ]
        for state, price, valid_until in cases:
            result = transition(price, state=state, valid_until=valid_until)
            if result is not None:
                with self.subTest(state=state, price=price, valid_until=valid_until):
                    self.assertIn(result[0], PLAN_TRANSITIONS[state])
                    self.assertIn(result[1], PRE_OPEN_REASON_CODES)
                    self.assertIn(
                        result[0], {"ARMED", "GAPPED_ABANDON", "EXPIRED", "INVALIDATED"}
                    )


if __name__ == "__main__":
    unittest.main()
