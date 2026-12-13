"""Tests for A/B comparison arm pooling, confounding detection, pending states, and test feasibility."""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal

from code.config import get_settings
from code.data import load_marketing_requests
from code.engine import analyze_ab_comparison, evaluate_proposed_test_feasibility
from code.retrieval import EvidenceRetriever
from code.schemas import (
    ABTestArm,
    ABTestComparison,
    AdLimit,
    CaseEvidenceBundle,
    CaseScope,
    CreativeAsset,
    DeliveryRecord,
    MarketingRequest,
    MetricStatus,
    ObjectiveType,
    OutcomeSnapshot,
    SecondaryOperator,
    SecondarySnapshot,
)


class TestABComparisonsAndFeasibility(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.settings = get_settings()
        cls.retriever = EvidenceRetriever(cls.settings.paths)

    def test_multi_delivery_arm_pooling_from_sqlite(self) -> None:
        # ab-test_107 has 1 delivery in arm_01 and 2 deliveries in arm_02
        as_of = date(2026, 3, 27)
        cmps = self.retriever.get_ab_tests_for_deliveries(["delivery_573"], as_of=as_of)
        self.assertEqual(len(cmps), 1)
        cmp = cmps[0]
        dids = [d for arm in cmp.arms for d in arm.delivery_ids]
        d_map = self.retriever.get_deliveries_by_ids(dids, as_of=as_of)
        sc_map = self.retriever.get_scopes_by_ids([d.scope_id for d in d_map.values()])
        ads_map = self.retriever.get_ads_by_ids([d.ad_id for d in d_map.values()])
        out_map, fun_map = self.retriever.get_latest_outcome_reports(dids, as_of=as_of)
        sec_map = self.retriever.get_latest_secondary_reports(dids, as_of=as_of)

        # Infer event and metric dynamically from the fetched reports
        ev = next(k[1] for k in out_map.keys() if out_map[k].stage == "outcome")
        met = next(k[1] for k in sec_map.keys())
        req = MarketingRequest(
            "t_pool", "campaign_09", "test", as_of, date(2026, 3, 30),
            Decimal("100"), ObjectiveType.COST_PER_OUTCOME, ev, None, None,
            met, SecondaryOperator.LTE, Decimal("10"),
        )
        bundle = CaseEvidenceBundle(
            request=req, brief=None, scopes=tuple(sc_map.values()),
            deliveries_by_scope={}, latest_outcomes=out_map, all_funnel_snapshots=fun_map,
            latest_secondaries=sec_map, active_ad_limits={}, ad_limit_history={},
            ads=ads_map, ab_tests=(cmp,), video_segments_by_delivery={},
            referenced_peer_deliveries={}, campaign_peer_deliveries=(),
            all_deliveries_by_id=d_map, scopes_by_id=sc_map,
        )
        analyzed = analyze_ab_comparison(cmp, bundle)
        self.assertEqual(len(analyzed.arms), 2)
        self.assertEqual(len(analyzed.arms[1].delivery_ids), 2)
        self.assertTrue(analyzed.arms[1].pooling_valid)
        self.assertGreater(analyzed.arms[1].spend_usd, Decimal("0"))

    def test_controlled_vs_confounded_comparisons(self) -> None:
        # Clean single-factor comparison: ab-test_01 (video vs text only, all else fixed)
        as_of_clean = date(2026, 6, 5)
        cmps_clean = self.retriever.get_ab_tests_for_deliveries(["delivery_01"], as_of=as_of_clean)
        dids_clean = [d for arm in cmps_clean[0].arms for d in arm.delivery_ids]
        d_map = self.retriever.get_deliveries_by_ids(dids_clean, as_of=as_of_clean)
        sc_map = self.retriever.get_scopes_by_ids([d.scope_id for d in d_map.values()])
        ads_map = self.retriever.get_ads_by_ids([d.ad_id for d in d_map.values()])
        out_map, fun_map = self.retriever.get_latest_outcome_reports(dids_clean, as_of=as_of_clean)
        sec_map = self.retriever.get_latest_secondary_reports(dids_clean, as_of=as_of_clean)
        req_clean = MarketingRequest(
            "t_clean", "campaign_03", "test", as_of_clean, date(2026, 6, 7),
            Decimal("180"), ObjectiveType.COST_PER_OUTCOME, "first_fulfilled_attributed_app_order",
            None, None, "seven_day_uninstall_rate", SecondaryOperator.LTE, Decimal("10"),
        )
        b_clean = CaseEvidenceBundle(
            request=req_clean, brief=None, scopes=tuple(sc_map.values()),
            deliveries_by_scope={}, latest_outcomes=out_map, all_funnel_snapshots=fun_map,
            latest_secondaries=sec_map, active_ad_limits={}, ad_limit_history={},
            ads=ads_map, ab_tests=tuple(cmps_clean), video_segments_by_delivery={},
            referenced_peer_deliveries={}, campaign_peer_deliveries=(),
            all_deliveries_by_id=d_map, scopes_by_id=sc_map,
        )
        res_clean = analyze_ab_comparison(cmps_clean[0], b_clean)
        self.assertFalse(res_clean.is_confounded)

        # Confounded comparison: ab-test_127 (presentation + CTA difference)
        as_of_conf = date(2026, 12, 1)
        cmps_conf = self.retriever.get_ab_tests_for_deliveries(["delivery_2018"], as_of=as_of_conf)
        dids_conf = [d for arm in cmps_conf[0].arms for d in arm.delivery_ids]
        dc_map = self.retriever.get_deliveries_by_ids(dids_conf, as_of=as_of_conf)
        scc_map = self.retriever.get_scopes_by_ids([d.scope_id for d in dc_map.values()])
        adsc_map = self.retriever.get_ads_by_ids([d.ad_id for d in dc_map.values()])
        outc_map, func_map = self.retriever.get_latest_outcome_reports(dids_conf, as_of=as_of_conf)
        secc_map = self.retriever.get_latest_secondary_reports(dids_conf, as_of=as_of_conf)
        vseg_map = self.retriever.get_video_segments(dids_conf, as_of=as_of_conf)
        ev_c = next(k[1] for k in outc_map.keys() if outc_map[k].stage == "outcome")
        met_c = next(k[1] for k in secc_map.keys())
        req_conf = MarketingRequest(
            "t_conf", "campaign_06", "test", as_of_conf, date(2026, 12, 5),
            Decimal("150"), ObjectiveType.COST_PER_OUTCOME, ev_c, None, None,
            met_c, SecondaryOperator.LTE, Decimal("10"),
        )
        b_conf = CaseEvidenceBundle(
            request=req_conf, brief=None, scopes=tuple(scc_map.values()),
            deliveries_by_scope={}, latest_outcomes=outc_map, all_funnel_snapshots=func_map,
            latest_secondaries=secc_map, active_ad_limits={}, ad_limit_history={},
            ads=adsc_map, ab_tests=tuple(cmps_conf), video_segments_by_delivery=vseg_map,
            referenced_peer_deliveries={}, campaign_peer_deliveries=(),
            all_deliveries_by_id=dc_map, scopes_by_id=scc_map,
        )
        res_conf = analyze_ab_comparison(cmps_conf[0], b_conf)
        self.assertTrue(res_conf.is_confounded)
        self.assertIn("Confounded comparison", res_conf.causal_scope_note)

    def test_pending_experiment_preserves_pending_state(self) -> None:
        as_of = date(2026, 6, 5)
        req = MarketingRequest(
            "t_pend", "campaign_01", "test", as_of, date(2026, 6, 8),
            Decimal("100"), ObjectiveType.COST_PER_OUTCOME, "ev", None, None,
            "rate", SecondaryOperator.LTE, Decimal("10"),
        )
        sc = CaseScope("s1", "t_pend", "US", "East", "all", "FB", "feed", "mob", "iOS", "en", "18+", True, Decimal("100"))
        d1 = DeliveryRecord("d1", "s1", date(2026, 6, 1), 1000, 50, 60, None, Decimal("50"), "a1")
        d2 = DeliveryRecord("d2", "s1", date(2026, 6, 1), 1000, 50, 60, None, Decimal("50"), "a2")
        a1 = CreativeAsset("a1", "campaign_01", "copy1", "Shop", (), "campaign", "B")
        a2 = CreativeAsset("a2", "campaign_01", "copy2", "Shop", (), "campaign", "B")
        cmp = ABTestComparison(
            "cmp_pend",
            (
                ABTestArm("cmp_pend", "arm_01", ("d1",), "rand", "ctrl", "all", as_of),
                ABTestArm("cmp_pend", "arm_02", ("d2",), "rand", "treat", "all", as_of),
            ),
            as_of,
        )
        bundle = CaseEvidenceBundle(
            request=req, brief=None, scopes=(sc,), deliveries_by_scope={"s1": (d1, d2)},
            latest_outcomes={
                ("d1", "ev"): OutcomeSnapshot("or1", "d1", "ev", "outcome", 10, date(2026, 6, 4), None, None),
                ("d2", "ev"): OutcomeSnapshot("or2", "d2", "ev", "outcome", None, date(2026, 6, 4), date(2026, 6, 8), None),
            },
            all_funnel_snapshots={},
            latest_secondaries={
                ("d1", "rate"): SecondarySnapshot("sr1", "d1", "rate", 1, 20, 3, date(2026, 6, 4), None),
                ("d2", "rate"): SecondarySnapshot("sr2", "d2", "rate", None, 20, 3, date(2026, 6, 4), date(2026, 6, 8)),
            },
            active_ad_limits={}, ad_limit_history={}, ads={"a1": a1, "a2": a2},
            ab_tests=(cmp,), video_segments_by_delivery={},
            referenced_peer_deliveries={}, campaign_peer_deliveries=(),
            all_deliveries_by_id={"d1": d1, "d2": d2}, scopes_by_id={"s1": sc},
        )
        analyzed = analyze_ab_comparison(cmp, bundle)
        self.assertTrue(analyzed.has_pending_evidence)
        self.assertEqual(analyzed.arms[1].primary.status, MetricStatus.PENDING)
        self.assertIsNone(analyzed.arms[1].primary.value)
        self.assertEqual(analyzed.arms[1].secondary.status, MetricStatus.PENDING)
        self.assertIsNone(analyzed.arms[1].secondary.meets_limit)

    def test_proposed_test_budget_capacity_and_deadline_feasibility(self) -> None:
        req = MarketingRequest(
            "t_feas",
            "campaign_08",
            "Approve rollout then check whether the balance can buy the test and meet the January 31 result deadline.",
            date(2026, 1, 27),
            date(2026, 1, 30),
            Decimal("160"),
            ObjectiveType.COST_PER_OUTCOME,
            "ev",
            None,
            None,
            "rate",
            SecondaryOperator.LTE,
            Decimal("10"),
        )
        lim = AdLimit(
            "lim_test",
            "s1",
            "a1",
            Decimal("81"),
            None,
            date(2026, 1, 26),
            date(2026, 1, 26),
            (
                "The separate New York test slot is January 28. "
                "The agreed media floor is $22 for each arm and the experiment readout setup is $6 once. "
                "Each arm must book 15 distinct eligible recipients, with 34 available per arm in total "
                "and 18 assigned per arm per day. Allow two days after delivery for fulfillment and eligibility reports."
            ),
        )
        # Case A: $60 unallocated -> fits $50 cost, 1 delivery + 2 review days = Jan 31 -> fits deadline
        feas_ok = evaluate_proposed_test_feasibility(req, Decimal("60"), active_limits=(lim,))
        self.assertEqual(feas_ok.estimated_cost_usd, Decimal("50"))
        self.assertTrue(feas_ok.fits_budget)
        self.assertEqual(feas_ok.shortfall_usd, Decimal("0"))
        self.assertTrue(feas_ok.capacity_sufficient)
        self.assertEqual(feas_ok.delivery_days, 1)
        self.assertEqual(feas_ok.review_window_days, 2)
        self.assertEqual(feas_ok.projected_result_date, date(2026, 1, 31))
        self.assertTrue(feas_ok.fits_deadline)

        # Case B: $30 unallocated -> $20 shortfall
        feas_short = evaluate_proposed_test_feasibility(req, Decimal("30"), active_limits=(lim,))
        self.assertFalse(feas_short.fits_budget)
        self.assertEqual(feas_short.shortfall_usd, Decimal("20"))

    def test_incompatible_arm_deliveries_rejected_from_pooling(self) -> None:
        # ab-test_219 (reported 2026-06-05) pools scope_137 (assigned iPhone cohort) with scope_139 (open prospecting) in arm_02
        as_of = date(2026, 6, 6)
        cmps = self.retriever.get_ab_tests_for_deliveries(["delivery_539"], as_of=as_of)
        self.assertEqual(len(cmps), 1)
        cmp = cmps[0]
        dids = [d for arm in cmp.arms for d in arm.delivery_ids]
        d_map = self.retriever.get_deliveries_by_ids(dids, as_of=as_of)
        sc_map = self.retriever.get_scopes_by_ids([d.scope_id for d in d_map.values()])
        ads_map = self.retriever.get_ads_by_ids([d.ad_id for d in d_map.values()])
        out_map, fun_map = self.retriever.get_latest_outcome_reports(dids, as_of=as_of)
        sec_map = self.retriever.get_latest_secondary_reports(dids, as_of=as_of)
        ev = next(k[1] for k in out_map.keys() if out_map[k].stage == "outcome")
        met = next(k[1] for k in sec_map.keys())
        req = MarketingRequest(
            "t_incompat", "campaign_03", "test", as_of, date(2026, 6, 4),
            Decimal("100"), ObjectiveType.COST_PER_OUTCOME, ev, None, None,
            met, SecondaryOperator.LTE, Decimal("10"),
        )
        bundle = CaseEvidenceBundle(
            request=req, brief=None, scopes=tuple(sc_map.values()),
            deliveries_by_scope={}, latest_outcomes=out_map, all_funnel_snapshots=fun_map,
            latest_secondaries=sec_map, active_ad_limits={}, ad_limit_history={},
            ads=ads_map, ab_tests=(cmp,), video_segments_by_delivery={},
            referenced_peer_deliveries={}, campaign_peer_deliveries=(),
            all_deliveries_by_id=d_map, scopes_by_id=sc_map,
        )
        analyzed = analyze_ab_comparison(cmp, bundle)
        self.assertFalse(analyzed.arms[1].pooling_valid)
        self.assertEqual(analyzed.arms[1].primary.status, MetricStatus.UNAVAILABLE)
        self.assertEqual(analyzed.arms[1].secondary.status, MetricStatus.UNAVAILABLE)
        self.assertTrue(analyzed.is_confounded)

    def test_iso_start_date_and_alternate_deadline_phrasings(self) -> None:
        req = MarketingRequest(
            "t_iso",
            "campaign_04",
            "Price the London test and say whether both arms can settle by December 13.",
            date(2026, 12, 9),
            date(2026, 12, 11),
            Decimal("150"),
            ObjectiveType.COST_PER_OUTCOME,
            "ev",
            None,
            None,
            "rate",
            SecondaryOperator.LTE,
            Decimal("10"),
        )
        lim_fit = AdLimit(
            "l_fit", "s1", "a1", Decimal("50"), None, date(2026, 12, 9), date(2026, 12, 9),
            "London talent clearance begins 2026-12-10. Media is $23 per arm with no setup charge. "
            "The slot takes 19 unique eligible people per arm, with 24 available per arm and room to assign 21 per arm each day. "
            "Allow two days after delivery for the claims review."
        )
        f1 = evaluate_proposed_test_feasibility(req, Decimal("50"), active_limits=(lim_fit,))
        self.assertEqual(f1.estimated_cost_usd, Decimal("46"))
        self.assertTrue(f1.fits_budget)
        self.assertEqual(f1.delivery_days, 1)
        self.assertEqual(f1.projected_result_date, date(2026, 12, 13))
        self.assertTrue(f1.fits_deadline)

        lim_late = AdLimit(
            "l_late", "s1", "a1", Decimal("50"), None, date(2026, 12, 9), date(2026, 12, 9),
            lim_fit.reason.replace("2026-12-10", "2026-12-11")
        )
        f2 = evaluate_proposed_test_feasibility(req, Decimal("50"), active_limits=(lim_late,))
        self.assertEqual(f2.projected_result_date, date(2026, 12, 14))
        self.assertFalse(f2.fits_deadline)


if __name__ == "__main__":
    unittest.main()
