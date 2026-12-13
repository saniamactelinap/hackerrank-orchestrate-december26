"""Comprehensive tests for Milestone 4 deterministic evaluator, LLM judge, reporting, and CLI."""

from __future__ import annotations

import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from code.agent import CampaignOrchestrator
from code.ai import (
    ExecutionStatus,
    MockLLMProvider,
    MockVLMProvider,
    TextReasoningRequest,
    TextReasoningResponse,
    UsageMetadata,
)
from code.config import get_settings
from code.creative import CreativeInspectionCache, InspectionStatus, VisualInspectionRecord, build_creative_manifest
from code.data import load_marketing_requests, load_sample_outputs
from code.evaluation import (
    CampaignEvaluator,
    csv_row_to_case_plan,
    render_evaluation_markdown,
    render_usage_report_markdown,
)
from code.evaluation.main import main as eval_cli_main
from code.retrieval import EvidenceRetriever
from code.schemas import (
    AllocationItem,
    CandidateEvaluation,
    CasePlan,
    EvidenceRef,
    MetricStatus,
    PrimaryMetricResult,
)


class _FakeJudgeLLM:
    provider_name = "fake_judge"
    model_name = "judge-v1"
    is_mock = False

    def __init__(self, *, fail: bool = False, raise_exc: bool = False) -> None:
        self.fail = fail
        self.raise_exc = raise_exc

    def reason(self, request: TextReasoningRequest) -> TextReasoningResponse:
        if self.raise_exc:
            raise RuntimeError("Judge network failure")
        if self.fail:
            return TextReasoningResponse(
                status=ExecutionStatus.ERROR,
                raw_text=None,
                structured_json=None,
                usage=UsageMetadata(self.provider_name, self.model_name, ExecutionStatus.ERROR, False),
                is_mock=False,
                error_message="Simulated judge error",
            )
        payload = {
            "rationale_clarity": 5,
            "evidence_grounding": 4,
            "recommendation_usefulness": 5,
            "uncertainty_explanation": 4,
            "creative_recommendation_quality": 4,
            "experiment_recommendation_quality": 5,
            "summary": "Clear, evidence-grounded rationale.",
        }
        return TextReasoningResponse(
            status=ExecutionStatus.SUCCESS,
            raw_text=json.dumps(payload),
            structured_json=payload,
            usage=UsageMetadata(self.provider_name, self.model_name, ExecutionStatus.SUCCESS, False, 400, 80, 480, Decimal("0.00020")),
            is_mock=False,
        )


