"""Anthropic Claude LLM and VLM provider adapters using lazy anthropic SDK import."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Callable

from code.ai.config import AIProviderConfig, MissingCredentialsError
from code.ai.models import (
    ExecutionStatus,
    TextReasoningRequest,
    TextReasoningResponse,
    VisualInspectionRequest,
    VisualInspectionResponse,
)

from .base import (
    build_failed_visual_response,
    build_usage,
    build_visual_record_from_payload,
    classify_sdk_exception,
    encode_image_base64,
    execute_with_retry,
    parse_and_validate_json,
    sanitize_error_message,
)


def _default_anthropic_client_factory(api_key: str, timeout: float) -> Any:
    try:
        from anthropic import Anthropic  # type: ignore
    except ImportError as exc:
        raise ImportError(
            "anthropic SDK is required for AnthropicProvider. Install with: pip install anthropic"
        ) from exc
    return Anthropic(api_key=api_key, timeout=timeout)


class _AnthropicBase:
    provider_name = "anthropic"
    is_mock = False

    def __init__(
        self,
        config: AIProviderConfig,
        *,
        client_factory: Callable[[str, float], Any] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config = config
        self.model_name = config.model
        self._sleep_fn = sleep_fn
        api_key = config.get_api_key()
        if not api_key:
            raise MissingCredentialsError(
                f"Anthropic adapter requires '{config.api_key_env_var or 'ANTHROPIC_API_KEY'}' to be set."
            )
        self._api_key = api_key
        factory = client_factory or _default_anthropic_client_factory
        self._client = factory(api_key, config.timeout_seconds)

    def _extract_tokens(self, response: Any) -> tuple[int | None, int | None]:
        usage = getattr(response, "usage", None)
        if usage is None:
            return None, None
        return getattr(usage, "input_tokens", None), getattr(usage, "output_tokens", None)

    def _extract_text(self, response: Any) -> str:
        blocks = getattr(response, "content", None) or []
        parts = [getattr(b, "text", "") for b in blocks if getattr(b, "type", "") == "text"]
        return "\n".join(p for p in parts if p)


class AnthropicLLMProvider(_AnthropicBase):
    """Structured text reasoning adapter for Anthropic Claude."""

    def reason(self, request: TextReasoningRequest) -> TextReasoningResponse:
        t0 = time.monotonic()

        def _call() -> Any:
            try:
                user_text = request.user_prompt
                if request.json_schema is not None:
                    user_text = f"{user_text}\n\nRespond with valid JSON only, matching the schema."
                return self._client.messages.create(
                    model=self.model_name,
                    system=request.system_prompt,
                    temperature=request.temperature,
                    max_tokens=request.max_output_tokens or 2048,
                    messages=[{"role": "user", "content": user_text}],
                )
            except Exception as exc:
                raise classify_sdk_exception(exc, (self._api_key,)) from exc

        try:
            resp, _ = execute_with_retry(
                _call, max_retries=self.config.max_retries, sleep_fn=self._sleep_fn
            )
            latency_ms = int((time.monotonic() - t0) * 1000)
            raw_text = self._extract_text(resp)
            in_tok, out_tok = self._extract_tokens(resp)
            if request.json_schema is not None:
                payload, err = parse_and_validate_json(raw_text, request.json_schema)
                if err is not None:
                    return TextReasoningResponse(
                        status=ExecutionStatus.ERROR,
                        raw_text=raw_text,
                        structured_json=None,
                        usage=build_usage(
                            self.config, ExecutionStatus.ERROR,
                            input_tokens=in_tok, output_tokens=out_tok, latency_ms=latency_ms,
                        ),
                        is_mock=False,
                        error_message=err,
                    )
            else:
                payload = None
            return TextReasoningResponse(
                status=ExecutionStatus.SUCCESS,
                raw_text=raw_text,
                structured_json=payload,
                usage=build_usage(
                    self.config, ExecutionStatus.SUCCESS,
                    input_tokens=in_tok, output_tokens=out_tok, latency_ms=latency_ms,
                ),
                is_mock=False,
            )
        except Exception as exc:
            latency_ms = int((time.monotonic() - t0) * 1000)
            return TextReasoningResponse(
                status=ExecutionStatus.ERROR,
                raw_text=None,
                structured_json=None,
                usage=build_usage(
                    self.config, ExecutionStatus.ERROR,
                    input_tokens=None, output_tokens=None, latency_ms=latency_ms,
                ),
                is_mock=False,
                error_message=sanitize_error_message(str(exc), (self._api_key,)),
            )


class AnthropicVLMProvider(_AnthropicBase):
    """Multimodal image & extracted-video-frame inspection adapter for Anthropic Claude."""

    def inspect(self, request: VisualInspectionRequest) -> VisualInspectionResponse:
        t0 = time.monotonic()
        asset = request.asset
        if not asset.file_exists or asset.sha256 is None or not request.image_inputs:
            return build_failed_visual_response(
                self.config, request, "Missing asset file or image inputs for VLM inspection."
            )

        def _call() -> Any:
            try:
                blocks: list[dict[str, Any]] = []
                for img in request.image_inputs:
                    b64, mime = encode_image_base64(img.path)
                    blocks.append(
                        {
                            "type": "image",
                            "source": {"type": "base64", "media_type": mime, "data": b64},
                        }
                    )
                blocks.append({"type": "text", "text": f"{request.prompt}\nRespond with valid JSON only."})
                return self._client.messages.create(
                    model=self.model_name,
                    temperature=0.0,
                    max_tokens=1536,
                    messages=[{"role": "user", "content": blocks}],
                )
            except Exception as exc:
                raise classify_sdk_exception(exc, (self._api_key,)) from exc

        try:
            resp, _ = execute_with_retry(
                _call, max_retries=self.config.max_retries, sleep_fn=self._sleep_fn
            )
            latency_ms = int((time.monotonic() - t0) * 1000)
            raw_text = self._extract_text(resp)
            in_tok, out_tok = self._extract_tokens(resp)
            payload, err = parse_and_validate_json(raw_text, request.json_schema)
            if err is not None or payload is None:
                raise ValueError(err or "Empty JSON response from VLM")

            rec = build_visual_record_from_payload(
                request, payload, provider_name=self.provider_name, model_name=self.model_name
            )
            return VisualInspectionResponse(
                status=ExecutionStatus.SUCCESS,
                record=rec,
                usage=build_usage(
                    self.config, ExecutionStatus.SUCCESS,
                    input_tokens=in_tok, output_tokens=out_tok, latency_ms=latency_ms,
                ),
                is_mock=False,
            )
        except Exception as exc:
            latency_ms = int((time.monotonic() - t0) * 1000)
            return build_failed_visual_response(
                self.config,
                request,
                sanitize_error_message(str(exc), (self._api_key,)),
                latency_ms=latency_ms,
            )
