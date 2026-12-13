"""Markdown report generators for code/evaluation/evaluation.md and usage_report.md."""

from __future__ import annotations

import collections
from decimal import Decimal
from pathlib import Path
from typing import Sequence

from code.agent import AgentTraceRecord
from code.creative import InspectionStatus

from .evaluator import CaseEvaluationResult, EvaluationSummary
from .llm_judge import JudgeEvaluationResult


def render_evaluation_markdown(
    summary: EvaluationSummary,
    *,
    sample_summary: EvaluationSummary | None = None,
) -> str:
    """Render comprehensive evaluation.md documenting formulas, rubric, and per-case verdicts."""
    lines: list[str] = [
        "# Campaign Agent Evaluation Report (`evaluation.md`)",
        "",
        "## 1. Evaluation Architecture",
        "",
        "The evaluator separates **authoritative deterministic verification** from **optional qualitative LLM-as-judge grading**:",
        "",
        "- **Deterministic Validators (`code/evaluation/validators.py`):** Recompute allocations, `as_of` / `effective_on` cutoffs, primary & secondary metrics, shared scope caps, ad limits, A/B confounding restrictions, creative visual provenance honesty, and `source_id` citations directly from SQLite and campaign briefs.",
        "- **Qualitative Judge (`code/evaluation/llm_judge.py`):** Optional structured 1–5 rubric via `LLMReasoningProvider`. Mock judge runs never emit fabricated numeric scores (`explanation_quality = null`).",
        "- **Non-Masking Rule:** Any hard deterministic check failure forces `hard_correctness = 0.0` and `verdict = HARD_FAIL`, regardless of average scores or judge ratings.",
        "",
        "## 2. Metrics, Formulas, and Thresholds",
        "",
        "| Dimension | Formula | Threshold / Rule |",
        "| :--- | :--- | :--- |",
        "| `hard_correctness` | `1.0` if all hard checks pass else `0.0` | Mandatory `1.0` for `PASS` |",
        "| `objective_performance` | `passed(alloc + metric checks) / total(alloc + metric checks)` | Target `1.0` |",
        "| `evidence_grounding` | `passed(evidence checks) / total(evidence checks)` | Target `1.0` |",
        "| `creative_quality` | `passed(creative checks) / total(creative checks)` (when recs present) | Penalizes false visual verification |",
        "| `experiment_quality` | `passed(A/B checks) / total(A/B checks)` (when comparisons present) | Hard-fails unflagged confounding |",
        "| `explanation_quality` | `sum(6 rubric scores 1..5) / 30.0` (real judge only) | `null` in mock/skipped mode |",
        "",
        "### Hard Constraints Checked",
        "- `budget_reconciliation`: `sum(allocation_usd) + unallocated_budget_usd == budget_usd` and `unallocated_budget_usd >= 0`.",
        "- `positive_allocations` & `no_duplicate_allocations`: every allocation `> 0`, unique `(ad_variant_id, scope_id)`.",
        "- `eligible_scopes_only` & `no_peer_ads_funded`: only `case_scopes.eligible == 1` and `ads.ad_source == 'campaign'`.",
        "- `shared_scope_caps_respected` & `ad_limits_respected`: `sum_ad(alloc in scope) <= scope.max_spend_usd` and `alloc <= active_ad_limit.max_spend_usd` (`remaining_capacity != 0`).",
        "- `secondary_constraints_met`: funded candidates require `secondary.meets_limit is True`.",
        "- `temporal_cutoff_respected` & `pending_values_preserved`: no record dated after `as_of`; pending/unavailable never coerced to `0`.",
        "- `optimizer_allocation_parity`, `objective_metric_match`, `metric_values_accurate`: exact parity with `Decimal` engine (`±0.02` rounding tolerance).",
        "- `creative_no_false_visual_verification`: `visual_inspection` claims require `InspectionStatus.INSPECTED` (never `UNINSPECTED`, `UNCERTAIN`, `FAILED`, or mock).",
        "- `ab_confounding_respected` & `ab_feasibility_math_accurate`: confounded tests must qualify causal scope; test cost/deadline math must match.",
        "",
        "## 3. Commands",
        "",
        "```bash",
        "# Evaluate 37 worked sample plans + mock agent in offline mode",
        "py code/evaluation/main.py --sample --provider mock",
        "",
        "# Evaluate a single case",
        "py code/evaluation/main.py --case-id case_01 --sample --provider mock",
        "",
        "# Evaluate all 500 scored requests in mock mode (no output.csv generated)",
        "py code/evaluation/main.py --all --provider mock",
        "```",
        "",
        "## 4. Aggregate Results",
        "",
        f"**Primary Evaluated Run:** `{summary.dataset_label}` (`{summary.total_cases}` cases)",
        f"- **Verdicts:** `PASS`: {summary.pass_count} | `PASS_WITH_WARNINGS`: {summary.warn_count} | `HARD_FAIL`: {summary.hard_fail_count}",
        f"- **Execution Modes:** `{summary.execution_modes}`",
        f"- **Avg `objective_performance`:** `{summary.avg_objective_performance}`",
        f"- **Avg `evidence_grounding`:** `{summary.avg_evidence_grounding}`",
        f"- **Avg `creative_quality`:** `{summary.avg_creative_quality}`",
        f"- **Avg `experiment_quality`:** `{summary.avg_experiment_quality}`",
        f"- **Avg `explanation_quality` (Real Judge):** `{summary.avg_explanation_quality}`",
    ]

    if sample_summary is not None:
        lines.extend(
            [
                "",
                f"**Reference Worked Sample Check:** `{sample_summary.dataset_label}` (`{sample_summary.total_cases}` cases)",
                f"- **Verdicts:** `PASS`: {sample_summary.pass_count} | `PASS_WITH_WARNINGS`: {sample_summary.warn_count} | `HARD_FAIL`: {sample_summary.hard_fail_count}",
                f"- **Avg `objective_performance`:** `{sample_summary.avg_objective_performance}` | **Avg `evidence_grounding`:** `{sample_summary.avg_evidence_grounding}`",
            ]
        )

    lines.extend(
        [
            "",
            "## 5. Known Limitations",
            "",
            "- In `deterministic_offline` mode (zero API cost), allocations, metrics, A/B comparison analyses (including confounding caveats), test feasibility math, `source_id` citations, and grounded rationales are produced deterministically, while visual creative assets remain `UNINSPECTED` (`creative_recommendations_json: []`) with no fabricated VLM claims.",
            "- In `mock_test` mode, `creative_recommendations`, `comparisons`, `evidence_refs`, and `rationale` are offline mock stubs.",
            "- Without a live LLM judge key, qualitative `explanation_quality` remains `null` rather than emitting synthetic scores.",
            "",
            "## 6. Per-Case Verdicts",
            "",
            "| `case_id` | `campaign_id` | `objective` | `mode` | `verdict` | `hard` | `obj_perf` | `grounding` | `failed_checks` |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
    )

    for r in summary.case_results:
        failed_str = ", ".join(r.failed_checks) if r.failed_checks else "-"
        lines.append(
            f"| `{r.case_id}` | `{r.campaign_id}` | `{r.objective}` | `{r.execution_mode}` | "
            f"**{r.verdict}** | `{r.scores.hard_correctness}` | `{r.scores.objective_performance:.2f}` | "
            f"`{r.scores.evidence_grounding:.2f}` | {failed_str} |"
        )

    return "\n".join(lines) + "\n"


def render_usage_report_markdown(
    results: Sequence[CaseEvaluationResult],
    *,
    run_label: str = "evaluation_run",
) -> str:
    """Render evaluation/usage_report.md preserving unknown costs as Unknown (never 0)."""
    total_reqs = len(results)
    mode_counts = collections.Counter(r.execution_mode for r in results)
    ok_reqs = sum(
        1
        for r in results
        if r.execution_mode in ("real_ai", "mock_test", "deterministic_offline", "cached_real", "csv_reference")
    )
    fail_reqs = sum(1 for r in results if r.execution_mode in ("failed", "unavailable"))

    by_model: dict[tuple[str, str], dict] = {}
    total_in = 0
    total_out = 0
    total_cache_hits = 0
    total_cache_misses = 0
    total_retries = 0
    total_latency_ms = 0
    unavail_inspections = 0
    known_cost = Decimal("0")
    cost_known_cases = 0

    for r in results:
        tr = r.trace
        if tr is None:
            continue
        prov = tr.llm_provider
        mod = tr.llm_model
        entry = by_model.setdefault(
            (prov, mod),
            {
                "calls": 0,
                "in_tok": 0,
                "out_tok": 0,
                "cost": Decimal("0"),
                "cost_known": 0,
                "is_mock": (tr.execution_mode == "mock_test"),
            },
        )
        entry["calls"] += 1
        tu = tr.token_usage or {}
        if isinstance(tu.get("input_tokens"), int):
            entry["in_tok"] += tu["input_tokens"]
            total_in += tu["input_tokens"]
        if isinstance(tu.get("output_tokens"), int):
            entry["out_tok"] += tu["output_tokens"]
            total_out += tu["output_tokens"]
        if tr.estimated_cost_usd is not None:
            c = Decimal(str(tr.estimated_cost_usd))
            entry["cost"] += c
            entry["cost_known"] += 1
            known_cost += c
            cost_known_cases += 1

        total_cache_hits += tr.creative_cache_hits
        total_cache_misses += tr.creative_cache_misses
        total_retries += tr.retries
        total_latency_ms += tr.latency_ms
        for st in tr.vlm_statuses.values():
            if st in (InspectionStatus.UNINSPECTED.value, InspectionStatus.FAILED.value):
                unavail_inspections += 1

        # Include optional judge usage if present
        jr = r.judge_result
        if jr.usage is not None:
            jkey = (jr.usage.provider, f"{jr.usage.model} (judge)")
            je = by_model.setdefault(
                jkey,
                {
                    "calls": 0,
                    "in_tok": 0,
                    "out_tok": 0,
                    "cost": Decimal("0"),
                    "cost_known": 0,
                    "is_mock": jr.is_mock,
                },
            )
            je["calls"] += 1
            if jr.usage.input_tokens is not None:
                je["in_tok"] += jr.usage.input_tokens
                total_in += jr.usage.input_tokens
            if jr.usage.output_tokens is not None:
                je["out_tok"] += jr.usage.output_tokens
                total_out += jr.usage.output_tokens
            if jr.usage.estimated_cost_usd is not None:
                je["cost"] += jr.usage.estimated_cost_usd
                je["cost_known"] += 1
                known_cost += jr.usage.estimated_cost_usd
                cost_known_cases += 1

    avg_tokens = round((total_in + total_out) / max(1, total_reqs), 2)
    avg_latency = round(total_latency_ms / max(1, total_reqs), 2)
    if cost_known_cases == 0:
        total_cost_str = "Unknown (no provider pricing/usage data)"
        avg_cost_str = "Unknown"
    else:
        total_cost_str = f"${known_cost}"
        avg_cost_str = f"${(known_cost / Decimal(max(1, total_reqs))).quantize(Decimal('0.000001'))}"

    lines = [
        "# Token Usage and Cost Analysis (`usage_report.md`)",
        "",
        f"**Run Label:** `{run_label}`",
        "",
        "## 1. Overall Summary",
        "",
        f"- **Total Requests:** {total_reqs}",
        f"- **Successful / Completed Requests:** {ok_reqs}",
        f"- **Failed / Unavailable Requests:** {fail_reqs}",
        f"- **Execution Modes:** `{dict(mode_counts)}`",
        f"- **Total Input Tokens:** {total_in}",
        f"- **Total Output Tokens:** {total_out}",
        f"- **Total Tokens:** {total_in + total_out}",
        f"- **Average Tokens per Request:** {avg_tokens}",
        f"- **Estimated Total Cost (USD):** {total_cost_str}",
        f"- **Estimated Cost per Request (USD):** {avg_cost_str}",
        f"- **Creative Cache Hits / Misses:** {total_cache_hits} / {total_cache_misses}",
        f"- **Uninspected / Failed Creative Status Entries:** {unavail_inspections}",
        f"- **Total Retries:** {total_retries}",
        f"- **Average Latency (ms):** {avg_latency}",
        "",
        "## 2. Per-Provider & Model Breakdown",
        "",
        "| Provider | Model | Mode | Calls | Input Tokens | Output Tokens | Estimated Cost (USD) |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]

    for (prov, mod), info in sorted(by_model.items()):
        c_str = f"${info['cost']}" if info["cost_known"] > 0 else "Unknown"
        if info["is_mock"]:
            m_str = "mock"
        elif prov == "deterministic_offline":
            m_str = "deterministic_offline"
        else:
            m_str = "real"
        lines.append(
            f"| `{prov}` | `{mod}` | `{m_str}` | {info['calls']} | {info['in_tok']} | {info['out_tok']} | {c_str} |"
        )

    lines.extend(
        [
            "",
            "## 3. Per-Case Usage & Telemetry",
            "",
            "| `case_id` | `mode` | `llm_status` | `in_tokens` | `out_tokens` | `est_cost_usd` | `cache_h/m` | `latency_ms` | `retries` |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
    )

    for r in results:
        tr = r.trace
        if tr is None:
            lines.append(f"| `{r.case_id}` | `{r.execution_mode}` | `n/a` | - | - | Unknown | - | - | - |")
            continue
        tu = tr.token_usage or {}
        in_t = tu.get("input_tokens", "-")
        out_t = tu.get("output_tokens", "-")
        c_str = f"${tr.estimated_cost_usd}" if tr.estimated_cost_usd is not None else "Unknown"
        lines.append(
            f"| `{r.case_id}` | `{tr.execution_mode}` | `{tr.llm_status}` | {in_t} | {out_t} | {c_str} | "
            f"{tr.creative_cache_hits}/{tr.creative_cache_misses} | {tr.latency_ms} | {tr.retries} |"
        )

    return "\n".join(lines) + "\n"


def write_evaluation_reports(
    summary: EvaluationSummary,
    *,
    eval_out_path: Path,
    usage_out_path: Path,
    sample_summary: EvaluationSummary | None = None,
    run_label: str = "evaluation_run",
) -> tuple[Path, Path]:
    """Write evaluation.md and usage_report.md to disk cleanly."""
    eval_out_path.parent.mkdir(parents=True, exist_ok=True)
    usage_out_path.parent.mkdir(parents=True, exist_ok=True)
    eval_out_path.write_text(
        render_evaluation_markdown(summary, sample_summary=sample_summary),
        encoding="utf-8",
        newline="\n",
    )
    usage_out_path.write_text(
        render_usage_report_markdown(summary.case_results, run_label=run_label),
        encoding="utf-8",
        newline="\n",
    )
    return eval_out_path, usage_out_path
