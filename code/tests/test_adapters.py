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
)
from code.ai.adapters import (
    AnthropicLLMProvider,
    AnthropicVLMProvider,
    GeminiLLMProvider,
    GeminiVLMProvider,
    OpenAILLMProvider,
    OpenAIVLMProvider,
)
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
