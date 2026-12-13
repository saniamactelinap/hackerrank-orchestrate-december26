"""OpenAI LLM and VLM provider adapters using lazy openai SDK import."""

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


def _default_openai_client_factory(api_key: str, timeout: float) -> Any:
    try:
        from openai import OpenAI  # type: ignore
    except ImportError as exc:
        raise ImportError(
            "openai SDK is required for OpenAIProvider. Install with: pip install openai"
        ) from exc
    return OpenAI(api_key=api_key, timeout=timeout)


class _OpenAIBase:
    provider_name = "openai"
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
                f"OpenAI adapter requires '{config.api_key_env_var or 'OPENAI_API_KEY'}' to be set."
            )
        self._api_key = api_key
        factory = client_factory or _default_openai_client_factory
        self._client = factory(api_key, config.timeout_seconds)

    def _extract_tokens(self, response: Any) -> tuple[int | None, int | None]:
        usage = getattr(response, "usage", None)
        if usage is None:
            return None, None
        return getattr(usage, "prompt_tokens", None), getattr(usage, "completion_tokens", None)


class OpenAILLMProvider(_OpenAIBase):
    """Structured text reasoning adapter for OpenAI Chat Completions."""

    def reason(self, request: TextReasoningRequest) -> TextReasoningResponse:
        t0 = time.monotonic()

        def _call() -> Any:
            try:
                kwargs: dict[str, Any] = {
                    "model": self.model_name,
                    "temperature": request.temperature,
                    "messages": [
                        {"role": "system", "content": request.system_prompt},
                        {"role": "user", "content": request.user_prompt},
                    ],
                }
                if request.max_output_tokens is not None:
                    kwargs["max_tokens"] = request.max_output_tokens
                if request.json_schema is not None:
                    kwargs["response_format"] = {"type": "json_object"}
                return self._client.chat.completions.create(**kwargs)
            except Exception as exc:
                raise classify_sdk_exception(exc, (self._api_key,)) from exc

        try:
            resp, _ = execute_with_retry(
                _call, max_retries=self.config.max_retries, sleep_fn=self._sleep_fn
            )
            latency_ms = int((time.monotonic() - t0) * 1000)
            raw_text = resp.choices[0].message.content or ""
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


class OpenAIVLMProvider(_OpenAIBase):
    """Multimodal image & extracted-video-frame inspection adapter for OpenAI."""

    def inspect(self, request: VisualInspectionRequest) -> VisualInspectionResponse:
        t0 = time.monotonic()
        asset = request.asset
        if not asset.file_exists or asset.sha256 is None or not request.image_inputs:
            return build_failed_visual_response(
                self.config, request, "Missing asset file or image inputs for VLM inspection."
            )

        def _call() -> Any:
            try:
                content: list[dict[str, Any]] = [{"type": "text", "text": request.prompt}]
                for img in request.image_inputs:
                    b64, mime = encode_image_base64(img.path)
                    content.append(
                        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}
                    )
                return self._client.chat.completions.create(
                    model=self.model_name,
                    temperature=0.0,
                    response_format={"type": "json_object"},
                    messages=[{"role": "user", "content": content}],
                )
            except Exception as exc:
                raise classify_sdk_exception(exc, (self._api_key,)) from exc

        try:
            resp, _ = execute_with_retry(
                _call, max_retries=self.config.max_retries, sleep_fn=self._sleep_fn
            )
            latency_ms = int((time.monotonic() - t0) * 1000)
            raw_text = resp.choices[0].message.content or ""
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
