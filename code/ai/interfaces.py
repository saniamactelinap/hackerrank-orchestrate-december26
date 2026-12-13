"""Provider-independent LLM, VLM, and VisualInspector adapter interfaces."""

from __future__ import annotations

from typing import Protocol, Sequence

from code.creative.models import MediaAssetMetadata, VisualInspectionRecord
from code.schemas import VideoSegmentMetric

from .models import (
    ImageInput,
    TextReasoningRequest,
    TextReasoningResponse,
    VisualInspectionRequest,
    VisualInspectionResponse,
)


class LLMReasoningProvider(Protocol):
    """Abstract interface for structured text reasoning providers."""

    provider_name: str
    model_name: str
    is_mock: bool

    def reason(self, request: TextReasoningRequest) -> TextReasoningResponse:
        """Execute structured text reasoning and return response with usage telemetry."""
        ...


class VLMInspectionProvider(Protocol):
    """Abstract interface for image and video-frame visual inspection providers."""

    provider_name: str
    model_name: str
    is_mock: bool

    def inspect(self, request: VisualInspectionRequest) -> VisualInspectionResponse:
        """Inspect an image or video frames and return a structured inspection record."""
        ...


class VLMVisualInspectorAdapter:
    """Adapts any VLMInspectionProvider to the code.creative.VisualInspector protocol."""

    def __init__(self, vlm_provider: VLMInspectionProvider, default_prompt: str = "") -> None:
        self._vlm = vlm_provider
        self.provider_name = vlm_provider.provider_name
        self.model_name = vlm_provider.model_name
        self._default_prompt = default_prompt or (
            "Inspect the creative asset strictly for visible products, objects, people, "
            "actions, readable text, composition, and brand visibility."
        )

    def inspect_asset(
        self,
        asset: MediaAssetMetadata,
        *,
        video_segments: Sequence[VideoSegmentMetric] = (),
        prompt_version: str = "v1",
        image_inputs: Sequence[ImageInput] = (),
    ) -> VisualInspectionRecord:
        req = VisualInspectionRequest(
            asset=asset,
            prompt=self._default_prompt,
            image_inputs=tuple(image_inputs),
            video_segments=tuple(video_segments),
            prompt_version=prompt_version,
        )
        resp = self._vlm.inspect(req)
        return resp.record
