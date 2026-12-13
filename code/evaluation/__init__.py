"""Evaluation system for campaign allocations, metrics, creatives, A/B tests, and judge scoring."""

from .evaluator import CampaignEvaluator, CaseEvaluationResult, EvaluationSummary, csv_row_to_case_plan
from .llm_judge import JudgeEvaluationResult, evaluate_with_llm_judge
from .metrics import DimensionScores, compute_dimension_scores
from .reporting import render_evaluation_markdown, render_usage_report_markdown, write_evaluation_reports
from .validators import (
    CheckResult,
    validate_ab_comparisons,
    validate_allocations_and_constraints,
    validate_creative_recommendations,
    validate_evidence_references,
    validate_objective_metrics,
)

__all__ = [
    "CampaignEvaluator",
    "CaseEvaluationResult",
    "CheckResult",
    "DimensionScores",
    "EvaluationSummary",
    "JudgeEvaluationResult",
    "compute_dimension_scores",
    "csv_row_to_case_plan",
    "evaluate_with_llm_judge",
    "render_evaluation_markdown",
    "render_usage_report_markdown",
    "validate_ab_comparisons",
    "validate_allocations_and_constraints",
    "validate_creative_recommendations",
    "validate_evidence_references",
    "validate_objective_metrics",
    "write_evaluation_reports",
]
