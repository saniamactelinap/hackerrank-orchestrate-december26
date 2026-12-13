"""CLI entrypoint for the HackerRank Orchestrate December 2026 campaign agent."""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Sequence

# Ensure repository root is importable when invoked as `python3 code/main.py`
_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from code.agent import (  # noqa: E402
    CampaignOrchestrator,
    DeterministicOfflineProvider,
    TraceLogger,
    summarize_trace_file,
    validate_decision_grounding,
)
from code.agent.prompts import collect_valid_source_ids  # noqa: E402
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
from code.creative import (  # noqa: E402
    CreativeInspectionCache,
    CreativeInspectionPipeline,
    build_creative_manifest,
    find_visual_constraint_pairs,
)
from code.data import load_marketing_requests  # noqa: E402
from code.engine import (  # noqa: E402
    analyze_all_ab_comparisons,
    evaluate_case_candidates,
    optimize_allocations,
)
from code.retrieval import EvidenceRetriever  # noqa: E402


def _resolve_configs(provider_override: str | None, model_override: str | None, *, require_creds: bool):
    load_dotenv_file()
    env = dict(os.environ)
    if provider_override:
        env["LLM_PROVIDER"] = provider_override
        env["VLM_PROVIDER"] = provider_override
    if model_override:
        env["LLM_MODEL"] = model_override
        env["VLM_MODEL"] = model_override
    fallback_mock = provider_override is None
    llm_cfg = load_ai_config_from_env(
        role="llm",
        environ=env,
        require_credentials=require_creds,
        fallback_to_mock_when_live_disabled=fallback_mock,
    )
    vlm_cfg = load_ai_config_from_env(
        role="vlm",
        environ=env,
        require_credentials=require_creds,
        fallback_to_mock_when_live_disabled=fallback_mock,
    )
    return llm_cfg, vlm_cfg


def _cmd_config(args: argparse.Namespace) -> int:
    llm_cfg, vlm_cfg = _resolve_configs(args.provider, args.model, require_creds=False)
    info = {
        "llm": {
            "provider": llm_cfg.provider.value,
            "model": llm_cfg.model,
            "api_key_env_var": llm_cfg.api_key_env_var,
            "has_credentials": llm_cfg.has_credentials,
            "is_mock": llm_cfg.provider.value == "mock",
            "allow_live_calls": llm_cfg.allow_live_calls,
            "max_live_requests": llm_cfg.max_live_requests,
        },
        "vlm": {
            "provider": vlm_cfg.provider.value,
            "model": vlm_cfg.model,
            "api_key_env_var": vlm_cfg.api_key_env_var,
            "has_credentials": vlm_cfg.has_credentials,
            "is_mock": vlm_cfg.provider.value == "mock",
            "allow_live_calls": vlm_cfg.allow_live_calls,
            "max_live_requests": vlm_cfg.max_live_requests,
        },
        "note": "Running inside Antigravity does not grant external provider API credits.",
    }
    print(json.dumps(info, indent=2))
    return 0


def _load_requests_by_source(use_sample: bool):
    settings = get_settings()
    csv_path = (
        settings.paths.sample_marketing_requests_csv
        if use_sample
        else settings.paths.marketing_requests_csv
    )
    return settings, load_marketing_requests(csv_path)


OUTPUT_CSV_COLUMNS: tuple[str, ...] = (
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
)


