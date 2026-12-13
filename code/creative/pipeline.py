"""Multimodal creative inspection pipeline for images, carousels, and sampled video frames."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from code.ai.interfaces import VLMInspectionProvider
from code.ai.models import ImageInput, UsageMetadata, VisualInspectionRequest
from code.config import DatasetPaths
from code.schemas import VideoSegmentMetric

from .cache import CreativeInspectionCache
from .constraints import find_visual_constraint_pairs
from .models import (
    CreativeManifest,
    InspectionStatus,
    MediaAssetMetadata,
    MediaType,
    VisualInspectionRecord,
)
from .video_frames import extract_video_frames

VLM_INSPECTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": [
        "visible_products_objects",
        "people_and_actions",
        "visible_text",
        "placement_and_composition",
        "brand_product_visibility",
        "confidence",
        "uncertain",
    ],
    "properties": {
        "visible_products_objects": {"type": "array"},
        "people_and_actions": {"type": "array"},
        "visible_text": {"type": "array"},
        "placement_and_composition": {"type": "string"},
        "brand_product_visibility": {"type": "string"},
        "quality_and_readability": {"type": "string"},
        "audience_mismatch_notes": {"type": "string"},
        "policy_or_constraint_notes": {"type": "string"},
        "confidence": {"type": "number"},
        "uncertain": {"type": "boolean"},
        "uncertainty_notes": {"type": "string"},
    },
}

DEFAULT_IMAGE_PROMPT = (
    "Inspect this marketing creative image strictly for visually observable details. "
    "Return JSON with: visible_products_objects, people_and_actions, visible_text (exact OCR), "
    "placement_and_composition, brand_product_visibility, quality_and_readability, "
    "audience_mismatch_notes, policy_or_constraint_notes, confidence (0.0-1.0), uncertain (boolean), "
    "and uncertainty_notes. Never invent unobservable details."
)


@dataclass(frozen=True)
class CarouselInspectionSummary:
    ad_id: str
    slide_records: tuple[VisualInspectionRecord, ...]
    overall_status: InspectionStatus
    aggregate_summary: str
    cache_hits: int
    cache_misses: int


def build_config_fingerprint(max_frames: int = 8, min_frame_diff: float = 2.0) -> str:
    raw = json.dumps({"max_frames": max_frames, "min_frame_diff": min_frame_diff}, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def _worst_status(statuses: Sequence[InspectionStatus]) -> InspectionStatus:
    if not statuses:
        return InspectionStatus.UNINSPECTED
    if InspectionStatus.FAILED in statuses:
        return InspectionStatus.FAILED
    if InspectionStatus.UNCERTAIN in statuses:
        return InspectionStatus.UNCERTAIN
    if InspectionStatus.UNINSPECTED in statuses:
        return InspectionStatus.UNINSPECTED
    return InspectionStatus.INSPECTED


class CreativeInspectionPipeline:
    """Coordinates hash-cached image, carousel, and video-frame VLM inspections."""

    def __init__(
        self,
        *,
        dataset_dir: Path,
        manifest: CreativeManifest,
        cache: CreativeInspectionCache,
        vlm_provider: VLMInspectionProvider,
        frame_cache_dir: Path | None = None,
        max_video_frames: int = 8,
        min_frame_diff: float = 2.0,
    ) -> None:
        self.dataset_dir = dataset_dir
        self.manifest = manifest
        self.cache = cache
        self.vlm_provider = vlm_provider
        self.frame_cache_dir = frame_cache_dir or (dataset_dir.parent / "code" / "creative" / ".frames_cache")
        self.max_video_frames = max_video_frames
        self.min_frame_diff = min_frame_diff
        self.config_fingerprint = build_config_fingerprint(max_video_frames, min_frame_diff)

    def inspect_asset(
        self,
        relative_path: str,
        *,
        video_segments: Sequence[VideoSegmentMetric] = (),
        prompt_version: str = "v1",
        force_refresh: bool = False,
    ) -> tuple[VisualInspectionRecord, bool, UsageMetadata | None]:
        """Inspect one media asset using cache when hash/provider/model/prompt/config match."""
        asset = self.manifest.assets.get(relative_path)
        if asset is None:
            asset = MediaAssetMetadata(
                relative_path=relative_path,
                media_type=MediaType.IMAGE,
                file_exists=False,
                sha256=None,
                size_bytes=None,
                width=None,
                height=None,
                format_name=None,
            )

        if not force_refresh:
            cached = self.cache.lookup(
                asset,
                provider=self.vlm_provider.provider_name,
                model=self.vlm_provider.model_name,
                prompt_version=prompt_version,
                config_fingerprint=self.config_fingerprint,
            )
            if cached is not None:
                return cached, True, None

        if not asset.file_exists or asset.sha256 is None:
            req = VisualInspectionRequest(
                asset=asset,
                prompt=DEFAULT_IMAGE_PROMPT,
                image_inputs=(),
                video_segments=tuple(video_segments),
                json_schema=VLM_INSPECTION_SCHEMA,
                prompt_version=prompt_version,
            )
            resp = self.vlm_provider.inspect(req)
            return resp.record, False, resp.usage

        if asset.media_type == MediaType.IMAGE:
            image_inputs = (
                ImageInput(
                    path=self.dataset_dir / relative_path,
                    mime_type="image/jpeg",
                    label=relative_path,
                ),
            )
            prompt = DEFAULT_IMAGE_PROMPT
        else:
            frames_dir = self.frame_cache_dir / asset.sha256[:16]
            frames = extract_video_frames(
                self.dataset_dir / relative_path,
                frames_dir,
                video_segments=video_segments,
                max_frames=self.max_video_frames,
                min_frame_diff=self.min_frame_diff,
            )
            image_inputs = tuple(
                ImageInput(
                    path=fr.path,
                    mime_type="image/jpeg",
                    frame_index=fr.frame_index,
                    timestamp_ms=fr.timestamp_ms,
                    label=fr.label,
                )
                for fr in frames
            )
            ts_desc = ", ".join(f"{fr.timestamp_ms}ms (frame {fr.frame_index})" for fr in frames)
            prompt = (
                f"{DEFAULT_IMAGE_PROMPT} Note: Only representative video frames were extracted "
                f"at [{ts_desc}]. Do not claim events occurred outside these sampled timestamps."
            )

        req = VisualInspectionRequest(
            asset=asset,
            prompt=prompt,
            image_inputs=image_inputs,
            video_segments=tuple(video_segments),
            json_schema=VLM_INSPECTION_SCHEMA,
            prompt_version=prompt_version,
        )
        resp = self.vlm_provider.inspect(req)
        rec = resp.record
        if rec.config_fingerprint != self.config_fingerprint:
            rec = VisualInspectionRecord(
                relative_path=rec.relative_path,
                asset_sha256=rec.asset_sha256,
                media_type=rec.media_type,
                status=rec.status,
                visible_products_objects=rec.visible_products_objects,
                people_and_actions=rec.people_and_actions,
                visible_text=rec.visible_text,
                placement_and_composition=rec.placement_and_composition,
                brand_product_visibility=rec.brand_product_visibility,
                confidence=rec.confidence,
                uncertainty_notes=rec.uncertainty_notes,
                supporting_timestamps=rec.supporting_timestamps,
                inspector_provider=rec.inspector_provider,
                inspector_model=rec.inspector_model,
                inspected_at=rec.inspected_at,
                prompt_version=rec.prompt_version,
                config_fingerprint=self.config_fingerprint,
                error_message=rec.error_message,
            )
        # Never cache FAILED inspections so transient errors can be retried cleanly
        if rec.status != InspectionStatus.FAILED:
            self.cache.put(rec)
        return rec, False, resp.usage

    def inspect_ad(
        self,
        ad_id: str,
        *,
        video_segments: Sequence[VideoSegmentMetric] = (),
        prompt_version: str = "v1",
        force_refresh: bool = False,
    ) -> CarouselInspectionSummary:
        """Inspect all media paths of an ad (handling text-only, single, and carousel ads)."""
        link = self.manifest.ad_links.get(ad_id)
        if link is None or not link.relative_paths:
            return CarouselInspectionSummary(
                ad_id=ad_id,
                slide_records=(),
                overall_status=InspectionStatus.UNINSPECTED,
                aggregate_summary=f"Ad {ad_id} has no media attachments (text-only).",
                cache_hits=0,
                cache_misses=0,
            )

        records: list[VisualInspectionRecord] = []
        hits = 0
        misses = 0
        for p in link.relative_paths:
            rec, hit, _ = self.inspect_asset(
                p,
                video_segments=video_segments,
                prompt_version=prompt_version,
                force_refresh=force_refresh,
            )
            records.append(rec)
            if hit:
                hits += 1
            else:
                misses += 1

        overall = _worst_status([r.status for r in records])
        slide_notes = "; ".join(
            f"{Path(r.relative_path).name}: {r.status.value}"
            + (f" ({', '.join(r.visible_products_objects[:3])})" if r.visible_products_objects else "")
            for r in records
        )
        return CarouselInspectionSummary(
            ad_id=ad_id,
            slide_records=tuple(records),
            overall_status=overall,
            aggregate_summary=f"{len(records)} asset(s) [{overall.value}]: {slide_notes}",
            cache_hits=hits,
            cache_misses=misses,
        )

    def inspect_visual_constraint_assets(
        self,
        paths: DatasetPaths,
        *,
        prompt_version: str = "v1",
    ) -> list[tuple[VisualInspectionRecord, bool, UsageMetadata | None]]:
        """Inspect all unique assets attached to the 62 active visual constraint pairs."""
        pairs = find_visual_constraint_pairs(paths, self.manifest, self.cache, scored_only_active=True)
        unique_paths = sorted({mp for p in pairs for mp in p.media_paths})
        results = []
        for mp in unique_paths:
            results.append(self.inspect_asset(mp, prompt_version=prompt_version))
        return results
