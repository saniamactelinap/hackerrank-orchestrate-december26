"""A/B comparison analysis, arm pooling, confounding detection, and test feasibility."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from code.schemas import (
    ABTestArm,
    ABTestComparison,
    AdLimit,
    CaseEvidenceBundle,
    CaseScope,
    CreativeAsset,
    DeliveryRecord,
    EvidenceRef,
    MarketingRequest,
    MetricStatus,
    PrimaryMetricResult,
    SecondaryMetricResult,
)

from .metrics import compute_primary_metric, compute_secondary_metric

_PER_ARM_RE = re.compile(
    r"(?:at\s+least\s+\$([0-9]+(?:\.[0-9]+)?)\s+(?:of\s+media\s+)?per\s+arm|"
    r"media\s+floor\s+is\s+\$([0-9]+(?:\.[0-9]+)?)\s+for\s+each\s+arm|"
    r"\$([0-9]+(?:\.[0-9]+)?)[-\s]+per[-\s]+arm)",
    re.IGNORECASE,
)
_SETUP_FEE_RE = re.compile(
    r"(?:one[-\s]time\s+\$([0-9]+(?:\.[0-9]+)?)\s+(?:setup\s+)?fee|"
    r"setup\s+is\s+\$([0-9]+(?:\.[0-9]+)?)\s+once)",
    re.IGNORECASE,
)
_RECIPIENTS_RE = re.compile(
    r"(?:book\s+(\d+)\s+distinct\s+eligible\s+recipients,\s+with\s+(\d+)\s+available\s+per\s+arm\s+in\s+total\s+"
    r"and\s+(\d+)\s+assigned\s+per\s+arm\s+per\s+day|"
    r"takes\s+(\d+)\s+unique\s+eligible\s+people\s+per\s+arm,\s+with\s+(\d+)\s+available\s+per\s+arm\s+"
    r"and\s+room\s+to\s+assign\s+(\d+)\s+per\s+arm\s+each\s+day)",
    re.IGNORECASE,
)
_REVIEW_DAYS_RE = re.compile(
    r"Allow\s+(zero|one|two|three|four|five|six|seven|\d+)\s+days?\s+after\s+delivery",
    re.IGNORECASE,
)
_SLOT_DATE_RE = re.compile(
    r"test\s+slot\s+is\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2})",
    re.IGNORECASE,
)
_BEGINS_ISO_RE = re.compile(r"begins\s+(\d{4}-\d{2}-\d{2})", re.IGNORECASE)
_DEADLINE_DATE_RE = re.compile(
    r"(?:(?:the\s+)?(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2})\s+result\s+deadline|"
    r"(?:report|settle|result)\s+by\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2})|"
    r"review\s+is\s+on\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}))",
    re.IGNORECASE,
)
_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4,
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}
_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4,
    "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
}


@dataclass(frozen=True)
class ArmPerformanceResult:
    arm_id: str
    delivery_ids: tuple[str, ...]
    ad_ids: tuple[str, ...]
    scope_ids: tuple[str, ...]
    spend_usd: Decimal
    impressions: int
    clicks: int
    qualifying_outcomes: int | None
    primary: PrimaryMetricResult
    secondary: SecondaryMetricResult
    outcome_report_ids: tuple[str, ...]
    secondary_report_ids: tuple[str, ...]
    playback_windows: tuple[tuple[int, int], ...]
    pooling_valid: bool
    pooling_note: str


@dataclass(frozen=True)
class AnalyzedComparisonResult:
    comparison_id: str
    arms: tuple[ArmPerformanceResult, ...]
    varied: tuple[str, ...]
    held_fixed: tuple[str, ...]
    is_confounded: bool
    confounding_reasons: tuple[str, ...]
    causal_scope_note: str
    has_pending_evidence: bool
    has_unavailable_evidence: bool
    evidence_refs: tuple[EvidenceRef, ...]
    reported_on: date


@dataclass(frozen=True)
class ProposedTestFeasibility:
    per_arm_media_usd: Decimal | None
    setup_fee_usd: Decimal
    estimated_cost_usd: Decimal | None
    available_for_test_usd: Decimal
    fits_budget: bool | None
    shortfall_usd: Decimal | None
    required_recipients_per_arm: int | None
    available_recipients_per_arm: int | None
    daily_assignments_per_arm: int | None
    capacity_sufficient: bool | None
    delivery_days: int | None
    review_window_days: int | None
    test_start_date: date | None
    projected_result_date: date | None
    target_result_deadline: date | None
    fits_deadline: bool | None
    source_ids: tuple[str, ...]


def _parse_month_day(month_str: str, day_str: str, ref_date: date) -> date:
    m = _MONTHS[month_str.lower()]
    d = int(day_str)
    yr = ref_date.year
    candidate = date(yr, m, d)
    if candidate < ref_date - timedelta(days=180):
        candidate = date(yr + 1, m, d)
    return candidate


def _check_arm_pooling_validity(
    arm: ABTestArm,
    deliveries: list[DeliveryRecord],
    bundle: CaseEvidenceBundle,
) -> tuple[bool, str]:
    """Validate whether multiple deliveries in one arm share compatible ad/scope/cohort."""
    if len(deliveries) != len(arm.delivery_ids):
        return False, "Missing delivery record(s) at or before as_of cutoff."
    if len(deliveries) <= 1:
        return True, "Single delivery arm."
    ad_ids = {d.ad_id for d in deliveries}
    scopes = [bundle.scopes_by_id.get(d.scope_id) for d in deliveries]
    if any(s is None for s in scopes):
        return False, "Missing scope metadata for one or more arm deliveries."
    valid_scopes = [s for s in scopes if s is not None]
    cohorts = {
        (s.country, s.region, s.audience, s.platform, s.channel, s.os, s.language)
        for s in valid_scopes
    }
    if len(ad_ids) > 1:
        return False, f"Arm spans multiple distinct ad IDs ({sorted(ad_ids)})."
    if len(cohorts) > 1:
        return False, "Arm deliveries span incompatible audience, region, or channel cohorts."
    return True, f"Pooled {len(deliveries)} compatible deliveries for {arm.arm_id}."


def _detect_varied_and_confounding(
    comparison: ABTestComparison,
    arm_results: list[ArmPerformanceResult],
    bundle: CaseEvidenceBundle,
) -> tuple[tuple[str, ...], tuple[str, ...], bool, tuple[str, ...]]:
    """Distinguish creative variations from delivery/budget differences and flag confounding."""
    creative_varied: list[str] = []
    delivery_varied: list[str] = []
    confound_reasons: list[str] = []

    if any(not arm.pooling_valid for arm in arm_results):
        confound_reasons.append("One or more arms contain incompatible deliveries that cannot be validly pooled.")

    if len(arm_results) >= 2:
        a1, a2 = arm_results[0], arm_results[1]
        ads1 = [bundle.ads[aid] for aid in a1.ad_ids if aid in bundle.ads]
        ads2 = [bundle.ads[aid] for aid in a2.ad_ids if aid in bundle.ads]

        if {a.ad_copy for a in ads1} != {a.ad_copy for a in ads2}:
            creative_varied.append("ad copy")
        if {a.cta for a in ads1} != {a.cta for a in ads2}:
            creative_varied.append("CTA label")
        if {a.media_paths for a in ads1} != {a.media_paths for a in ads2}:
            creative_varied.append("media attachment/creative")
        if a1.playback_windows != a2.playback_windows and (a1.playback_windows or a2.playback_windows):
            creative_varied.append("video playback window")

        sc1 = {
            (s.country, s.region, s.audience, s.platform, s.channel)
            for sid in a1.scope_ids
            if (s := bundle.scopes_by_id.get(sid)) is not None
        }
        sc2 = {
            (s.country, s.region, s.audience, s.platform, s.channel)
            for sid in a2.scope_ids
            if (s := bundle.scopes_by_id.get(sid)) is not None
        }
        if sc1 != sc2:
            delivery_varied.append("audience or placement scope")
            confound_reasons.append("Delivery difference: arms ran on different audience/placement scopes.")

        if a1.spend_usd != a2.spend_usd:
            delivery_varied.append("arm spend")
            confound_reasons.append(
                f"Budget/spend difference: arm spend differed (${a1.spend_usd} vs ${a2.spend_usd})."
            )

    chg_text = " ".join(arm.changed_element for arm in comparison.arms)
    chg_low = chg_text.lower()
    if "also reports a cta difference" in chg_low or "also changed" in chg_low:
        if "CTA label" not in creative_varied:
            creative_varied.append("CTA label")
        confound_reasons.append("Creative difference: changed_element notes an accompanying CTA/secondary change.")
    if "both " in chg_low and " and " in chg_low:
        m = re.search(r"changed\s+in\s+both\s+([^\.]+)", chg_low)
        if m:
            creative_varied.append(m.group(1).strip())
            confound_reasons.append(f"Creative confounding: multiple attributes changed ({m.group(1).strip()}).")

    if len(set(creative_varied)) >= 2:
        confound_reasons.append(
            f"Multiple creative factors varied simultaneously: {', '.join(dict.fromkeys(creative_varied))}."
        )

    held_raw = comparison.arms[0].held_fixed if comparison.arms else ""
    held_fixed = (held_raw,) if held_raw else ()
    all_varied = tuple(dict.fromkeys(creative_varied + delivery_varied)) or ("creative/copy variant",)
    confound_unique = tuple(dict.fromkeys(confound_reasons))
    return all_varied, held_fixed, len(confound_unique) > 0, confound_unique


def analyze_ab_comparison(
    comparison: ABTestComparison,
    bundle: CaseEvidenceBundle,
) -> AnalyzedComparisonResult:
    """Pool deliveries per arm, compute primary/secondary metrics, and flag confounding."""
    req = bundle.request
    arm_results: list[ArmPerformanceResult] = []
    refs: list[EvidenceRef] = [
        EvidenceRef(
            source_id=comparison.comparison_id,
            detail=f"A/B comparison ({len(comparison.arms)} arms, reported {comparison.reported_on.isoformat()})",
        )
    ]

    for arm in comparison.arms:
        deliveries = [
            bundle.all_deliveries_by_id[did]
            for did in arm.delivery_ids
            if did in bundle.all_deliveries_by_id
        ]
        pooling_valid, pooling_note = _check_arm_pooling_validity(arm, deliveries, bundle)
        spend = sum((d.spend_usd for d in deliveries), Decimal("0"))
        impressions = sum(d.impressions for d in deliveries)
        clicks = sum(d.clicks for d in deliveries)

        out_snaps = [
            bundle.latest_outcomes[(d.delivery_id, req.success_event)]
            for d in deliveries
            if (d.delivery_id, req.success_event) in bundle.latest_outcomes
        ]
        # Do not pool incompatible deliveries, or when any delivery lacks an outcome snapshot
        if not pooling_valid or len(out_snaps) < len(arm.delivery_ids):
            primary = PrimaryMetricResult(
                name=req.objective.value,
                value=None,
                unit="count" if req.objective.value == "max_confirmed_outcomes" else "USD",
                status=MetricStatus.UNAVAILABLE,
            )
            outcomes = None
        else:
            primary, outcomes = compute_primary_metric(req, spend, out_snaps)

        sec_snaps = [
            bundle.latest_secondaries[(d.delivery_id, req.secondary_metric)]
            for d in deliveries
            if (d.delivery_id, req.secondary_metric) in bundle.latest_secondaries
        ]
        if not pooling_valid or len(sec_snaps) < len(arm.delivery_ids):
            secondary = compute_secondary_metric(
                [], req.secondary_metric, req.secondary_operator, req.secondary_limit_pct
            )
        else:
            secondary = compute_secondary_metric(
                sec_snaps, req.secondary_metric, req.secondary_operator, req.secondary_limit_pct
            )

        windows: list[tuple[int, int]] = []
        for did in arm.delivery_ids:
            for seg in bundle.video_segments_by_delivery.get(did, ()):
                windows.append((seg.segment_start_ms, seg.segment_end_ms))

        for d in deliveries:
            refs.append(
                EvidenceRef(
                    source_id=d.delivery_id,
                    detail=f"{arm.arm_id} delivery (${d.spend_usd} spend, ad {d.ad_id})",
                )
            )
        for s in out_snaps:
            refs.append(
                EvidenceRef(
                    source_id=s.report_id,
                    detail=f"{arm.arm_id} outcome {s.event}={s.count}",
                )
            )
        for sr in sec_snaps:
            refs.append(
                EvidenceRef(
                    source_id=sr.report_id,
                    detail=f"{arm.arm_id} secondary {sr.metric}: {sr.numerator}/{sr.denominator}",
                )
            )

        arm_results.append(
            ArmPerformanceResult(
                arm_id=arm.arm_id,
                delivery_ids=arm.delivery_ids,
                ad_ids=tuple(dict.fromkeys(d.ad_id for d in deliveries)),
                scope_ids=tuple(dict.fromkeys(d.scope_id for d in deliveries)),
                spend_usd=spend,
                impressions=impressions,
                clicks=clicks,
                qualifying_outcomes=outcomes,
                primary=primary,
                secondary=secondary,
                outcome_report_ids=tuple(s.report_id for s in out_snaps),
                secondary_report_ids=tuple(sr.report_id for sr in sec_snaps),
                playback_windows=tuple(sorted(set(windows))),
                pooling_valid=pooling_valid,
                pooling_note=pooling_note,
            )
        )

    varied, held_fixed, is_confounded, confound_reasons = _detect_varied_and_confounding(
        comparison, arm_results, bundle
    )
    if is_confounded:
        causal_note = (
            "Confounded comparison: attribute observed difference only to the combined variant "
            "as tested; do not credit a single isolated element without a follow-up test."
        )
    else:
        causal_note = "Controlled single-factor comparison supporting attribution to the varied element."

    has_pending = any(
        a.primary.status == MetricStatus.PENDING or a.secondary.status == MetricStatus.PENDING
        for a in arm_results
    )
    has_unavail = any(
        a.primary.status == MetricStatus.UNAVAILABLE or a.secondary.status == MetricStatus.UNAVAILABLE
        for a in arm_results
    )

    return AnalyzedComparisonResult(
        comparison_id=comparison.comparison_id,
        arms=tuple(arm_results),
        varied=varied,
        held_fixed=held_fixed,
        is_confounded=is_confounded,
        confounding_reasons=confound_reasons,
        causal_scope_note=causal_note,
        has_pending_evidence=has_pending,
        has_unavailable_evidence=has_unavail,
        evidence_refs=tuple(refs),
        reported_on=comparison.reported_on,
    )


def analyze_all_ab_comparisons(
    bundle: CaseEvidenceBundle,
) -> list[AnalyzedComparisonResult]:
    """Analyze every as_of-visible A/B comparison in a CaseEvidenceBundle."""
    return [analyze_ab_comparison(c, bundle) for c in bundle.ab_tests]


def evaluate_proposed_test_feasibility(
    request: MarketingRequest,
    unallocated_budget_usd: Decimal,
    active_limits: tuple[AdLimit, ...] = (),
    default_review_window_days: int | None = None,
) -> ProposedTestFeasibility:
    """Compute two-arm test cost, budget fit, capacity check, and deadline feasibility."""
    texts = [request.question] + [lim.reason for lim in active_limits]
    combined = "\n".join(texts)
    source_ids = [request.case_id] + [lim.limit_id for lim in active_limits]

    per_arm: Decimal | None = None
    for t in texts:
        m = _PER_ARM_RE.search(t)
        if m:
            raw = next(g for g in m.groups() if g is not None)
            per_arm = Decimal(raw)
            break

    setup_fee = Decimal("0")
    for t in texts:
        m = _SETUP_FEE_RE.search(t)
        if m:
            raw = next(g for g in m.groups() if g is not None)
            setup_fee = Decimal(raw)
            break

    est_cost = (Decimal("2") * per_arm + setup_fee) if per_arm is not None else None
    fits_budget = (unallocated_budget_usd >= est_cost) if est_cost is not None else None
    shortfall = (
        max(Decimal("0"), est_cost - unallocated_budget_usd) if est_cost is not None else None
    )

    req_rec: int | None = None
    avail_rec: int | None = None
    daily_rec: int | None = None
    cap_ok: bool | None = None
    delivery_days: int | None = None

    m_rec = _RECIPIENTS_RE.search(combined)
    if m_rec:
        nums = [g for g in m_rec.groups() if g is not None]
        req_rec = int(nums[0])
        avail_rec = int(nums[1])
        daily_rec = int(nums[2])
        cap_ok = req_rec <= avail_rec
        delivery_days = math.ceil(req_rec / daily_rec) if daily_rec > 0 else None

    review_days = default_review_window_days
    m_rev = _REVIEW_DAYS_RE.search(combined)
    if m_rev:
        raw_d = m_rev.group(1).lower()
        review_days = _WORDS[raw_d] if raw_d in _WORDS else int(raw_d)

    start_date: date | None = None
    m_iso = _BEGINS_ISO_RE.search(combined)
    if m_iso:
        start_date = date.fromisoformat(m_iso.group(1))
    else:
        m_slot = _SLOT_DATE_RE.search(combined)
        if m_slot:
            start_date = _parse_month_day(m_slot.group(1), m_slot.group(2), request.as_of)

    target_dl: date | None = None
    m_dl = _DEADLINE_DATE_RE.search(combined)
    if m_dl:
        dl_parts = [g for g in m_dl.groups() if g is not None]
        target_dl = _parse_month_day(dl_parts[0], dl_parts[1], request.as_of)

    proj_result: date | None = None
    fits_dl: bool | None = None
    if start_date is not None and delivery_days is not None and review_days is not None:
        proj_result = start_date + timedelta(days=delivery_days + review_days)
        if target_dl is not None:
            fits_dl = proj_result <= target_dl

    return ProposedTestFeasibility(
        per_arm_media_usd=per_arm,
        setup_fee_usd=setup_fee,
        estimated_cost_usd=est_cost,
        available_for_test_usd=unallocated_budget_usd,
        fits_budget=fits_budget,
        shortfall_usd=shortfall,
        required_recipients_per_arm=req_rec,
        available_recipients_per_arm=avail_rec,
        daily_assignments_per_arm=daily_rec,
        capacity_sufficient=cap_ok,
        delivery_days=delivery_days,
        review_window_days=review_days,
        test_start_date=start_date,
        projected_result_date=proj_result,
        target_result_deadline=target_dl,
        fits_deadline=fits_dl,
        source_ids=tuple(source_ids),
    )
