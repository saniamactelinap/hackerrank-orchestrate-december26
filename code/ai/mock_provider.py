"""Deterministic, zero-network mock LLM and VLM providers for offline testing."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable

from code.creative.models import InspectionStatus, TimestampEvidence, VisualInspectionRecord

from .models import (
    ExecutionStatus,
    TextReasoningRequest,
    TextReasoningResponse,
    UsageMetadata,
    VisualInspectionRequest,
    VisualInspectionResponse,
    validate_structured_payload,
)


def _estimate_tokens(text: str) -> int:
    return max(1, len(text.split()))


def _stub_value_for_schema(prop_spec: dict[str, Any], key_name: str) -> Any:
    if "enum" in prop_spec and prop_spec["enum"]:
        return prop_spec["enum"][0]
    ptype = prop_spec.get("type", "string")
    if ptype == "boolean":
        return False
    if ptype == "integer":
        return 0
    if ptype == "number":
        return 0.0
    if ptype == "array":
        return []
    if ptype == "object":
        return {}
    return f"MOCK_PLACEHOLDER_{key_name}"


class MockLLMProvider:
    """Offline mock LLM provider that produces deterministic, explicitly marked test results."""

    provider_name = "mock"
    is_mock = True

    def __init__(
        self,
        model_name: str = "mock-offline-v1",
        *,
        custom_responder: Callable[[TextReasoningRequest], dict[str, Any]] | None = None,
        simulate_unavailable: bool = False,
        simulate_error: str | None = None,
    ) -> None:
        self.model_name = model_name
        self._custom_responder = custom_responder
        self._simulate_unavailable = simulate_unavailable
        self._simulate_error = simulate_error

    def reason(self, request: TextReasoningRequest) -> TextReasoningResponse:
        in_tokens = _estimate_tokens(request.system_prompt) + _estimate_tokens(request.user_prompt)

        if self._simulate_error is not None:
            usage = UsageMetadata(
                provider=self.provider_name,
                model=self.model_name,
                execution_status=ExecutionStatus.ERROR,
                is_mock=True,
                input_tokens=in_tokens,
                output_tokens=0,
                total_tokens=in_tokens,
                estimated_cost_usd=Decimal("0.000000"),
                latency_ms=0,
            )
            return TextReasoningResponse(
                status=ExecutionStatus.ERROR,
                raw_text=None,
                structured_json=None,
                usage=usage,
                is_mock=True,
                error_message=f"MOCK_ERROR: {self._simulate_error}",
            )

        if self._simulate_unavailable:
            usage = UsageMetadata(
                provider=self.provider_name,
                model=self.model_name,
                execution_status=ExecutionStatus.UNAVAILABLE,
                is_mock=True,
                input_tokens=in_tokens,
                output_tokens=0,
                total_tokens=in_tokens,
                estimated_cost_usd=Decimal("0.000000"),
                latency_ms=0,
            )
            return TextReasoningResponse(
                status=ExecutionStatus.UNAVAILABLE,
                raw_text=None,
                structured_json=None,
                usage=usage,
                is_mock=True,
                error_message="MOCK_UNAVAILABLE: Offline mock configured as unavailable.",
            )

        if self._custom_responder is not None:
            payload = self._custom_responder(request)
        elif request.json_schema is not None:
            payload = {}
            props = request.json_schema.get("properties", {})
            for req_key in request.json_schema.get("required", []):
                spec = props.get(req_key, {})
                payload[req_key] = _stub_value_for_schema(spec, req_key)
            if request.json_schema.get("additionalProperties", True):
                payload["is_mock"] = True
                payload["mock_notice"] = "MOCK/TEST RESULT: No real LLM inference occurred."
        else:
            payload = {
                "is_mock": True,
                "mock_notice": "MOCK/TEST RESULT: No real LLM inference occurred.",
                "summary": "Deterministic offline mock reasoning output.",
            }

        ok, errs = validate_structured_payload(payload, request.json_schema)
        raw_text = json.dumps(payload, sort_keys=True)
        out_tokens = _estimate_tokens(raw_text)

        if not ok:
            usage = UsageMetadata(
                provider=self.provider_name,
                model=self.model_name,
                execution_status=ExecutionStatus.ERROR,
                is_mock=True,
                input_tokens=in_tokens,
                output_tokens=out_tokens,
                total_tokens=in_tokens + out_tokens,
                estimated_cost_usd=Decimal("0.000000"),
                latency_ms=0,
            )
            return TextReasoningResponse(
                status=ExecutionStatus.ERROR,
                raw_text=raw_text,
                structured_json=None,
                usage=usage,
                is_mock=True,
                error_message="Structured schema validation failed: " + "; ".join(errs),
            )

        usage = UsageMetadata(
            provider=self.provider_name,
            model=self.model_name,
            execution_status=ExecutionStatus.MOCK_RESULT,
            is_mock=True,
            input_tokens=in_tokens,
            output_tokens=out_tokens,
            total_tokens=in_tokens + out_tokens,
            estimated_cost_usd=Decimal("0.000000"),
            latency_ms=0,
        )
        return TextReasoningResponse(
            status=ExecutionStatus.MOCK_RESULT,
            raw_text=raw_text,
            structured_json=payload,
            usage=usage,
            is_mock=True,
        )


class MockVLMProvider:
    """Offline mock VLM provider that NEVER fabricates visual findings or compliance."""

    provider_name = "mock"
    is_mock = True

    def __init__(
        self,
        model_name: str = "mock-vlm-offline-v1",
        *,
        simulate_uncertain: bool = False,
        simulate_error: str | None = None,
    ) -> None:
        self.model_name = model_name
        self._simulate_uncertain = simulate_uncertain
        self._simulate_error = simulate_error

    def inspect(self, request: VisualInspectionRequest) -> VisualInspectionResponse:
        asset = request.asset
        in_tokens = _estimate_tokens(request.prompt) + (len(request.image_inputs) * 256)

        if self._simulate_error is not None or not asset.file_exists or asset.sha256 is None:
            err = self._simulate_error or f"Asset missing on disk: {asset.relative_path}"
            rec = VisualInspectionRecord(
                relative_path=asset.relative_path,
                asset_sha256=asset.sha256 or "",
                media_type=asset.media_type,
                status=InspectionStatus.FAILED,
                confidence=None,
                uncertainty_notes=f"MOCK_ERROR: {err}",
                inspector_provider=self.provider_name,
                inspector_model=self.model_name,
                inspected_at=datetime.now(timezone.utc).isoformat(),
                prompt_version=request.prompt_version,
                error_message=err,
            )
            usage = UsageMetadata(
                provider=self.provider_name,
                model=self.model_name,
                execution_status=ExecutionStatus.ERROR,
                is_mock=True,
                input_tokens=in_tokens,
                output_tokens=0,
                total_tokens=in_tokens,
                estimated_cost_usd=Decimal("0.000000"),
                latency_ms=0,
            )
            return VisualInspectionResponse(
                status=ExecutionStatus.ERROR,
                record=rec,
                usage=usage,
                is_mock=True,
                error_message=err,
            )

        timestamps: list[TimestampEvidence] = [
            TimestampEvidence(
                start_ms=img.timestamp_ms,
                frame_index=img.frame_index,
                note="MOCK: Frame registered; no real visual inspection executed.",
            )
            for img in request.image_inputs
            if img.timestamp_ms is not None
        ]
        for seg in request.video_segments:
            timestamps.append(
                TimestampEvidence(
                    start_ms=seg.segment_start_ms,
                    end_ms=seg.segment_end_ms,
                    note="MOCK: Segment registered; no real visual inspection executed.",
                )
            )

        insp_status = (
            InspectionStatus.UNCERTAIN
            if self._simulate_uncertain
            else InspectionStatus.UNINSPECTED
        )
        rec = VisualInspectionRecord(
            relative_path=asset.relative_path,
            asset_sha256=asset.sha256,
            media_type=asset.media_type,
            status=insp_status,
            confidence=None,
            uncertainty_notes=(
                "MOCK/TEST RESULT: Offline mock provider executed; no real AI visual "
                "inspection occurred and visual compliance is NOT established."
            ),
            supporting_timestamps=tuple(timestamps),
            inspector_provider=self.provider_name,
            inspector_model=self.model_name,
            inspected_at=None,
            prompt_version=request.prompt_version,
        )
        usage = UsageMetadata(
            provider=self.provider_name,
            model=self.model_name,
            execution_status=ExecutionStatus.MOCK_RESULT,
            is_mock=True,
            input_tokens=in_tokens,
            output_tokens=0,
            total_tokens=in_tokens,
            estimated_cost_usd=Decimal("0.000000"),
            latency_ms=0,
        )
        return VisualInspectionResponse(
            status=ExecutionStatus.MOCK_RESULT,
            record=rec,
            usage=usage,
            is_mock=True,
        )
