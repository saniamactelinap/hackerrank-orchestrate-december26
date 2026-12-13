"""Hash-validated JSON cache for visual inspection records and provenance."""

from __future__ import annotations

import json
from pathlib import Path

from .models import InspectionStatus, MediaAssetMetadata, VisualInspectionRecord


class CreativeInspectionCache:
    """Stores and retrieves VisualInspectionRecord entries keyed by path and SHA-256."""

    def __init__(self, cache_path: Path | None = None) -> None:
        self.cache_path = cache_path
        self._records: dict[str, VisualInspectionRecord] = {}
        if cache_path is not None and cache_path.is_file():
            self.load(cache_path)

    def load(self, path: Path) -> None:
        raw = json.loads(path.read_text(encoding="utf-8"))
        entries = raw.get("records", {})
        self._records = {
            k: VisualInspectionRecord.from_dict(v) for k, v in entries.items()
        }

    def save(self, path: Path | None = None) -> Path:
        target = path or self.cache_path
        if target is None:
            raise ValueError("No cache_path configured for saving")
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": 1,
            "record_count": len(self._records),
            "records": {k: v.to_dict() for k, v in sorted(self._records.items())},
        }
        target.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        return target

    def put(self, record: VisualInspectionRecord) -> None:
        self._records[record.relative_path] = record

    def get(
        self, asset: MediaAssetMetadata
    ) -> VisualInspectionRecord | None:
        """Return cached record only if the asset SHA-256 matches (invalidates stale entries)."""
        rec = self._records.get(asset.relative_path)
        if rec is None:
            return None
        if asset.sha256 is None or rec.asset_sha256 != asset.sha256:
            return None
        return rec

    def get_status(self, asset: MediaAssetMetadata) -> InspectionStatus:
        rec = self.get(asset)
        return rec.status if rec is not None else InspectionStatus.UNINSPECTED

    def all_records(self) -> dict[str, VisualInspectionRecord]:
        return dict(self._records)
