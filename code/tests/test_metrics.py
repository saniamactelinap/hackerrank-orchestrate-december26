"""Unit tests for Decimal metric precision, operators, pending states, and audit bounds."""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal

from code.engine import (
    compute_primary_metric,
    compute_secondary_metric,
    parse_question_unit_contributions,
    parse_worst_case_audit,
)
from code.schemas import (
    MarketingRequest,
    MetricStatus,
    ObjectiveType,
    OutcomeSnapshot,
    ReservationQuote,
    SecondaryOperator,
    SecondarySnapshot,
)


def _req(obj: ObjectiveType = ObjectiveType.COST_PER_OUTCOME, **kw) -> MarketingRequest:
    defaults = dict(
        case_id="test_case",
        campaign_id="campaign_01",
        question="Test",
        as_of=date(2026, 6, 1),
        decision_deadline=date(2026, 6, 3),
        budget_usd=Decimal("100"),
        objective=obj,
        success_event="order",
        outcome_value_usd=None,
        incentive_cost_usd=None,
        secondary_metric="return_rate",
        secondary_operator=SecondaryOperator.LTE,
        secondary_limit_pct=Decimal("10"),
    )
    defaults.update(kw)
    return MarketingRequest(**defaults)


class TestMetrics(unittest.TestCase):
    def test_cost_per_outcome_and_zero_outcomes_unavailable(self) -> None:
        snap_ok = OutcomeSnapshot("r1", "d1", "order", "outcome", 12, date(2026, 5, 30), None, None)
        res, cnt = compute_primary_metric(_req(), Decimal("72"), [snap_ok])
        self.assertEqual(cnt, 12)
        self.assertEqual(res.value, Decimal("6.00"))
        self.assertEqual(res.status, MetricStatus.CONFIRMED)

        snap_zero = OutcomeSnapshot("r2", "d1", "order", "outcome", 0, date(2026, 5, 30), None, None)
        res0, cnt0 = compute_primary_metric(_req(), Decimal("72"), [snap_zero])
        self.assertEqual(cnt0, 0)
        self.assertIsNone(res0.value)
        self.assertEqual(res0.status, MetricStatus.UNAVAILABLE)

    def test_secondary_lte_gte_and_pending_never_zero(self) -> None:
        s_pass = SecondarySnapshot("sr1", "d1", "rate", 1, 25, 7, date(2026, 5, 30), None)
        r_lte = compute_secondary_metric([s_pass], "rate", SecondaryOperator.LTE, Decimal("4"))
        self.assertEqual(r_lte.value, Decimal("4.00"))
        self.assertTrue(r_lte.meets_limit)

        s_share = SecondarySnapshot("sr2", "d2", "share", 89, 100, 3, date(2026, 5, 30), None)
        r_gte = compute_secondary_metric([s_share], "share", SecondaryOperator.GTE, Decimal("90"))
        self.assertEqual(r_gte.value, Decimal("89.00"))
        self.assertFalse(r_gte.meets_limit)

        s_pend = SecondarySnapshot("sr3", "d3", "rate", None, 28, 7, date(2026, 5, 30), date(2026, 6, 5))
        r_pend = compute_secondary_metric([s_pend], "rate", SecondaryOperator.LTE, Decimal("10"))
        self.assertIsNone(r_pend.value)
        self.assertEqual(r_pend.status, MetricStatus.PENDING)
        self.assertIsNone(r_pend.meets_limit)

    def test_worst_case_audit_bounds(self) -> None:
        q = (
            "It covers a fixed 100-checkout cohort: 98 have been adjudicated and two are unresolved. "
            "The audit handoff records 1 misroutes among the 98 adjudicated checkouts. "
            "Require the Spanish variant's worst-case rate to be at or below the 2% limit before spending today."
        )
        spec = parse_worst_case_audit(q)
        self.assertIsNotNone(spec)
        assert spec is not None
        self.assertEqual((spec.cohort_size, spec.adjudicated_hits, spec.unresolved_count), (100, 1, 2))
        s_pend = SecondarySnapshot("sr", "d", "misroute", None, 100, 3, date(2026, 10, 23), date(2026, 10, 26))
        sec = compute_secondary_metric([s_pend], "misroute", SecondaryOperator.LTE, Decimal("2"), audit_spec=spec)
        self.assertEqual(sec.best_case_pct, Decimal("1.00"))
        self.assertEqual(sec.worst_case_pct, Decimal("3.00"))
        self.assertEqual(sec.tolerable_additional_hits, 1)
        self.assertFalse(sec.meets_limit)

    def test_projected_net_value_reservation(self) -> None:
        req = _req(ObjectiveType.NET_VALUE, incentive_cost_usd=Decimal("0.55"))
        snap = OutcomeSnapshot("r1", "d1", "order", "outcome", 25, date(2026, 7, 10), None, None)
        quote = ReservationQuote("ad_101", "scope_340", Decimal("135"), True, Decimal("9.20"), True, "l1")
        res, _ = compute_primary_metric(req, Decimal("100"), [snap], reservation_quote=quote)
        # floor(135 * 25 / 100) = 33; 33 * (9.20 - 0.55) - 135 = 33 * 8.65 - 135 = 285.45 - 135 = 150.45
        self.assertEqual(res.status, MetricStatus.PROJECTED)
        self.assertEqual(res.value, Decimal("150.45"))

    def test_question_unit_contributions_respect_effective_date(self) -> None:
        q = "The signed contribution terms published and effective on 2026-12-15 are $22 per qualifying unit for ad_09 and $25 for ad_11."
        self.assertEqual(parse_question_unit_contributions(q, date(2026, 12, 14)), {})
        parsed = parse_question_unit_contributions(q, date(2026, 12, 16))
        self.assertEqual(parsed, {"ad_09": Decimal("22"), "ad_11": Decimal("25")})


if __name__ == "__main__":
    unittest.main()