class TestEvaluationSystem(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.settings = get_settings()
        cls.retriever = EvidenceRetriever(cls.settings.paths)
        cls.manifest = build_creative_manifest(cls.settings.paths)
        cls.samples = {
            r.case_id: r
            for r in load_marketing_requests(cls.settings.paths.sample_marketing_requests_csv)
        }
        cls.sample_out = load_sample_outputs(cls.settings.paths.sample_output_csv)

    def test_sample_worked_plan_passes_all_validators(self) -> None:
        ev = CampaignEvaluator(manifest=self.manifest, creative_cache=CreativeInspectionCache())
        for cid in ("case_01", "case_03", "case_12", "case_13", "case_16", "case_32", "case_637"):
            req = self.samples[cid]
            bundle = self.retriever.build_case_bundle(req)
            plan = csv_row_to_case_plan(self.sample_out[cid], bundle)
            res = ev.evaluate_case(bundle, plan, execution_mode="csv_reference")
            self.assertEqual(res.scores.hard_correctness, 1.0, f"{cid} failed: {res.failed_checks}")
            self.assertEqual(res.verdict, "PASS", f"{cid} unexpected verdict: {res.failed_checks}")

    def test_hard_constraint_violations_never_masked(self) -> None:
        req = self.samples["case_01"]
        bundle = self.retriever.build_case_bundle(req)
        good_plan = csv_row_to_case_plan(self.sample_out["case_01"], bundle)

        # Violate budget reconciliation, duplicate allocations, ineligible/peer ad, and pending->0
        bad_dm = list(good_plan.decision_metrics)
        # Force a pending metric to have non-null value 0
        pending_cand = next(c for c in bad_dm if c.secondary.status == MetricStatus.PENDING)
        bad_dm[0] = CandidateEvaluation(
            pending_cand.ad_id, pending_cand.scope_id, True, False, pending_cand.delivery_ids,
            pending_cand.spend_usd, pending_cand.qualifying_outcomes,
            PrimaryMetricResult("net_value", Decimal("0"), "USD", MetricStatus.PENDING),  # wrong obj + coerced 0
            pending_cand.secondary, pending_cand.active_ad_limit, pending_cand.effective_ad_cap_usd,
            pending_cand.scope_cap_usd, pending_cand.reservation_quote, False,
        )
        bad_plan = CasePlan(
            case_id="case_01",
            allocations=(
                AllocationItem("ad_12", "scope_110", Decimal("90")),  # exceeds ad_limit $55 & scope $70
                AllocationItem("ad_12", "scope_110", Decimal("10")),  # duplicate
            ),
            unallocated_budget_usd=Decimal("999"),  # budget mismatch
            decision_metrics=tuple(bad_dm),
            creative_recommendations=(
                {
                    "ad_variant_id": "ad_13",
                    "element": "video opening",
                    "proposed_change": "Open with phone shot",
                    "evidence_basis": "visual_inspection",  # uninspected in cache!
                    "source_id": "fake_source_99",
                },
            ),
            comparisons=(
                {
                    "status": "analyzed",
                    "comparison_id": "bad_cmp_id",
                    "arms": ["arm_01"],
                    "varied": ["x"],
                    "held_fixed": ["y"],
                    "finding": "Won",
                },
            ),
            evidence_refs=(EvidenceRef("hallucinated_ref", "detail"),),
            rationale="Bad plan.",
        )

        # Even with a generous real judge, HARD_FAIL must NOT be hidden!
        ev = CampaignEvaluator(
            manifest=self.manifest,
            creative_cache=CreativeInspectionCache(),
            judge_provider=_FakeJudgeLLM(),
        )
        res = ev.evaluate_case(bundle, bad_plan, execution_mode="real_ai")
        self.assertEqual(res.verdict, "HARD_FAIL")
        self.assertEqual(res.scores.hard_correctness, 0.0)
        self.assertIn("budget_reconciliation", res.failed_checks)
        self.assertIn("no_duplicate_allocations", res.failed_checks)
        self.assertIn("ad_limits_respected", res.failed_checks)
        self.assertIn("shared_scope_caps_respected", res.failed_checks)
        self.assertIn("pending_values_preserved", res.failed_checks)
        self.assertIn("creative_no_false_visual_verification", res.failed_checks)
        self.assertIn("evidence_refs_valid_ids", res.failed_checks)
        self.assertIn("ab_valid_comparison_ids", res.failed_checks)
        self.assertIsNotNone(res.scores.explanation_quality)

    def test_confounded_ab_causal_claim_and_test_math_caught(self) -> None:
        req = self.samples["case_32"]  # has confounded ab-test_32
        bundle = self.retriever.build_case_bundle(req)
        plan = csv_row_to_case_plan(self.sample_out["case_32"], bundle)
        bad_cmp_plan = CasePlan(
            case_id=plan.case_id,
            allocations=plan.allocations,
            unallocated_budget_usd=plan.unallocated_budget_usd,
            decision_metrics=plan.decision_metrics,
            creative_recommendations=plan.creative_recommendations,
            comparisons=(
                {
                    "status": "analyzed",
                    "comparison_id": "ab-test_32",
                    "arms": ["arm_01", "arm_02"],
                    "varied": ["cup count"],
                    "held_fixed": ["audience"],
                    "finding": "Single cup caused the 50% lift.",  # omits confounding!
                },
            ),
            evidence_refs=plan.evidence_refs,
            rationale=plan.rationale,
        )
        ev = CampaignEvaluator(manifest=self.manifest, creative_cache=CreativeInspectionCache())
        res = ev.evaluate_case(bundle, bad_cmp_plan, execution_mode="real_ai")
        self.assertEqual(res.verdict, "HARD_FAIL")
        self.assertIn("ab_confounding_respected", res.failed_checks)

    def test_visual_inspection_requires_real_inspected_cache_status(self) -> None:
        req = self.samples["case_01"]
        bundle = self.retriever.build_case_bundle(req)
        plan = csv_row_to_case_plan(self.sample_out["case_01"], bundle)
        vid_plan = CasePlan(
            case_id=plan.case_id,
            allocations=plan.allocations,
            unallocated_budget_usd=plan.unallocated_budget_usd,
            decision_metrics=plan.decision_metrics,
            creative_recommendations=(
                {
                    "ad_variant_id": "ad_13",
                    "element": "opening shot",
                    "proposed_change": "Open with phone order screen",
                    "evidence_basis": "visual_inspection",
                    "source_id": "ad_13",
                },
            ),
            comparisons=plan.comparisons,
            evidence_refs=plan.evidence_refs,
            rationale=plan.rationale,
        )
        cache = CreativeInspectionCache()
        ev = CampaignEvaluator(manifest=self.manifest, creative_cache=cache)
        res_uninsp = ev.evaluate_case(bundle, vid_plan, execution_mode="real_ai")
        self.assertIn("creative_no_false_visual_verification", res_uninsp.failed_checks)

        # Now populate INSPECTED record in cache -> passes!
        vid_rel = self.manifest.ad_links["ad_13"].relative_paths[0]
        vid_asset = self.manifest.assets[vid_rel]
        assert vid_asset.sha256 is not None
        cache.put(
            VisualInspectionRecord(
                relative_path=vid_rel,
                asset_sha256=vid_asset.sha256,
                media_type=vid_asset.media_type,
                status=InspectionStatus.INSPECTED,
                inspector_provider="fake",
                inspector_model="vlm-1",
            )
        )
        res_insp = ev.evaluate_case(bundle, vid_plan, execution_mode="real_ai")
        self.assertNotIn("creative_no_false_visual_verification", res_insp.failed_checks)

    def test_mock_judge_and_failing_real_judge_handling(self) -> None:
        req = self.samples["case_01"]
        bundle = self.retriever.build_case_bundle(req)
        plan = csv_row_to_case_plan(self.sample_out["case_01"], bundle)

        ev_mock = CampaignEvaluator(manifest=self.manifest, judge_provider=MockLLMProvider())
        r_mock = ev_mock.evaluate_case(bundle, plan, execution_mode="csv_reference")
        self.assertEqual(r_mock.judge_result.judge_status, "mock_judge")
        self.assertIsNone(r_mock.scores.explanation_quality)

        ev_err = CampaignEvaluator(manifest=self.manifest, judge_provider=_FakeJudgeLLM(fail=True))
        r_err = ev_err.evaluate_case(bundle, plan, execution_mode="csv_reference")
        self.assertEqual(r_err.judge_result.judge_status, "failed")
        self.assertEqual(r_err.verdict, "PASS")  # deterministic checks still pass without crash

        ev_exc = CampaignEvaluator(manifest=self.manifest, judge_provider=_FakeJudgeLLM(raise_exc=True))
        r_exc = ev_exc.evaluate_case(bundle, plan, execution_mode="csv_reference")
        self.assertEqual(r_exc.judge_result.judge_status, "failed")

    def test_usage_report_unknown_cost_and_cli_report_generation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            eval_md = tmp_path / "eval.md"
            usage_md = tmp_path / "usage.md"

            rc_single = eval_cli_main([
                "--case-id", "case_01", "--provider", "mock", "--with-judge",
                "--eval-out", str(eval_md), "--usage-out", str(usage_md),
            ])
            self.assertEqual(rc_single, 0)
            self.assertTrue(eval_md.is_file())
            self.assertTrue(usage_md.is_file())
            eval_txt = eval_md.read_text(encoding="utf-8")
            usage_txt = usage_md.read_text(encoding="utf-8")
            self.assertIn("`case_01`", eval_txt)
            self.assertIn("mock_test", usage_txt)

            # Verify Unknown cost rendering when estimated_cost_usd is None
            orch = CampaignOrchestrator(
                settings=self.settings,
                llm_provider=_FakeJudgeLLM(),  # wait: test trace with None cost via custom orchestrator
                vlm_provider=MockVLMProvider(),
            )
            # Direct usage report check with a None-cost trace
            res = orch.run_case(self.samples["case_01"])
            # Force None cost trace copy for check
            from dataclasses import replace
            tr_none = replace(res.trace, estimated_cost_usd=None)
            ev = CampaignEvaluator(manifest=self.manifest)
            eval_res = ev.evaluate_case(
                self.retriever.build_case_bundle(self.samples["case_01"]),
                res.plan,
                trace=tr_none,
                execution_mode="real_ai",
            )
            u_unknown = render_usage_report_markdown([eval_res], run_label="unknown_cost_test")
            self.assertIn("Unknown", u_unknown)
            self.assertNotIn("$0", u_unknown)

            # Evaluate worked sample CSV directly via CLI
            rc_csv = eval_cli_main([
                "--sample", "--decisions-csv", str(self.settings.paths.sample_output_csv),
                "--provider", "mock", "--eval-out", str(eval_md), "--usage-out", str(usage_md),
            ])
            self.assertEqual(rc_csv, 0)
            self.assertIn("`case_637`", eval_md.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
