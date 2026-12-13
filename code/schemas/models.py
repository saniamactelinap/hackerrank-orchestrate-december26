"""Typed domain models for campaign evidence, metrics, constraints, and plans."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Any


class ObjectiveType(str, Enum):
    COST_PER_OUTCOME = "cost_per_outcome"
    NET_VALUE = "net_value"
    MAX_CONFIRMED_OUTCOMES = "max_confirmed_outcomes"


class SecondaryOperator(str, Enum):
    LTE = "<="
    GTE = ">="


class MetricStatus(str, Enum):
    CONFIRMED = "confirmed"
    PENDING = "pending"
    UNAVAILABLE = "unavailable"
    PARTIAL_WINDOW = "partial_window"
    PROJECTED = "projected"


@dataclass(frozen=True)
class CampaignBrief:
    campaign_id: str
    title: str
    summary: str
    primary_metric_desc: str
    qualifying_outcome_desc: str
    total_budget_usd: Decimal | None
    testing_allowance_usd: Decimal | None
    decision_deadline_note: str
    file_path: str


@dataclass(frozen=True)
class MarketingRequest:
    case_id: str
    campaign_id: str
    question: str
    as_of: date
    decision_deadline: date
    budget_usd: Decimal
    objective: ObjectiveType
    success_event: str
    outcome_value_usd: Decimal | None
    incentive_cost_usd: Decimal | None
    secondary_metric: str
    secondary_operator: SecondaryOperator
    secondary_limit_pct: Decimal


@dataclass(frozen=True)
class CaseScope:
    scope_id: str
    case_id: str | None
    country: str
    region: str | None
    audience: str
    platform: str
    channel: str
    device: str | None
    os: str | None
    language: str | None
    age_band: str | None
    eligible: bool | None
    max_spend_usd: Decimal | None


@dataclass(frozen=True)
class CreativeAsset:
    ad_id: str
    campaign_id: str
    ad_copy: str | None
    cta: str | None
    media_paths: tuple[str, ...]
    ad_source: str  # 'campaign' or 'peer'
    brand: str

    @property
    def is_peer(self) -> bool:
        return self.ad_source == "peer"

    @property
    def is_carousel(self) -> bool:
        return len(self.media_paths) > 1


@dataclass(frozen=True)
class DeliveryRecord:
    delivery_id: str
    scope_id: str
    delivery_date: date
    impressions: int
    clicks: int
    interactions: int | None
    video_starts: int | None
    spend_usd: Decimal
    ad_id: str


@dataclass(frozen=True)
class OutcomeSnapshot:
    report_id: str
    delivery_id: str
    event: str
    stage: str  # 'funnel' or 'outcome'
    count: int | None
    reported_on: date
    settles_on: date | None
    measurement_definition: str | None

    @property
    def is_confirmed(self) -> bool:
        return self.count is not None and self.settles_on is None

    @property
    def is_pending(self) -> bool:
        return self.count is None and self.settles_on is not None


@dataclass(frozen=True)
class SecondarySnapshot:
    report_id: str
    delivery_id: str
    metric: str
    numerator: int | None
    denominator: int | None
    window_days: int
    reported_on: date
    settles_on: date | None

    @property
    def is_confirmed(self) -> bool:
        return self.numerator is not None and self.denominator is not None and self.settles_on is None

    @property
    def is_pending(self) -> bool:
        return self.numerator is None and self.settles_on is not None


@dataclass(frozen=True)
class AdLimit:
    limit_id: str
    scope_id: str
    ad_id: str
    max_spend_usd: Decimal | None
    remaining_capacity: int | None
    effective_on: date
    reported_on: date
    reason: str


@dataclass(frozen=True)
class ABTestArm:
    comparison_id: str
    arm_id: str
    delivery_ids: tuple[str, ...]
    assignment_method: str
    changed_element: str
    held_fixed: str
    reported_on: date


@dataclass(frozen=True)
class ABTestComparison:
    comparison_id: str
    arms: tuple[ABTestArm, ...]
    reported_on: date


@dataclass(frozen=True)
class VideoSegmentMetric:
    segment_report_id: str
    delivery_id: str
    segment_start_ms: int
    segment_end_ms: int
    playbacks_at_start: int
    playbacks_at_end: int
    cta_clicks: int | None
    reported_on: date


@dataclass(frozen=True)
class WorstCaseAuditSpec:
    """Audit bounds explicitly specified in a request for an unresolved cohort."""

    ad_id: str | None
    cohort_size: int
    adjudicated_count: int
    unresolved_count: int
    adjudicated_hits: int
    require_worst_case: bool = True


@dataclass(frozen=True)
class ReservationQuote:
    """Indivisible full-block or signed contribution booking terms."""

    ad_id: str
    scope_id: str
    price_usd: Decimal
    is_indivisible: bool
    unit_contribution_usd: Decimal | None = None
    contribution_before_incentive: bool = False
    limit_id: str | None = None


@dataclass(frozen=True)
class PrimaryMetricResult:
    name: str
    value: Decimal | int | None
    unit: str
    status: MetricStatus
    efficiency_per_dollar: Decimal | None = None

    def to_output_dict(self) -> dict[str, Any]:
        val: float | int | None
        if self.value is None:
            val = None
        elif isinstance(self.value, int):
            val = self.value
        else:
            val = float(self.value)
        return {
            "name": self.name,
            "value": val,
            "unit": self.unit,
            "status": self.status.value,
        }


@dataclass(frozen=True)
class SecondaryMetricResult:
    name: str
    value: Decimal | None
    unit: str
    status: MetricStatus
    operator: SecondaryOperator
    limit: Decimal
    meets_limit: bool | None
    numerator: int | None = None
    denominator: int | None = None
    best_case_pct: Decimal | None = None
    worst_case_pct: Decimal | None = None
    tolerable_additional_hits: int | None = None

    def to_output_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "value": float(self.value) if self.value is not None else None,
            "unit": self.unit,
            "status": self.status.value,
            "operator": self.operator.value,
            "limit": float(self.limit) if self.limit % 1 else int(self.limit),
            "meets_limit": self.meets_limit,
        }
        if self.numerator is not None:
            out["numerator"] = self.numerator
        if self.denominator is not None:
            out["denominator"] = self.denominator
        return out


@dataclass(frozen=True)
class CandidateEvaluation:
    """Evaluated (ad_id, scope_id) candidate ready for optimization."""

    ad_id: str
    scope_id: str
    scope_eligible: bool
    is_peer: bool
    delivery_ids: tuple[str, ...]
    spend_usd: Decimal
    qualifying_outcomes: int | None
    primary: PrimaryMetricResult
    secondary: SecondaryMetricResult
    active_ad_limit: AdLimit | None
    effective_ad_cap_usd: Decimal | None  # None means no ad-specific cap
    scope_cap_usd: Decimal | None
    reservation_quote: ReservationQuote | None
    can_fund: bool
    exclusion_reasons: tuple[str, ...] = ()
    outcome_report_ids: tuple[str, ...] = ()
    secondary_report_ids: tuple[str, ...] = ()

    def to_decision_metric_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "ad_variant_id": self.ad_id,
            "scope": {"scope_id": self.scope_id},
            "spend_usd": float(self.spend_usd) if self.spend_usd % 1 else int(self.spend_usd),
            "qualifying_outcomes": self.qualifying_outcomes,
            "primary": self.primary.to_output_dict(),
            "secondary": self.secondary.to_output_dict(),
        }
        return d


@dataclass(frozen=True)
class AllocationItem:
    ad_variant_id: str
    scope_id: str
    allocation_usd: Decimal

    def to_output_dict(self) -> dict[str, Any]:
        amt: int | float = int(self.allocation_usd) if self.allocation_usd % 1 == 0 else float(self.allocation_usd)
        return {
            "ad_variant_id": self.ad_variant_id,
            "scope": {"scope_id": self.scope_id},
            "allocation_usd": amt,
        }


@dataclass(frozen=True)
class EvidenceRef:
    source_id: str
    detail: str

    def to_output_dict(self) -> dict[str, str]:
        return {"source_id": self.source_id, "detail": self.detail}


@dataclass(frozen=True)
class CaseEvidenceBundle:
    """Complete as_of-filtered evidence bundle for one MarketingRequest."""

    request: MarketingRequest
    brief: CampaignBrief | None
    scopes: tuple[CaseScope, ...]
    deliveries_by_scope: dict[str, tuple[DeliveryRecord, ...]]
    latest_outcomes: dict[tuple[str, str], OutcomeSnapshot]  # (delivery_id, event) -> latest snapshot <= as_of
    all_funnel_snapshots: dict[str, tuple[OutcomeSnapshot, ...]]  # delivery_id -> funnel snapshots <= as_of
    latest_secondaries: dict[tuple[str, str], SecondarySnapshot]  # (delivery_id, metric) -> latest snapshot <= as_of
    active_ad_limits: dict[tuple[str, str], AdLimit]  # (scope_id, ad_id) -> active limit <= as_of
    ad_limit_history: dict[tuple[str, str], tuple[AdLimit, ...]]
    ads: dict[str, CreativeAsset]
    ab_tests: tuple[ABTestComparison, ...]
    video_segments_by_delivery: dict[str, tuple[VideoSegmentMetric, ...]]
    referenced_peer_deliveries: dict[str, DeliveryRecord]
    campaign_peer_deliveries: tuple[DeliveryRecord, ...]
    all_deliveries_by_id: dict[str, DeliveryRecord] = field(default_factory=dict)
    scopes_by_id: dict[str, CaseScope] = field(default_factory=dict)


@dataclass(frozen=True)
class CasePlan:
    case_id: str
    allocations: tuple[AllocationItem, ...]
    unallocated_budget_usd: Decimal
    decision_metrics: tuple[CandidateEvaluation, ...]
    creative_recommendations: tuple[dict[str, Any], ...] = ()
    comparisons: tuple[dict[str, Any], ...] = ()
    evidence_refs: tuple[EvidenceRef, ...] = ()
    rationale: str = ""
