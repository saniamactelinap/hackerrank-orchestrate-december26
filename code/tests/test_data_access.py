"""Tests for SQLite store, brief loader, request loader, and creative media splitting."""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal

from code.config import get_settings
from code.data import load_all_briefs, load_marketing_requests, load_sample_outputs
from code.retrieval import EvidenceRetriever


class TestDataAccess(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.settings = get_settings()
        cls.retriever = EvidenceRetriever(cls.settings.paths)

    def test_load_all_30_briefs(self) -> None:
        briefs = load_all_briefs(self.settings.paths.campaign_briefs_dir)
        self.assertEqual(len(briefs), 30)
        for cid, brief in briefs.items():
            self.assertTrue(cid.startswith("campaign_"))
            self.assertTrue(brief.summary)
            self.assertIsNotNone(brief.total_budget_usd)

    def test_load_requests_and_samples(self) -> None:
        scored = load_marketing_requests(self.settings.paths.marketing_requests_csv)
        samples = load_marketing_requests(self.settings.paths.sample_marketing_requests_csv)
        sample_out = load_sample_outputs(self.settings.paths.sample_output_csv)
        self.assertEqual(len(scored), 500)
        self.assertEqual(len(samples), 37)
        self.assertEqual(len(sample_out), 37)
        self.assertIsInstance(scored[0].budget_usd, Decimal)

    def test_carousel_media_paths_exist_on_disk(self) -> None:
        ads = self.retriever.get_ads_by_ids(["ad_36", "ad_104", "ad_12", "ad_13"])
        self.assertEqual(len(ads["ad_36"].media_paths), 8)
        self.assertTrue(ads["ad_36"].is_carousel)
        self.assertEqual(len(ads["ad_104"].media_paths), 3)
        self.assertEqual(ads["ad_12"].media_paths, ())
        for ad in ads.values():
            for rel in ad.media_paths:
                self.assertTrue((self.settings.paths.dataset_dir / rel).exists(), f"Missing {rel}")

    def test_peer_deliveries_and_case_bundles(self) -> None:
        samples = load_marketing_requests(self.settings.paths.sample_marketing_requests_csv)
        for req in samples:
            bundle = self.retriever.build_case_bundle(req)
            self.assertIsNotNone(bundle.brief)
            self.assertGreaterEqual(len(bundle.scopes), 1)
            for s in bundle.scopes:
                self.assertEqual(s.case_id, req.case_id)
                self.assertIsNotNone(s.eligible)


if __name__ == "__main__":
    unittest.main()
