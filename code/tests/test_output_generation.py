"""Tests for deterministic grounded synthesis and output.csv generation contract."""

from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from code.agent import load_traces_by_case
from code.config import get_settings
from code.creative import CreativeInspectionCache, build_creative_manifest
from code.data import load_marketing_requests, load_sample_outputs
from code.evaluation import CampaignEvaluator, csv_row_to_case_plan
from code.main import OUTPUT_CSV_COLUMNS, main as cli_main
from code.retrieval import EvidenceRetriever


class TestOutputGenerationContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.settings = get_settings()
        cls.retriever = EvidenceRetriever(cls.settings.paths)
        cls.manifest = build_creative_manifest(cls.settings.paths)

    def test_generate_sample_output_csv_matches_contract_and_passes_evaluator(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            out_csv = tmp_dir / "sample_gen_output.csv"
            trace_file = tmp_dir / "sample_trace.jsonl"

            rc = cli_main([
                "generate-output",
                "--sample",
                "--provider",
                "deterministic",
                "--out",
                str(out_csv),
                "--trace-file",
                str(trace_file),
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(out_csv.is_file())
            self.assertTrue(trace_file.is_file())

            raw_bytes = out_csv.read_bytes()
            self.assertEqual(raw_bytes.count(b"\r\n"), 0, "Output CSV must use LF line endings.")

            with out_csv.open("r", encoding="utf-8", newline="") as fh:
                reader = csv.reader(fh)
                header = next(reader)
                self.assertEqual(tuple(header), OUTPUT_CSV_COLUMNS)

            parsed = load_sample_outputs(out_csv)
            samples = load_marketing_requests(self.settings.paths.sample_marketing_requests_csv)
            self.assertEqual(len(parsed), len(samples))

            traces = load_traces_by_case(trace_file)
            self.assertEqual(len(traces), len(samples))

            evaluator = CampaignEvaluator(
                manifest=self.manifest,
                creative_cache=CreativeInspectionCache(),
            )
            results = []
            for req in samples:
                tr = traces[req.case_id]
                self.assertEqual(tr.execution_mode, "deterministic_offline")
                # Uninspected creatives must stay uninspected offline
                for st in tr.vlm_statuses.values():
                    self.assertEqual(st, "uninspected")
                bundle = self.retriever.build_case_bundle(req)
                plan = csv_row_to_case_plan(parsed[req.case_id], bundle)
                self.assertGreater(len(plan.evidence_refs), 0)
                self.assertEqual(plan.creative_recommendations, ())
                ev = evaluator.evaluate_case(bundle, plan, trace=tr, execution_mode=tr.execution_mode)
                results.append(ev)

            summary = evaluator.summarize("sample_gen", results)
            self.assertEqual(summary.hard_fail_count, 0)
            self.assertEqual(summary.warn_count, 0)
            self.assertEqual(summary.pass_count, len(samples))


if __name__ == "__main__":
    unittest.main()
