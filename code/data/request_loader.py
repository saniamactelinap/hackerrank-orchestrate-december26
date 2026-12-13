"""CSV loaders for marketing requests and sample reference outputs."""

from __future__ import annotations

import csv
import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from code.schemas import MarketingRequest, ObjectiveType, SecondaryOperator


def _opt_decimal(val: str | None) -> Decimal | None:
    if val is None or val.strip() == "":
        return None
    return Decimal(val.strip())


def load_marketing_requests(csv_path: Path) -> list[MarketingRequest]:
    """Load marketing_requests.csv or sample_marketing_requests.csv into typed requests."""
    if not csv_path.exists():
        raise FileNotFoundError(f"Requests CSV not found: {csv_path}")
    requests: list[MarketingRequest] = []
    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            requests.append(
                MarketingRequest(
                    case_id=row["case_id"].strip(),
                    campaign_id=row["campaign_id"].strip(),
                    question=row["question"].strip(),
                    as_of=date.fromisoformat(row["as_of"].strip()),
                    decision_deadline=date.fromisoformat(row["decision_deadline"].strip()),
                    budget_usd=Decimal(row["budget_usd"].strip()),
                    objective=ObjectiveType(row["objective"].strip()),
                    success_event=row["success_event"].strip(),
                    outcome_value_usd=_opt_decimal(row.get("outcome_value_usd")),
                    incentive_cost_usd=_opt_decimal(row.get("incentive_cost_usd")),
                    secondary_metric=row["secondary_metric"].strip(),
                    secondary_operator=SecondaryOperator(row["secondary_operator"].strip()),
                    secondary_limit_pct=Decimal(row["secondary_limit_pct"].strip()),
                )
            )
    return requests


def load_sample_outputs(csv_path: Path) -> dict[str, dict[str, Any]]:
    """Load sample_output.csv (or generated output.csv) keyed by case_id with parsed JSON."""
    if not csv_path.exists():
        raise FileNotFoundError(f"Output CSV not found: {csv_path}")
    results: dict[str, dict[str, Any]] = {}
    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            results[row["case_id"].strip()] = {
                "case_id": row["case_id"].strip(),
                "allocations": json.loads(row["allocations_json"]),
                "unallocated_budget_usd": Decimal(row["unallocated_budget_usd"].strip()),
                "decision_metrics": json.loads(row["decision_metrics_json"]),
                "creative_recommendations": json.loads(row["creative_recommendations_json"]),
                "comparisons": json.loads(row["comparisons_json"]),
                "evidence_refs": json.loads(row["evidence_refs_json"]),
                "rationale": row["rationale"],
            }
    return results
