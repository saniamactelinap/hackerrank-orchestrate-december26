"""Provider-independent visual inspection interface and safe uninspected default."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Protocol, Sequence

from code.schemas import VideoSegmentMetric

from .models import InspectionStatus, MediaAssetMetadata, TimestampEvidence, VisualInspectionRecord


class VisualInspector(Protocol):
    """Provider-independent interface for inspecting image or video creative assets."""

    provider_name: str
    model_name: str

    def inspect_asset(
        self,
        asset: MediaAssetMetadata,
        *,
        video_segments: Sequence[VideoSegmentMetric] = (),
        prompt_version: str = "v1",
    ) -> VisualInspectionRecord:
        """Inspect one media asset and return a structured, provenance-tracked record."""
        ...


class UninspectedVisualInspector:
    """Offline placeholder inspector that marks assets UNINSPECTED without inventing findings."""

    provider_name = "offline_stub"
    model_name = "none"

    def inspect_asset(
        self,
        asset: MediaAssetMetadata,
        *,
        video_segments: Sequence[VideoSegmentMetric] = (),
        prompt_version: str = "v1",
    ) -> VisualInspectionRecord:
        if not asset.file_exists or asset.sha256 is None:
            return VisualInspectionRecord(
                relative_path=asset.relative_path,
                asset_sha256=asset.sha256 or "",
                media_type=asset.media_type,
                status=InspectionStatus.FAILED,
                confidence=None,
                uncertainty_notes="Asset file missing on disk.",
                inspector_provider=self.provider_name,
                inspector_model=self.model_name,
                inspected_at=datetime.now(timezone.utc).isoformat(),
                prompt_version=prompt_version,
                error_message=f"File not found: {asset.relative_path}",
            )

        segment_stubs = tuple(
            TimestampEvidence(
                start_ms=seg.segment_start_ms,
                end_ms=seg.segment_end_ms,
                note="Segment window awaiting VLM visual inspection.",
            )
            for seg in video_segments
        )
        return VisualInspectionRecord(
            relative_path=asset.relative_path,
            asset_sha256=asset.sha256,
            media_type=asset.media_type,
            status=InspectionStatus.UNINSPECTED,
            confidence=None,
            uncertainty_notes="Asset indexed with verified hash; visual inspection not yet executed.",
            supporting_timestamps=segment_stubs,
            inspector_provider=self.provider_name,
            inspector_model=self.model_name,
            inspected_at=None,
            prompt_version=prompt_version,
        )
