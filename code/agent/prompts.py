"""Structured evidence serialization, valid source-ID collection, and reasoning schemas."""

from __future__ import annotations

import json
from typing import Any

from code.creative.constraints import is_visual_constraint_reason
from code.creative.models import VisualInspectionRecord
from code.engine.comparisons import AnalyzedComparisonResult, ProposedTestFeasibility
from code.schemas import (
    AllocationItem,
    CandidateEvaluation,
    CaseEvidenceBundle,
)

AGENT_SYSTEM_PROMPT = """You are a senior performance marketing strategist and data auditor.
You receive pre-verified, as_of-cutoff-filtered deterministic evidence, optimizer allocations,
A/B test analyses, test feasibility calculations, and cached creative inspection records.

MANDATORY RULES:
1. Authoritative Optimizer: Never contradict or alter the deterministic allocations, unallocated_budget_usd,
   or calculated metrics. Explain them accurately.
2. Evidence Grounding: Cite ONLY source_ids present in valid_source_ids. Never invent metrics,
   delivery counts, report IDs, timestamps, or visual details.
3. Pending & Unavailable Preservation: Never convert pending, null, or uninspected values to zero
   or claim a pending/uninspected option is compliant.
4. Confounded A/B Tests: When is_confounded is true, never credit a single isolated element;
   attribute results only to the combined tested variant and recommend an isolating follow-up test.
5. Visual vs. Performance Basis: Explicitly mark whether each creative recommendation rests on
   visual_inspection, performance_evidence, copy_audit, or video_segment_metrics.
6. Output Format: Return strictly valid JSON matching the provided schema."""

AGENT_REASONING_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["creative_recommendations", "comparisons", "evidence_refs", "rationale"],
    "properties": {
        "creative_recommendations": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["ad_variant_id", "element", "proposed_change", "evidence_basis"],
                "properties": {
                    "ad_variant_id": {"type": ["string", "null"]},
                    "element": {"type": "string"},
                    "reference": {"type": ["string", "null"]},
                    "proposed_change": {"type": "string"},
                    "reason": {"type": "string"},
                    "source_id": {"type": ["string", "null"]},
                    "evidence_basis": {
                        "type": "string",
                        "enum": [
                            "visual_inspection",
                            "performance_evidence",
                            "copy_audit",
                            "video_segment_metrics",
                        ],
                    },
                    "confidence_note": {"type": "string"},
                },
            },
        },
        "comparisons": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["status", "arms", "varied", "held_fixed"],
                "properties": {
                    "status": {"type": "string", "enum": ["analyzed", "proposed"]},
                    "comparison_id": {"type": ["string", "null"]},
                    "arms": {"type": "array"},
                    "varied": {"type": "array"},
                    "held_fixed": {"type": "array"},
                    "finding": {"type": "string"},
                    "decision_rule": {"type": "string"},
                    "estimated_cost_usd": {"type": ["number", "null"]},
                    "available_for_test_usd": {"type": ["number", "null"]},
                    "fits_budget": {"type": ["boolean", "null"]},
                    "fits_deadline": {"type": ["boolean", "null"]},
                    "confounding_warning": {"type": ["string", "null"]},
                },
            },
        },
        "evidence_refs": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["source_id", "detail"],
                "properties": {
                    "source_id": {"type": "string"},
                    "detail": {"type": "string"},
                },
            },
        },
        "rationale": {"type": "string"},
    },
}


