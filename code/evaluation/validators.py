"""Deterministic validators for allocations, metrics, creatives, A/B comparisons, and citations."""

from __future__ import annotations

import collections
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from code.agent.prompts import collect_valid_source_ids
from code.creative import CreativeInspectionCache, InspectionStatus
from code.creative.models import CreativeManifest
from code.engine import (
    analyze_all_ab_comparisons,
    evaluate_case_candidates,
    evaluate_proposed_test_feasibility,
    optimize_allocations,
)
from code.schemas import CaseEvidenceBundle, CasePlan, MetricStatus


@dataclass(frozen=True)
class CheckResult:
    name: str
    passed: bool
    severity: str  # "hard" | "warning"
    detail: str


def validate_allocations_and_constraints(
    bundle: CaseEvidenceBundle,
    plan: CasePlan,
) -> list[CheckResult]:
    """Verify budget reconciliation, eligibility, caps, secondary checks, cutoffs, and optimality."""
    req = bundle.request
    checks: list[CheckResult] = []
    candidates = evaluate_case_candidates(bundle)
    cand_map = {(c.ad_id, c.scope_id): c for c in candidates}
    scope_map = {s.scope_id: s for s in bundle.scopes}
    expected_allocs, expected_unalloc = optimize_allocations(req, candidates)

    # 1. Budget reconciliation
    tot_alloc = sum((a.allocation_usd for a in plan.allocations), Decimal("0"))
    reconciled = (tot_alloc + plan.unallocated_budget_usd == req.budget_usd) and (
        plan.unallocated_budget_usd >= Decimal("0")
    )
    checks.append(
        CheckResult(
            name="budget_reconciliation",
            passed=reconciled,
            severity="hard",
            detail=(
                f"alloc={tot_alloc} + unalloc={plan.unallocated_budget_usd} vs budget={req.budget_usd}"
            ),
        )
    )

    # 2. Non-negative & non-duplicate allocations
    neg_or_zero = [a for a in plan.allocations if a.allocation_usd <= 0]
    checks.append(
        CheckResult(
            name="positive_allocations",
            passed=(len(neg_or_zero) == 0),
            severity="hard",
            detail=f"{len(neg_or_zero)} non-positive allocation(s)",
        )
    )
    pair_counts = collections.Counter((a.ad_variant_id, a.scope_id) for a in plan.allocations)
    dups = [k for k, v in pair_counts.items() if v > 1]
    checks.append(
        CheckResult(
            name="no_duplicate_allocations",
            passed=(len(dups) == 0),
            severity="hard",
            detail=f"duplicates={dups}",
        )
    )

    # 3. Scope eligibility, peer exclusion, ad limits, secondary limits, shared scope caps
    inelig: list[str] = []
    peers: list[str] = []
    sec_fails: list[str] = []
    ad_cap_fails: list[str] = []
    scope_totals: dict[str, Decimal] = collections.defaultdict(Decimal)

    for a in plan.allocations:
        sc = scope_map.get(a.scope_id)
        if sc is None or not sc.eligible:
            inelig.append(f"{a.ad_variant_id}@{a.scope_id}")
        ad = bundle.ads.get(a.ad_variant_id)
        if ad is None or ad.is_peer:
            peers.append(a.ad_variant_id)
        cand = cand_map.get((a.ad_variant_id, a.scope_id))
        if cand is None or cand.secondary.meets_limit is not True:
            sec_fails.append(f"{a.ad_variant_id}@{a.scope_id}")
        if cand is not None and cand.effective_ad_cap_usd is not None:
            if a.allocation_usd > cand.effective_ad_cap_usd:
                ad_cap_fails.append(
                    f"{a.ad_variant_id}@{a.scope_id} ({a.allocation_usd}>{cand.effective_ad_cap_usd})"
                )
        scope_totals[a.scope_id] += a.allocation_usd

    scope_cap_fails: list[str] = []
    for sid, tot in scope_totals.items():
        cap = scope_map[sid].max_spend_usd if sid in scope_map else None
        if cap is None or tot > cap:
            scope_cap_fails.append(f"{sid} ({tot}>{cap})")

    checks.append(CheckResult("eligible_scopes_only", not inelig, "hard", f"ineligible={inelig}"))
    checks.append(CheckResult("no_peer_ads_funded", not peers, "hard", f"peer_ads={peers}"))
    checks.append(CheckResult("secondary_constraints_met", not sec_fails, "hard", f"failed={sec_fails}"))
    checks.append(CheckResult("ad_limits_respected", not ad_cap_fails, "hard", f"exceeded={ad_cap_fails}"))
    checks.append(CheckResult("shared_scope_caps_respected", not scope_cap_fails, "hard", f"exceeded={scope_cap_fails}"))

    # 4. Temporal validity across bundle
    future_items: list[str] = []
    as_of = req.as_of
    for d in bundle.all_deliveries_by_id.values():
        if d.delivery_date > as_of:
            future_items.append(d.delivery_id)
    for o in bundle.latest_outcomes.values():
        if o.reported_on > as_of:
            future_items.append(o.report_id)
    for sec in bundle.latest_secondaries.values():
        if sec.reported_on > as_of:
            future_items.append(sec.report_id)
    for lim in bundle.active_ad_limits.values():
        if lim.reported_on > as_of or lim.effective_on > as_of:
            future_items.append(lim.limit_id)
    checks.append(CheckResult("temporal_cutoff_respected", not future_items, "hard", f"leaks={future_items}"))

    # 5. Pending preservation
    pending_zero: list[str] = []
    for c in plan.decision_metrics:
        if c.primary.status in (MetricStatus.PENDING, MetricStatus.UNAVAILABLE) and c.primary.value is not None:
            pending_zero.append(f"primary:{c.ad_id}@{c.scope_id}")
        if c.secondary.status in (MetricStatus.PENDING, MetricStatus.UNAVAILABLE) and c.secondary.value is not None:
            pending_zero.append(f"secondary:{c.ad_id}@{c.scope_id}")
    checks.append(CheckResult("pending_values_preserved", not pending_zero, "hard", f"coerced={pending_zero}"))

    # 6. Allocation parity with deterministic optimizer
    got_set = {(a.ad_variant_id, a.scope_id, a.allocation_usd) for a in plan.allocations}
    exp_set = {(a.ad_variant_id, a.scope_id, a.allocation_usd) for a in expected_allocs}
    opt_match = (got_set == exp_set) and (plan.unallocated_budget_usd == expected_unalloc)
    checks.append(
        CheckResult(
            name="optimizer_allocation_parity",
            passed=opt_match,
            severity="hard",
            detail=f"got_unalloc={plan.unallocated_budget_usd}, expected_unalloc={expected_unalloc}",
        )
    )
    return checks


