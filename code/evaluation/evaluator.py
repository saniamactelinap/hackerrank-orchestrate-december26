"""End-to-end deterministic and qualitative evaluator for campaign agent decisions."""

from __future__ import annotations

import collections
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Sequence

from code.agent import AgentDecisionResult, AgentTraceRecord
from code.ai.interfaces import LLMReasoningProvider
from code.creative import CreativeInspectionCache
from code.creative.models import CreativeManifest
from code.engine import evaluate_case_candidates
from code.schemas import (
    AllocationItem,
    CandidateEvaluation,
    CaseEvidenceBundle,
    CasePlan,
    EvidenceRef,
    MetricStatus,
    PrimaryMetricResult,
    SecondaryMetricResult,
    SecondaryOperator,
)

from .llm_judge import JudgeEvaluationResult, evaluate_with_llm_judge
from .metrics import DimensionScores, compute_dimension_scores
from .validators import (
    CheckResult,
    validate_ab_comparisons,
    validate_allocations_and_constraints,
    validate_creative_recommendations,
    validate_evidence_references,
    validate_objective_metrics,
)


@dataclass(frozen=True)
class CaseEvaluationResult:
    case_id: str
    campaign_id: str
    objective: str
    verdict: str  # PASS | PASS_WITH_WARNINGS | HARD_FAIL
    execution_mode: str  # real_ai | mock_test | csv_reference | failed | unavailable
    scores: DimensionScores
    checks: tuple[CheckResult, ...]
    failed_checks: tuple[str, ...]
    judge_result: JudgeEvaluationResult
    trace: AgentTraceRecord | None = None

    @property
    def passed_hard_checks(self) -> bool:
        return self.scores.hard_correctness == 1.0


@dataclass(frozen=True)
class EvaluationSummary:
    dataset_label: str
    total_cases: int
    pass_count: int
    warn_count: int
    hard_fail_count: int
    avg_objective_performance: float
    avg_evidence_grounding: float
    avg_creative_quality: float | None
    avg_experiment_quality: float | None
    avg_explanation_quality: float | None
    execution_modes: dict[str, int]
    case_results: tuple[CaseEvaluationResult, ...]


def csv_row_to_case_plan(row: dict[str, Any], bundle: CaseEvidenceBundle) -> CasePlan:
    """Convert a parsed sample_output.csv/output.csv row dict into a CasePlan for evaluation."""
    allocs = tuple(
        AllocationItem(
            ad_variant_id=a["ad_variant_id"],
            scope_id=a["scope"]["scope_id"],
            allocation_usd=Decimal(str(a["allocation_usd"])),
        )
        for a in row["allocations"]
    )
    # Build CandidateEvaluation objects from CSV decision_metrics combined with bundle base
    base_cands = {(c.ad_id, c.scope_id): c for c in evaluate_case_candidates(bundle)}
    dm_cands: list[CandidateEvaluation] = []
    for dm in row["decision_metrics"]:
        key = (dm["ad_variant_id"], dm["scope"]["scope_id"])
        base = base_cands.get(key)
        p_raw = dm["primary"]
        s_raw = dm["secondary"]
        p_res = PrimaryMetricResult(
            name=p_raw["name"],
            value=Decimal(str(p_raw["value"])) if p_raw["value"] is not None else None,
            unit=p_raw["unit"],
            status=MetricStatus(p_raw["status"]),
        )
        s_res = SecondaryMetricResult(
            name=s_raw["name"],
            value=Decimal(str(s_raw["value"])) if s_raw["value"] is not None else None,
            unit=s_raw["unit"],
            status=MetricStatus(s_raw["status"]),
            operator=SecondaryOperator(s_raw["operator"]),
            limit=Decimal(str(s_raw["limit"])),
            meets_limit=s_raw["meets_limit"],
            numerator=s_raw.get("numerator"),
            denominator=s_raw.get("denominator"),
        )
        if base is not None:
            dm_cands.append(
                CandidateEvaluation(
                    ad_id=base.ad_id,
                    scope_id=base.scope_id,
                    scope_eligible=base.scope_eligible,
                    is_peer=base.is_peer,
                    delivery_ids=base.delivery_ids,
                    spend_usd=Decimal(str(dm.get("spend_usd", base.spend_usd))),
                    qualifying_outcomes=dm.get("qualifying_outcomes", base.qualifying_outcomes),
                    primary=p_res,
                    secondary=s_res,
                    active_ad_limit=base.active_ad_limit,
                    effective_ad_cap_usd=base.effective_ad_cap_usd,
                    scope_cap_usd=base.scope_cap_usd,
                    reservation_quote=base.reservation_quote,
                    can_fund=base.can_fund,
                    exclusion_reasons=base.exclusion_reasons,
                )
            )

    refs = tuple(
        EvidenceRef(source_id=r["source_id"], detail=r["detail"])
        for r in row["evidence_refs"]
    )
    return CasePlan(
        case_id=row["case_id"],
        allocations=allocs,
        unallocated_budget_usd=Decimal(str(row["unallocated_budget_usd"])),
        decision_metrics=tuple(dm_cands),
        creative_recommendations=tuple(row["creative_recommendations"]),
        comparisons=tuple(row["comparisons"]),
        evidence_refs=refs,
        rationale=row["rationale"],
    )


