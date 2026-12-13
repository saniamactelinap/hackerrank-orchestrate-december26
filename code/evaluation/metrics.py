"""Transparent multi-dimensional evaluation scoring formulas without hiding hard failures."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .validators import CheckResult


@dataclass(frozen=True)
class DimensionScores:
    """Six separated evaluation dimensions; hard_correctness never averaged over violations."""

    hard_correctness: float  # 1.0 iff all hard checks pass, else 0.0
    objective_performance: float  # [0.0, 1.0]
    evidence_grounding: float  # [0.0, 1.0]
    creative_quality: float | None  # None if no creative recommendations evaluated
    experiment_quality: float | None  # None if no comparisons evaluated
    explanation_quality: float | None  # From LLM judge when available (real or explicitly marked mock)

    def to_dict(self) -> dict[str, Any]:
        return {
            "hard_correctness": self.hard_correctness,
            "objective_performance": round(self.objective_performance, 4),
            "evidence_grounding": round(self.evidence_grounding, 4),
            "creative_quality": round(self.creative_quality, 4) if self.creative_quality is not None else None,
            "experiment_quality": round(self.experiment_quality, 4) if self.experiment_quality is not None else None,
            "explanation_quality": round(self.explanation_quality, 4) if self.explanation_quality is not None else None,
        }


def compute_dimension_scores(
    *,
    alloc_checks: list[CheckResult],
    metric_checks: list[CheckResult],
    creative_checks: list[CheckResult],
    ab_checks: list[CheckResult],
    evidence_checks: list[CheckResult],
    has_creative_recs: bool,
    has_comparisons: bool,
    judge_score: float | None = None,
) -> tuple[DimensionScores, str, list[str]]:
    """Compute separated dimension scores and explicit overall verdict.

    Verdicts:
      - HARD_FAIL: One or more hard deterministic constraints failed.
      - PASS_WITH_WARNINGS: All hard checks passed, one or more soft warnings occurred.
      - PASS: All hard and soft checks passed.
    """
    all_checks = alloc_checks + metric_checks + creative_checks + ab_checks + evidence_checks
    hard_failures = [c.name for c in all_checks if c.severity == "hard" and not c.passed]
    warnings = [c.name for c in all_checks if c.severity == "warning" and not c.passed]

    hard_score = 1.0 if not hard_failures else 0.0

    # Objective performance: fraction of allocation + metric checks passed (gated by 0 if parity/metric failed)
    obj_checks = alloc_checks + metric_checks
    obj_score = sum(1 for c in obj_checks if c.passed) / max(1, len(obj_checks))

    # Evidence grounding: fraction of evidence checks passed
    ev_score = sum(1 for c in evidence_checks if c.passed) / max(1, len(evidence_checks))

    creative_score: float | None = None
    if has_creative_recs:
        creative_score = sum(1 for c in creative_checks if c.passed) / max(1, len(creative_checks))

    exp_score: float | None = None
    if has_comparisons:
        exp_score = sum(1 for c in ab_checks if c.passed) / max(1, len(ab_checks))

    if hard_failures:
        verdict = "HARD_FAIL"
    elif warnings:
        verdict = "PASS_WITH_WARNINGS"
    else:
        verdict = "PASS"

    scores = DimensionScores(
        hard_correctness=hard_score,
        objective_performance=obj_score,
        evidence_grounding=ev_score,
        creative_quality=creative_score,
        experiment_quality=exp_score,
        explanation_quality=judge_score,
    )
    return scores, verdict, hard_failures + warnings
