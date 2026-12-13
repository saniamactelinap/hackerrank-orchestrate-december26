"""Constraint validation and candidate evaluation for campaign placements."""

from __future__ import annotations

import collections
import re
from decimal import Decimal

from code.schemas import (
    AdLimit,
    CandidateEvaluation,
    CaseEvidenceBundle,
    DeliveryRecord,
    MetricStatus,
    ObjectiveType,
    ReservationQuote,
)

from .metrics import (
    compute_primary_metric,
    compute_secondary_metric,
    parse_question_unit_contributions,
    parse_worst_case_audit,
)

_INDIVISIBLE_RE = re.compile(
    r"Signed\s+indivisible\s+booking.*?:\s*\$([0-9]+(?:\.[0-9]+)?)\s+total",
    re.IGNORECASE,
)
_FINANCE_RES_RE = re.compile(
    r"Signed\s+account\s+finance\s+terms\s+for\s+this\s+full\s+\$([0-9]+(?:\.[0-9]+)?)\s+booking\.\s*"
    r"Contribution\s+is\s+\$([0-9]+(?:\.[0-9]+)?)\s+per\s+qualifying\s+order",
    re.IGNORECASE,
)


def parse_reservation_quote(limit: AdLimit | None) -> ReservationQuote | None:
    """Parse indivisible block price or signed finance contribution quote from an active AdLimit."""
    if limit is None:
        return None
    reason = limit.reason or ""
    if "not approved for the current booking" in reason.lower():
        return None

    m_ind = _INDIVISIBLE_RE.search(reason)
    if m_ind:
        return ReservationQuote(
            ad_id=limit.ad_id,
            scope_id=limit.scope_id,
            price_usd=Decimal(m_ind.group(1)),
            is_indivisible=True,
            limit_id=limit.limit_id,
        )

    m_fin = _FINANCE_RES_RE.search(reason)
    if m_fin:
        return ReservationQuote(
            ad_id=limit.ad_id,
            scope_id=limit.scope_id,
            price_usd=Decimal(m_fin.group(1)),
            is_indivisible=True,
            unit_contribution_usd=Decimal(m_fin.group(2)),
            contribution_before_incentive="before the per-order incentive" in reason.lower(),
            limit_id=limit.limit_id,
        )
    return None


def _effective_ad_cap(limit: AdLimit | None) -> Decimal | None:
    if limit is None:
        return None
    if limit.remaining_capacity is not None and limit.remaining_capacity <= 0:
        return Decimal("0")
    return limit.max_spend_usd


def evaluate_case_candidates(bundle: CaseEvidenceBundle) -> list[CandidateEvaluation]:
    """Evaluate every (ad_id, scope_id) pair in a case bundle with all constraints."""
    req = bundle.request
    audit_spec = parse_worst_case_audit(req.question)
    unit_contribs = parse_question_unit_contributions(req.question, req.as_of)

    evaluations: list[CandidateEvaluation] = []
    for scope in bundle.scopes:
        deliveries = bundle.deliveries_by_scope.get(scope.scope_id, ())
        by_ad: dict[str, list[DeliveryRecord]] = collections.defaultdict(list)
        for d in deliveries:
            by_ad[d.ad_id].append(d)

        for ad_id, ad_deliveries in sorted(by_ad.items()):
            ad_asset = bundle.ads.get(ad_id)
            is_peer = ad_asset.is_peer if ad_asset is not None else False
            spend = sum((d.spend_usd for d in ad_deliveries), Decimal("0"))

            out_snaps = [
                bundle.latest_outcomes[(d.delivery_id, req.success_event)]
                for d in ad_deliveries
                if (d.delivery_id, req.success_event) in bundle.latest_outcomes
            ]
            sec_snaps = [
                bundle.latest_secondaries[(d.delivery_id, req.secondary_metric)]
                for d in ad_deliveries
                if (d.delivery_id, req.secondary_metric) in bundle.latest_secondaries
            ]

            active_lim = bundle.active_ad_limits.get((scope.scope_id, ad_id))
            res_quote = parse_reservation_quote(active_lim)
            eff_ad_cap = _effective_ad_cap(active_lim)

            primary, outcomes = compute_primary_metric(
                request=req,
                spend_usd=spend,
                outcome_snapshots=out_snaps,
                unit_contribution_override=unit_contribs.get(ad_id),
                reservation_quote=res_quote,
            )
            secondary = compute_secondary_metric(
                snapshots=sec_snaps,
                metric_name=req.secondary_metric,
                operator=req.secondary_operator,
                limit_pct=req.secondary_limit_pct,
                audit_spec=audit_spec,
            )

            reasons: list[str] = []
            scope_elig = bool(scope.eligible)
            if not scope_elig:
                reasons.append("ineligible_scope")
            if scope.max_spend_usd is None or scope.max_spend_usd <= 0:
                reasons.append("zero_or_missing_scope_cap")
            if is_peer:
                reasons.append("peer_ad_excluded")
            if eff_ad_cap is not None and eff_ad_cap <= 0:
                reasons.append("ad_limit_zero_or_exhausted")
            if secondary.meets_limit is not True:
                if secondary.status == MetricStatus.PENDING:
                    reasons.append("secondary_pending")
                elif secondary.status == MetricStatus.UNAVAILABLE:
                    reasons.append("secondary_unavailable")
                else:
                    reasons.append("secondary_limit_failed")
            if primary.value is None:
                reasons.append("primary_unavailable_or_pending")
            if (
                req.objective == ObjectiveType.NET_VALUE
                and res_quote is not None
                and primary.value is not None
                and Decimal(str(primary.value)) <= 0
            ):
                reasons.append("non_positive_projected_net_value")

            evaluations.append(
                CandidateEvaluation(
                    ad_id=ad_id,
                    scope_id=scope.scope_id,
                    scope_eligible=scope_elig,
                    is_peer=is_peer,
                    delivery_ids=tuple(d.delivery_id for d in ad_deliveries),
                    spend_usd=spend,
                    qualifying_outcomes=outcomes,
                    primary=primary,
                    secondary=secondary,
                    active_ad_limit=active_lim,
                    effective_ad_cap_usd=eff_ad_cap,
                    scope_cap_usd=scope.max_spend_usd,
                    reservation_quote=res_quote,
                    can_fund=(len(reasons) == 0),
                    exclusion_reasons=tuple(reasons),
                    outcome_report_ids=tuple(s.report_id for s in out_snaps),
                    secondary_report_ids=tuple(s.report_id for s in sec_snaps),
                )
            )
    return evaluations
