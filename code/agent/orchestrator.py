"""End-to-end campaign decision orchestrator preserving deterministic optimizer authority."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from code.ai.interfaces import LLMReasoningProvider, VLMInspectionProvider
from code.ai.models import ExecutionStatus
from code.config import Settings
from code.creative import (
    CreativeInspectionCache,
    CreativeInspectionPipeline,
    InspectionStatus,
    VisualInspectionRecord,
    build_creative_manifest,
)
from code.creative.models import CreativeManifest
from code.engine import (
    analyze_all_ab_comparisons,
    evaluate_case_candidates,
    evaluate_proposed_test_feasibility,
    optimize_allocations,
)
from code.retrieval import EvidenceRetriever
from code.schemas import CasePlan, EvidenceRef, MarketingRequest

from .prompts import build_structured_evidence_packet
from .reasoning import EvidenceGroundedReasoner
from .trace_logger import AgentTraceRecord, TraceLogger

AGENT_VERSION = "milestone3-v1"


@dataclass(frozen=True)
class AgentDecisionResult:
    plan: CasePlan
    trace: AgentTraceRecord
    execution_mode: str
    validation_passed: bool
    validation_errors: tuple[str, ...]
    is_mock: bool
    error_message: str | None = None

    def to_csv_row(self) -> dict[str, str]:
        """Format the plan into the exact 8-column output.csv contract."""
        unalloc = (
            str(int(self.plan.unallocated_budget_usd))
            if self.plan.unallocated_budget_usd % 1 == 0
            else str(self.plan.unallocated_budget_usd)
        )
        return {
            "case_id": self.plan.case_id,
            "allocations_json": json.dumps(
                [a.to_output_dict() for a in self.plan.allocations], separators=(",", ":")
            ),
            "unallocated_budget_usd": unalloc,
            "decision_metrics_json": json.dumps(
                [c.to_decision_metric_dict() for c in self.plan.decision_metrics],
                separators=(",", ":"),
            ),
            "creative_recommendations_json": json.dumps(
                list(self.plan.creative_recommendations), separators=(",", ":")
            ),
            "comparisons_json": json.dumps(
                list(self.plan.comparisons), separators=(",", ":")
            ),
            "evidence_refs_json": json.dumps(
                [r.to_output_dict() for r in self.plan.evidence_refs], separators=(",", ":")
            ),
            "rationale": self.plan.rationale,
        }


class CampaignOrchestrator:
    """Coordinates retrieval, deterministic optimization, creative VLM, LLM synthesis, and tracing."""

    def __init__(
        self,
        *,
        settings: Settings,
        llm_provider: LLMReasoningProvider,
        vlm_provider: VLMInspectionProvider,
        retriever: EvidenceRetriever | None = None,
        manifest: CreativeManifest | None = None,
        creative_cache: CreativeInspectionCache | None = None,
        trace_logger: TraceLogger | None = None,
        prompt_version: str = "v1",
        auto_inspect_media: bool = False,
    ) -> None:
        self.settings = settings
        self.llm_provider = llm_provider
        self.vlm_provider = vlm_provider
        self.retriever = retriever or EvidenceRetriever(settings.paths)
        self.manifest = manifest or build_creative_manifest(settings.paths)
        self.creative_cache = creative_cache or CreativeInspectionCache()
        self.trace_logger = trace_logger
        self.prompt_version = prompt_version
        self.auto_inspect_media = auto_inspect_media

        self.creative_pipeline = CreativeInspectionPipeline(
            dataset_dir=settings.paths.dataset_dir,
            manifest=self.manifest,
            cache=self.creative_cache,
            vlm_provider=vlm_provider,
        )
        self.reasoner = EvidenceGroundedReasoner(llm_provider, prompt_version=prompt_version)

    def run_case(self, request: MarketingRequest) -> AgentDecisionResult:
        """Execute full 15-step workflow for one MarketingRequest."""
        t0 = time.monotonic()
        req_ts = datetime.now(timezone.utc).isoformat()

        # Steps 1-7: Retrieval + Deterministic Metrics + Constraints + Optimizer
        bundle = self.retriever.build_case_bundle(request)
        candidates = evaluate_case_candidates(bundle)
        allocations, unallocated = optimize_allocations(request, candidates)

        # Steps 8-9: A/B Comparison Analysis + Proposed Test Feasibility
        ab_analyses = analyze_all_ab_comparisons(bundle)
        active_lims = tuple(bundle.active_ad_limits.values())
        feasibility = evaluate_proposed_test_feasibility(
            request, unallocated, active_limits=active_lims
        )

        # Steps 10-11: Creative Cache Lookup & Optional VLM Inspection
        visual_records: dict[str, VisualInspectionRecord] = {}
        cache_hits = 0
        cache_misses = 0
        frame_ts_map: dict[str, list[dict[str, Any]]] = {}
        vlm_statuses: dict[str, str] = {}
        vlm_cost = Decimal("0")
        vlm_cost_known = False

        # Collect media paths linked to this case's ads
        media_to_segs: dict[str, list] = {}
        for d in bundle.all_deliveries_by_id.values():
            ad = bundle.ads.get(d.ad_id)
            if ad is None:
                continue
            segs = list(bundle.video_segments_by_delivery.get(d.delivery_id, ()))
            for mp in ad.media_paths:
                media_to_segs.setdefault(mp, []).extend(segs)
        for ad in bundle.ads.values():
            for mp in ad.media_paths:
                media_to_segs.setdefault(mp, [])

        for mp, segs in sorted(media_to_segs.items()):
            asset = self.manifest.assets.get(mp)
            if asset is None:
                continue
            if self.auto_inspect_media:
                rec, hit, v_usage = self.creative_pipeline.inspect_asset(
                    mp, video_segments=segs, prompt_version=self.prompt_version
                )
                if hit:
                    cache_hits += 1
                else:
                    cache_misses += 1
                if v_usage is not None and v_usage.estimated_cost_usd is not None:
                    vlm_cost += v_usage.estimated_cost_usd
                    vlm_cost_known = True
            else:
                cached = self.creative_cache.get(asset)
                if cached is not None:
                    rec = cached
                    cache_hits += 1
                else:
                    cache_misses += 1
                    rec = VisualInspectionRecord(
                        relative_path=mp,
                        asset_sha256=asset.sha256 or "",
                        media_type=asset.media_type,
                        status=InspectionStatus.UNINSPECTED,
                        uncertainty_notes="Asset not yet inspected in cache.",
                    )
            visual_records[mp] = rec
            vlm_statuses[mp] = rec.status.value
            if rec.supporting_timestamps:
                frame_ts_map[mp] = [t.to_dict() for t in rec.supporting_timestamps]

        # Step 12-13: Grounded LLM Reasoning + Post-Validation
        packet, valid_ids = build_structured_evidence_packet(
            bundle=bundle,
            candidates=candidates,
            allocations=allocations,
            unallocated_budget_usd=unallocated,
            ab_analyses=ab_analyses,
            feasibility=feasibility,
            visual_records=visual_records,
        )
        reasoning = self.reasoner.synthesize(
            packet, valid_source_ids=valid_ids, ab_analyses=ab_analyses
        )

        # Step 14-15: Preserve Deterministic Optimizer Authority & Assemble CasePlan
        if reasoning.payload is not None:
            creative_recs = tuple(reasoning.payload.get("creative_recommendations", ()))
            comparisons = tuple(reasoning.payload.get("comparisons", ()))
            ev_refs = tuple(
                EvidenceRef(source_id=r["source_id"], detail=r["detail"])
                for r in reasoning.payload.get("evidence_refs", ())
            )
            rationale = str(reasoning.payload.get("rationale", ""))
        else:
            creative_recs = ()
            comparisons = ()
            ev_refs = ()
            rationale = f"LLM reasoning unavailable/failed: {reasoning.error_message}"

        plan = CasePlan(
            case_id=request.case_id,
            allocations=allocations,
            unallocated_budget_usd=unallocated,
            decision_metrics=tuple(candidates),
            creative_recommendations=creative_recs,
            comparisons=comparisons,
            evidence_refs=ev_refs,
            rationale=rationale,
        )

        if (
            self.llm_provider.provider_name == "deterministic_offline"
            and reasoning.status == ExecutionStatus.SUCCESS
        ):
            exec_mode = "deterministic_offline"
        elif reasoning.status == ExecutionStatus.MOCK_RESULT:
            exec_mode = "mock_test"
        elif reasoning.status == ExecutionStatus.SUCCESS:
            exec_mode = "real_ai"
        elif reasoning.status == ExecutionStatus.UNAVAILABLE:
            exec_mode = "unavailable"
        else:
            exec_mode = "failed"

        total_cost: str | None = None
        if reasoning.usage.estimated_cost_usd is not None or vlm_cost_known:
            combined_cost = (reasoning.usage.estimated_cost_usd or Decimal("0")) + vlm_cost
            total_cost = str(combined_cost)

        latency_ms = int((time.monotonic() - t0) * 1000)
        errors = (reasoning.error_message,) if reasoning.error_message else ()

        trace = AgentTraceRecord(
            case_id=request.case_id,
            request_timestamp=req_ts,
            as_of=request.as_of.isoformat(),
            agent_version=AGENT_VERSION,
            execution_mode=exec_mode,
            llm_provider=self.llm_provider.provider_name,
            llm_model=self.llm_provider.model_name,
            vlm_provider=self.vlm_provider.provider_name,
            vlm_model=self.vlm_provider.model_name,
            prompt_version=self.prompt_version,
            retrieved_source_ids=tuple(sorted(valid_ids)),
            optimizer_summary={
                "allocations": [a.to_output_dict() for a in allocations],
                "unallocated_budget_usd": float(unallocated),
                "reconciled": (
                    sum((a.allocation_usd for a in allocations), Decimal("0")) + unallocated
                    == request.budget_usd
                ),
            },
            creative_cache_hits=cache_hits,
            creative_cache_misses=cache_misses,
            inspected_media=tuple(sorted(visual_records.keys())),
            inspected_frame_timestamps=frame_ts_map,
            llm_status=reasoning.status.value,
            vlm_statuses=vlm_statuses,
            token_usage=reasoning.usage.to_dict(),
            estimated_cost_usd=total_cost,
            latency_ms=latency_ms,
            validation_passed=reasoning.validation_passed,
            validation_errors=reasoning.validation_errors,
            retries=reasoning.retries,
            errors=errors,
            decision_summary={
                "allocation_count": len(allocations),
                "creative_recommendation_count": len(creative_recs),
                "comparison_count": len(comparisons),
                "evidence_ref_count": len(ev_refs),
            },
        )
        if self.trace_logger is not None:
            self.trace_logger.log(trace)

        return AgentDecisionResult(
            plan=plan,
            trace=trace,
            execution_mode=exec_mode,
            validation_passed=reasoning.validation_passed,
            validation_errors=reasoning.validation_errors,
            is_mock=reasoning.is_mock,
            error_message=reasoning.error_message,
        )