def _build_orchestrator(args: argparse.Namespace) -> tuple[CampaignOrchestrator, Path]:
    settings = get_settings()
    prov_arg = getattr(args, "provider", None)
    if prov_arg == "deterministic":
        _, vlm_cfg = _resolve_configs(None, getattr(args, "model", None), require_creds=True)
        guard = ProviderUsageGuard(
            allow_live_calls=False,
            max_live_requests=0,
        )
        llm = DeterministicOfflineProvider()
        vlm = create_vlm_provider(vlm_cfg, guard=guard)
        trace_tag = "deterministic_offline"
    else:
        llm_cfg, vlm_cfg = _resolve_configs(prov_arg, getattr(args, "model", None), require_creds=True)
        guard = ProviderUsageGuard(
            allow_live_calls=llm_cfg.allow_live_calls and vlm_cfg.allow_live_calls,
            max_live_requests=llm_cfg.max_live_requests,
        )
        llm = create_llm_provider(llm_cfg, guard=guard)
        vlm = create_vlm_provider(vlm_cfg, guard=guard)
        trace_tag = llm_cfg.provider.value

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    trace_path = (
        Path(args.trace_file)
        if getattr(args, "trace_file", None)
        else settings.code_dir / "traces" / f"run_{trace_tag}_{stamp}.jsonl"
    )
    cache_path = (
        Path(args.cache_file)
        if getattr(args, "cache_file", None)
        else settings.code_dir / "creative" / "creative_cache.json"
    )
    cache = CreativeInspectionCache(cache_path)
    logger = TraceLogger(trace_path)
    orch = CampaignOrchestrator(
        settings=settings,
        llm_provider=llm,
        vlm_provider=vlm,
        creative_cache=cache,
        trace_logger=logger,
        auto_inspect_media=getattr(args, "auto_inspect_media", False),
    )
    return orch, trace_path


def _cmd_run_case(args: argparse.Namespace) -> int:
    settings, reqs = _load_requests_by_source(args.sample)
    req_map = {r.case_id: r for r in reqs}
    if args.case_id not in req_map:
        print(
            json.dumps({"error": f"Case '{args.case_id}' not found in selected request CSV."}),
            file=sys.stderr,
        )
        return 2
    orch, trace_path = _build_orchestrator(args)
    res = orch.run_case(req_map[args.case_id])
    out = {
        "case_id": res.plan.case_id,
        "execution_mode": res.execution_mode,
        "is_mock": res.is_mock,
        "validation_passed": res.validation_passed,
        "validation_errors": list(res.validation_errors),
        "error_message": res.error_message,
        "trace_file": str(trace_path),
        "csv_row": res.to_csv_row(),
    }
    print(json.dumps(out, indent=2))
    return 0 if res.execution_mode in ("mock_test", "deterministic_offline", "real_ai", "cached_real") else 1


def _cmd_run_batch(args: argparse.Namespace) -> int:
    _, reqs = _load_requests_by_source(args.sample)
    if not args.sample and not args.case_ids and args.limit is None:
        print(
            json.dumps(
                {
                    "error": (
                        "Refusing full 500-case scored batch by default. "
                        "Use --sample, --case-ids, or --limit N for bounded runs."
                    )
                }
            ),
            file=sys.stderr,
        )
        return 2

    selected = reqs
    if args.case_ids:
        wanted = {c.strip() for c in args.case_ids.split(",") if c.strip()}
        selected = [r for r in reqs if r.case_id in wanted]
    if args.limit is not None:
        selected = selected[: args.limit]

    orch, trace_path = _build_orchestrator(args)
    results = [orch.run_case(r) for r in selected]
    summary = summarize_trace_file(trace_path)
    summary["cases_processed"] = len(results)
    summary["validation_failures"] = sum(1 for r in results if not r.validation_passed)
    print(json.dumps(summary, indent=2))
    return 0


def _cmd_inspect_media(args: argparse.Namespace) -> int:
    settings = get_settings()
    _, vlm_cfg = _resolve_configs(args.provider, args.model, require_creds=True)
    guard = ProviderUsageGuard(
        allow_live_calls=vlm_cfg.allow_live_calls,
        max_live_requests=vlm_cfg.max_live_requests,
    )
    vlm = create_vlm_provider(vlm_cfg, guard=guard)
    manifest = build_creative_manifest(settings.paths)
    cache_path = (
        Path(args.cache_file)
        if args.cache_file
        else settings.code_dir / "creative" / "creative_cache.json"
    )
    cache = CreativeInspectionCache(cache_path)
    pipeline = CreativeInspectionPipeline(
        dataset_dir=settings.paths.dataset_dir,
        manifest=manifest,
        cache=cache,
        vlm_provider=vlm,
    )

    if args.ad_id:
        summary = pipeline.inspect_ad(args.ad_id)
        cache.save()
        print(
            json.dumps(
                {
                    "ad_id": summary.ad_id,
                    "overall_status": summary.overall_status.value,
                    "aggregate_summary": summary.aggregate_summary,
                    "cache_hits": summary.cache_hits,
                    "cache_misses": summary.cache_misses,
                    "provider": vlm.provider_name,
                    "is_mock": vlm.is_mock,
                },
                indent=2,
            )
        )
        return 0

    if args.visual_constraints_only:
        res_list = pipeline.inspect_visual_constraint_assets(settings.paths)
        cache.save()
        pairs = find_visual_constraint_pairs(settings.paths, manifest, cache, scored_only_active=True)
        print(
            json.dumps(
                {
                    "unique_assets_processed": len(res_list),
                    "cache_hits": sum(1 for _, hit, _ in res_list if hit),
                    "active_visual_constraint_pairs": len(pairs),
                    "still_requiring_inspection": sum(1 for p in pairs if p.requires_inspection),
                    "provider": vlm.provider_name,
                    "is_mock": vlm.is_mock,
                },
                indent=2,
            )
        )
        return 0

    print(
        json.dumps(
            {
                "total_unique_assets": manifest.total_unique_assets,
                "images": manifest.image_count,
                "videos": manifest.video_count,
                "carousels": manifest.carousel_ad_count,
                "text_only_ads": manifest.text_only_ad_count,
                "hint": "Pass --ad-id AD_ID or --visual-constraints-only to inspect assets.",
            },
            indent=2,
        )
    )
    return 0


