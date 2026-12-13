"""Google Gemini LLM and VLM provider adapters using lazy google-genai SDK import."""

from __future__ import annotations

import time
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
    execute_with_retry,
    parse_and_validate_json,
    sanitize_error_message,
)


def _default_gemini_client_factory(api_key: str, timeout_seconds: float = 60.0) -> Any:
    try:
        from google import genai  # type: ignore
    except ImportError as exc:
        raise ImportError(
            "google-genai SDK is required for GeminiProvider. Install with: pip install google-genai"
        ) from exc
    return genai.Client(
        api_key=api_key,
        http_options={"timeout": int(max(1.0, timeout_seconds) * 1000)},
    )


def _make_image_part(data: bytes, mime_type: str) -> Any:
    """Build google.genai.types.Part when SDK is installed, else dict for mocked tests."""
    try:
        from google.genai import types  # type: ignore

        return types.Part.from_bytes(data=data, mime_type=mime_type)
    except ImportError:
        return {"mime_type": mime_type, "data": data}


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _build_thinking_config(
    model_name: str,
    *,
    metadata: dict[str, Any] | None = None,
    max_output_tokens: int | None = None,
    is_vlm: bool = False,
) -> dict[str, Any] | None:
    """Select task-appropriate Gemini thinking settings without crippling tight budgets."""
    meta = metadata or {}
    if meta.get("thinking_level"):
        return {"thinking_level": str(meta["thinking_level"]).strip().upper()}
    if meta.get("thinking_budget") is not None:
        return {"thinking_budget": int(meta["thinking_budget"])}

    low = model_name.lower()
    if "gemini-3" not in low and "gemini-4" not in low:
        return None
    if is_vlm:
        return {"thinking_level": "LOW"}
    if max_output_tokens is not None and max_output_tokens <= 1024:
        # Keep thinking concise when a caller explicitly caps total output+thinking tokens.
        return {"thinking_level": "MINIMAL"}
    return {"thinking_level": "MEDIUM"}


def _extract_finish_reason(response: Any) -> str | None:
    candidates = getattr(response, "candidates", None)
    if not candidates:
        return None
    raw_fr = getattr(candidates[0], "finish_reason", None)
    if raw_fr is None:
        return None
    val = getattr(raw_fr, "value", None) or str(raw_fr)
    if "." in val:
        val = val.rsplit(".", 1)[-1]
    cleaned = val.strip().upper()
    return cleaned or None


def _check_response_completeness(
    finish_reason: str | None,
    raw_text: str,
    *,
    output_tokens: int | None = None,
    thoughts_tokens: int | None = None,
) -> str | None:
    """Detect token-limit truncation, blocked finish reasons, or empty responses."""
    if finish_reason is not None and finish_reason not in {"STOP", "FINISH_REASON_UNSPECIFIED"}:
        if finish_reason == "MAX_TOKENS":
            return (
                f"Truncated response: finish_reason=MAX_TOKENS "
                f"(output_tokens={output_tokens}, thoughts_tokens={thoughts_tokens})."
            )
        return f"Incomplete response: finish_reason={finish_reason}."
    if not raw_text or not raw_text.strip():
        return "Incomplete response: empty text output."
    return None


