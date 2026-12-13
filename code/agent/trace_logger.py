"""Structured JSONL trace logging and usage aggregation without secret exposure."""

from __future__ import annotations

import collections
import json
import threading
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class AgentTraceRecord:
    case_id: str
    request_timestamp: str
    as_of: str
    agent_version: str
    execution_mode: str  # real_ai | mock_test | cached_real | unavailable | failed
    llm_provider: str
    llm_model: str
    vlm_provider: str
    vlm_model: str
    prompt_version: str
    retrieved_source_ids: tuple[str, ...]
    optimizer_summary: dict[str, Any]
    creative_cache_hits: int
    creative_cache_misses: int
    inspected_media: tuple[str, ...]
    inspected_frame_timestamps: dict[str, list[dict[str, Any]]]
    llm_status: str
    vlm_statuses: dict[str, str]
    token_usage: dict[str, Any]
    estimated_cost_usd: str | None
    latency_ms: int
    validation_passed: bool
    validation_errors: tuple[str, ...]
    retries: int
    errors: tuple[str, ...]
    decision_summary: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["retrieved_source_ids"] = list(self.retrieved_source_ids)
        d["inspected_media"] = list(self.inspected_media)
        d["validation_errors"] = list(self.validation_errors)
        d["errors"] = list(self.errors)
        return d


class TraceLogger:
    """Thread-safe append-only JSONL writer for scored/development agent traces."""

    def __init__(self, trace_path: Path) -> None:
        self.trace_path = trace_path
        self._lock = threading.Lock()
        self.trace_path.parent.mkdir(parents=True, exist_ok=True)

    def log(self, record: AgentTraceRecord) -> None:
        line = json.dumps(record.to_dict(), sort_keys=True)
        with self._lock:
            with self.trace_path.open("a", encoding="utf-8", newline="\n") as fh:
                fh.write(line + "\n")


def summarize_trace_file(trace_path: Path) -> dict[str, Any]:
    """Compute exact call, token, status, and cost totals from a JSONL trace file."""
    if not trace_path.is_file():
        raise FileNotFoundError(f"Trace file not found: {trace_path}")

    total_cases = 0
    mode_counts: collections.Counter[str] = collections.Counter()
    by_model: dict[str, dict[str, Any]] = {}
    total_input = 0
    total_output = 0
    known_cost = Decimal("0")
    cost_known_count = 0

    with trace_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            total_cases += 1
            mode_counts[rec.get("execution_mode", "unknown")] += 1

            key = f"{rec.get('llm_provider')}:{rec.get('llm_model')}"
            entry = by_model.setdefault(
                key,
                {
                    "provider": rec.get("llm_provider"),
                    "model": rec.get("llm_model"),
                    "calls": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "estimated_cost_usd": Decimal("0"),
                    "cost_known_calls": 0,
                },
            )
            entry["calls"] += 1
            tu = rec.get("token_usage") or {}
            in_t = tu.get("input_tokens")
            out_t = tu.get("output_tokens")
            if isinstance(in_t, int):
                entry["input_tokens"] += in_t
                total_input += in_t
            if isinstance(out_t, int):
                entry["output_tokens"] += out_t
                total_output += out_t
            c_str = rec.get("estimated_cost_usd")
            if c_str is not None:
                c_dec = Decimal(str(c_str))
                entry["estimated_cost_usd"] += c_dec
                entry["cost_known_calls"] += 1
                known_cost += c_dec
                cost_known_count += 1

    per_model_out = []
    for entry in by_model.values():
        per_model_out.append(
            {
                "provider": entry["provider"],
                "model": entry["model"],
                "calls": entry["calls"],
                "input_tokens": entry["input_tokens"],
                "output_tokens": entry["output_tokens"],
                "estimated_cost_usd": str(entry["estimated_cost_usd"])
                if entry["cost_known_calls"] > 0
                else None,
            }
        )

    return {
        "trace_file": str(trace_path),
        "total_cases": total_cases,
        "execution_modes": dict(mode_counts),
        "total_input_tokens": total_input,
        "total_output_tokens": total_output,
        "total_tokens": total_input + total_output,
        "known_cost_usd": str(known_cost) if cost_known_count > 0 else None,
        "cost_known_cases": cost_known_count,
        "models": per_model_out,
    }