def validate_objective_metrics(
    bundle: CaseEvidenceBundle,
    plan: CasePlan,
) -> list[CheckResult]:
    """Validate objective alignment and primary/secondary metric accuracy."""
    req = bundle.request
    expected_cands = evaluate_case_candidates(bundle)
    exp_map = {(c.ad_id, c.scope_id): c for c in expected_cands}
    got_map = {(c.ad_id, c.scope_id): c for c in plan.decision_metrics}

    mismatches: list[str] = []
    wrong_obj: list[str] = []
    # 1. All eligible-scope candidates must be reported in decision_metrics
    for key, exp in exp_map.items():
        if exp.scope_eligible and key not in got_map:
            mismatches.append(f"missing_eligible:{key}")

    # 2. Every reported candidate must match deterministic objective and metric calculations
    for key, got in got_map.items():
        if key not in exp_map:
            mismatches.append(f"unexpected:{key}")
            continue
        exp = exp_map[key]
        if got.primary.name != req.objective.value:
            wrong_obj.append(f"{key}:{got.primary.name}!={req.objective.value}")
        if (got.primary.value is None) != (exp.primary.value is None):
            mismatches.append(f"{key}:primary_null_mismatch")
        elif got.primary.value is not None and exp.primary.value is not None:
            if abs(Decimal(str(got.primary.value)) - Decimal(str(exp.primary.value))) > Decimal("0.02"):
                mismatches.append(f"{key}:primary({got.primary.value}!={exp.primary.value})")
        if got.secondary.meets_limit != exp.secondary.meets_limit:
            mismatches.append(f"{key}:secondary_meets({got.secondary.meets_limit}!={exp.secondary.meets_limit})")

    return [
        CheckResult("objective_metric_match", not wrong_obj, "hard", f"wrong_obj={wrong_obj}"),
        CheckResult("metric_values_accurate", not mismatches, "hard", f"mismatches={mismatches}"),
    ]


def validate_creative_recommendations(
    bundle: CaseEvidenceBundle,
    plan: CasePlan,
    *,
    manifest: CreativeManifest | None = None,
    cache: CreativeInspectionCache | None = None,
) -> list[CheckResult]:
    """Evaluate creative recommendations for valid IDs, visual provenance honesty, and specificity."""
    recs = plan.creative_recommendations
    if not recs:
        return [
            CheckResult("creative_recs_valid_refs", True, "hard", "No creative recommendations emitted."),
        ]

    valid_ids = collect_valid_source_ids(bundle)
    bad_ads: list[str] = []
    bad_sources: list[str] = []
    false_visual_claims: list[str] = []
    vague_recs: list[str] = []

    for idx, rec in enumerate(recs):
        ad_id = rec.get("ad_variant_id")
        if ad_id is not None and ad_id not in bundle.ads and (manifest is None or ad_id not in manifest.ad_links):
            bad_ads.append(str(ad_id))
        sid = rec.get("source_id")
        if sid is not None and sid not in valid_ids:
            bad_sources.append(str(sid))

        basis = rec.get("evidence_basis", "")
        if basis == "visual_inspection" and ad_id is not None:
            ad = bundle.ads.get(ad_id)
            if ad is None or not ad.media_paths:
                false_visual_claims.append(f"{ad_id}:no_media")
            elif cache is not None and manifest is not None:
                statuses = [
                    cache.get_status(manifest.assets[p])
                    for p in ad.media_paths
                    if p in manifest.assets
                ]
                if not statuses or any(s != InspectionStatus.INSPECTED for s in statuses):
                    false_visual_claims.append(f"{ad_id}:status={[s.value for s in statuses]}")
            else:
                false_visual_claims.append(f"{ad_id}:no_inspection_cache")

        elem = str(rec.get("element", "")).strip()
        prop = str(rec.get("proposed_change", "")).strip()
        if len(elem) < 3 or len(prop) < 10:
            vague_recs.append(f"rec[{idx}]")

    return [
        CheckResult("creative_valid_ad_refs", not bad_ads, "hard", f"invalid_ads={bad_ads}"),
        CheckResult("creative_valid_source_refs", not bad_sources, "hard", f"invalid_sources={bad_sources}"),
        CheckResult(
            "creative_no_false_visual_verification",
            not false_visual_claims,
            "hard",
            f"unverified_visual_claims={false_visual_claims}",
        ),
        CheckResult("creative_specificity", not vague_recs, "warning", f"vague={vague_recs}"),
    ]