class _GeminiBase:
    provider_name = "gemini"
    is_mock = False

    def __init__(
        self,
        config: AIProviderConfig,
        *,
        client_factory: Callable[..., Any] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config = config
        self.model_name = config.model
        self._sleep_fn = sleep_fn
        api_key = config.get_api_key()
        if not api_key:
            raise MissingCredentialsError(
                f"Gemini adapter requires '{config.api_key_env_var or 'GEMINI_API_KEY'}' to be set."
            )
        self._api_key = api_key
        if client_factory is not None:
            self._client = client_factory(api_key)
        else:
            self._client = _default_gemini_client_factory(api_key, config.timeout_seconds)

    def _extract_tokens(self, response: Any) -> tuple[int | None, int | None, int | None]:
        um = getattr(response, "usage_metadata", None)
        if um is None:
            return None, None, None
        raw_in = getattr(um, "prompt_token_count", None)
        in_tok = raw_in if _is_int(raw_in) else None
        cand_tok = getattr(um, "candidates_token_count", None)
        thoughts_raw = getattr(um, "thoughts_token_count", None)
        thoughts_tok = thoughts_raw if _is_int(thoughts_raw) else None
        cand_valid = cand_tok if _is_int(cand_tok) else None
        if cand_valid is None and thoughts_tok is None:
            out_tok: int | None = None
        else:
            out_tok = (cand_valid or 0) + (thoughts_tok or 0)
        return in_tok, out_tok, thoughts_tok


class GeminiLLMProvider(_GeminiBase):
    """Structured text reasoning adapter for Google Gemini."""

    def reason(self, request: TextReasoningRequest) -> TextReasoningResponse:
        t0 = time.monotonic()

        def _call() -> Any:
            try:
                cfg: dict[str, Any] = {
                    "system_instruction": request.system_prompt,
                    "temperature": request.temperature,
                }
                if request.max_output_tokens is not None:
                    cfg["max_output_tokens"] = request.max_output_tokens
                thinking_cfg = _build_thinking_config(
                    self.model_name,
                    metadata=request.metadata,
                    max_output_tokens=request.max_output_tokens,
                    is_vlm=False,
                )
                if thinking_cfg is not None:
                    cfg["thinking_config"] = thinking_cfg
                if request.json_schema is not None:
                    cfg["response_mime_type"] = "application/json"
                    cfg["response_json_schema"] = request.json_schema
                return self._client.models.generate_content(
                    model=self.model_name,
                    contents=request.user_prompt,
                    config=cfg,
                )
            except Exception as exc:
                raise classify_sdk_exception(exc, (self._api_key,)) from exc

        try:
            resp, _ = execute_with_retry(
                _call, max_retries=self.config.max_retries, sleep_fn=self._sleep_fn
            )
            latency_ms = int((time.monotonic() - t0) * 1000)
            raw_text = getattr(resp, "text", None) or ""
            in_tok, out_tok, thoughts_tok = self._extract_tokens(resp)
            finish_reason = _extract_finish_reason(resp)
            completeness_err = _check_response_completeness(
                finish_reason,
                raw_text,
                output_tokens=out_tok,
                thoughts_tokens=thoughts_tok,
            )
            if completeness_err is not None:
                return TextReasoningResponse(
                    status=ExecutionStatus.ERROR,
                    raw_text=raw_text or None,
                    structured_json=None,
                    usage=build_usage(
                        self.config,
                        ExecutionStatus.ERROR,
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        latency_ms=latency_ms,
                    ),
                    is_mock=False,
                    error_message=completeness_err,
                )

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


class GeminiVLMProvider(_GeminiBase):
    """Multimodal image & extracted-video-frame inspection adapter for Google Gemini."""

    def inspect(self, request: VisualInspectionRequest) -> VisualInspectionResponse:
        t0 = time.monotonic()
        asset = request.asset
        if not asset.file_exists or asset.sha256 is None or not request.image_inputs:
            return build_failed_visual_response(
                self.config, request, "Missing asset file or image inputs for VLM inspection."
            )

        def _call() -> Any:
            try:
                parts: list[Any] = [request.prompt]
                for img in request.image_inputs:
                    parts.append(_make_image_part(img.path.read_bytes(), img.mime_type))
                cfg: dict[str, Any] = {
                    "temperature": 0.0,
                    "response_mime_type": "application/json",
                }
                thinking_cfg = _build_thinking_config(
                    self.model_name,
                    is_vlm=True,
                )
                if thinking_cfg is not None:
                    cfg["thinking_config"] = thinking_cfg
                if request.json_schema is not None:
                    cfg["response_json_schema"] = request.json_schema
                return self._client.models.generate_content(
                    model=self.model_name,
                    contents=parts,
                    config=cfg,
                )
            except Exception as exc:
                raise classify_sdk_exception(exc, (self._api_key,)) from exc

        try:
            resp, _ = execute_with_retry(
                _call, max_retries=self.config.max_retries, sleep_fn=self._sleep_fn
            )
            latency_ms = int((time.monotonic() - t0) * 1000)
            raw_text = getattr(resp, "text", None) or ""
            in_tok, out_tok, thoughts_tok = self._extract_tokens(resp)
            finish_reason = _extract_finish_reason(resp)
            completeness_err = _check_response_completeness(
                finish_reason,
                raw_text,
                output_tokens=out_tok,
                thoughts_tokens=thoughts_tok,
            )
            if completeness_err is not None:
                return build_failed_visual_response(
                    self.config,
                    request,
                    completeness_err,
                    latency_ms=latency_ms,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                )

            payload, err = parse_and_validate_json(raw_text, request.json_schema)
            if err is not None or payload is None:
                return build_failed_visual_response(
                    self.config,
                    request,
                    err or "Empty JSON response from VLM",
                    latency_ms=latency_ms,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                )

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
