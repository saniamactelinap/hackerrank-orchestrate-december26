"""Unit tests for Gemini, OpenAI, and Anthropic adapters using mocked SDK clients."""

from __future__ import annotations

import json
import unittest
from decimal import Decimal
from types import SimpleNamespace

from code.ai import (
    AIProviderConfig,
    ExecutionStatus,
    ImageInput,
    ProviderKind,
    TextReasoningRequest,
    VisualInspectionRequest,
    create_llm_provider,
    create_vlm_provider,
    load_ai_config_from_env,
)
from code.ai.adapters import (
    AnthropicLLMProvider,
    AnthropicVLMProvider,
    GeminiLLMProvider,
    GeminiVLMProvider,
    OpenAILLMProvider,
    OpenAIVLMProvider,
)
from code.ai.adapters.gemini_adapter import _make_image_part
from code.config import get_settings
from code.creative import InspectionStatus, build_creative_manifest


class _AuthError(Exception):
    status_code = 401


class _RateLimitError(Exception):
    status_code = 429


class TestProviderAdapters(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.settings = get_settings()
        cls.manifest = build_creative_manifest(cls.settings.paths)
        cls.sample_img = next(
            a for a in cls.manifest.assets.values() if a.relative_path.endswith(".jpg")
        )
        cls.sample_img_path = cls.settings.paths.dataset_dir / cls.sample_img.relative_path

    def _cfg(self, provider: ProviderKind, env_var: str, retries: int = 2) -> AIProviderConfig:
        return AIProviderConfig(
            provider=provider,
            model=f"{provider.value}-test-model",
            api_key_env_var=env_var,
            has_credentials=True,
            max_retries=retries,
            input_cost_per_1m_usd=Decimal("0.50"),
            output_cost_per_1m_usd=Decimal("1.50"),
        )

    def test_gemini_llm_and_vlm_with_mocked_sdk(self) -> None:
        llm_payload = {"answer": "allocate", "count": 2}
        vlm_payload = {
            "visible_products_objects": ["iced coffee cup"],
            "people_and_actions": ["customer holding cup"],
            "visible_text": ["Order ahead"],
            "placement_and_composition": "centered cup",
            "brand_product_visibility": "logo visible",
            "confidence": 0.91,
            "uncertain": False,
        }

        class _FakeModels:
            def __init__(self, text_out: str) -> None:
                self._out = text_out

            def generate_content(self, **kwargs):
                return SimpleNamespace(
                    text=self._out,
                    usage_metadata=SimpleNamespace(prompt_token_count=100, candidates_token_count=50),
                )

        env = {"GEMINI_API_KEY": "AIzaSecretTestKey123456"}
        cfg = self._cfg(ProviderKind.GEMINI, "GEMINI_API_KEY")
        # Pass key via patched environ helper
        import os
        old = os.environ.get("GEMINI_API_KEY")
        os.environ["GEMINI_API_KEY"] = env["GEMINI_API_KEY"]
        try:
            g_llm = GeminiLLMProvider(cfg, client_factory=lambda k: SimpleNamespace(models=_FakeModels(json.dumps(llm_payload))))
            r_llm = g_llm.reason(TextReasoningRequest("sys", "usr", json_schema={"type": "object", "required": ["answer"]}))
            self.assertEqual(r_llm.status, ExecutionStatus.SUCCESS)
            self.assertFalse(r_llm.is_mock)
            self.assertEqual(r_llm.structured_json, llm_payload)
            self.assertEqual(r_llm.usage.total_tokens, 150)
            self.assertEqual(r_llm.usage.estimated_cost_usd, Decimal("0.000125"))

            g_vlm = GeminiVLMProvider(cfg, client_factory=lambda k: SimpleNamespace(models=_FakeModels(json.dumps(vlm_payload))))
            r_vlm = g_vlm.inspect(
                VisualInspectionRequest(
                    asset=self.sample_img,
                    prompt="Inspect",
                    image_inputs=(ImageInput(path=self.sample_img_path, frame_index=0, timestamp_ms=0),),
                )
            )
            self.assertEqual(r_vlm.status, ExecutionStatus.SUCCESS)
            self.assertEqual(r_vlm.record.status, InspectionStatus.INSPECTED)
            self.assertEqual(r_vlm.record.visible_text, ("Order ahead",))
        finally:
            if old is None:
                os.environ.pop("GEMINI_API_KEY", None)
            else:
                os.environ["GEMINI_API_KEY"] = old

    def test_gemini_36_flash_sdk_types_and_factory_readiness(self) -> None:
        import os
        from google.genai import types

        cfg_llm = load_ai_config_from_env(
            role="llm",
            environ={"LLM_PROVIDER": "gemini", "GEMINI_API_KEY": "AIzaDummyKeyOfflineOnly123"},
            require_credentials=True,
        )
        cfg_vlm = load_ai_config_from_env(
            role="vlm",
            environ={
                "LLM_PROVIDER": "gemini",
                "VLM_PROVIDER": "gemini",
                "VLM_MODEL": "gemini-3.6-flash",
                "GEMINI_API_KEY": "AIzaDummyKeyOfflineOnly123",
            },
            require_credentials=True,
        )
        self.assertEqual(cfg_llm.model, "gemini-3.6-flash")
        self.assertEqual(cfg_vlm.model, "gemini-3.6-flash")

        # Verify _make_image_part produces genuine google.genai.types.Part for image & video frame
        part_jpg = _make_image_part(b"fake-jpg-bytes", "image/jpeg")
        part_png = _make_image_part(b"fake-png-bytes", "image/png")
        self.assertIsInstance(part_jpg, types.Part)
        self.assertIsInstance(part_png, types.Part)
        self.assertEqual(part_jpg.inline_data.mime_type, "image/jpeg")
        self.assertEqual(part_png.inline_data.mime_type, "image/png")

        # Verify factory initializes real google.genai.Client locally without making API calls
        old = os.environ.get("GEMINI_API_KEY")
        os.environ["GEMINI_API_KEY"] = "AIzaDummyKeyOfflineOnly123"
        try:
            real_llm = create_llm_provider(cfg_llm)
            real_vlm = create_vlm_provider(cfg_vlm)
            self.assertIsInstance(real_llm, GeminiLLMProvider)
            self.assertIsInstance(real_vlm, GeminiVLMProvider)
            self.assertEqual(real_llm.model_name, "gemini-3.6-flash")
            self.assertEqual(real_vlm.model_name, "gemini-3.6-flash")
            self.assertFalse(real_llm.is_mock)

            # Verify mocked retry + invalid JSON schema handling on GeminiLLMProvider
            attempts = {"n": 0}
            captured_parts: list = []

            class _RetryModels:
                def generate_content(self, **kwargs):
                    attempts["n"] += 1
                    captured_parts.append(kwargs.get("contents"))
                    if attempts["n"] == 1:
                        raise _RateLimitError("429 transient rate limit")
                    return SimpleNamespace(
                        text='{"missing_required": true}',
                        usage_metadata=SimpleNamespace(prompt_token_count=20, candidates_token_count=5),
                    )

            g_retry = GeminiLLMProvider(
                cfg_llm,
                client_factory=lambda k: SimpleNamespace(models=_RetryModels()),
                sleep_fn=lambda _: None,
            )
            bad_resp = g_retry.reason(
                TextReasoningRequest("sys", "usr", json_schema={"type": "object", "required": ["decision"]})
            )
            self.assertEqual(attempts["n"], 2)
            self.assertEqual(bad_resp.status, ExecutionStatus.ERROR)
            self.assertIn("Schema validation failed", bad_resp.error_message or "")
        finally:
            if old is None:
                os.environ.pop("GEMINI_API_KEY", None)
            else:
                os.environ["GEMINI_API_KEY"] = old

    def test_gemini_schema_thinking_truncation_and_finish_reasons(self) -> None:
        import os
        from google.genai import types

        old = os.environ.get("GEMINI_API_KEY")
        os.environ["GEMINI_API_KEY"] = "AIzaDummyOfflineGeminiKey999"
        try:
            cfg = AIProviderConfig(
                provider=ProviderKind.GEMINI,
                model="gemini-3.6-flash",
                api_key_env_var="GEMINI_API_KEY",
                has_credentials=True,
                max_retries=0,
            )
            seen_configs: list[dict] = []
            schema = {
                "type": "object",
                "required": ["status", "provider", "purpose"],
                "properties": {
                    "status": {"type": "string"},
                    "provider": {"type": "string"},
                    "purpose": {"type": "string"},
                },
            }

            class _InspectableModels:
                def __init__(self, fn) -> None:
                    self._fn = fn

                def generate_content(self, **kwargs):
                    seen_configs.append(kwargs["config"])
                    return self._fn(kwargs)

            # 1. Valid structured JSON + schema propagation + thoughts token usage (no pricing -> None)
            llm = GeminiLLMProvider(
                cfg,
                client_factory=lambda k: SimpleNamespace(
                    models=_InspectableModels(
                        lambda kw: SimpleNamespace(
                            text=json.dumps({"status": "ok", "provider": "gemini", "purpose": "smoke"}),
                            candidates=[SimpleNamespace(finish_reason=types.FinishReason.STOP)],
                            usage_metadata=SimpleNamespace(
                                prompt_token_count=40,
                                candidates_token_count=18,
                                thoughts_token_count=12,
                            ),
                        )
                    )
                ),
            )
            r_ok = llm.reason(TextReasoningRequest("sys", "usr", json_schema=schema))
            self.assertEqual(r_ok.status, ExecutionStatus.SUCCESS)
            self.assertEqual(r_ok.structured_json["status"], "ok")
            self.assertEqual(seen_configs[-1]["response_mime_type"], "application/json")
            self.assertEqual(seen_configs[-1]["response_json_schema"], schema)
            self.assertEqual(seen_configs[-1]["thinking_config"], {"thinking_level": "MEDIUM"})
            self.assertNotIn("max_output_tokens", seen_configs[-1])
            self.assertEqual(r_ok.usage.input_tokens, 40)
            self.assertEqual(r_ok.usage.output_tokens, 30)  # 18 candidates + 12 thoughts
            self.assertEqual(r_ok.usage.total_tokens, 70)
            self.assertIsNone(r_ok.usage.estimated_cost_usd)

            # 2. Missing optional schema on plain-text LLM request -> preserves compatibility & uses MINIMAL thinking for small cap
            r_plain = llm.reason(TextReasoningRequest("sys", "plain text", json_schema=None, max_output_tokens=256))
            self.assertEqual(r_plain.status, ExecutionStatus.SUCCESS)
            self.assertIsNone(r_plain.structured_json)
            self.assertNotIn("response_mime_type", seen_configs[-1])
            self.assertNotIn("response_json_schema", seen_configs[-1])
            self.assertEqual(seen_configs[-1]["max_output_tokens"], 256)
            self.assertEqual(seen_configs[-1]["thinking_config"], {"thinking_level": "MINIMAL"})

            # 3. Truncated response via MAX_TOKENS finish reason even if text is non-empty
            llm_trunc = GeminiLLMProvider(
                cfg,
                client_factory=lambda k: SimpleNamespace(
                    models=_InspectableModels(
                        lambda kw: SimpleNamespace(
                            text='{"status": "ok", "provider": "gemini',
                            candidates=[SimpleNamespace(finish_reason=types.FinishReason.MAX_TOKENS)],
                            usage_metadata=SimpleNamespace(
                                prompt_token_count=43,
                                candidates_token_count=11,
                                thoughts_token_count=245,
                            ),
                        )
                    )
                ),
            )
            r_trunc = llm_trunc.reason(TextReasoningRequest("sys", "usr", json_schema=schema, max_output_tokens=256))
            self.assertEqual(r_trunc.status, ExecutionStatus.ERROR)
            self.assertFalse(r_trunc.is_mock)
            self.assertIsNone(r_trunc.structured_json)
            self.assertIn("MAX_TOKENS", r_trunc.error_message or "")
            self.assertEqual(r_trunc.usage.input_tokens, 43)
            self.assertEqual(r_trunc.usage.output_tokens, 256)

            # 4. Malformed/truncated JSON without finish_reason still rejected (never SUCCESS)
            llm_malformed = GeminiLLMProvider(
                cfg,
                client_factory=lambda k: SimpleNamespace(
                    models=_InspectableModels(
                        lambda kw: SimpleNamespace(
                            text='{"status": "ok", "provider": "gem',
                            usage_metadata=SimpleNamespace(prompt_token_count=30, candidates_token_count=10),
                        )
                    )
                ),
            )
            r_mal = llm_malformed.reason(TextReasoningRequest("sys", "usr", json_schema=schema))
            self.assertEqual(r_mal.status, ExecutionStatus.ERROR)
            self.assertIn("Invalid JSON output", r_mal.error_message or "")

            # 5. Blocked finish reason (SAFETY) on plain-text or VLM request rejected cleanly
            llm_safety = GeminiLLMProvider(
                cfg,
                client_factory=lambda k: SimpleNamespace(
                    models=_InspectableModels(
                        lambda kw: SimpleNamespace(
                            text="partial output",
                            candidates=[SimpleNamespace(finish_reason=types.FinishReason.SAFETY)],
                        )
                    )
                ),
            )
            r_safe = llm_safety.reason(TextReasoningRequest("sys", "usr", json_schema=None))
            self.assertEqual(r_safe.status, ExecutionStatus.ERROR)
            self.assertIn("SAFETY", r_safe.error_message or "")

            # 6. VLM optional missing schema preserves response_mime_type without response_json_schema + LOW thinking + preserves usage on truncation
            vlm_trunc = GeminiVLMProvider(
                cfg,
                client_factory=lambda k: SimpleNamespace(
                    models=_InspectableModels(
                        lambda kw: SimpleNamespace(
                            text='{"visible_products_objects": ["chair"',
                            candidates=[SimpleNamespace(finish_reason=types.FinishReason.MAX_TOKENS)],
                            usage_metadata=SimpleNamespace(prompt_token_count=300, candidates_token_count=20),
                        )
                    )
                ),
            )
            r_vlm = vlm_trunc.inspect(
                VisualInspectionRequest(
                    asset=self.sample_img,
                    prompt="Inspect",
                    image_inputs=(ImageInput(path=self.sample_img_path),),
                    json_schema=None,
                )
            )
            self.assertEqual(r_vlm.status, ExecutionStatus.ERROR)
            self.assertEqual(r_vlm.record.status, InspectionStatus.FAILED)
            self.assertEqual(seen_configs[-1]["response_mime_type"], "application/json")
            self.assertNotIn("response_json_schema", seen_configs[-1])
            self.assertEqual(seen_configs[-1]["thinking_config"], {"thinking_level": "LOW"})
            self.assertEqual(r_vlm.usage.input_tokens, 300)
            self.assertEqual(r_vlm.usage.output_tokens, 20)
        finally:
            if old is None:
                os.environ.pop("GEMINI_API_KEY", None)
            else:
                os.environ["GEMINI_API_KEY"] = old

    def test_openai_llm_vlm_retry_rate_limit_and_secret_redaction(self) -> None:
        import os
        secret = "sk-OpenAISecretKey999999"
        old = os.environ.get("OPENAI_API_KEY")
        os.environ["OPENAI_API_KEY"] = secret
        try:
            cfg = self._cfg(ProviderKind.OPENAI, "OPENAI_API_KEY", retries=2)
            calls = {"n": 0}
            sleeps: list[float] = []

            class _FakeCompletions:
                def create(self, **kwargs):
                    calls["n"] += 1
                    if calls["n"] == 1:
                        raise _RateLimitError(f"429 rate limit for key {secret}")
                    return SimpleNamespace(
                        choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": true}'))],
                        usage=SimpleNamespace(prompt_tokens=200, completion_tokens=40),
                    )

            o_llm = OpenAILLMProvider(
                cfg,
                client_factory=lambda k, t: SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions())),
                sleep_fn=sleeps.append,
            )
            resp = o_llm.reason(TextReasoningRequest("sys", "usr", json_schema={"type": "object", "required": ["ok"]}))
            self.assertEqual(resp.status, ExecutionStatus.SUCCESS)
            self.assertEqual(calls["n"], 2)
            self.assertEqual(len(sleeps), 1)

            # Auth error must NOT retry and must scrub secret
            auth_calls = {"n": 0}

            class _AuthFailCompletions:
                def create(self, **kwargs):
                    auth_calls["n"] += 1
                    raise _AuthError(f"401 Unauthorized using {secret}")

            o_fail = OpenAILLMProvider(
                cfg,
                client_factory=lambda k, t: SimpleNamespace(chat=SimpleNamespace(completions=_AuthFailCompletions())),
                sleep_fn=lambda _: None,
            )
            r_auth = o_fail.reason(TextReasoningRequest("sys", "usr"))
            self.assertEqual(r_auth.status, ExecutionStatus.ERROR)
            self.assertFalse(r_auth.is_mock)
            self.assertEqual(auth_calls["n"], 1)
            self.assertNotIn(secret, r_auth.error_message or "")
            self.assertIn("[REDACTED]", r_auth.error_message or "")

            # OpenAI VLM with invalid JSON must return FAILED, never compliant
            class _BadVLMCompletions:
                def create(self, **kwargs):
                    return SimpleNamespace(
                        choices=[SimpleNamespace(message=SimpleNamespace(content="not-json"))],
                        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
                    )

            o_vlm = OpenAIVLMProvider(
                cfg,
                client_factory=lambda k, t: SimpleNamespace(chat=SimpleNamespace(completions=_BadVLMCompletions())),
            )
            r_vlm = o_vlm.inspect(
                VisualInspectionRequest(self.sample_img, "Inspect", image_inputs=(ImageInput(self.sample_img_path),))
            )
            self.assertEqual(r_vlm.status, ExecutionStatus.ERROR)
            self.assertEqual(r_vlm.record.status, InspectionStatus.FAILED)
        finally:
            if old is None:
                os.environ.pop("OPENAI_API_KEY", None)
            else:
                os.environ["OPENAI_API_KEY"] = old

    def test_anthropic_llm_vlm_timeout_exhausted_and_uncertain(self) -> None:
        import os
        secret = "sk-ant-AnthropicSecret88888"
        old = os.environ.get("ANTHROPIC_API_KEY")
        os.environ["ANTHROPIC_API_KEY"] = secret
        try:
            cfg = self._cfg(ProviderKind.ANTHROPIC, "ANTHROPIC_API_KEY", retries=2)
            timeout_calls = {"n": 0}

            class _TimeoutMessages:
                def create(self, **kwargs):
                    timeout_calls["n"] += 1
                    raise TimeoutError("Request timed out")

            a_timeout = AnthropicLLMProvider(
                cfg,
                client_factory=lambda k, t: SimpleNamespace(messages=_TimeoutMessages()),
                sleep_fn=lambda _: None,
            )
            r_to = a_timeout.reason(TextReasoningRequest("sys", "usr"))
            self.assertEqual(r_to.status, ExecutionStatus.ERROR)
            self.assertFalse(r_to.is_mock)
            self.assertEqual(timeout_calls["n"], 3)  # 1 initial + 2 retries

            # VLM returning low confidence -> UNCERTAIN
            uncertain_payload = {
                "visible_products_objects": ["phone"],
                "people_and_actions": [],
                "visible_text": [],
                "placement_and_composition": "blurry",
                "brand_product_visibility": "unclear",
                "confidence": 0.35,
                "uncertain": True,
                "uncertainty_notes": "Low light obscures branding.",
            }

            class _UncertainMessages:
                def create(self, **kwargs):
                    return SimpleNamespace(
                        content=[SimpleNamespace(type="text", text=json.dumps(uncertain_payload))],
                        usage=SimpleNamespace(input_tokens=80, output_tokens=30),
                    )

            a_vlm = AnthropicVLMProvider(
                cfg,
                client_factory=lambda k, t: SimpleNamespace(messages=_UncertainMessages()),
            )
            r_vlm = a_vlm.inspect(
                VisualInspectionRequest(self.sample_img, "Inspect", image_inputs=(ImageInput(self.sample_img_path),))
            )
            self.assertEqual(r_vlm.status, ExecutionStatus.SUCCESS)
            self.assertEqual(r_vlm.record.status, InspectionStatus.UNCERTAIN)
        finally:
            if old is None:
                os.environ.pop("ANTHROPIC_API_KEY", None)
            else:
                os.environ["ANTHROPIC_API_KEY"] = old


if __name__ == "__main__":
    unittest.main()
