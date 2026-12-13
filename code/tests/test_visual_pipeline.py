"""Tests for multimodal VLM creative inspection, OpenCV video sampling, carousels, and caching."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from code.ai.models import ExecutionStatus, UsageMetadata, VisualInspectionRequest, VisualInspectionResponse
from code.config import get_settings
from code.creative import (
    CreativeInspectionCache,
    CreativeInspectionPipeline,
    InspectionStatus,
    MediaType,
    TimestampEvidence,
    VisualInspectionRecord,
    build_creative_manifest,
    evaluate_visual_compliance,
    extract_video_frames,
)
from code.retrieval import EvidenceRetriever


class _FakeVLMProvider:
    def __init__(self, provider: str = "fake_vlm", model: str = "fake-v1", *, fail: bool = False, uncertain: bool = False) -> None:
        self.provider_name = provider
        self.model_name = model
        self.is_mock = False
        self.fail = fail
        self.uncertain = uncertain
        self.calls = 0

    def inspect(self, request: VisualInspectionRequest) -> VisualInspectionResponse:
        self.calls += 1
        asset = request.asset
        if self.fail or not asset.file_exists:
            rec = VisualInspectionRecord(
                relative_path=asset.relative_path,
                asset_sha256=asset.sha256 or "",
                media_type=asset.media_type,
                status=InspectionStatus.FAILED,
                inspector_provider=self.provider_name,
                inspector_model=self.model_name,
                inspected_at=datetime.now(timezone.utc).isoformat(),
                prompt_version=request.prompt_version,
                error_message="Simulated VLM failure",
            )
            return VisualInspectionResponse(
                status=ExecutionStatus.ERROR,
                record=rec,
                usage=UsageMetadata(self.provider_name, self.model_name, ExecutionStatus.ERROR, False),
                is_mock=False,
                error_message="Simulated VLM failure",
            )
        st = InspectionStatus.UNCERTAIN if self.uncertain else InspectionStatus.INSPECTED
        ts = tuple(
            TimestampEvidence(
                start_ms=img.timestamp_ms or 0,
                frame_index=img.frame_index,
                note=img.label or "",
            )
            for img in request.image_inputs
            if img.timestamp_ms is not None or img.frame_index is not None
        )
        rec = VisualInspectionRecord(
            relative_path=asset.relative_path,
            asset_sha256=asset.sha256 or "",
            media_type=asset.media_type,
            status=st,
            visible_products_objects=("product",),
            people_and_actions=("hand holding phone",),
            visible_text=("Order ahead",),
            placement_and_composition="center",
            brand_product_visibility="visible",
            confidence=0.4 if self.uncertain else 0.92,
            uncertainty_notes="Sampled frames only." if asset.media_type == MediaType.VIDEO else None,
            supporting_timestamps=ts,
            inspector_provider=self.provider_name,
            inspector_model=self.model_name,
            inspected_at=datetime.now(timezone.utc).isoformat(),
            prompt_version=request.prompt_version,
        )
        return VisualInspectionResponse(
            status=ExecutionStatus.SUCCESS,
            record=rec,
            usage=UsageMetadata(self.provider_name, self.model_name, ExecutionStatus.SUCCESS, False, 300, 40, 340, Decimal("0.0001")),
            is_mock=False,
        )


class TestVisualInspectionPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.settings = get_settings()
        cls.manifest = build_creative_manifest(cls.settings.paths)
        cls.retriever = EvidenceRetriever(cls.settings.paths)

    def test_video_frame_extraction_aligns_with_segments(self) -> None:
        from datetime import date
        segs = self.retriever.get_video_segments(["delivery_03"], as_of=date(2026, 6, 5))["delivery_03"]
        video_rel = self.manifest.ad_links["ad_13"].relative_paths[0]
        with tempfile.TemporaryDirectory() as tmp:
            frames = extract_video_frames(
                self.settings.paths.dataset_dir / video_rel,
                Path(tmp),
                video_segments=segs,
                max_frames=6,
            )
            self.assertGreaterEqual(len(frames), 2)
            self.assertLessEqual(len(frames), 6)
            for fr in frames:
                self.assertTrue(fr.path.is_file())
                self.assertGreaterEqual(fr.timestamp_ms, 0)
            # Ensure segment IDs from video_segment_metrics are captured on extracted frames
            all_seg_ids = {sid for fr in frames for sid in fr.aligned_segment_ids}
            self.assertTrue(any(s.segment_report_id in all_seg_ids for s in segs))

    def test_image_video_carousel_and_cache_provenance_invalidation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cache = CreativeInspectionCache(tmp_path / "cache.json")
            vlm1 = _FakeVLMProvider(model="model-a")
            pipe1 = CreativeInspectionPipeline(
                dataset_dir=self.settings.paths.dataset_dir,
                manifest=self.manifest,
                cache=cache,
                vlm_provider=vlm1,
                frame_cache_dir=tmp_path / "frames",
            )

            # Carousel ad_104 (3 JPG slides)
            summary = pipe1.inspect_ad("ad_104", prompt_version="v1")
            self.assertEqual(len(summary.slide_records), 3)
            self.assertEqual(summary.overall_status, InspectionStatus.INSPECTED)
            self.assertEqual(summary.cache_misses, 3)
            self.assertEqual(vlm1.calls, 3)

            # Second run with identical model & prompt hits cache
            summary_hit = pipe1.inspect_ad("ad_104", prompt_version="v1")
            self.assertEqual(summary_hit.cache_hits, 3)
            self.assertEqual(vlm1.calls, 3)

            # Changing prompt_version MUST miss cache (never reuse stale inspection)
            summary_new_prompt = pipe1.inspect_ad("ad_104", prompt_version="v2")
            self.assertEqual(summary_new_prompt.cache_misses, 3)
            self.assertEqual(vlm1.calls, 6)

            # Changing model MUST miss cache
            vlm2 = _FakeVLMProvider(model="model-b")
            pipe2 = CreativeInspectionPipeline(
                dataset_dir=self.settings.paths.dataset_dir,
                manifest=self.manifest,
                cache=cache,
                vlm_provider=vlm2,
                frame_cache_dir=tmp_path / "frames",
            )
            summary_new_model = pipe2.inspect_ad("ad_104", prompt_version="v1")
            self.assertEqual(summary_new_model.cache_misses, 3)
            self.assertEqual(vlm2.calls, 3)

            # Video ad_13 preserves frame timestamps
            v_rec, hit, _ = pipe2.inspect_asset(self.manifest.ad_links["ad_13"].relative_paths[0])
            self.assertFalse(hit)
            self.assertEqual(v_rec.status, InspectionStatus.INSPECTED)
            self.assertGreater(len(v_rec.supporting_timestamps), 0)

    def test_failed_missing_and_uncertain_never_compliant_and_not_cached(self) -> None:
        img_rel = next(a.relative_path for a in self.manifest.assets.values() if a.media_type == MediaType.IMAGE)
        with tempfile.TemporaryDirectory() as tmp:
            cache = CreativeInspectionCache()
            vlm_fail = _FakeVLMProvider(fail=True)
            pipe_fail = CreativeInspectionPipeline(
                dataset_dir=self.settings.paths.dataset_dir,
                manifest=self.manifest,
                cache=cache,
                vlm_provider=vlm_fail,
                frame_cache_dir=Path(tmp),
            )
            rec_fail, _, _ = pipe_fail.inspect_asset(img_rel)
            self.assertEqual(rec_fail.status, InspectionStatus.FAILED)
            # Failed record must NOT be cached
            self.assertEqual(len(cache.all_records()), 0)
            self.assertEqual(
                evaluate_visual_compliance((img_rel,), self.manifest, cache),
                (InspectionStatus.UNINSPECTED,),
            )

            # Missing file
            rec_miss, _, _ = pipe_fail.inspect_asset("media/does-not-exist.jpg")
            self.assertEqual(rec_miss.status, InspectionStatus.FAILED)

            # Uncertain finding stays UNCERTAIN
            pipe_unc = CreativeInspectionPipeline(
                dataset_dir=self.settings.paths.dataset_dir,
                manifest=self.manifest,
                cache=cache,
                vlm_provider=_FakeVLMProvider(uncertain=True),
                frame_cache_dir=Path(tmp),
            )
            rec_unc, _, _ = pipe_unc.inspect_asset(img_rel)
            self.assertEqual(rec_unc.status, InspectionStatus.UNCERTAIN)
            self.assertEqual(
                evaluate_visual_compliance((img_rel,), self.manifest, cache),
                (InspectionStatus.UNCERTAIN,),
            )


if __name__ == "__main__":
    unittest.main()
