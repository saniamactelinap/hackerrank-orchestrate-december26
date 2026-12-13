"""Deterministic Decimal-precision primary, secondary, and audit metric calculations."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, ROUND_FLOOR, ROUND_HALF_UP

from code.schemas import (
    MarketingRequest,
    MetricStatus,
    ObjectiveType,
    OutcomeSnapshot,
    PrimaryMetricResult,
    ReservationQuote,
    SecondaryMetricResult,
    SecondaryOperator,
    SecondarySnapshot,
    WorstCaseAuditSpec,
)

_TWO_PLACES = Decimal("0.01")
_HUNDRED = Decimal("100")

_AUDIT_COHORT_RE = re.compile(
    r"fixed\s+(\d+)[-\s]\w+\s+cohort:\s*(\d+)\s+have\s+been\s+adjudicated\s+and\s+(\w+|\d+)\s+are\s+unresolved",
    re.IGNORECASE,
)
_AUDIT_HITS_RE = re.compile(
    r"records\s+(\d+)\s+\w+\s+among\s+the\s+(\d+)\s+adjudicated", re.IGNORECASE
)
_WORD_NUMS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5}

_CONTRIB_DATE_RE = re.compile(
    r"effective\s+on\s+(\d{4}-\d{2}-\d{2})\s+are\s+([^\.]+)\.", re.IGNORECASE
)
_CONTRIB_PAIR_RE = re.compile(
    r"\$([0-9]+(?:\.[0-9]+)?)(?:\s+per\s+qualifying\s+\w+)?\s+for\s+(ad_\d+)", re.IGNORECASE
)


def _q2(val: Decimal) -> Decimal:
    return val.quantize(_TWO_PLACES, rounding=ROUND_HALF_UP)


def parse_worst_case_audit(question: str) -> WorstCaseAuditSpec | None:
    """Parse explicit fixed-cohort unresolved audit parameters from question text."""
    m_cohort = _AUDIT_COHORT_RE.search(question)
    m_hits = _AUDIT_HITS_RE.search(question)
    if not m_cohort or not m_hits:
        return None
    cohort_size = int(m_cohort.group(1))
    adj_count = int(m_cohort.group(2))
    unres_raw = m_cohort.group(3).lower()
    unresolved = _WORD_NUMS[unres_raw] if unres_raw in _WORD_NUMS else int(unres_raw)
    adj_hits = int(m_hits.group(1))
    require_wc = "worst-case" in question.lower() or "worst case" in question.lower()
    return WorstCaseAuditSpec(
        ad_id=None,
        cohort_size=cohort_size,
        adjudicated_count=adj_count,
        unresolved_count=unresolved,
        adjudicated_hits=adj_hits,
        require_worst_case=require_wc,
    )


def parse_question_unit_contributions(question: str, as_of: date) -> dict[str, Decimal]:
    """Parse effective-dated per-ad contribution amounts from request text."""
    out: dict[str, Decimal] = {}
    for m in _CONTRIB_DATE_RE.finditer(question):
        eff_date = date.fromisoformat(m.group(1))
        if eff_date <= as_of:
            clause = m.group(2)
            for pm in _CONTRIB_PAIR_RE.finditer(clause):
                out[pm.group(2)] = Decimal(pm.group(1))
    return out


def _passes_operator(val: Decimal, op: SecondaryOperator, limit: Decimal) -> bool:
    if op == SecondaryOperator.LTE:
        return val <= limit
    return val >= limit


def compute_secondary_metric(
    snapshots: list[SecondarySnapshot],
    metric_name: str,
    operator: SecondaryOperator,
    limit_pct: Decimal,
    audit_spec: WorstCaseAuditSpec | None = None,
) -> SecondaryMetricResult:
    """Compute secondary metric status, percentage, and limit compliance."""
    if not snapshots:
        return SecondaryMetricResult(
            name=metric_name,
            value=None,
            unit="percent",
            status=MetricStatus.UNAVAILABLE,
            operator=operator,
            limit=limit_pct,
            meets_limit=None,
        )

    # Check if any snapshot is pending
    if any(s.is_pending or s.numerator is None or s.denominator is None for s in snapshots):
        # Support explicit worst-case cohort audit when numerator is pending and denominator matches cohort
        if (
            audit_spec is not None
            and len(snapshots) == 1
            and snapshots[0].denominator == audit_spec.cohort_size
            and operator == SecondaryOperator.LTE
        ):
            n = Decimal(audit_spec.cohort_size)
            best_pct = _q2(_HUNDRED * Decimal(audit_spec.adjudicated_hits) / n)
            worst_exact = _HUNDRED * Decimal(audit_spec.adjudicated_hits + audit_spec.unresolved_count) / n
            worst_pct = _q2(worst_exact)
            max_allowed_hits = int(
                (limit_pct * n / _HUNDRED).to_integral_value(rounding=ROUND_FLOOR)
            )
            tolerable = max_allowed_hits - audit_spec.adjudicated_hits
            meets = worst_exact <= limit_pct if audit_spec.require_worst_case else None
            return SecondaryMetricResult(
                name=metric_name,
                value=None,
                unit="percent",
                status=MetricStatus.PENDING,
                operator=operator,
                limit=limit_pct,
                meets_limit=meets,
                denominator=audit_spec.cohort_size,
                best_case_pct=best_pct,
                worst_case_pct=worst_pct,
                tolerable_additional_hits=tolerable,
            )

        denom = sum(s.denominator for s in snapshots if s.denominator is not None)
        return SecondaryMetricResult(
            name=metric_name,
            value=None,
            unit="percent",
            status=MetricStatus.PENDING,
            operator=operator,
            limit=limit_pct,
            meets_limit=None,
            denominator=denom if denom > 0 else None,
        )

    tot_num = sum(s.numerator for s in snapshots if s.numerator is not None)
    tot_den = sum(s.denominator for s in snapshots if s.denominator is not None)
    if tot_den <= 0:
        return SecondaryMetricResult(
            name=metric_name,
            value=None,
            unit="percent",
            status=MetricStatus.UNAVAILABLE,
            operator=operator,
            limit=limit_pct,
            meets_limit=None,
            numerator=tot_num,
            denominator=tot_den,
        )

    exact_pct = _HUNDRED * Decimal(tot_num) / Decimal(tot_den)
    rounded_pct = _q2(exact_pct)
    meets = _passes_operator(exact_pct, operator, limit_pct)
    return SecondaryMetricResult(
        name=metric_name,
        value=rounded_pct,
        unit="percent",
        status=MetricStatus.CONFIRMED,
        operator=operator,
        limit=limit_pct,
        meets_limit=meets,
        numerator=tot_num,
        denominator=tot_den,
    )


def compute_primary_metric(
    request: MarketingRequest,
    spend_usd: Decimal,
    outcome_snapshots: list[OutcomeSnapshot],
    unit_contribution_override: Decimal | None = None,
    reservation_quote: ReservationQuote | None = None,
) -> tuple[PrimaryMetricResult, int | None]:
    """Compute primary metric result and total confirmed qualifying outcomes."""
    obj = request.objective
    if not outcome_snapshots:
        unit = "count" if obj == ObjectiveType.MAX_CONFIRMED_OUTCOMES else "USD"
        return (
            PrimaryMetricResult(
                name=obj.value, value=None, unit=unit, status=MetricStatus.UNAVAILABLE
            ),
            None,
        )

    if any(s.is_pending or s.count is None for s in outcome_snapshots):
        unit = "count" if obj == ObjectiveType.MAX_CONFIRMED_OUTCOMES else "USD"
        return (
            PrimaryMetricResult(
                name=obj.value, value=None, unit=unit, status=MetricStatus.PENDING
            ),
            None,
        )

    outcomes = sum(s.count for s in outcome_snapshots if s.count is not None)

    if obj == ObjectiveType.COST_PER_OUTCOME:
        if outcomes == 0:
            return (
                PrimaryMetricResult(
                    name=obj.value,
                    value=None,
                    unit="USD",
                    status=MetricStatus.UNAVAILABLE,
                ),
                0,
            )
        exact_cpo = spend_usd / Decimal(outcomes)
        eff = Decimal(outcomes) / spend_usd if spend_usd > 0 else None
        return (
            PrimaryMetricResult(
                name=obj.value,
                value=_q2(exact_cpo),
                unit="USD",
                status=MetricStatus.CONFIRMED,
                efficiency_per_dollar=eff,
            ),
            outcomes,
        )

    if obj == ObjectiveType.MAX_CONFIRMED_OUTCOMES:
        if (
            reservation_quote is not None
            and reservation_quote.is_indivisible
            and spend_usd > 0
        ):
            proj = int(
                (reservation_quote.price_usd * Decimal(outcomes) / spend_usd).to_integral_value(
                    rounding=ROUND_FLOOR
                )
            )
            eff = Decimal(proj) / reservation_quote.price_usd if reservation_quote.price_usd > 0 else None
            return (
                PrimaryMetricResult(
                    name=obj.value,
                    value=proj,
                    unit="count",
                    status=MetricStatus.PROJECTED,
                    efficiency_per_dollar=eff,
                ),
                outcomes,
            )
        eff = Decimal(outcomes) / spend_usd if spend_usd > 0 else None
        return (
            PrimaryMetricResult(
                name=obj.value,
                value=outcomes,
                unit="count",
                status=MetricStatus.CONFIRMED,
                efficiency_per_dollar=eff,
            ),
            outcomes,
        )

    # ObjectiveType.NET_VALUE
    if (
        reservation_quote is not None
        and reservation_quote.is_indivisible
        and reservation_quote.unit_contribution_usd is not None
        and spend_usd > 0
    ):
        proj_outcomes = int(
            (reservation_quote.price_usd * Decimal(outcomes) / spend_usd).to_integral_value(
                rounding=ROUND_FLOOR
            )
        )
        incentive = request.incentive_cost_usd or Decimal("0")
        unit_net = reservation_quote.unit_contribution_usd - incentive
        net_val = _q2(Decimal(proj_outcomes) * unit_net - reservation_quote.price_usd)
        eff = (
            (Decimal(proj_outcomes) * unit_net - reservation_quote.price_usd)
            / reservation_quote.price_usd
            if reservation_quote.price_usd > 0
            else None
        )
        return (
            PrimaryMetricResult(
                name=obj.value,
                value=net_val,
                unit="USD",
                status=MetricStatus.PROJECTED,
                efficiency_per_dollar=eff,
            ),
            outcomes,
        )

    unit_val = unit_contribution_override if unit_contribution_override is not None else request.outcome_value_usd
    if unit_val is None:
        return (
            PrimaryMetricResult(
                name=obj.value, value=None, unit="USD", status=MetricStatus.UNAVAILABLE
            ),
            outcomes,
        )
    net_val_exact = Decimal(outcomes) * unit_val - spend_usd
    eff = net_val_exact / spend_usd if spend_usd > 0 else None
    return (
        PrimaryMetricResult(
            name=obj.value,
            value=_q2(net_val_exact),
            unit="USD",
            status=MetricStatus.CONFIRMED,
            efficiency_per_dollar=eff,
        ),
        outcomes,
    )
