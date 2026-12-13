"""Shared retry, backoff, secret redaction, cost, and JSON extraction utilities for adapters."""

from __future__ import annotations

import base64
import json
import random
import re
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, TypeVar

from code.ai.config import AIProviderConfig
from code.ai.models import (
    ExecutionStatus,
    UsageMetadata,
    VisualInspectionRequest,
    VisualInspectionResponse,
    validate_structured_payload,
)
from code.creative.models import InspectionStatus, TimestampEvidence, VisualInspectionRecord

T = TypeVar("T")

MAX_ALLOWED_RETRIES = 5


class AdapterAuthenticationError(RuntimeError):
    """Non-retryable authentication/authorization failure (401/403)."""


class AdapterTransientError(RuntimeError):
    """Retryable transient error (429 rate limit, 5xx, network timeout)."""


class AdapterPermanentError(RuntimeError):
    """Non-retryable client or schema failure."""


def sanitize_error_message(message: str, secrets: tuple[str | None, ...] = ()) -> str:
    """Scrub any known API key or bearer token from error strings before logging."""
    cleaned = message
    for sec in secrets:
        if sec and len(sec) >= 6:
            cleaned = cleaned.replace(sec, "[REDACTED]")
    cleaned = re.sub(r"(sk-[A-Za-z0-9_\-]{8,}|AIza[A-Za-z0-9_\-]{8,})", "[REDACTED]", cleaned)
    return cleaned


def encode_image_base64(path: Path) -> tuple[str, str]:
    """Read an image file and return (base64_str, mime_type)."""
    suffix = path.suffix.lower()
    mime = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }.get(suffix, "image/jpeg")
    raw = path.read_bytes()
    return base64.b64encode(raw).decode("ascii"), mime


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Parse JSON object from raw model text, stripping optional markdown code fences."""
    text = raw_text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError(f"Expected JSON object, got {type(parsed).__name__}")
    return parsed


def compute_estimated_cost(
    config: AIProviderConfig,
    input_tokens: int | None,
    output_tokens: int | None,
) -> Decimal | None:
    """Calculate estimated USD cost strictly from known token counts and configured pricing."""
    if (
        input_tokens is None
        or output_tokens is None
        or config.input_cost_per_1m_usd is None
        or config.output_cost_per_1m_usd is None
    ):
        return None
    million = Decimal("1000000")
    cost = (
        Decimal(input_tokens) * config.input_cost_per_1m_usd / million
        + Decimal(output_tokens) * config.output_cost_per_1m_usd / million
    )
    return cost.quantize(Decimal("0.000001"))


def execute_with_retry(
    fn: Callable[[], T],
    *,
    max_retries: int,
    base_delay_seconds: float = 0.5,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[T, int]:
    """Run fn with bounded exponential backoff on AdapterTransientError. Returns (result, attempts)."""
    effective_max = min(max(0, max_retries), MAX_ALLOWED_RETRIES)
    attempts = 0
    while True:
        attempts += 1
        try:
            return fn(), attempts
        except AdapterAuthenticationError:
            raise
        except AdapterPermanentError:
            raise
        except AdapterTransientError:
            if attempts > effective_max:
                raise
            delay = base_delay_seconds * (2 ** (attempts - 1)) + random.uniform(0.0, 0.1 * base_delay_seconds)
            sleep_fn(delay)


def build_usage(
    config: AIProviderConfig,
    status: ExecutionStatus,
    *,
    input_tokens: int | None,
    output_tokens: int | None,
    latency_ms: int,
) -> UsageMetadata:
    total = (
        (input_tokens + output_tokens)
        if (input_tokens is not None and output_tokens is not None)
        else None
    )
    return UsageMetadata(
        provider=config.provider.value,
        model=config.model,
        execution_status=status,
        is_mock=False,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total,
        estimated_cost_usd=compute_estimated_cost(config, input_tokens, output_tokens),
        latency_ms=latency_ms,
    )


def classify_sdk_exception(exc: Exception, secrets: tuple[str | None, ...] = ()) -> Exception:
    """Map vendor SDK/HTTP exceptions into Auth, Transient, or Permanent adapter errors."""
    msg = sanitize_error_message(str(exc), secrets)
    low = msg.lower()
    status_code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if status_code in (401, 403) or "unauthorized" in low or "invalid api key" in low or "authentication" in low or "permission_denied" in low:
        return AdapterAuthenticationError(msg)
    if (
        status_code in (408, 429, 500, 502, 503, 504)
        or "rate limit" in low
        or "429" in low
        or "timeout" in low
        or "timed out" in low
        or "temporarily unavailable" in low
        or isinstance(exc, TimeoutError)
    ):
        return AdapterTransientError(msg)
    return AdapterPermanentError(msg)


def parse_and_validate_json(
    raw_text: str,
    json_schema: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Parse JSON and validate against optional schema; returns (payload, error_msg)."""
    try:
        payload = extract_json_object(raw_text)
    except Exception as exc:
        return None, f"Invalid JSON output: {exc}"
    ok, errs = validate_structured_payload(payload, json_schema)
    if not ok:
        return None, "Schema validation failed: " + "; ".join(errs)
    return payload, None


