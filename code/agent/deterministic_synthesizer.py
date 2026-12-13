"""Deterministic, evidence-grounded offline synthesizer with zero AI fabrication."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from code.ai.models import (
    ExecutionStatus,
    TextReasoningRequest,
    TextReasoningResponse,
    UsageMetadata,
    validate_structured_payload,
)

_EVIDENCE_HEADER = "Analyze the structured campaign evidence below and produce the grounded JSON response.\n\n"


def _fmt_num(value: Any) -> str:
    if value is None:
        return "null"
    try:
        d = Decimal(str(value))
        if d % 1 == 0:
            return str(int(d))
        return f"{d:.2f}".rstrip("0").rstrip(".")
    except Exception:
        return str(value)


def _extract_packet_from_prompt(user_prompt: str) -> dict[str, Any] | None:
    if _EVIDENCE_HEADER in user_prompt:
        raw = user_prompt.split(_EVIDENCE_HEADER, 1)[1].strip()
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
    return None


def _build_comparisons(
    ab_comparisons: list[dict[str, Any]],
    feas: dict[str, Any] | None,
    req: dict[str, Any],
) -> list[dict[str, Any]]:
    comparisons: list[dict[str, Any]] = []
    for ab in ab_comparisons:
        arm_parts: list[str] = []
        has_unavail = False
        for arm in ab.get("arms", []):
            p = arm.get("primary", {})
            s = arm.get("secondary", {})
            p_val = _fmt_num(p.get("value"))
            s_val = _fmt_num(s.get("value"))
            p_status = p.get("status", "unavailable")
            s_status = s.get("status", "unavailable")
            if p_status == "unavailable" or s_status == "unavailable":
                has_unavail = True
            dids = ", ".join(arm.get("delivery_ids", []))
            pool_txt = "" if arm.get("pooling_valid", True) else f" [{arm.get('pooling_note', 'unpooled')}]"
            arm_parts.append(
                f"{arm['arm_id']} (deliveries: {dids}; spend ${_fmt_num(arm.get('spend_usd'))}; "
                f"outcomes={arm.get('qualifying_outcomes')}; {p.get('name')}={p_val} [{p_status}]; "
                f"{s.get('name')}={s_val}% [{s_status}], meets_limit={s.get('meets_limit')}){pool_txt}"
            )

        finding = "; ".join(arm_parts) if arm_parts else "No valid arm delivery records."
        if ab.get("has_pending_evidence"):
            finding += " Note: one or more arm metrics remain pending at cutoff."
        if has_unavail:
            finding += " Note: unavailable delivery or outcome metric prevents full evaluation."

        confounding_warning: str | None = None
        if ab.get("is_confounded"):
            reasons = "; ".join(ab.get("confounding_reasons", []))
            note = ab.get("causal_scope_note") or (
                "Confounded comparison: attribute observed difference only to the combined variant; cannot isolate single element."
            )
            confounding_warning = f"{note} ({reasons})" if reasons else note
            finding += f" Confounded: {confounding_warning}"

        entry: dict[str, Any] = {
            "status": "analyzed",
            "comparison_id": ab["comparison_id"],
            "arms": [a["arm_id"] for a in ab.get("arms", [])],
            "varied": list(ab.get("varied", [])),
            "held_fixed": list(ab.get("held_fixed", [])),
            "finding": finding,
        }
        if confounding_warning is not None:
            entry["confounding_warning"] = confounding_warning
        comparisons.append(entry)

    if feas is not None:
        rule = (
            f"Switch only if follow-up test improves {req['objective']} while keeping "
            f"{req['secondary_metric']} {req['secondary_operator']} {_fmt_num(req['secondary_limit_pct'])}% after both arms settle."
        )
        prop_entry: dict[str, Any] = {
            "status": "proposed",
            "comparison_id": None,
            "arms": ["control", "proposed_variant"],
            "varied": ["candidate creative or delivery change isolated in next test"],
            "held_fixed": ["audience", "placement", "channel", "offer"],
            "available_for_test_usd": feas.get("available_for_test_usd"),
            "decision_rule": rule,
        }
        if feas.get("estimated_cost_usd") is not None:
            prop_entry["estimated_cost_usd"] = feas["estimated_cost_usd"]
            prop_entry["fits_budget"] = feas.get("fits_budget")
        if feas.get("fits_deadline") is not None:
            prop_entry["fits_deadline"] = feas["fits_deadline"]
        comparisons.append(prop_entry)

    return comparisons


def _build_evidence_refs(packet: dict[str, Any], max_refs: int = 24) -> list[dict[str, str]]:
    req = packet["request"]
    valid_ids = set(packet.get("valid_source_ids", []))
    scope_by_id = {s["scope_id"]: s for s in packet.get("scopes", [])}
    refs: list[dict[str, str]] = []
    seen_ids: set[str] = set()

    def _add(source_id: str | None, detail: str) -> None:
        if not source_id or source_id not in valid_ids or source_id in seen_ids:
            return
        if len(refs) >= max_refs:
            return
        seen_ids.add(source_id)
        refs.append({"source_id": source_id, "detail": detail})

    _add(
        req["case_id"],
        f"Budget ${_fmt_num(req['budget_usd'])}, objective {req['objective']}, "
        f"{req['secondary_metric']} {req['secondary_operator']} {_fmt_num(req['secondary_limit_pct'])}%, cutoff {req['as_of']}",
    )

    alloc_pairs = {
        (a["ad_variant_id"], a["scope"]["scope_id"])
        for a in packet.get("authoritative_allocations", [])
    }
    cand_map = {
        (c["ad_id"], c["scope_id"]): c
        for c in packet.get("candidate_evaluations", [])
    }

    for alloc in packet.get("authoritative_allocations", []):
        ad_id = alloc["ad_variant_id"]
        sid = alloc["scope"]["scope_id"]
        sc = scope_by_id.get(sid, {})
        _add(
            sid,
            f"Eligible scope ({sc.get('region') or sc.get('country')}, {sc.get('channel')}/{sc.get('platform')}); "
            f"cap ${_fmt_num(sc.get('max_spend_usd'))}; allocated ${_fmt_num(alloc['allocation_usd'])} to {ad_id}",
        )
        c = cand_map.get((ad_id, sid))
        if c:
            if c.get("active_ad_limit"):
                lim = c["active_ad_limit"]
                _add(
                    lim["limit_id"],
                    f"Active ad limit for {ad_id}@{sid}: max ${_fmt_num(lim.get('max_spend_usd'))}, "
                    f"remaining_capacity={lim.get('remaining_capacity')}",
                )
            for oid in c.get("outcome_report_ids", [])[:2]:
                _add(
                    oid,
                    f"Outcome report for {ad_id}@{sid}: {c['qualifying_outcomes']} outcomes, "
                    f"{req['objective']}={_fmt_num(c['primary'].get('value'))}",
                )
            for sec_id in c.get("secondary_report_ids", [])[:2]:
                sec = c["secondary"]
                _add(
                    sec_id,
                    f"Secondary {sec['name']}={_fmt_num(sec.get('value'))}% ({sec['status']}, meets_limit={sec['meets_limit']})",
                )
            for did in c.get("delivery_ids", [])[:2]:
                _add(did, f"Delivery for {ad_id}@{sid}: spend ${_fmt_num(c.get('spend_usd'))}")

    for ab in packet.get("ab_comparisons", []):
        _add(
            ab["comparison_id"],
            f"A/B comparison ({len(ab.get('arms', []))} arms, confounded={ab.get('is_confounded')}, reported {ab.get('reported_on')})",
        )

    for did, segs in sorted(packet.get("video_segments_by_delivery", {}).items()):
        for seg in segs[:2]:
            _add(
                seg["segment_report_id"],
                f"Video segment {seg['start_ms']}-{seg['end_ms']}ms for {did}: cta_clicks={seg.get('cta_clicks')}",
            )

    # Add key excluded/pending eligible-scope evidence to explain remaining unallocated budget
    for c in packet.get("candidate_evaluations", []):
        if (c["ad_id"], c["scope_id"]) in alloc_pairs:
            continue
        if not c.get("scope_eligible"):
            _add(c["scope_id"], f"Ineligible scope excluded for {c['ad_id']}")
            continue
        sc = scope_by_id.get(c["scope_id"], {})
        _add(
            c["scope_id"],
            f"Eligible scope ({sc.get('region') or sc.get('country')}, cap ${_fmt_num(sc.get('max_spend_usd'))})",
        )
        if c.get("active_ad_limit"):
            lim = c["active_ad_limit"]
            _add(lim["limit_id"], f"Ad limit for {c['ad_id']}@{c['scope_id']}: {lim.get('reason')}")
        for sec_id in c.get("secondary_report_ids", [])[:1]:
            sec = c["secondary"]
            _add(
                sec_id,
                f"Candidate {c['ad_id']}@{c['scope_id']} secondary {sec['status']} "
                f"(value={_fmt_num(sec.get('value'))}%, meets_limit={sec['meets_limit']})",
            )
        for oid in c.get("outcome_report_ids", [])[:1]:
            _add(
                oid,
                f"Candidate {c['ad_id']}@{c['scope_id']} outcomes={c['qualifying_outcomes']}",
            )
    return refs


def _build_rationale(packet: dict[str, Any]) -> str:
    req = packet["request"]
    allocs = packet.get("authoritative_allocations", [])
    unalloc = _fmt_num(packet.get("authoritative_unallocated_budget_usd"))
    budget = _fmt_num(req.get("budget_usd"))
    cands = packet.get("candidate_evaluations", [])
    abs_list = packet.get("ab_comparisons", [])
    feas = packet.get("proposed_test_feasibility")
    creatives = packet.get("creatives", [])

    if allocs:
        alloc_desc = "; ".join(
            f"{a['ad_variant_id']} in {a['scope']['scope_id']} (${_fmt_num(a['allocation_usd'])})"
            for a in allocs
        )
        s1 = (
            f"Fund {alloc_desc} to optimize {req['objective']} within {req['secondary_metric']} "
            f"{req['secondary_operator']} {_fmt_num(req['secondary_limit_pct'])}% as of {req['as_of']} "
            f"(${unalloc} unallocated of ${budget})."
        )
    else:
        s1 = (
            f"Fund $0 and leave ${unalloc} of ${budget} unallocated as of {req['as_of']}: "
            f"no eligible campaign ads met confirmed {req['secondary_metric']} "
            f"{req['secondary_operator']} {_fmt_num(req['secondary_limit_pct'])}% and capacity rules for {req['objective']}."
        )

    notes: list[str] = []
    pending_count = sum(
        1 for c in cands if c.get("secondary", {}).get("status") == "pending" and c.get("scope_eligible")
    )
    if pending_count:
        notes.append(f"{pending_count} eligible candidate(s) have pending secondary reports held as unresolved")
    if abs_list:
        conf_count = sum(1 for a in abs_list if a.get("is_confounded"))
        if conf_count:
            notes.append(f"{len(abs_list)} A/B comparison(s) analyzed ({conf_count} confounded without isolated element attribution)")
        else:
            notes.append(f"{len(abs_list)} controlled A/B comparison(s) analyzed")
    if feas is not None:
        if feas.get("estimated_cost_usd") is not None:
            notes.append(
                f"proposed follow-up test cost ${_fmt_num(feas['estimated_cost_usd'])} "
                f"(fits_budget={feas.get('fits_budget')}, available ${_fmt_num(feas.get('available_for_test_usd'))})"
            )
    has_uninspected = any(
        insp.get("status") in ("uninspected", "failed")
        for cr in creatives
        for insp in cr.get("visual_inspections", [])
    )
    if has_uninspected:
        notes.append("creative visual assets remain UNINSPECTED offline")

    return s1 + (" " + "; ".join(notes).capitalize() + "." if notes else "")


def synthesize_deterministic_decision(packet: dict[str, Any]) -> dict[str, Any]:
    """Produce schema-valid, strictly evidence-grounded fields without AI fabrication."""
    return {
        "creative_recommendations": [],
        "comparisons": _build_comparisons(
            packet.get("ab_comparisons", []),
            packet.get("proposed_test_feasibility"),
            packet["request"],
        ),
        "evidence_refs": _build_evidence_refs(packet),
        "rationale": _build_rationale(packet),
    }


class DeterministicOfflineProvider:
    """Offline rule-based grounded synthesizer preserving UNINSPECTED visuals and optimizer authority."""

    provider_name = "deterministic_offline"
    model_name = "rule-engine-v1"
    is_mock = False

    def reason(self, request: TextReasoningRequest) -> TextReasoningResponse:
        packet = _extract_packet_from_prompt(request.user_prompt)
        if packet is None:
            payload = {
                "creative_recommendations": [],
                "comparisons": [],
                "evidence_refs": [],
                "rationale": "Deterministic offline synthesis unavailable without structured evidence packet.",
            }
        else:
            payload = synthesize_deterministic_decision(packet)

        ok, errs = validate_structured_payload(payload, request.json_schema)
        if not ok:
            return TextReasoningResponse(
                status=ExecutionStatus.ERROR,
                raw_text=json.dumps(payload, sort_keys=True),
                structured_json=None,
                usage=UsageMetadata(
                    provider=self.provider_name,
                    model=self.model_name,
                    execution_status=ExecutionStatus.ERROR,
                    is_mock=False,
                    input_tokens=0,
                    output_tokens=0,
                    total_tokens=0,
                    estimated_cost_usd=Decimal("0.000000"),
                    latency_ms=0,
                ),
                is_mock=False,
                error_message="Deterministic synthesis validation failed: " + "; ".join(errs),
            )

        return TextReasoningResponse(
            status=ExecutionStatus.SUCCESS,
            raw_text=json.dumps(payload, sort_keys=True),
            structured_json=payload,
            usage=UsageMetadata(
                provider=self.provider_name,
                model=self.model_name,
                execution_status=ExecutionStatus.SUCCESS,
                is_mock=False,
                input_tokens=0,
                output_tokens=0,
                total_tokens=0,
                estimated_cost_usd=Decimal("0.000000"),
                latency_ms=0,
            ),
            is_mock=False,
        )