def _cmd_usage_summary(args: argparse.Namespace) -> int:
    summary = summarize_trace_file(Path(args.trace_file))
    print(json.dumps(summary, indent=2))
    return 0


def _cmd_validate_decision(args: argparse.Namespace) -> int:
    settings, reqs = _load_requests_by_source(args.sample)
    req_map = {r.case_id: r for r in reqs}
    if args.case_id not in req_map:
        print(json.dumps({"error": f"Case '{args.case_id}' not found."}), file=sys.stderr)
        return 2
    req = req_map[args.case_id]
    payload = json.loads(Path(args.decision_json).read_text(encoding="utf-8"))

    retriever = EvidenceRetriever(settings.paths)
    bundle = retriever.build_case_bundle(req)
    candidates = evaluate_case_candidates(bundle)
    allocs, unalloc = optimize_allocations(req, candidates)
    ab_analyses = analyze_all_ab_comparisons(bundle)
    valid_ids = collect_valid_source_ids(bundle)

    errs = validate_decision_grounding(
        payload, valid_source_ids=valid_ids, ab_analyses=ab_analyses
    )
    if "allocations" in payload:
        got_tot = sum((Decimal(str(a["allocation_usd"])) for a in payload["allocations"]), Decimal("0"))
        got_unalloc = Decimal(str(payload.get("unallocated_budget_usd", 0)))
        if got_tot + got_unalloc != req.budget_usd:
            errs.append(f"Budget reconciliation mismatch: {got_tot} + {got_unalloc} != {req.budget_usd}")
    print(
        json.dumps(
            {
                "case_id": req.case_id,
                "valid": len(errs) == 0,
                "errors": errs,
                "expected_unallocated_usd": float(unalloc),
                "expected_allocations": [a.to_output_dict() for a in allocs],
            },
            indent=2,
        )
    )
    return 0 if not errs else 1