def collect_valid_source_ids(bundle: CaseEvidenceBundle) -> set[str]:
    """Collect every legitimate evidence ID visible for this case at or before as_of."""
    ids: set[str] = {bundle.request.case_id, bundle.request.campaign_id}
    for s in bundle.scopes:
        ids.add(s.scope_id)
    for sid in bundle.scopes_by_id:
        ids.add(sid)
    for d in bundle.all_deliveries_by_id.values():
        ids.add(d.delivery_id)
        ids.add(d.ad_id)
        ids.add(d.scope_id)
    for d_list in bundle.deliveries_by_scope.values():
        for d in d_list:
            ids.add(d.delivery_id)
            ids.add(d.ad_id)
    for aid in bundle.ads:
        ids.add(aid)
    for snap in bundle.latest_outcomes.values():
        ids.add(snap.report_id)
    for snaps in bundle.all_funnel_snapshots.values():
        for snap in snaps:
            ids.add(snap.report_id)
    for sec in bundle.latest_secondaries.values():
        ids.add(sec.report_id)
    for lim_list in bundle.ad_limit_history.values():
        for lim in lim_list:
            ids.add(lim.limit_id)
    for lim in bundle.active_ad_limits.values():
        ids.add(lim.limit_id)
    for cmp in bundle.ab_tests:
        ids.add(cmp.comparison_id)
        for arm in cmp.arms:
            ids.add(arm.arm_id)
            ids.update(arm.delivery_ids)
    for seg_list in bundle.video_segments_by_delivery.values():
        for seg in seg_list:
            ids.add(seg.segment_report_id)
    for pd in bundle.referenced_peer_deliveries.values():
        ids.add(pd.delivery_id)
        ids.add(pd.ad_id)
    for pd in bundle.campaign_peer_deliveries:
        ids.add(pd.delivery_id)
        ids.add(pd.ad_id)
    return ids


