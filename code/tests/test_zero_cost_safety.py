"""Offline unit tests for free-tier safety guard and mock creative pipeline invariants."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from code.ai import (
    AIProviderConfig,
    ExecutionStatus,
    GuardedLLMProvider,
    GuardedVLMProvider,
    ImageInput,
    InvalidProviderConfigError,
    LiveExecutionDisabledError,
    MockLLMProvider,
    MockVLMProvider,
    ProviderKind,
    ProviderUsageGuard,
    TextReasoningRequest,
    TextReasoningResponse,
    UsageLimitExceededError,
    UsageMetadata,
    VisualInspectionRequest,
    create_llm_provider,
    create_vlm_provider,
    load_ai_config_from_env,
    validate_structured_payload,
)
from code.ai.adapters.base import MAX_ALLOWED_RETRIES, execute_with_retry, AdapterTransientError
from code.config import get_settings
from code.creative import (
    CreativeInspectionCache,
    CreativeInspectionPipeline,
    InspectionStatus,
    MediaType,
    VLM_INSPECTION_SCHEMA,
    build_creative_manifest,
    evaluate_visual_compliance,
    make_cache_key,
)
from code.evaluation import CampaignEvaluator
from code.evaluation.evaluator import csv_row_to_case_plan
from code.main import main as cli_main
from code.retrieval import EvidenceRetriever
from code.schemas import CasePlan, VideoSegmentMetric


class _FakePaidLLM:
    provider_name = "gemini"
    model_name = "gemini-3.6-flash"
    is_mock = False

    def __init__(self, cost: Decimal | None = None) -> None:
        self.calls = 0
        self._cost = cost

    def reason(self, request: TextReasoningRequest) -> TextReasoningResponse:
        self.calls += 1
        return TextReasoningResponse(
            status=ExecutionStatus.SUCCESS,
            raw_text='{"ok": true}',
            structured_json={"ok": True},
            usage=UsageMetadata(
                provider=self.provider_name,
                model=self.model_name,
                execution_status=ExecutionStatus.SUCCESS,
                is_mock=False,
                input_tokens=40,
                output_tokens=15,
                total_tokens=55,
                estimated_cost_usd=self._cost,
                latency_ms=10,
            ),
            is_mock=False,
        )


class TestZeroCostSafetyAndCreativeOffline(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.settings = get_settings()
        cls.manifest = build_creative_manifest(cls.settings.paths)
        cls.retriever = EvidenceRetriever(cls.settings.paths)

    def test_disabled_live_execution_defaults_to_mock_and_blocks_live_providers(self) -> None:
        env = {
            "LLM_PROVIDER": "gemini",
            "LLM_MODEL": "gemini-3.6-flash",
            "VLM_PROVIDER": "gemini",
            "VLM_MODEL": "gemini-3.6-flash",
            "GEMINI_API_KEY": "AIzaFakeSecretNeverLogged123456",
            "AI_ALLOW_LIVE_CALLS": "false",
            "AI_MAX_LIVE_REQUESTS": "0",
        }
        llm_cfg = load_ai_config_from_env(role="llm", environ=env, require_credentials=True)
        vlm_cfg = load_ai_config_from_env(role="vlm", environ=env, require_credentials=True)
        self.assertEqual(llm_cfg.provider, ProviderKind.MOCK)
        self.assertEqual(vlm_cfg.provider, ProviderKind.MOCK)
        self.assertFalse(llm_cfg.allow_live_calls)
        self.assertEqual(llm_cfg.max_live_requests, 0)

        # Direct non-mock instantiation with allow_live_calls=False must fail cleanly without fallback
        strict_cfg = load_ai_config_from_env(
            role="llm",
            environ=env,
            require_credentials=True,
            fallback_to_mock_when_live_disabled=False,
        )
        self.assertEqual(strict_cfg.provider, ProviderKind.GEMINI)
        with self.assertRaises(LiveExecutionDisabledError):
            create_llm_provider(strict_cfg)
        with self.assertRaises(LiveExecutionDisabledError):
            create_vlm_provider(strict_cfg)

        # Guarded wrapper blocks before any call when allow_live_calls=False
        guard = ProviderUsageGuard(allow_live_calls=False, max_live_requests=0)
        inner = _FakePaidLLM()
        guarded = GuardedLLMProvider(inner, guard, raise_on_block=True)
        with self.assertRaises(LiveExecutionDisabledError):
            guarded.reason(TextReasoningRequest("sys", "usr"))
        self.assertEqual(inner.calls, 0)

        # Mock calls continue to work offline under disabled live mode
        guarded_mock = GuardedLLMProvider(MockLLMProvider(), guard)
        mock_resp = guarded_mock.reason(TextReasoningRequest("sys", "usr"))
        self.assertEqual(mock_resp.status, ExecutionStatus.MOCK_RESULT)
        self.assertTrue(mock_resp.is_mock)

    def test_usage_guard_enforces_request_cap_unknown_cost_and_no_secret_leaks(self) -> None:
        secret = "AIzaGuardSecretKeyMustNotAppear999"
        guard = ProviderUsageGuard(allow_live_calls=True, max_live_requests=2)
        inner = _FakePaidLLM(cost=None)  # Unconfigured pricing -> cost unknown
        guarded = GuardedLLMProvider(inner, guard, raise_on_block=True)

        guarded.reason(TextReasoningRequest("sys", "call 1"))
        guarded.reason(TextReasoningRequest("sys", "call 2"))
        # 3rd call must stop BEFORE hitting inner provider
        with self.assertRaises(UsageLimitExceededError):
            guarded.reason(TextReasoningRequest("sys", "call 3"))

        self.assertEqual(inner.calls, 2)
        summary = guard.summary()
        self.assertEqual(summary["live_calls_attempted"], 2)
        self.assertEqual(summary["remaining_live_requests"], 0)
        self.assertEqual(summary["blocked_calls"], 1)
        self.assertEqual(summary["total_input_tokens"], 80)
        self.assertEqual(summary["total_output_tokens"], 30)
        self.assertEqual(summary["total_tokens"], 110)
        self.assertIsNone(summary["estimated_cost_usd"])
        self.assertEqual(summary["estimated_cost_display"], "Unknown")
        self.assertNotEqual(summary["estimated_cost_display"], "$0")
        self.assertNotIn(secret, json.dumps(summary))

        # Non-raising mode still blocks inner call and marks UNAVAILABLE
        guarded_soft = GuardedLLMProvider(inner, guard, raise_on_block=False)
        soft_resp = guarded_soft.reason(TextReasoningRequest("sys", "call 4"))
        self.assertEqual(inner.calls, 2)
        self.assertEqual(soft_resp.status, ExecutionStatus.UNAVAILABLE)

    def test_retries_are_strictly_bounded(self) -> None:
        with self.assertRaises(InvalidProviderConfigError):
            load_ai_config_from_env(
                role="llm", environ={"AI_MAX_RETRIES": str(MAX_ALLOWED_RETRIES + 1)}
            )

        calls = {"n": 0}

        def _always_transient():
            calls["n"] += 1
            raise AdapterTransientError("429 transient")

        with self.assertRaises(AdapterTransientError):
            execute_with_retry(_always_transient, max_retries=999, sleep_fn=lambda _: None)
        self.assertEqual(calls["n"], 1 + MAX_ALLOWED_RETRIES)

    def test_cli_offline_defaults_and_live_lock_enforcement(self) -> None:
        # Config command succeeds safely offline
        self.assertEqual(cli_main(["config"]), 0)
        # Explicit live provider while AI_ALLOW_LIVE_CALLS=false in .env must exit 2 without live call
        self.assertEqual(
            cli_main(["run-case", "--sample", "--case-id", "case_01", "--provider", "gemini"]),
            2,
        )

    def test_mock_creative_pipeline_hashing_cache_and_non_compliance(self) -> None:
        # 1. Verify manifest hashes, schema validation, and cache keys offline
        self.assertEqual(self.manifest.total_unique_assets, 88)
        jpg_asset = next(
            a for a in self.manifest.assets.values() if a.media_type == MediaType.IMAGE and a.file_exists
        )
        self.assertTrue(jpg_asset.sha256 and len(jpg_asset.sha256) == 64)

        k1 = make_cache_key(jpg_asset.relative_path, jpg_asset.sha256, "mock", "mock-vlm-offline-v1", "v1", "fp1")
        k2 = make_cache_key(jpg_asset.relative_path, jpg_asset.sha256, "gemini", "gemini-3.6-flash", "v1", "fp1")
        self.assertNotEqual(k1, k2)

        ok, errs = validate_structured_payload(
            {
                "visible_products_objects": ["chair"],
                "people_and_actions": [],
                "visible_text": [],
                "placement_and_composition": "centered",
                "brand_product_visibility": "visible",
                "confidence": 0.9,
                "uncertain": False,
            },
            VLM_INSPECTION_SCHEMA,
        )
        self.assertTrue(ok, errs)
        bad_ok, _ = validate_structured_payload({"visible_products_objects": ["chair"]}, VLM_INSPECTION_SCHEMA)
        self.assertFalse(bad_ok)

        with tempfile.TemporaryDirectory() as tmp:
            cache = CreativeInspectionCache(Path(tmp) / "cache.json")
            pipe = CreativeInspectionPipeline(
                dataset_dir=self.settings.paths.dataset_dir,
                manifest=self.manifest,
                cache=cache,
                vlm_provider=MockVLMProvider(),
                frame_cache_dir=Path(tmp) / "frames",
            )

            # 2. Single JPG via MockVLMProvider stays UNINSPECTED (never compliant)
            img_rec, hit, usage = pipe.inspect_asset(jpg_asset.relative_path)
            self.assertFalse(hit)
            self.assertEqual(img_rec.status, InspectionStatus.UNINSPECTED)
            self.assertIsNotNone(usage)
            self.assertEqual(
                evaluate_visual_compliance((jpg_asset.relative_path,), self.manifest, cache),
                (InspectionStatus.UNINSPECTED,),
            )

            # 3. Carousel ad_104 (3 slides) retains all slides and UNINSPECTED status
            c_summary = pipe.inspect_ad("ad_104")
            self.assertEqual(len(c_summary.slide_records), 3)
            self.assertEqual(c_summary.overall_status, InspectionStatus.UNINSPECTED)

            # 4. Video ad_13 extracts OpenCV frames + preserves segment timestamps, stays UNINSPECTED
            segs = self.retriever.get_video_segments(["delivery_03"], as_of=date(2026, 6, 5))["delivery_03"]
            vid_rel = self.manifest.ad_links["ad_13"].relative_paths[0]
            vid_rec, _, _ = pipe.inspect_asset(vid_rel, video_segments=segs)
            self.assertEqual(vid_rec.status, InspectionStatus.UNINSPECTED)
            self.assertGreater(len(vid_rec.supporting_timestamps), 0)

            # 5. Failed mock VLM is NOT cached and never becomes PASS/compliant
            fail_pipe = CreativeInspectionPipeline(
                dataset_dir=self.settings.paths.dataset_dir,
                manifest=self.manifest,
                cache=CreativeInspectionCache(),
                vlm_provider=MockVLMProvider(simulate_error="simulated_offline_failure"),
                frame_cache_dir=Path(tmp) / "frames_fail",
            )
            fail_rec, _, _ = fail_pipe.inspect_asset(jpg_asset.relative_path)
            self.assertEqual(fail_rec.status, InspectionStatus.FAILED)
            self.assertEqual(
                evaluate_visual_compliance((jpg_asset.relative_path,), self.manifest, fail_pipe.cache),
                (InspectionStatus.UNINSPECTED,),
            )

            # 6. Uncertain mock VLM remains UNCERTAIN
            unc_pipe = CreativeInspectionPipeline(
                dataset_dir=self.settings.paths.dataset_dir,
                manifest=self.manifest,
                cache=CreativeInspectionCache(),
                vlm_provider=MockVLMProvider(simulate_uncertain=True),
                frame_cache_dir=Path(tmp) / "frames_unc",
            )
            unc_rec, _, _ = unc_pipe.inspect_asset(jpg_asset.relative_path)
            self.assertEqual(unc_rec.status, InspectionStatus.UNCERTAIN)

            # 7. Evaluator rejects unsupported visual_inspection claims when creative is UNINSPECTED
            from code.data import load_marketing_requests, load_sample_outputs

            reqs = {
                r.case_id: r
                for r in load_marketing_requests(self.settings.paths.sample_marketing_requests_csv)
            }
            s_out = load_sample_outputs(self.settings.paths.sample_output_csv)
            bundle = self.retriever.build_case_bundle(reqs["case_01"])
            base_plan = csv_row_to_case_plan(s_out["case_01"], bundle)
            unsupported_plan = CasePlan(
                case_id=base_plan.case_id,
                allocations=base_plan.allocations,
                unallocated_budget_usd=base_plan.unallocated_budget_usd,
                decision_metrics=base_plan.decision_metrics,
                creative_recommendations=(
                    {
                        "ad_variant_id": "ad_01",
                        "element": "visual_product",
                        "proposed_change": "Ensure visible kit logo",
                        "evidence_basis": "visual_inspection",
                        "source_id": "ad_01",
                    },
                ),
                comparisons=base_plan.comparisons,
                evidence_refs=base_plan.evidence_refs,
                rationale=base_plan.rationale,
            )
            evaluator = CampaignEvaluator(manifest=self.manifest, creative_cache=cache)
            ev_res = evaluator.evaluate_case(bundle, unsupported_plan, execution_mode="mock_test")
            self.assertEqual(ev_res.verdict, "HARD_FAIL")
            self.assertIn("creative_no_false_visual_verification", ev_res.failed_checks)


if __name__ == "__main__":
    unittest.main()
