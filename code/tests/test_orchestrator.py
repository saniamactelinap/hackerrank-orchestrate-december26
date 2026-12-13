"""End-to-end tests for CampaignOrchestrator, LLM grounding, traces, and CLI commands."""

from __future__ import annotations

import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from code.agent import (
    CampaignOrchestrator,
    TraceLogger,
    summarize_trace_file,
    validate_decision_grounding,
)
from code.ai import (
    ExecutionStatus,
    MockLLMProvider,
    MockVLMProvider,
    TextReasoningRequest,
    TextReasoningResponse,
    UsageMetadata,
)
from code.config import get_settings
from code.data import load_marketing_requests
from code.main import main as cli_main


class _FakeRealLLM:
    provider_name = "fake_real"
    model_name = "fake-real-v1"
    is_mock = False

    def __init__(self, payload: dict | None = None, *, fail: bool = False) -> None:
        self._payload = payload
        self._fail = fail

    def reason(self, request: TextReasoningRequest) -> TextReasoningResponse:
        if self._fail:
            return TextReasoningResponse(
                status=ExecutionStatus.ERROR,
                raw_text=None,
                structured_json=None,
                usage=UsageMetadata(self.provider_name, self.model_name, ExecutionStatus.ERROR, False),
                is_mock=False,
                error_message="Simulated LLM API failure",
            )
        p = self._payload or {
            "creative_recommendations": [],
            "comparisons": [],
            "evidence_refs": [{"source_id": request.metadata["case_id"], "detail": "Request cutoff and budget"}],
            "rationale": "Grounded rationale preserving deterministic allocations.",
        }
        return TextReasoningResponse(
            status=ExecutionStatus.SUCCESS,
            raw_text=json.dumps(p),
            structured_json=p,
            usage=UsageMetadata(self.provider_name, self.model_name, ExecutionStatus.SUCCESS, False, 500, 120, 620, Decimal("0.00025")),
            is_mock=False,
        )


class TestAgentOrchestration(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.settings = get_settings()
        cls.samples = {
            r.case_id: r
            for r in load_marketing_requests(cls.settings.paths.sample_marketing_requests_csv)
        }

    def test_single_and_multi_case_mock_orchestration_with_traces(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            trace_file = Path(tmp) / "mock_traces.jsonl"
            orch = CampaignOrchestrator(
                settings=self.settings,
                llm_provider=MockLLMProvider(),
                vlm_provider=MockVLMProvider(),
                trace_logger=TraceLogger(trace_file),
            )
            # case_01 (allocations + AB + video), case_13 (all pending/failing -> $0 alloc), case_32 (confounded AB)
            for cid in ("case_01", "case_13", "case_32"):
                res = orch.run_case(self.samples[cid])
                self.assertTrue(res.is_mock)
                self.assertEqual(res.execution_mode, "mock_test")
                self.assertTrue(res.validation_passed)
                self.assertTrue(res.trace.optimizer_summary["reconciled"])
                if cid == "case_13":
                    self.assertEqual(res.plan.allocations, ())
                    self.assertEqual(res.plan.unallocated_budget_usd, Decimal("200"))

            summary = summarize_trace_file(trace_file)
            self.assertEqual(summary["total_cases"], 3)
            self.assertEqual(summary["execution_modes"]["mock_test"], 3)

    def test_grounding_rejects_hallucinated_source_ids_and_unqualified_confounded_ab(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            trace_file = Path(tmp) / "real_traces.jsonl"
            bad_payload = {
                "creative_recommendations": [
                    {
                        "ad_variant_id": "ad_102",
                        "element": "image",
                        "proposed_change": "Test two cups",
                        "evidence_basis": "performance_evidence",
                        "source_id": "nonexistent_source_999",
                    }
                ],
                "comparisons": [
                    {
                        "status": "analyzed",
                        "comparison_id": "ab-test_32",
                        "arms": ["arm_01", "arm_02"],
                        "varied": ["cup count"],
                        "held_fixed": ["audience"],
                        "finding": "One cup won.",
                    }
                ],
                "evidence_refs": [{"source_id": "fabricated_ref_1", "detail": "Fake"}],
                "rationale": "Hallucinated rationale.",
            }
            orch = CampaignOrchestrator(
                settings=self.settings,
                llm_provider=_FakeRealLLM(payload=bad_payload),
                vlm_provider=MockVLMProvider(),
                trace_logger=TraceLogger(trace_file),
            )
            res = orch.run_case(self.samples["case_32"])
            self.assertEqual(res.execution_mode, "failed")
            self.assertFalse(res.validation_passed)
            self.assertGreaterEqual(len(res.validation_errors), 1)
            # Even when LLM fails validation, deterministic optimizer allocations stay intact!
            self.assertEqual(len(res.plan.allocations), 1)
            self.assertEqual(res.plan.allocations[0].allocation_usd, Decimal("40"))

    def test_llm_error_never_falls_back_to_mock(self) -> None:
        orch = CampaignOrchestrator(
            settings=self.settings,
            llm_provider=_FakeRealLLM(fail=True),
            vlm_provider=MockVLMProvider(),
        )
        res = orch.run_case(self.samples["case_01"])
        self.assertFalse(res.is_mock)
        self.assertEqual(res.execution_mode, "failed")
        self.assertIn("Simulated LLM API failure", res.error_message or "")

    def test_cli_commands_offline(self) -> None:
        self.assertEqual(cli_main(["config"]), 0)
        with tempfile.TemporaryDirectory() as tmp:
            tfile = Path(tmp) / "cli.jsonl"
            rc = cli_main([
                "run-batch", "--sample", "--case-ids", "case_01,case_12",
                "--provider", "mock", "--trace-file", str(tfile),
            ])
            self.assertEqual(rc, 0)
            self.assertEqual(cli_main(["usage-summary", "--trace-file", str(tfile)]), 0)
            # Full 500 batch without --limit or --case-ids must be refused safely
            self.assertEqual(cli_main(["run-batch", "--provider", "mock"]), 2)


if __name__ == "__main__":
    unittest.main()
