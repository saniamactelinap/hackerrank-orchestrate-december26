"""Tests enforcing as_of temporal cutoffs across reports, limits, and A/B tests."""

from __future__ import annotations

import unittest
from datetime import date

from code.config import get_settings
from code.retrieval import EvidenceRetriever


class TestTemporalCutoffs(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.retriever = EvidenceRetriever(get_settings().paths)

    def test_outcome_snapshot_cutoff_no_future_leakage(self) -> None:
        # delivery_1000 has snapshot 140 on 2026-08-20 and reconciled 70 on 2026-08-28
        latest_early, _ = self.retriever.get_latest_outcome_reports(
            ["delivery_1000"], as_of=date(2026, 8, 25)
        )
        snap_early = latest_early[("delivery_1000", "verified_first_sandbox_campaign_published")]
        self.assertEqual(snap_early.count, 140)
        self.assertEqual(snap_early.reported_on, date(2026, 8, 20))

        latest_late, _ = self.retriever.get_latest_outcome_reports(
            ["delivery_1000"], as_of=date(2026, 8, 28)
        )
        snap_late = latest_late[("delivery_1000", "verified_first_sandbox_campaign_published")]
        self.assertEqual(snap_late.count, 70)
        self.assertEqual(snap_late.reported_on, date(2026, 8, 28))

    def test_pending_to_settled_secondary_cutoff(self) -> None:
        # delivery_04 has pending snapshot on 2026-06-05 (settles 2026-06-08) and settled on 2026-06-08
        early = self.retriever.get_latest_secondary_reports(["delivery_04"], as_of=date(2026, 6, 5))
        s_early = early[("delivery_04", "seven_day_uninstall_rate")]
        self.assertIsNone(s_early.numerator)
        self.assertTrue(s_early.is_pending)

        settled = self.retriever.get_latest_secondary_reports(["delivery_04"], as_of=date(2026, 6, 8))
        s_settled = settled[("delivery_04", "seven_day_uninstall_rate")]
        self.assertEqual(s_settled.numerator, 0)
        self.assertTrue(s_settled.is_confirmed)

    def test_ad_limits_require_both_reported_and_effective_on(self) -> None:
        # scope_1017 / ad_50:
        #   2026-12-11 (eff 12-11): 125.0
        #   2026-12-16 (eff 12-16): 0.0
        #   2026-12-17 (eff 12-21): 125.0 (reported early, NOT effective yet on 12-18!)
        active_dec18, _ = self.retriever.get_active_ad_limits(["scope_1017"], as_of=date(2026, 12, 18))
        lim_dec18 = active_dec18[("scope_1017", "ad_50")]
        self.assertEqual(float(lim_dec18.max_spend_usd), 0.0)
        self.assertEqual(lim_dec18.effective_on, date(2026, 12, 16))

        active_dec21, _ = self.retriever.get_active_ad_limits(["scope_1017"], as_of=date(2026, 12, 21))
        lim_dec21 = active_dec21[("scope_1017", "ad_50")]
        self.assertEqual(float(lim_dec21.max_spend_usd), 125.0)
        self.assertEqual(lim_dec21.effective_on, date(2026, 12, 21))

    def test_ab_tests_multi_delivery_arm_pooling(self) -> None:
        # ab-test_107 has arm_01 (1 delivery) and arm_02 (2 deliveries), reported 2026-03-27
        none_before = self.retriever.get_ab_tests_for_deliveries(["delivery_573"], as_of=date(2026, 3, 26))
        self.assertEqual(none_before, [])

        cmps = self.retriever.get_ab_tests_for_deliveries(["delivery_573"], as_of=date(2026, 3, 27))
        self.assertEqual(len(cmps), 1)
        self.assertEqual(cmps[0].comparison_id, "ab-test_107")
        self.assertEqual(len(cmps[0].arms[1].delivery_ids), 2)


if __name__ == "__main__":
    unittest.main()
