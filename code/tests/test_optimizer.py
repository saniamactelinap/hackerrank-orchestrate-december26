"""Unit tests for constraint filtering and budget optimization engine."""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal

from code.engine import optimize_allocations
from code.schemas import (
    AdLimit,
    CandidateEvaluation,
    MarketingRequest,
    MetricStatus,
    ObjectiveType,
    PrimaryMetricResult,
    ReservationQuote,
    SecondaryMetricResult,
    SecondaryOperator,
)


def _cand(
    ad_id: str,
    scope_id: str,
    spend: str,
    outcomes: int,
    cpo: str,
    scope_cap: str,
    ad_cap: str | None = None,
    can_fund: bool = True,
    quote: ReservationQuote | None = None,
) -> CandidateEvaluation:
    sp = Decimal(spend)
    eff = Decimal(outcomes) / sp if sp > 0 else None
    lim = (
        AdLimit("l1", scope_id, ad_id, Decimal(ad_cap), None, date(2026, 1, 1), date(2026, 1, 1), "")
        if ad_cap is not None
        else None
    )
    return CandidateEvaluation(
        ad_id=ad_id,
        scope_id=scope_id,
        scope_eligible=True,
        is_peer=False,
        delivery_ids=("d1",),
        spend_usd=sp,
        qualifying_outcomes=outcomes,
        primary=PrimaryMetricResult("cost_per_outcome", Decimal(cpo), "USD", MetricStatus.CONFIRMED, eff),
        secondary=SecondaryMetricResult("r", Decimal("3"), "percent", MetricStatus.CONFIRMED, SecondaryOperator.LTE, Decimal("10"), True, 3, 100),
        active_ad_limit=lim,
        effective_ad_cap_usd=Decimal(ad_cap) if ad_cap is not None else None,
        scope_cap_usd=Decimal(scope_cap),
        reservation_quote=quote,
        can_fund=can_fund,
    )


def _req(budget: str, obj: ObjectiveType = ObjectiveType.COST_PER_OUTCOME) -> MarketingRequest:
    return MarketingRequest(
        "c1", "camp_1", "q", date(2026, 6, 1), date(2026, 6, 3),
        Decimal(budget), obj, "ev", None, None, "r", SecondaryOperator.LTE, Decimal("10")
    )


class TestOptimizer(unittest.TestCase):
    def test_shared_scope_cap_and_multi_ad_spillover(self) -> None:
        # s1 has total scope cap 75; ad1 capped at 30, ad2 fills remaining 45; s2 capped at 89
        cands = [
            _cand("ad1", "s1", "58", 16, "3.62", "75", ad_cap="30"),
            _cand("ad2", "s2", "82", 18, "4.56", "89"),
            _cand("ad3", "s1", "73", 11, "6.64", "75"),
        ]
        allocs, unalloc = optimize_allocations(_req("200"), cands)
        self.assertEqual([(a.ad_variant_id, a.scope_id, a.allocation_usd) for a in allocs], [
            ("ad1", "s1", Decimal("30")),
            ("ad2", "s2", Decimal("89")),
            ("ad3", "s1", Decimal("45")),
        ])
        self.assertEqual(unalloc, Decimal("36"))
        self.assertEqual(sum(a.allocation_usd for a in allocs) + unalloc, Decimal("200"))

    def test_zero_budget_returns_empty_allocations(self) -> None:
        cands = [_cand("ad1", "s1", "50", 10, "5.00", "100")]
        allocs, unalloc = optimize_allocations(_req("0"), cands)
        self.assertEqual(allocs, ())
        self.assertEqual(unalloc, Decimal("0"))

    def test_mutually_exclusive_indivisible_reservation(self) -> None:
        q1 = ReservationQuote("ad1", "s1", Decimal("150"), True)
        q2 = ReservationQuote("ad2", "s1", Decimal("71"), True)
        c1 = CandidateEvaluation(
            "ad1", "s1", True, False, ("d1",), Decimal("100"), 20,
            PrimaryMetricResult("max_confirmed_outcomes", 30, "count", MetricStatus.PROJECTED, Decimal("0.2")),
            SecondaryMetricResult("r", Decimal("3"), "percent", MetricStatus.CONFIRMED, SecondaryOperator.LTE, Decimal("10"), True, 3, 100),
            None, Decimal("150"), Decimal("160"), q1, True
        )
        c2 = CandidateEvaluation(
            "ad2", "s1", True, False, ("d2",), Decimal("100"), 20,
            PrimaryMetricResult("max_confirmed_outcomes", 14, "count", MetricStatus.PROJECTED, Decimal("0.197")),
            SecondaryMetricResult("r", Decimal("3"), "percent", MetricStatus.CONFIRMED, SecondaryOperator.LTE, Decimal("10"), True, 3, 100),
            None, Decimal("71"), Decimal("160"), q2, True
        )
        allocs, unalloc = optimize_allocations(_req("160", ObjectiveType.MAX_CONFIRMED_OUTCOMES), [c1, c2])
        self.assertEqual(len(allocs), 1)
        self.assertEqual((allocs[0].ad_variant_id, allocs[0].allocation_usd), ("ad1", Decimal("150")))
        self.assertEqual(unalloc, Decimal("10"))


if __name__ == "__main__":
    unittest.main()