def build_visual_record_from_payload(
    request: VisualInspectionRequest,
    payload: dict[str, Any],
    *,
    provider_name: str,
    model_name: str,
) -> VisualInspectionRecord:
    """Construct a provenance-tracked VisualInspectionRecord from validated VLM JSON."""
    conf = payload.get("confidence")
    uncertain = bool(payload.get("uncertain", False)) or (
        conf is not None and float(conf) < 0.5
    )
    status = InspectionStatus.UNCERTAIN if uncertain else InspectionStatus.INSPECTED
    ts_list = tuple(
        TimestampEvidence(
            start_ms=img.timestamp_ms or 0,
            frame_index=img.frame_index,
            note=img.label or "Inspected frame",
        )
        for img in request.image_inputs
        if img.timestamp_ms is not None or img.frame_index is not None
    )
    return VisualInspectionRecord(
        relative_path=request.asset.relative_path,
        asset_sha256=request.asset.sha256 or "",
        media_type=request.asset.media_type,
        status=status,
        visible_products_objects=tuple(payload.get("visible_products_objects", ())),
        people_and_actions=tuple(payload.get("people_and_actions", ())),
        visible_text=tuple(payload.get("visible_text", ())),
        placement_and_composition=payload.get("placement_and_composition"),
        brand_product_visibility=payload.get("brand_product_visibility"),
        confidence=float(conf) if conf is not None else None,
        uncertainty_notes=payload.get("uncertainty_notes"),
        supporting_timestamps=ts_list,
        inspector_provider=provider_name,
        inspector_model=model_name,
        inspected_at=datetime.now(timezone.utc).isoformat(),
        prompt_version=request.prompt_version,
    )


def build_failed_visual_response(
    config: AIProviderConfig,
    request: VisualInspectionRequest,
    error_message: str,
    *,
    latency_ms: int = 0,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
) -> VisualInspectionResponse:
    """Build an explicit FAILED / ERROR VisualInspectionResponse without fabricating compliance."""
    rec = VisualInspectionRecord(
        relative_path=request.asset.relative_path,
        asset_sha256=request.asset.sha256 or "",
        media_type=request.asset.media_type,
        status=InspectionStatus.FAILED,
        inspector_provider=config.provider.value,
        inspector_model=config.model,
        inspected_at=datetime.now(timezone.utc).isoformat(),
        prompt_version=request.prompt_version,
        error_message=error_message,
    )
    return VisualInspectionResponse(
        status=ExecutionStatus.ERROR,
        record=rec,
        usage=build_usage(
            config,
            ExecutionStatus.ERROR,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=latency_ms,
        ),
        is_mock=False,
        error_message=error_message,
    )
