"""Composite-key, hash-validated JSON cache for visual inspection records."""

from __future__ import annotations

import json
from pathlib import Path

from .models import InspectionStatus, MediaAssetMetadata, VisualInspectionRecord


def make_cache_key(
    relative_path: str,
    asset_sha256: str,
    provider: str,
    model: str,
    prompt_version: str,
    config_fingerprint: str = "default",
) -> str:
    """Build deterministic composite key spanning asset hash, provider, model, prompt, and config."""
    return f"{relative_path}::{asset_sha256}::{provider}::{model}::{prompt_version}::{config_fingerprint}"


class CreativeInspectionCache:
    """Stores and retrieves VisualInspectionRecord entries with strict provenance keying."""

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
            "schema_version": 2,
            "record_count": len(self._records),
            "records": {k: v.to_dict() for k, v in sorted(self._records.items())},
        }
        target.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        return target

    def put(self, record: VisualInspectionRecord) -> str:
        key = make_cache_key(
            record.relative_path,
            record.asset_sha256,
            record.inspector_provider,
            record.inspector_model,
            record.prompt_version,
            record.config_fingerprint,
        )
        self._records[key] = record
        return key

    def lookup(
        self,
        asset: MediaAssetMetadata,
        *,
        provider: str,
        model: str,
        prompt_version: str = "v1",
        config_fingerprint: str = "default",
    ) -> VisualInspectionRecord | None:
        """Exact lookup requiring asset hash, provider, model, prompt_version, and config match."""
        if asset.sha256 is None:
            return None
        key = make_cache_key(
            asset.relative_path,
            asset.sha256,
            provider,
            model,
            prompt_version,
            config_fingerprint,
        )
        rec = self._records.get(key)
        if rec is None or rec.asset_sha256 != asset.sha256:
            return None
        return rec

    def get(self, asset: MediaAssetMetadata) -> VisualInspectionRecord | None:
        """Return latest matching record by relative_path and SHA-256 (any non-failed provider)."""
        if asset.sha256 is None:
            return None
        matches = [
            rec
            for rec in self._records.values()
            if rec.relative_path == asset.relative_path and rec.asset_sha256 == asset.sha256
        ]
        if not matches:
            return None
        # Prefer inspected/uncertain over uninspected/failed when provider isn't pinned
        priority = {
            InspectionStatus.INSPECTED: 3,
            InspectionStatus.UNCERTAIN: 2,
            InspectionStatus.UNINSPECTED: 1,
            InspectionStatus.FAILED: 0,
        }
        matches.sort(key=lambda r: (priority.get(r.status, 0), r.inspected_at or ""), reverse=True)
        return matches[0]

    def get_status(self, asset: MediaAssetMetadata) -> InspectionStatus:
        rec = self.get(asset)
        return rec.status if rec is not None else InspectionStatus.UNINSPECTED

    def all_records(self) -> dict[str, VisualInspectionRecord]:
        return dict(self._records)
