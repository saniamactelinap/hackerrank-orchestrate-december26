"""Evidence-grounded LLM reasoning and deterministic post-validation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from code.ai.interfaces import LLMReasoningProvider
from code.ai.models import (
    ExecutionStatus,
    TextReasoningRequest,
    UsageMetadata,
    validate_structured_payload,
)
from code.engine.comparisons import AnalyzedComparisonResult

from .prompts import (
    AGENT_REASONING_JSON_SCHEMA,
    AGENT_SYSTEM_PROMPT,
    render_evidence_prompt,
)


@dataclass(frozen=True)
class ReasoningResult:
    status: ExecutionStatus
    payload: dict[str, Any] | None
    usage: UsageMetadata
    is_mock: bool
    validation_passed: bool
    validation_errors: tuple[str, ...]
    retries: int
    error_message: str | None = None


def validate_decision_grounding(
    payload: dict[str, Any],
    *,
    valid_source_ids: set[str],
    ab_analyses: list[AnalyzedComparisonResult],
) -> list[str]:
    """Verify schema, valid source_id citations, and confounded comparison warnings."""
    ok, schema_errs = validate_structured_payload(payload, AGENT_REASONING_JSON_SCHEMA)
    errors = list(schema_errs)
    if not ok:
        return errors

    for ref in payload.get("evidence_refs", []):
        sid = ref.get("source_id")
        if sid not in valid_source_ids:
            errors.append(f"Ungrounded evidence_refs source_id: '{sid}'")

    for rec in payload.get("creative_recommendations", []):
        sid = rec.get("source_id")
        if sid is not None and sid not in valid_source_ids:
            errors.append(f"Ungrounded creative_recommendations source_id: '{sid}'")

    confounded_ids = {c.comparison_id for c in ab_analyses if c.is_confounded}
    for cmp_entry in payload.get("comparisons", []):
        cid = cmp_entry.get("comparison_id")
        if cid in confounded_ids and cmp_entry.get("status") == "analyzed":
            if not cmp_entry.get("confounding_warning") and "confound" not in (
                cmp_entry.get("finding") or ""
            ).lower():
                errors.append(
                    f"Confounded comparison '{cid}' omitted confounding warning/qualification."
                )

    return errors


class EvidenceGroundedReasoner:
    """Executes structured LLM reasoning over verified evidence with grounding checks."""

    def __init__(
        self,
        llm_provider: LLMReasoningProvider,
        *,
        prompt_version: str = "v1",
        max_validation_retries: int = 1,
    ) -> None:
        self.llm_provider = llm_provider
        self.prompt_version = prompt_version
        self.max_validation_retries = max_validation_retries

    def synthesize(
        self,
        evidence_packet: dict[str, Any],
        *,
        valid_source_ids: set[str],
        ab_analyses: list[AnalyzedComparisonResult],
    ) -> ReasoningResult:
        """Call LLM provider with schema & grounding checks. Never falls back to mock on error."""
        user_prompt = render_evidence_prompt(evidence_packet)
        retries = 0
        last_usage: UsageMetadata | None = None
        last_errors: list[str] = []

        for attempt in range(self.max_validation_retries + 1):
            prompt_to_send = user_prompt
            if attempt > 0 and last_errors:
                retries += 1
                prompt_to_send = (
                    f"{user_prompt}\n\nPREVIOUS OUTPUT VALIDATION ERRORS (fix strictly):\n- "
                    + "\n- ".join(last_errors)
                )

            req = TextReasoningRequest(
                system_prompt=AGENT_SYSTEM_PROMPT,
                user_prompt=prompt_to_send,
                json_schema=AGENT_REASONING_JSON_SCHEMA,
                temperature=0.0,
                metadata={
                    "case_id": evidence_packet["request"]["case_id"],
                    "prompt_version": self.prompt_version,
                },
            )
            resp = self.llm_provider.reason(req)
            last_usage = resp.usage

            # Never silently fall back or mask failed/unavailable real provider execution
            if resp.status in (ExecutionStatus.ERROR, ExecutionStatus.UNAVAILABLE):
                return ReasoningResult(
                    status=resp.status,
                    payload=None,
                    usage=resp.usage,
                    is_mock=resp.is_mock,
                    validation_passed=False,
                    validation_errors=(resp.error_message or "Provider failed",),
                    retries=retries,
                    error_message=resp.error_message,
                )

            payload = resp.structured_json or {}
            # In mock mode, default stub payload has empty evidence_refs/rationale; skip strict
            # source_id check only if payload is an explicit mock stub unless custom_responder provided refs
            if resp.is_mock and payload.get("is_mock") is True and not payload.get("evidence_refs"):
                return ReasoningResult(
                    status=resp.status,
                    payload=payload,
                    usage=resp.usage,
                    is_mock=True,
                    validation_passed=True,
                    validation_errors=(),
                    retries=retries,
                )

            errs = validate_decision_grounding(
                payload, valid_source_ids=valid_source_ids, ab_analyses=ab_analyses
            )
            if not errs:
                return ReasoningResult(
                    status=resp.status,
                    payload=payload,
                    usage=resp.usage,
                    is_mock=resp.is_mock,
                    validation_passed=True,
                    validation_errors=(),
                    retries=retries,
                )
            last_errors = errs

        assert last_usage is not None
        return ReasoningResult(
            status=ExecutionStatus.ERROR,
            payload=None,
            usage=last_usage,
            is_mock=last_usage.is_mock,
            validation_passed=False,
            validation_errors=tuple(last_errors),
            retries=retries,
            error_message="Grounding validation failed: " + "; ".join(last_errors),
        )