class CampaignEvaluator:
    """Runs deterministic validators and optional qualitative LLM judge over agent decisions."""

    def __init__(
        self,
        *,
        manifest: CreativeManifest | None = None,
        creative_cache: CreativeInspectionCache | None = None,
        judge_provider: LLMReasoningProvider | None = None,
    ) -> None:
        self.manifest = manifest
        self.creative_cache = creative_cache
        self.judge_provider = judge_provider

    def evaluate_case(
        self,
        bundle: CaseEvidenceBundle,
        plan: CasePlan,
        *,
        trace: AgentTraceRecord | None = None,
        execution_mode: str = "csv_reference",
    ) -> CaseEvaluationResult:
        is_mock = execution_mode == "mock_test"
        alloc_checks = validate_allocations_and_constraints(bundle, plan)
        metric_checks = validate_objective_metrics(bundle, plan)
        creative_checks = validate_creative_recommendations(
            bundle, plan, manifest=self.manifest, cache=self.creative_cache
        )
        ab_checks = validate_ab_comparisons(bundle, plan)
        ev_checks = validate_evidence_references(
            bundle, plan, require_non_empty=(not is_mock)
        )

        judge_res = evaluate_with_llm_judge(self.judge_provider, bundle, plan)

        scores, verdict, failed = compute_dimension_scores(
            alloc_checks=alloc_checks,
            metric_checks=metric_checks,
            creative_checks=creative_checks,
            ab_checks=ab_checks,
            evidence_checks=ev_checks,
            has_creative_recs=len(plan.creative_recommendations) > 0,
            has_comparisons=len(plan.comparisons) > 0,
            judge_score=judge_res.normalized_score,
        )

        # Judge cannot override hard constraint failures; failed real agent run also flagged
        if execution_mode in ("failed", "unavailable") and verdict == "PASS":
            verdict = "PASS_WITH_WARNINGS"

        all_checks = tuple(alloc_checks + metric_checks + creative_checks + ab_checks + ev_checks)
        return CaseEvaluationResult(
            case_id=bundle.request.case_id,
            campaign_id=bundle.request.campaign_id,
            objective=bundle.request.objective.value,
            verdict=verdict,
            execution_mode=execution_mode,
            scores=scores,
            checks=all_checks,
            failed_checks=tuple(failed),
            judge_result=judge_res,
            trace=trace,
        )

    def summarize(
        self, dataset_label: str, results: Sequence[CaseEvaluationResult]
    ) -> EvaluationSummary:
        n = len(results)
        pass_c = sum(1 for r in results if r.verdict == "PASS")
        warn_c = sum(1 for r in results if r.verdict == "PASS_WITH_WARNINGS")
        fail_c = sum(1 for r in results if r.verdict == "HARD_FAIL")
        modes = dict(collections.Counter(r.execution_mode for r in results))

        avg_obj = sum(r.scores.objective_performance for r in results) / max(1, n)
        avg_ev = sum(r.scores.evidence_grounding for r in results) / max(1, n)

        cr_vals = [r.scores.creative_quality for r in results if r.scores.creative_quality is not None]
        ab_vals = [r.scores.experiment_quality for r in results if r.scores.experiment_quality is not None]
        ex_vals = [r.scores.explanation_quality for r in results if r.scores.explanation_quality is not None]

        return EvaluationSummary(
            dataset_label=dataset_label,
            total_cases=n,
            pass_count=pass_c,
            warn_count=warn_c,
            hard_fail_count=fail_c,
            avg_objective_performance=round(avg_obj, 4),
            avg_evidence_grounding=round(avg_ev, 4),
            avg_creative_quality=round(sum(cr_vals) / len(cr_vals), 4) if cr_vals else None,
            avg_experiment_quality=round(sum(ab_vals) / len(ab_vals), 4) if ab_vals else None,
            avg_explanation_quality=round(sum(ex_vals) / len(ex_vals), 4) if ex_vals else None,
            execution_modes=modes,
            case_results=tuple(results),
        )