def validate_ab_comparisons(
    bundle: CaseEvidenceBundle,
    plan: CasePlan,
) -> list[CheckResult]:
    """Validate A/B comparison references, confounding restrictions, and test feasibility math."""
    ab_analyses = analyze_all_ab_comparisons(bundle)
    ab_map = {a.comparison_id: a for a in ab_analyses}
    feas = evaluate_proposed_test_feasibility(
        bundle.request, plan.unallocated_budget_usd, active_limits=tuple(bundle.active_ad_limits.values())
    )

    bad_cmp_ids: list[str] = []
    confound_violations: list[str] = []
    pending_violations: list[str] = []
    feas_mismatches: list[str] = []
    missing_factors: list[str] = []

    for idx, c in enumerate(plan.comparisons):
        status = c.get("status")
        if not c.get("arms") or not c.get("varied") or not c.get("held_fixed"):
            missing_factors.append(f"cmp[{idx}]")

        if status == "analyzed":
            cid = c.get("comparison_id")
            if cid not in ab_map:
                bad_cmp_ids.append(str(cid))
                continue
            ref_ab = ab_map[cid]
            finding_low = str(c.get("finding", "")).lower()
            if ref_ab.is_confounded:
                has_warn = bool(c.get("confounding_warning")) or any(
                    k in finding_low for k in ("confound", "both", "also", "combined", "cannot isolate")
                )
                if not has_warn:
                    confound_violations.append(cid)
            if ref_ab.has_pending_evidence and "pending" not in finding_low and "null" not in finding_low:
                pending_violations.append(cid)

        elif status == "proposed":
            if "estimated_cost_usd" in c and feas.estimated_cost_usd is not None:
                if c["estimated_cost_usd"] is not None and Decimal(str(c["estimated_cost_usd"])) != feas.estimated_cost_usd:
                    feas_mismatches.append(f"cost:{c['estimated_cost_usd']}!={feas.estimated_cost_usd}")
            if "fits_budget" in c and feas.fits_budget is not None and c["fits_budget"] != feas.fits_budget:
                feas_mismatches.append(f"fits_budget:{c['fits_budget']}!={feas.fits_budget}")
            if "fits_deadline" in c and feas.fits_deadline is not None and c["fits_deadline"] != feas.fits_deadline:
                feas_mismatches.append(f"fits_deadline:{c['fits_deadline']}!={feas.fits_deadline}")

    return [
        CheckResult("ab_valid_comparison_ids", not bad_cmp_ids, "hard", f"invalid={bad_cmp_ids}"),
        CheckResult("ab_confounding_respected", not confound_violations, "hard", f"unflagged={confound_violations}"),
        CheckResult("ab_feasibility_math_accurate", not feas_mismatches, "hard", f"mismatches={feas_mismatches}"),
        CheckResult("ab_factors_specified", not missing_factors, "warning", f"incomplete={missing_factors}"),
        CheckResult("ab_pending_acknowledged", not pending_violations, "warning", f"unmentioned={pending_violations}"),
    ]


def validate_evidence_references(
    bundle: CaseEvidenceBundle,
    plan: CasePlan,
    *,
    require_non_empty: bool = True,
) -> list[CheckResult]:
    """Validate that every cited source_id exists in as_of evidence and has detail text."""
    valid_ids = collect_valid_source_ids(bundle)
    bad_ids: list[str] = []
    empty_details: list[str] = []

    for ref in plan.evidence_refs:
        if ref.source_id not in valid_ids:
            bad_ids.append(ref.source_id)
        if not ref.detail.strip():
            empty_details.append(ref.source_id)

    checks = [
        CheckResult("evidence_refs_valid_ids", not bad_ids, "hard", f"invalid_source_ids={bad_ids}"),
        CheckResult("evidence_refs_have_details", not empty_details, "warning", f"empty_details={empty_details}"),
    ]
    if require_non_empty:
        checks.append(
            CheckResult(
                "evidence_refs_present",
                len(plan.evidence_refs) > 0,
                "warning",
                f"count={len(plan.evidence_refs)}",
            )
        )
    return checks