def build_structured_evidence_packet(
    *,
    bundle: CaseEvidenceBundle,
    candidates: list[CandidateEvaluation],
    allocations: tuple[AllocationItem, ...],
    unallocated_budget_usd: Any,
    ab_analyses: list[AnalyzedComparisonResult],
    feasibility: ProposedTestFeasibility | None,
    visual_records: dict[str, VisualInspectionRecord],
) -> tuple[dict[str, Any], set[str]]:
    """Build a bounded, structured JSON evidence packet and the valid source_id set."""
    req = bundle.request
    valid_ids = collect_valid_source_ids(bundle)

    cand_rows: list[dict[str, Any]] = []
    for c in candidates:
        lim_info = None
        if c.active_ad_limit is not None:
            lim_info = {
                "limit_id": c.active_ad_limit.limit_id,
                "max_spend_usd": str(c.active_ad_limit.max_spend_usd)
                if c.active_ad_limit.max_spend_usd is not None
                else None,
                "remaining_capacity": c.active_ad_limit.remaining_capacity,
                "effective_on": c.active_ad_limit.effective_on.isoformat(),
                "reason": c.active_ad_limit.reason,
                "has_visual_constraint": is_visual_constraint_reason(c.active_ad_limit.reason),
            }
        sec_dict = c.secondary.to_output_dict()
        if c.secondary.worst_case_pct is not None:
            sec_dict["best_case_pct"] = float(c.secondary.best_case_pct or 0)
            sec_dict["worst_case_pct"] = float(c.secondary.worst_case_pct)
            sec_dict["tolerable_additional_hits"] = c.secondary.tolerable_additional_hits

        cand_rows.append(
            {
                "ad_id": c.ad_id,
                "scope_id": c.scope_id,
                "scope_eligible": c.scope_eligible,
                "is_peer": c.is_peer,
                "delivery_ids": list(c.delivery_ids),
                "spend_usd": float(c.spend_usd),
                "qualifying_outcomes": c.qualifying_outcomes,
                "primary": c.primary.to_output_dict(),
                "secondary": sec_dict,
                "active_ad_limit": lim_info,
                "can_fund": c.can_fund,
                "exclusion_reasons": list(c.exclusion_reasons),
                "outcome_report_ids": list(c.outcome_report_ids),
                "secondary_report_ids": list(c.secondary_report_ids),
            }
        )

    creatives_info: list[dict[str, Any]] = []
    for ad_id, ad in sorted(bundle.ads.items()):
        slide_insp = [
            visual_records[p].to_dict() for p in ad.media_paths if p in visual_records
        ]
        creatives_info.append(
            {
                "ad_id": ad_id,
                "ad_source": ad.ad_source,
                "brand": ad.brand,
                "ad_copy": ad.ad_copy,
                "cta": ad.cta,
                "media_paths": list(ad.media_paths),
                "is_carousel": ad.is_carousel,
                "visual_inspections": slide_insp,
            }
        )

    video_segs_info: dict[str, list[dict[str, Any]]] = {}
    for did, segs in bundle.video_segments_by_delivery.items():
        video_segs_info[did] = [
            {
                "segment_report_id": s.segment_report_id,
                "start_ms": s.segment_start_ms,
                "end_ms": s.segment_end_ms,
                "playbacks_at_start": s.playbacks_at_start,
                "playbacks_at_end": s.playbacks_at_end,
                "cta_clicks": s.cta_clicks,
            }
            for s in segs
        ]

    ab_info: list[dict[str, Any]] = []
    for res in ab_analyses:
        ab_info.append(
            {
                "comparison_id": res.comparison_id,
                "reported_on": res.reported_on.isoformat(),
                "varied": list(res.varied),
                "held_fixed": list(res.held_fixed),
                "is_confounded": res.is_confounded,
                "confounding_reasons": list(res.confounding_reasons),
                "causal_scope_note": res.causal_scope_note,
                "has_pending_evidence": res.has_pending_evidence,
                "arms": [
                    {
                        "arm_id": a.arm_id,
                        "delivery_ids": list(a.delivery_ids),
                        "ad_ids": list(a.ad_ids),
                        "spend_usd": float(a.spend_usd),
                        "qualifying_outcomes": a.qualifying_outcomes,
                        "primary": a.primary.to_output_dict(),
                        "secondary": a.secondary.to_output_dict(),
                        "pooling_valid": a.pooling_valid,
                        "pooling_note": a.pooling_note,
                    }
                    for a in res.arms
                ],
            }
        )

    feas_dict = None
    if feasibility is not None and (
        feasibility.estimated_cost_usd is not None or feasibility.projected_result_date is not None
    ):
        feas_dict = {
            "estimated_cost_usd": float(feasibility.estimated_cost_usd)
            if feasibility.estimated_cost_usd is not None
            else None,
            "available_for_test_usd": float(feasibility.available_for_test_usd),
            "fits_budget": feasibility.fits_budget,
            "shortfall_usd": float(feasibility.shortfall_usd)
            if feasibility.shortfall_usd is not None
            else None,
            "delivery_days": feasibility.delivery_days,
            "review_window_days": feasibility.review_window_days,
            "projected_result_date": feasibility.projected_result_date.isoformat()
            if feasibility.projected_result_date
            else None,
            "target_result_deadline": feasibility.target_result_deadline.isoformat()
            if feasibility.target_result_deadline
            else None,
            "fits_deadline": feasibility.fits_deadline,
        }

    packet = {
        "request": {
            "case_id": req.case_id,
            "campaign_id": req.campaign_id,
            "question": req.question,
            "as_of": req.as_of.isoformat(),
            "decision_deadline": req.decision_deadline.isoformat(),
            "budget_usd": float(req.budget_usd),
            "objective": req.objective.value,
            "success_event": req.success_event,
            "secondary_metric": req.secondary_metric,
            "secondary_operator": req.secondary_operator.value,
            "secondary_limit_pct": float(req.secondary_limit_pct),
        },
        "campaign_brief": (
            {
                "title": bundle.brief.title,
                "summary": bundle.brief.summary,
                "primary_metric_desc": bundle.brief.primary_metric_desc,
                "qualifying_outcome_desc": bundle.brief.qualifying_outcome_desc,
            }
            if bundle.brief
            else None
        ),
        "authoritative_allocations": [a.to_output_dict() for a in allocations],
        "authoritative_unallocated_budget_usd": float(unallocated_budget_usd),
        "scopes": [
            {
                "scope_id": s.scope_id,
                "country": s.country,
                "region": s.region,
                "audience": s.audience,
                "platform": s.platform,
                "channel": s.channel,
                "language": s.language,
                "eligible": s.eligible,
                "max_spend_usd": float(s.max_spend_usd) if s.max_spend_usd is not None else None,
            }
            for s in bundle.scopes
        ],
        "candidate_evaluations": cand_rows,
        "creatives": creatives_info,
        "video_segments_by_delivery": video_segs_info,
        "ab_comparisons": ab_info,
        "proposed_test_feasibility": feas_dict,
        "valid_source_ids": sorted(valid_ids),
    }
    return packet, valid_ids


def render_evidence_prompt(packet: dict[str, Any]) -> str:
    return (
        "Analyze the structured campaign evidence below and produce the grounded JSON response.\n\n"
        + json.dumps(packet, indent=2, sort_keys=True)
    )
