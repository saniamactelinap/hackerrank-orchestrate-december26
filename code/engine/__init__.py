"""Deterministic metric, constraint, comparison, and budget optimization engine."""

from .comparisons import (
    AnalyzedComparisonResult,
    ArmPerformanceResult,
    ProposedTestFeasibility,
    analyze_ab_comparison,
    analyze_all_ab_comparisons,
    evaluate_proposed_test_feasibility,
)
from .constraints import evaluate_case_candidates, parse_reservation_quote
from .metrics import (
    compute_primary_metric,
    compute_secondary_metric,
    parse_question_unit_contributions,
    parse_worst_case_audit,
)
from .optimizer import optimize_allocations

__all__ = [
    "AnalyzedComparisonResult",
    "ArmPerformanceResult",
    "ProposedTestFeasibility",
    "analyze_ab_comparison",
    "analyze_all_ab_comparisons",
    "compute_primary_metric",
    "compute_secondary_metric",
    "evaluate_case_candidates",
    "evaluate_proposed_test_feasibility",
    "optimize_allocations",
    "parse_question_unit_contributions",
    "parse_reservation_quote",
    "parse_worst_case_audit",
]
