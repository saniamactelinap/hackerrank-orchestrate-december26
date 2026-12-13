"""Strongly typed request, response, usage, and validation models for code/ai/."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from code.creative.models import MediaAssetMetadata, VisualInspectionRecord
    from code.schemas import VideoSegmentMetric


class ProviderKind(str, Enum):
    MOCK = "mock"
    GEMINI = "gemini"
    OPENAI = "openai"
    ANTHROPIC = "anthropic"


class ExecutionStatus(str, Enum):
    SUCCESS = "success"
    MOCK_RESULT = "mock_result"
    UNAVAILABLE = "unavailable"
    ERROR = "error"


@dataclass(frozen=True)
class ImageInput:
    """Single image or extracted video-frame input passed to a VLM provider."""

    path: Path
    mime_type: str = "image/jpeg"
    frame_index: int | None = None
    timestamp_ms: int | None = None
    label: str | None = None


@dataclass(frozen=True)
class UsageMetadata:
    """Provider-neutral token, cost, latency, and status telemetry."""

    provider: str
    model: str
    execution_status: ExecutionStatus
    is_mock: bool
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    estimated_cost_usd: Decimal | None = None
    latency_ms: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "execution_status": self.execution_status.value,
            "is_mock": self.is_mock,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
            "estimated_cost_usd": (
                str(self.estimated_cost_usd) if self.estimated_cost_usd is not None else None
            ),
            "latency_ms": self.latency_ms,
        }


@dataclass(frozen=True)
class TextReasoningRequest:
    """Input payload for a provider-independent LLM text reasoning call."""

    system_prompt: str
    user_prompt: str
    json_schema: dict[str, Any] | None = None
    temperature: float = 0.0
    max_output_tokens: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TextReasoningResponse:
    """Structured output and telemetry returned by an LLM reasoning provider."""

    status: ExecutionStatus
    raw_text: str | None
    structured_json: dict[str, Any] | None
    usage: UsageMetadata
    is_mock: bool
    error_message: str | None = None


@dataclass(frozen=True)
class VisualInspectionRequest:
    """Input payload for image or video-frame inspection by a VLM provider."""

    asset: MediaAssetMetadata
    prompt: str
    image_inputs: tuple[ImageInput, ...] = ()
    video_segments: tuple[VideoSegmentMetric, ...] = ()
    json_schema: dict[str, Any] | None = None
    prompt_version: str = "v1"


@dataclass(frozen=True)
class VisualInspectionResponse:
    """Structured creative inspection output and telemetry from a VLM provider."""

    status: ExecutionStatus
    record: VisualInspectionRecord
    usage: UsageMetadata
    is_mock: bool
    error_message: str | None = None


def validate_structured_payload(
    payload: Any, json_schema: dict[str, Any] | None
) -> tuple[bool, list[str]]:
    """Validate structured JSON output against a JSON Schema (graceful fallback if no jsonschema)."""
    if json_schema is None:
        return isinstance(payload, dict), ([] if isinstance(payload, dict) else ["Payload is not a JSON object."])
    if not isinstance(payload, dict):
        return False, [f"Expected dict payload, got {type(payload).__name__}."]

    try:
        import jsonschema  # type: ignore

        validator = jsonschema.Draft7Validator(json_schema)
        errs = [e.message for e in validator.iter_errors(payload)]
        return (len(errs) == 0), errs
    except ImportError:
        errors: list[str] = []
        for req_key in json_schema.get("required", []):
            if req_key not in payload:
                errors.append(f"Missing required key: {req_key}")
        props = json_schema.get("properties", {})
        type_map = {
            "string": str,
            "integer": int,
            "number": (int, float),
            "boolean": bool,
            "array": list,
            "object": dict,
        }
        for k, spec in props.items():
            if k in payload and "type" in spec:
                expected = type_map.get(spec["type"])
                if expected is not None and payload[k] is not None:
                    if spec["type"] == "integer" and isinstance(payload[k], bool):
                        errors.append(f"Field '{k}' must be integer, got bool.")
                    elif not isinstance(payload[k], expected):
                        errors.append(f"Field '{k}' expected {spec['type']}, got {type(payload[k]).__name__}.")
        return (len(errors) == 0), errors
