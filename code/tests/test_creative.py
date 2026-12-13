"""Tests for creative asset indexing, hash cache invalidation, timestamps, and visual constraints."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from code.config import get_settings
from code.creative import (
    CreativeInspectionCache,
    InspectionStatus,
    MediaAssetMetadata,
    MediaType,
    UninspectedVisualInspector,
    VisualInspectionRecord,
    build_creative_manifest,
    evaluate_visual_compliance,
    find_visual_constraint_pairs,
    index_media_file,
)
from code.retrieval import EvidenceRetriever


class TestCreativeFoundation(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.settings = get_settings()
        cls.manifest = build_creative_manifest(cls.settings.paths)
        cls.retriever = EvidenceRetriever(cls.settings.paths)

    def test_all_media_types_carousels_and_shared_assets(self) -> None:
        self.assertEqual(self.manifest.total_ads, 221)
        self.assertEqual(self.manifest.total_unique_assets, 88)
        self.assertEqual(self.manifest.image_count, 60)
        self.assertEqual(self.manifest.video_count, 28)
        self.assertEqual(self.manifest.carousel_ad_count, 6)
        self.assertEqual(self.manifest.text_only_ad_count, 8)
        self.assertEqual(self.manifest.missing_asset_paths, ())
        self.assertEqual(self.manifest.unreferenced_disk_paths, ())

        # Duplicate / shared asset references across multiple ads
        shared_assets = [
            a for a in self.manifest.assets.values() if len(a.referenced_by_ad_ids) > 1
        ]
        self.assertGreater(len(shared_assets), 0)

    def test_missing_asset_handled_cleanly_without_crashing(self) -> None:
        meta = index_media_file(
            self.settings.paths.dataset_dir,
            "media/nonexistent/missing-creative.jpg",
            referenced_by_ad_ids=("ad_999",),
        )
        self.assertFalse(meta.file_exists)
        self.assertIsNone(meta.sha256)
        inspector = UninspectedVisualInspector()
        rec = inspector.inspect_asset(meta)
        self.assertEqual(rec.status, InspectionStatus.FAILED)

    def test_asset_hash_change_invalidates_cache_entry(self) -> None:
        sample_asset = next(
            a for a in self.manifest.assets.values() if a.media_type == MediaType.IMAGE
        )
        assert sample_asset.sha256 is not None
        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "creative_cache.json"
            cache = CreativeInspectionCache(cache_file)
            rec = VisualInspectionRecord(
                relative_path=sample_asset.relative_path,
                asset_sha256=sample_asset.sha256,
                media_type=sample_asset.media_type,
                status=InspectionStatus.INSPECTED,
                visible_products_objects=("cup",),
                confidence=0.95,
                inspector_provider="test",
                inspector_model="test-vlm",
            )
            cache.put(rec)
            cache.save()

            reloaded = CreativeInspectionCache(cache_file)
            self.assertIsNotNone(reloaded.get(sample_asset))

            modified_asset = MediaAssetMetadata(
                relative_path=sample_asset.relative_path,
                media_type=sample_asset.media_type,
                file_exists=True,
                sha256="0" * 64,
                size_bytes=sample_asset.size_bytes,
                width=sample_asset.width,
                height=sample_asset.height,
                format_name=sample_asset.format_name,
            )
            self.assertIsNone(reloaded.get(modified_asset))
            self.assertEqual(reloaded.get_status(modified_asset), InspectionStatus.UNINSPECTED)

    def test_video_timestamp_alignment_and_segment_provenance(self) -> None:
        segs_by_del = self.retriever._video_db.fetch_all(
            "SELECT segment_report_id, delivery_id, segment_start_ms, segment_end_ms "
            "FROM video_segment_metrics"
        )
        dels = self.retriever._delivery_db.fetch_all(
            "SELECT delivery_id, ad_id FROM delivery_report"
        )
        del_to_ad = {r["delivery_id"]: r["ad_id"] for r in dels}

        checked = 0
        for row in segs_by_del:
            ad_id = del_to_ad[row["delivery_id"]]
            link = self.manifest.ad_links[ad_id]
            asset = self.manifest.assets[link.relative_paths[0]]
            self.assertEqual(asset.media_type, MediaType.VIDEO)
            self.assertIsNotNone(asset.duration_ms)
            assert asset.duration_ms is not None
            self.assertGreaterEqual(row["segment_start_ms"], 0)
            self.assertGreater(row["segment_end_ms"], row["segment_start_ms"])
            self.assertLessEqual(row["segment_end_ms"], asset.duration_ms + 500)
            checked += 1
        self.assertEqual(checked, 594)

    def test_uncertain_and_uninspected_never_marked_compliant(self) -> None:
        sample_asset = next(iter(self.manifest.assets.values()))
        assert sample_asset.sha256 is not None
        cache = CreativeInspectionCache()

        # Uninspected asset must remain UNINSPECTED
        statuses = evaluate_visual_compliance((sample_asset.relative_path,), self.manifest, cache)
        self.assertEqual(statuses, (InspectionStatus.UNINSPECTED,))

        # Uncertain visual finding must preserve UNCERTAIN
        cache.put(
            VisualInspectionRecord(
                relative_path=sample_asset.relative_path,
                asset_sha256=sample_asset.sha256,
                media_type=sample_asset.media_type,
                status=InspectionStatus.UNCERTAIN,
                confidence=0.42,
                uncertainty_notes="Low-resolution frame obscures cup count.",
            )
        )
        statuses_u = evaluate_visual_compliance((sample_asset.relative_path,), self.manifest, cache)
        self.assertEqual(statuses_u, (InspectionStatus.UNCERTAIN,))

    def test_visual_constraint_pairs_identified(self) -> None:
        cache = CreativeInspectionCache()
        pairs = find_visual_constraint_pairs(
            self.settings.paths, self.manifest, cache, scored_only_active=True
        )
        self.assertEqual(len(pairs), 62)
        self.assertTrue(all(p.requires_inspection for p in pairs))


if __name__ == "__main__":
    unittest.main()
