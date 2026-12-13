"""Regression test validating deterministic engine against all 37 sample worked plans."""

from __future__ import annotations

import unittest
from decimal import Decimal

from code.config import get_settings
from code.data import load_marketing_requests, load_sample_outputs
from code.engine import evaluate_case_candidates, optimize_allocations
from code.retrieval import EvidenceRetriever


class TestSampleRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        settings = get_settings()
        cls.retriever = EvidenceRetriever(settings.paths)
        cls.samples = load_marketing_requests(settings.paths.sample_marketing_requests_csv)
        cls.expected = load_sample_outputs(settings.paths.sample_output_csv)

    def test_all_37_samples_budget_reconciliation_and_allocations(self) -> None:
        mismatches: list[str] = []
        for req in self.samples:
            bundle = self.retriever.build_case_bundle(req)
            candidates = evaluate_case_candidates(bundle)
            allocs, unalloc = optimize_allocations(req, candidates)

            # Budget reconciliation invariant
            self.assertEqual(
                sum((a.allocation_usd for a in allocs), Decimal("0")) + unalloc,
                req.budget_usd,
                f"{req.case_id} budget reconciliation failed",
            )

            exp = self.expected[req.case_id]
            got_set = {
                (a.ad_variant_id, a.scope_id, Decimal(str(a.allocation_usd)))
                for a in allocs
            }
            exp_set = {
                (a["ad_variant_id"], a["scope"]["scope_id"], Decimal(str(a["allocation_usd"])))
                for a in exp["allocations"]
            }
            if got_set != exp_set or unalloc != exp["unallocated_budget_usd"]:
                mismatches.append(
                    f"{req.case_id}: got={sorted(got_set)} unalloc={unalloc} "
                    f"vs exp={sorted(exp_set)} unalloc={exp['unallocated_budget_usd']}"
                )

        self.assertEqual(mismatches, [], "Sample allocation mismatches:\n" + "\n".join(mismatches))

    def test_all_37_samples_metrics_parity(self) -> None:
        metric_mismatches: list[str] = []
        for req in self.samples:
            bundle = self.retriever.build_case_bundle(req)
            candidates = evaluate_case_candidates(bundle)
            cand_map = {(c.ad_id, c.scope_id): c for c in candidates}
            exp = self.expected[req.case_id]

            for dm in exp["decision_metrics"]:
                key = (dm["ad_variant_id"], dm["scope"]["scope_id"])
                if key not in cand_map:
                    metric_mismatches.append(f"{req.case_id}: missing candidate {key}")
                    continue
                got = cand_map[key]
                exp_p = dm["primary"]["value"]
                got_p = float(got.primary.value) if got.primary.value is not None else None
                if (exp_p is None) != (got_p is None) or (
                    exp_p is not None and abs(float(exp_p) - got_p) > 0.02
                ):
                    metric_mismatches.append(
                        f"{req.case_id} {key} primary: got={got_p} exp={exp_p}"
                    )
                if got.secondary.meets_limit != dm["secondary"]["meets_limit"]:
                    metric_mismatches.append(
                        f"{req.case_id} {key} secondary meets_limit: got={got.secondary.meets_limit} "
                        f"(val={got.secondary.value}) exp={dm['secondary']['meets_limit']} (val={dm['secondary']['value']})"
                    )
        self.assertEqual(metric_mismatches, [], "Sample metric mismatches:\n" + "\n".join(metric_mismatches))


if __name__ == "__main__":
    unittest.main()
