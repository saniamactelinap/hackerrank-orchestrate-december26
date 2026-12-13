"""Typed data models for creative asset manifests and visual inspection results."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class MediaType(str, Enum):
    IMAGE = "image"
    VIDEO = "video"
    TEXT_ONLY = "text_only"


class InspectionStatus(str, Enum):
    UNINSPECTED = "uninspected"
    INSPECTED = "inspected"
    FAILED = "failed"
    UNCERTAIN = "uncertain"


@dataclass(frozen=True)
class MediaAssetMetadata:
    relative_path: str
    media_type: MediaType
    file_exists: bool
    sha256: str | None
    size_bytes: int | None
    width: int | None
    height: int | None
    format_name: str | None
    duration_ms: int | None = None
    fps: float | None = None
    frame_count: int | None = None
    referenced_by_ad_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["media_type"] = self.media_type.value
        d["referenced_by_ad_ids"] = list(self.referenced_by_ad_ids)
        return d


@dataclass(frozen=True)
class AdMediaLink:
    ad_id: str
    campaign_id: str
    ad_source: str
    brand: str
    media_type: MediaType
    is_carousel: bool
    relative_paths: tuple[str, ...]
    missing_paths: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["media_type"] = self.media_type.value
        d["relative_paths"] = list(self.relative_paths)
        d["missing_paths"] = list(self.missing_paths)
        return d


@dataclass(frozen=True)
class CreativeManifest:
    total_ads: int
    total_unique_assets: int
    image_count: int
    video_count: int
    carousel_ad_count: int
    text_only_ad_count: int
    missing_asset_paths: tuple[str, ...]
    unreferenced_disk_paths: tuple[str, ...]
    assets: dict[str, MediaAssetMetadata]
    ad_links: dict[str, AdMediaLink]

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_ads": self.total_ads,
            "total_unique_assets": self.total_unique_assets,
            "image_count": self.image_count,
            "video_count": self.video_count,
            "carousel_ad_count": self.carousel_ad_count,
            "text_only_ad_count": self.text_only_ad_count,
            "missing_asset_paths": list(self.missing_asset_paths),
            "unreferenced_disk_paths": list(self.unreferenced_disk_paths),
            "assets": {k: v.to_dict() for k, v in sorted(self.assets.items())},
            "ad_links": {k: v.to_dict() for k, v in sorted(self.ad_links.items())},
        }


@dataclass(frozen=True)
class TimestampEvidence:
    start_ms: int
    end_ms: int | None = None
    frame_index: int | None = None
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class VisualInspectionRecord:
    relative_path: str
    asset_sha256: str
    media_type: MediaType
    status: InspectionStatus
    visible_products_objects: tuple[str, ...] = ()
    people_and_actions: tuple[str, ...] = ()
    visible_text: tuple[str, ...] = ()
    placement_and_composition: str | None = None
    brand_product_visibility: str | None = None
    confidence: float | None = None
    uncertainty_notes: str | None = None
    supporting_timestamps: tuple[TimestampEvidence, ...] = ()
    inspector_provider: str = "uninspected"
    inspector_model: str = "none"
    inspected_at: str | None = None
    prompt_version: str = "v1"
    config_fingerprint: str = "default"
    error_message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "relative_path": self.relative_path,
            "asset_sha256": self.asset_sha256,
            "media_type": self.media_type.value,
            "status": self.status.value,
            "visible_products_objects": list(self.visible_products_objects),
            "people_and_actions": list(self.people_and_actions),
            "visible_text": list(self.visible_text),
            "placement_and_composition": self.placement_and_composition,
            "brand_product_visibility": self.brand_product_visibility,
            "confidence": self.confidence,
            "uncertainty_notes": self.uncertainty_notes,
            "supporting_timestamps": [t.to_dict() for t in self.supporting_timestamps],
            "inspector_provider": self.inspector_provider,
            "inspector_model": self.inspector_model,
            "inspected_at": self.inspected_at,
            "prompt_version": self.prompt_version,
            "config_fingerprint": self.config_fingerprint,
            "error_message": self.error_message,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "VisualInspectionRecord":
        return cls(
            relative_path=data["relative_path"],
            asset_sha256=data["asset_sha256"],
            media_type=MediaType(data["media_type"]),
            status=InspectionStatus(data["status"]),
            visible_products_objects=tuple(data.get("visible_products_objects", ())),
            people_and_actions=tuple(data.get("people_and_actions", ())),
            visible_text=tuple(data.get("visible_text", ())),
            placement_and_composition=data.get("placement_and_composition"),
            brand_product_visibility=data.get("brand_product_visibility"),
            confidence=data.get("confidence"),
            uncertainty_notes=data.get("uncertainty_notes"),
            supporting_timestamps=tuple(
                TimestampEvidence(**t) for t in data.get("supporting_timestamps", ())
            ),
            inspector_provider=data.get("inspector_provider", "unknown"),
            inspector_model=data.get("inspector_model", "unknown"),
            inspected_at=data.get("inspected_at"),
            prompt_version=data.get("prompt_version", "v1"),
            config_fingerprint=data.get("config_fingerprint", "default"),
            error_message=data.get("error_message"),
        )
