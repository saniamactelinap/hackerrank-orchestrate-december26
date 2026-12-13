"""Unit tests for provider-independent AI foundation, config, mock behavior, and error states."""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from code.ai import (
    ExecutionStatus,
    ImageInput,
    InvalidProviderConfigError,
    MissingCredentialsError,
    MockLLMProvider,
    MockVLMProvider,
    ProviderKind,
    TextReasoningRequest,
    VLMVisualInspectorAdapter,
    VisualInspectionRequest,
    create_llm_provider,
    create_vlm_provider,
    load_ai_config_from_env,
    validate_structured_payload,
)
from code.config import get_settings
from code.creative import (
    CreativeInspectionCache,
    InspectionStatus,
    MediaAssetMetadata,
    MediaType,
    build_creative_manifest,
    evaluate_visual_compliance,
)
from code.schemas import VideoSegmentMetric


class TestAIProviderFoundation(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.settings = get_settings()
        cls.manifest = build_creative_manifest(cls.settings.paths)

    def test_default_mock_config_and_factory(self) -> None:
        cfg_llm = load_ai_config_from_env(role="llm", environ={})
        cfg_vlm = load_ai_config_from_env(role="vlm", environ={})
        self.assertEqual(cfg_llm.provider, ProviderKind.MOCK)
        self.assertEqual(cfg_vlm.provider, ProviderKind.MOCK)
        self.assertTrue(cfg_llm.has_credentials)

        llm = create_llm_provider(cfg_llm)
        vlm = create_vlm_provider(cfg_vlm)
        self.assertTrue(llm.is_mock)
        self.assertTrue(vlm.is_mock)

    def test_missing_credentials_raises_clear_actionable_error_without_secret_leak(self) -> None:
        with self.assertRaises(MissingCredentialsError) as ctx:
            load_ai_config_from_env(
                role="llm",
                environ={"LLM_PROVIDER": "gemini"},
                require_credentials=True,
            )
        msg = str(ctx.exception)
        self.assertIn("GEMINI_API_KEY", msg)
        self.assertIn("Antigravity", msg)

        cfg = load_ai_config_from_env(
            role="llm", environ={"LLM_PROVIDER": "openai"}, require_credentials=False
        )
        with self.assertRaises(MissingCredentialsError):
            create_llm_provider(cfg)

        # Ensure API key is not embedded in config repr even when present in env
        secret = "sk-test-secret-value-never-log"
        cfg_with_key = load_ai_config_from_env(
            role="llm", environ={"LLM_PROVIDER": "openai", "OPENAI_API_KEY": secret}
        )
        self.assertNotIn(secret, repr(cfg_with_key))
        self.assertEqual(cfg_with_key.get_api_key({"OPENAI_API_KEY": secret}), secret)

    def test_invalid_provider_and_numeric_config_errors(self) -> None:
        with self.assertRaises(InvalidProviderConfigError):
            load_ai_config_from_env(role="llm", environ={"LLM_PROVIDER": "unknown_vendor"})
        with self.assertRaises(InvalidProviderConfigError):
            load_ai_config_from_env(role="bad_role", environ={})
        with self.assertRaises(InvalidProviderConfigError):
            load_ai_config_from_env(role="llm", environ={"AI_TEMPERATURE": "9.5"})
        with self.assertRaises(InvalidProviderConfigError):
            load_ai_config_from_env(role="llm", environ={"AI_TIMEOUT_SECONDS": "-5"})

    def test_real_provider_with_key_without_network_call(self) -> None:
        import os
        old = os.environ.get("ANTHROPIC_API_KEY")
        os.environ["ANTHROPIC_API_KEY"] = "placeholder-key"
        try:
            cfg = load_ai_config_from_env(
                role="llm",
                environ=os.environ | {"LLM_PROVIDER": "anthropic"},
                require_credentials=True,
            )

            class _FakeClient:
                pass

            llm = create_llm_provider(cfg, client_factory=lambda k, t: _FakeClient())
            self.assertFalse(llm.is_mock)
            self.assertEqual(llm.provider_name, "anthropic")
        finally:
            if old is None:
                os.environ.pop("ANTHROPIC_API_KEY", None)
            else:
                os.environ["ANTHROPIC_API_KEY"] = old

    def test_mock_llm_structured_response_and_usage_metadata(self) -> None:
        schema = {
            "type": "object",
            "required": ["decision", "confidence_score", "reasons"],
            "properties": {
                "decision": {"type": "string", "enum": ["hold", "allocate"]},
                "confidence_score": {"type": "number"},
                "reasons": {"type": "array"},
            },
        }
        llm = MockLLMProvider()
        req = TextReasoningRequest(
            system_prompt="You are a campaign strategist.",
            user_prompt="Summarize the evidence.",
            json_schema=schema,
        )
        resp1 = llm.reason(req)
        resp2 = llm.reason(req)

        self.assertEqual(resp1.status, ExecutionStatus.MOCK_RESULT)
        self.assertTrue(resp1.is_mock)
        self.assertEqual(resp1.structured_json, resp2.structured_json)
        assert resp1.structured_json is not None
        self.assertTrue(resp1.structured_json["is_mock"])
        ok, errs = validate_structured_payload(resp1.structured_json, schema)
        self.assertTrue(ok, errs)

        self.assertEqual(resp1.usage.provider, "mock")
        self.assertTrue(resp1.usage.is_mock)
        self.assertEqual(resp1.usage.execution_status, ExecutionStatus.MOCK_RESULT)
        self.assertGreater(resp1.usage.input_tokens or 0, 0)
        self.assertGreater(resp1.usage.output_tokens or 0, 0)
        self.assertEqual(
            resp1.usage.total_tokens,
            (resp1.usage.input_tokens or 0) + (resp1.usage.output_tokens or 0),
        )
        self.assertEqual(resp1.usage.estimated_cost_usd, Decimal("0.000000"))

    def test_mock_llm_schema_validation_error_and_unavailable_states(self) -> None:
        schema = {
            "type": "object",
            "required": ["required_field"],
            "properties": {"required_field": {"type": "integer"}},
        }
        bad_llm = MockLLMProvider(custom_responder=lambda _: {"required_field": "wrong-type"})
        resp_bad = bad_llm.reason(
            TextReasoningRequest(system_prompt="sys", user_prompt="usr", json_schema=schema)
        )
        self.assertEqual(resp_bad.status, ExecutionStatus.ERROR)
        self.assertIsNone(resp_bad.structured_json)
        self.assertIn("validation failed", resp_bad.error_message or "")

        unavail_llm = MockLLMProvider(simulate_unavailable=True)
        resp_unavail = unavail_llm.reason(TextReasoningRequest(system_prompt="s", user_prompt="u"))
        self.assertEqual(resp_unavail.status, ExecutionStatus.UNAVAILABLE)
        self.assertEqual(resp_unavail.usage.execution_status, ExecutionStatus.UNAVAILABLE)

        err_llm = MockLLMProvider(simulate_error="rate_limit_test")
        resp_err = err_llm.reason(TextReasoningRequest(system_prompt="s", user_prompt="u"))
        self.assertEqual(resp_err.status, ExecutionStatus.ERROR)
        self.assertIn("MOCK_ERROR", resp_err.error_message or "")

    def test_mock_vlm_never_marks_assets_inspected_or_compliant(self) -> None:
        img_asset = next(
            a for a in self.manifest.assets.values() if a.media_type == MediaType.IMAGE
        )
        vid_asset = next(
            a for a in self.manifest.assets.values() if a.media_type == MediaType.VIDEO
        )
        vlm = MockVLMProvider()
        adapter = VLMVisualInspectorAdapter(vlm)

        # Image inspection via MockVLMProvider
        resp_img = vlm.inspect(
            VisualInspectionRequest(
                asset=img_asset,
                prompt="Check visible product.",
                image_inputs=(ImageInput(path=self.settings.paths.dataset_dir / img_asset.relative_path),),
            )
        )
        self.assertEqual(resp_img.status, ExecutionStatus.MOCK_RESULT)
        self.assertTrue(resp_img.is_mock)
        self.assertNotEqual(resp_img.record.status, InspectionStatus.INSPECTED)
        self.assertEqual(resp_img.record.status, InspectionStatus.UNINSPECTED)
        self.assertIsNone(resp_img.record.confidence)
        self.assertIn("MOCK/TEST RESULT", resp_img.record.uncertainty_notes or "")

        # Verify cache + compliance evaluator never treat mock output as compliant
        cache = CreativeInspectionCache()
        cache.put(resp_img.record)
        self.assertEqual(
            evaluate_visual_compliance((img_asset.relative_path,), self.manifest, cache),
            (InspectionStatus.UNINSPECTED,),
        )

        # Video frame inspection via ImageInput + VideoSegmentMetric
        seg = VideoSegmentMetric("vs1", "d1", 3000, 4000, 690, 580, 36, date(2026, 5, 28))
        rec_vid = adapter.inspect_asset(
            vid_asset,
            video_segments=(seg,),
            image_inputs=(
                ImageInput(
                    path=self.settings.paths.dataset_dir / img_asset.relative_path,
                    frame_index=90,
                    timestamp_ms=3000,
                ),
            ),
        )
        self.assertEqual(rec_vid.status, InspectionStatus.UNINSPECTED)
        self.assertEqual(len(rec_vid.supporting_timestamps), 2)
        self.assertEqual(rec_vid.supporting_timestamps[0].frame_index, 90)
        self.assertEqual(rec_vid.supporting_timestamps[1].start_ms, 3000)

        # Uncertain simulation and missing-file error state
        vlm_uncertain = MockVLMProvider(simulate_uncertain=True)
        resp_unc = vlm_uncertain.inspect(VisualInspectionRequest(asset=img_asset, prompt="Check"))
        self.assertEqual(resp_unc.record.status, InspectionStatus.UNCERTAIN)

        missing_asset = MediaAssetMetadata(
            "media/missing.jpg", MediaType.IMAGE, False, None, None, None, None, None
        )
        resp_missing = vlm.inspect(VisualInspectionRequest(asset=missing_asset, prompt="Check"))
        self.assertEqual(resp_missing.status, ExecutionStatus.ERROR)
        self.assertEqual(resp_missing.record.status, InspectionStatus.FAILED)


if __name__ == "__main__":
    unittest.main()
