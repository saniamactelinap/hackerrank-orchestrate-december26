"""CLI entrypoint for evaluating the campaign agent and generating evaluation/usage reports."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Sequence

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from code.agent import CampaignOrchestrator, load_traces_by_case  # noqa: E402
from code.ai import (  # noqa: E402
    AIConfigError,
    LiveExecutionDisabledError,
    ProviderUsageGuard,
    UsageLimitExceededError,
    create_llm_provider,
    create_vlm_provider,
    load_ai_config_from_env,
    load_dotenv_file,
)
from code.config import get_settings  # noqa: E402
from code.creative import CreativeInspectionCache, build_creative_manifest  # noqa: E402
from code.data import load_marketing_requests, load_sample_outputs  # noqa: E402
from code.evaluation.evaluator import CampaignEvaluator, csv_row_to_case_plan  # noqa: E402
from code.evaluation.reporting import write_evaluation_reports  # noqa: E402
from code.retrieval import EvidenceRetriever  # noqa: E402


def _resolve_providers(provider: str | None, model: str | None, *, with_judge: bool):
    load_dotenv_file()
    env = dict(os.environ)
    if provider:
        env["LLM_PROVIDER"] = provider
        env["VLM_PROVIDER"] = provider
    if model:
        env["LLM_MODEL"] = model
        env["VLM_MODEL"] = model

    fallback_mock = provider is None
    llm_cfg = load_ai_config_from_env(
        role="llm",
        environ=env,
        require_credentials=True,
        fallback_to_mock_when_live_disabled=fallback_mock,
    )
    vlm_cfg = load_ai_config_from_env(
        role="vlm",
        environ=env,
        require_credentials=True,
        fallback_to_mock_when_live_disabled=fallback_mock,
    )
    guard = ProviderUsageGuard(
        allow_live_calls=llm_cfg.allow_live_calls and vlm_cfg.allow_live_calls,
        max_live_requests=llm_cfg.max_live_requests,
    )
    llm = create_llm_provider(llm_cfg, guard=guard)
    vlm = create_vlm_provider(vlm_cfg, guard=guard)
    judge = create_llm_provider(llm_cfg, guard=guard) if with_judge else None
    return llm, vlm, judge, llm_cfg


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Evaluate the Orchestrate campaign agent (never generates root output.csv)."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--sample", action="store_true", help="Evaluate all 37 sample requests.")
    mode.add_argument("--case-id", default=None, help="Evaluate a single case_id.")
    mode.add_argument("--all", action="store_true", help="Evaluate all 500 scored requests.")

    parser.add_argument("--provider", choices=["mock", "gemini", "openai", "anthropic"], default=None)
    parser.add_argument("--model", default=None)
    parser.add_argument("--with-judge", action="store_true", help="Enable qualitative LLM judge.")
    parser.add_argument("--input-csv", default=None, help="Optional override requests CSV path.")
    parser.add_argument("--decisions-csv", default=None, help="Optional CSV of pre-generated decisions to audit.")
    parser.add_argument("--trace-file", default=None, help="Optional JSONL trace file matching --decisions-csv.")
    parser.add_argument("--cache-file", default=None, help="Optional creative cache JSON path.")
    parser.add_argument("--eval-out", default=None, help="Destination for evaluation.md.")
    parser.add_argument("--usage-out", default=None, help="Destination for usage_report.md.")
    parser.add_argument("--no-write", action="store_true", help="Skip writing markdown report files.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    settings = get_settings()

    try:
        llm, vlm, judge, llm_cfg = _resolve_providers(
            args.provider, args.model, with_judge=args.with_judge
        )
    except (AIConfigError, LiveExecutionDisabledError, UsageLimitExceededError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2

    retriever = EvidenceRetriever(settings.paths)
    manifest = build_creative_manifest(settings.paths)
    cache_path = (
        Path(args.cache_file)
        if args.cache_file
        else settings.code_dir / "creative" / "creative_cache.json"
    )
    cache = CreativeInspectionCache(cache_path)
    evaluator = CampaignEvaluator(manifest=manifest, creative_cache=cache, judge_provider=judge)

    # Select requests
    if args.input_csv:
        reqs = load_marketing_requests(Path(args.input_csv))
        label = Path(args.input_csv).name
    elif args.sample:
        reqs = load_marketing_requests(settings.paths.sample_marketing_requests_csv)
        label = "sample_marketing_requests.csv (37 cases)"
    elif args.all:
        reqs = load_marketing_requests(settings.paths.marketing_requests_csv)
        label = "marketing_requests.csv (500 scored cases)"
    else:
        all_s = load_marketing_requests(settings.paths.sample_marketing_requests_csv)
        all_m = load_marketing_requests(settings.paths.marketing_requests_csv)
        by_id = {r.case_id: r for r in (all_s + all_m)}
        if args.case_id not in by_id:
            print(json.dumps({"error": f"Case '{args.case_id}' not found."}), file=sys.stderr)
            return 2
        reqs = [by_id[args.case_id]]
        label = f"single_case:{args.case_id}"

    # Evaluate pre-generated CSV decisions if provided, else run orchestrator in-memory
    results = []
    if args.decisions_csv:
        parsed_rows = load_sample_outputs(Path(args.decisions_csv))
        traces_by_case = load_traces_by_case(Path(args.trace_file)) if args.trace_file else {}
        for r in reqs:
            bundle = retriever.build_case_bundle(r)
            plan = csv_row_to_case_plan(parsed_rows[r.case_id], bundle)
            tr = traces_by_case.get(r.case_id)
            mode = tr.execution_mode if tr is not None else "csv_reference"
            results.append(evaluator.evaluate_case(bundle, plan, trace=tr, execution_mode=mode))
    else:
        orch = CampaignOrchestrator(
            settings=settings,
            llm_provider=llm,
            vlm_provider=vlm,
            retriever=retriever,
            manifest=manifest,
            creative_cache=cache,
        )
        for r in reqs:
            bundle = retriever.build_case_bundle(r)
            decision = orch.run_case(r)
            results.append(
                evaluator.evaluate_case(
                    bundle,
                    decision.plan,
                    trace=decision.trace,
                    execution_mode=decision.execution_mode,
                )
            )

    summary = evaluator.summarize(label, results)

    # Also evaluate sample_output.csv as reference check when evaluating --all or --sample
    sample_ref_summary = None
    if (not args.decisions_csv and args.sample) or args.all:
        s_reqs = load_marketing_requests(settings.paths.sample_marketing_requests_csv)
        s_out = load_sample_outputs(settings.paths.sample_output_csv)
        s_res = []
        for sr in s_reqs:
            sb = retriever.build_case_bundle(sr)
            splan = csv_row_to_case_plan(s_out[sr.case_id], sb)
            s_res.append(evaluator.evaluate_case(sb, splan, execution_mode="csv_reference"))
        sample_ref_summary = evaluator.summarize("sample_output.csv (37 worked plans)", s_res)

    if not args.no_write:
        eval_out = Path(args.eval_out) if args.eval_out else settings.code_dir / "evaluation" / "evaluation.md"
        usage_out = Path(args.usage_out) if args.usage_out else settings.code_dir / "evaluation" / "usage_report.md"
        if args.decisions_csv and results and results[0].trace is not None:
            tr0 = results[0].trace
            run_tag = f"{label} [{tr0.llm_provider}:{tr0.llm_model}]"
        elif args.decisions_csv:
            run_tag = f"{label} [csv_decisions:{Path(args.decisions_csv).name}]"
        else:
            run_tag = f"{label} [{llm_cfg.provider.value}:{llm_cfg.model}]"
        write_evaluation_reports(
            summary,
            eval_out_path=eval_out,
            usage_out_path=usage_out,
            sample_summary=sample_ref_summary,
            run_label=run_tag,
        )

    out_payload = {
        "dataset": summary.dataset_label,
        "total_cases": summary.total_cases,
        "pass": summary.pass_count,
        "warnings": summary.warn_count,
        "hard_fail": summary.hard_fail_count,
        "execution_modes": summary.execution_modes,
        "avg_objective_performance": summary.avg_objective_performance,
        "avg_evidence_grounding": summary.avg_evidence_grounding,
        "avg_creative_quality": summary.avg_creative_quality,
        "avg_experiment_quality": summary.avg_experiment_quality,
        "avg_explanation_quality": summary.avg_explanation_quality,
    }
    print(json.dumps(out_payload, indent=2))
    return 0 if summary.hard_fail_count == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
