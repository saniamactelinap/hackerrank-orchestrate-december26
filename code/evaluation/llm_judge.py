"""Optional LLM-as-judge qualitative evaluator using provider-independent interfaces."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from code.ai.interfaces import LLMReasoningProvider
from code.ai.models import ExecutionStatus, TextReasoningRequest, UsageMetadata
from code.schemas import CaseEvidenceBundle, CasePlan

JUDGE_SYSTEM_PROMPT = """You are an impartial marketing analytics auditor grading an AI agent's campaign plan.
Score ONLY against the supplied deterministic evidence and request.
Never reward fabricated citations, ignored confounding, or claims violating deterministic limits.
Return strict JSON scoring 1 (poor) to 5 (excellent) for each rubric dimension."""

JUDGE_RUBRIC_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": [
        "rationale_clarity",
        "evidence_grounding",
        "recommendation_usefulness",
        "uncertainty_explanation",
        "creative_recommendation_quality",
        "experiment_recommendation_quality",
        "summary",
    ],
    "properties": {
        "rationale_clarity": {"type": "integer"},
        "evidence_grounding": {"type": "integer"},
        "recommendation_usefulness": {"type": "integer"},
        "uncertainty_explanation": {"type": "integer"},
        "creative_recommendation_quality": {"type": "integer"},
        "experiment_recommendation_quality": {"type": "integer"},
        "summary": {"type": "string"},
    },
}


@dataclass(frozen=True)
class JudgeEvaluationResult:
    judge_status: str  # real_judge | mock_judge | failed | skipped
    is_mock: bool
    normalized_score: float | None  # [0.0, 1.0], None on failure/skip/mock placeholder
    rubric_scores: dict[str, int] | None
    summary: str
    usage: UsageMetadata | None
    error_message: str | None = None


def evaluate_with_llm_judge(
    judge_provider: LLMReasoningProvider | None,
    bundle: CaseEvidenceBundle,
    plan: CasePlan,
) -> JudgeEvaluationResult:
    """Run optional qualitative judge without ever overriding deterministic verdicts or crashing."""
    if judge_provider is None:
        return JudgeEvaluationResult(
            judge_status="skipped",
            is_mock=False,
            normalized_score=None,
            rubric_scores=None,
            summary="Qualitative LLM judge disabled.",
            usage=None,
        )

    prompt_payload = {
        "case_id": bundle.request.case_id,
        "question": bundle.request.question,
        "as_of": bundle.request.as_of.isoformat(),
        "budget_usd": float(bundle.request.budget_usd),
        "objective": bundle.request.objective.value,
        "allocations": [a.to_output_dict() for a in plan.allocations],
        "unallocated_budget_usd": float(plan.unallocated_budget_usd),
        "creative_recommendations": list(plan.creative_recommendations),
        "comparisons": list(plan.comparisons),
        "evidence_refs": [r.to_output_dict() for r in plan.evidence_refs],
        "rationale": plan.rationale,
    }
    req = TextReasoningRequest(
        system_prompt=JUDGE_SYSTEM_PROMPT,
        user_prompt=json.dumps(prompt_payload, indent=2, sort_keys=True),
        json_schema=JUDGE_RUBRIC_SCHEMA,
        temperature=0.0,
        metadata={"case_id": bundle.request.case_id, "role": "judge"},
    )
    try:
        resp = judge_provider.reason(req)
    except Exception as exc:
        return JudgeEvaluationResult(
            judge_status="failed",
            is_mock=getattr(judge_provider, "is_mock", False),
            normalized_score=None,
            rubric_scores=None,
            summary="Judge invocation raised an exception.",
            usage=None,
            error_message=str(exc),
        )

    if resp.status in (ExecutionStatus.ERROR, ExecutionStatus.UNAVAILABLE) or not resp.structured_json:
        return JudgeEvaluationResult(
            judge_status="failed",
            is_mock=resp.is_mock,
            normalized_score=None,
            rubric_scores=None,
            summary="Judge failed or returned invalid structured output.",
            usage=resp.usage,
            error_message=resp.error_message,
        )

    data = resp.structured_json
    if resp.is_mock:
        return JudgeEvaluationResult(
            judge_status="mock_judge",
            is_mock=True,
            normalized_score=None,  # Never claim a mock judge score is a real LLM score
            rubric_scores=None,
            summary="MOCK JUDGE: Offline placeholder run; no real qualitative LLM grading performed.",
            usage=resp.usage,
        )

    keys = [
        "rationale_clarity",
        "evidence_grounding",
        "recommendation_usefulness",
        "uncertainty_explanation",
        "creative_recommendation_quality",
        "experiment_recommendation_quality",
    ]
    raw_scores: dict[str, int] = {}
    for k in keys:
        val = int(data.get(k, 0))
        raw_scores[k] = min(5, max(1, val))
    avg = sum(raw_scores.values()) / (5.0 * len(keys))
    return JudgeEvaluationResult(
        judge_status="real_judge",
        is_mock=False,
        normalized_score=round(avg, 4),
        rubric_scores=raw_scores,
        summary=str(data.get("summary", "")),
        usage=resp.usage,
    )