def _cmd_generate_output(args: argparse.Namespace) -> int:
    settings, reqs = _load_requests_by_source(args.sample)
    if args.provider is None:
        args.provider = "deterministic"

    orch, trace_path = _build_orchestrator(args)
    out_path = Path(args.out) if args.out else (settings.repo_root / "output.csv")
    out_path.parent.mkdir(parents=True, exist_ok=True)

    results = [orch.run_case(r) for r in reqs]
    rows = [res.to_csv_row() for res in results]

    with out_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(OUTPUT_CSV_COLUMNS), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)

    # Immediate structural integrity check on generated CSV
    seen_ids: list[str] = []
    invalid_json_cells = 0
    for row in rows:
        seen_ids.append(row["case_id"])
        for col in (
            "allocations_json",
            "decision_metrics_json",
            "creative_recommendations_json",
            "comparisons_json",
            "evidence_refs_json",
        ):
            try:
                parsed = json.loads(row[col])
                if not isinstance(parsed, list):
                    invalid_json_cells += 1
            except Exception:
                invalid_json_cells += 1

    summary = summarize_trace_file(trace_path)
    summary["output_csv"] = str(out_path)
    summary["rows_written"] = len(rows)
    summary["unique_case_ids"] = len(set(seen_ids))
    summary["invalid_json_cells"] = invalid_json_cells
    summary["validation_failures"] = sum(1 for r in results if not r.validation_passed)
    print(json.dumps(summary, indent=2))
    return 0 if (summary["validation_failures"] == 0 and invalid_json_cells == 0) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="HackerRank Orchestrate Dec 2026 Campaign Agent CLI (no output.csv generation by default)."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_cfg = sub.add_parser("config", help="Inspect active provider configuration and credential status.")
    p_cfg.add_argument("--provider", choices=["mock", "gemini", "openai", "anthropic"], default=None)
    p_cfg.add_argument("--model", default=None)
    p_cfg.set_defaults(func=_cmd_config)

    p_rc = sub.add_parser("run-case", help="Run the agent pipeline on a single case.")
    p_rc.add_argument("--case-id", required=True)
    p_rc.add_argument("--sample", action="store_true", help="Read from sample_marketing_requests.csv")
    p_rc.add_argument("--provider", choices=["deterministic", "mock", "gemini", "openai", "anthropic"], default=None)
    p_rc.add_argument("--model", default=None)
    p_rc.add_argument("--trace-file", default=None)
    p_rc.add_argument("--cache-file", default=None)
    p_rc.add_argument("--auto-inspect-media", action="store_true")
    p_rc.set_defaults(func=_cmd_run_case)

    p_rb = sub.add_parser("run-batch", help="Run a bounded batch of requests (never full 500 by default).")
    p_rb.add_argument("--sample", action="store_true", help="Read from sample_marketing_requests.csv")
    p_rb.add_argument("--case-ids", default=None, help="Comma-separated list of case_ids")
    p_rb.add_argument("--limit", type=int, default=None, help="Max cases to process")
    p_rb.add_argument("--provider", choices=["deterministic", "mock", "gemini", "openai", "anthropic"], default=None)
    p_rb.add_argument("--model", default=None)
    p_rb.add_argument("--trace-file", default=None)
    p_rb.add_argument("--cache-file", default=None)
    p_rb.add_argument("--auto-inspect-media", action="store_true")
    p_rb.set_defaults(func=_cmd_run_batch)

    p_go = sub.add_parser(
        "generate-output",
        help="Run the complete campaign pipeline and write submission-formatted output.csv.",
    )
    p_go.add_argument("--out", default=None, help="Output CSV path (defaults to repository root output.csv).")
    p_go.add_argument("--sample", action="store_true", help="Use 37 sample requests instead of 500 scored requests.")
    p_go.add_argument(
        "--provider",
        choices=["deterministic", "mock", "gemini", "openai", "anthropic"],
        default=None,
        help="Reasoning provider (defaults to deterministic offline grounded engine).",
    )
    p_go.add_argument("--model", default=None)
    p_go.add_argument("--trace-file", default=None)
    p_go.add_argument("--cache-file", default=None)
    p_go.add_argument("--auto-inspect-media", action="store_true")
    p_go.set_defaults(func=_cmd_generate_output)

    p_im = sub.add_parser("inspect-media", help="Inspect creative media assets or summarize manifest.")
    p_im.add_argument("--ad-id", default=None)
    p_im.add_argument("--visual-constraints-only", action="store_true")
    p_im.add_argument("--provider", choices=["mock", "gemini", "openai", "anthropic"], default=None)
    p_im.add_argument("--model", default=None)
    p_im.add_argument("--cache-file", default=None)
    p_im.set_defaults(func=_cmd_inspect_media)

    p_us = sub.add_parser("usage-summary", help="Summarize token usage and cost from a JSONL trace file.")
    p_us.add_argument("--trace-file", required=True)
    p_us.set_defaults(func=_cmd_usage_summary)

    p_vd = sub.add_parser("validate-decision", help="Validate a structured decision JSON against invariants.")
    p_vd.add_argument("--case-id", required=True)
    p_vd.add_argument("--decision-json", required=True)
    p_vd.add_argument("--sample", action="store_true")
    p_vd.set_defaults(func=_cmd_validate_decision)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (AIConfigError, LiveExecutionDisabledError, UsageLimitExceededError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
