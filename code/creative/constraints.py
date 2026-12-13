"""Detection and compliance gating for visual creative constraints in ad_limits."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from code.config import DatasetPaths
from code.data import ReadOnlySQLiteStore, load_marketing_requests

from .cache import CreativeInspectionCache
from .models import CreativeManifest, InspectionStatus

_VISUAL_CONSTRAINT_RE = re.compile(
    r"(trafficking\s+handoff|visibly|pack\s+shot|hero|playback\s+window|"
    r"white\s+sku|meal\s+table|preview\s+master|single\s+served|"
    r"cocoa-topped\s+cup|ingredient|must\s+introduce|approved\s+presentation)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class VisualConstraintPair:
    """An ad+scope limit carrying a visual creative requirement that needs inspection."""

    case_id: str | None
    scope_id: str
    ad_id: str
    limit_id: str
    effective_on: date
    reported_on: date
    reason: str
    media_paths: tuple[str, ...]
    inspection_statuses: tuple[InspectionStatus, ...]
    requires_inspection: bool


def is_visual_constraint_reason(reason: str) -> bool:
    """Return True when an ad_limits.reason describes a visual/creative requirement."""
    return bool(_VISUAL_CONSTRAINT_RE.search(reason or ""))


def evaluate_visual_compliance(
    media_paths: tuple[str, ...],
    manifest: CreativeManifest,
    cache: CreativeInspectionCache,
) -> tuple[InspectionStatus, ...]:
    """Return actual inspection statuses for media_paths; never marks uninspected as compliant."""
    statuses: list[InspectionStatus] = []
    for p in media_paths:
        meta = manifest.assets.get(p)
        if meta is None or not meta.file_exists:
            statuses.append(InspectionStatus.FAILED)
        else:
            statuses.append(cache.get_status(meta))
    return tuple(statuses)


def find_visual_constraint_pairs(
    paths: DatasetPaths,
    manifest: CreativeManifest,
    cache: CreativeInspectionCache,
    *,
    scored_only_active: bool = True,
) -> list[VisualConstraintPair]:
    """Identify all (case_id, scope_id, ad_id) pairs governed by visual ad_limits."""
    scopes_db = ReadOnlySQLiteStore(paths.case_scopes_db)
    limits_db = ReadOnlySQLiteStore(paths.ad_limits_db)

    scope_to_case: dict[str, str | None] = {
        r["scope_id"]: r["case_id"]
        for r in scopes_db.fetch_all("SELECT scope_id, case_id FROM case_scopes")
    }
    requests_by_case = {
        r.case_id: r for r in load_marketing_requests(paths.marketing_requests_csv)
    }

    limit_rows = limits_db.fetch_all(
        "SELECT limit_id, scope_id, ad_id, effective_on, reported_on, reason "
        "FROM ad_limits ORDER BY scope_id, ad_id, effective_on ASC, reported_on ASC, limit_id ASC"
    )

    if scored_only_active:
        # Resolve latest active limit per (case_id, scope_id, ad_id) as of request.as_of
        latest_active: dict[tuple[str, str, str], dict] = {}
        for r in limit_rows:
            cid = scope_to_case.get(r["scope_id"])
            if cid is None or cid not in requests_by_case:
                continue
            as_of = requests_by_case[cid].as_of
            eff = date.fromisoformat(r["effective_on"])
            rep = date.fromisoformat(r["reported_on"])
            if rep <= as_of and eff <= as_of:
                latest_active[(cid, r["scope_id"], r["ad_id"])] = r
        candidates = list(latest_active.values())
    else:
        candidates = limit_rows

    results: list[VisualConstraintPair] = []
    for r in candidates:
        if not is_visual_constraint_reason(r["reason"]):
            continue
        cid = scope_to_case.get(r["scope_id"])
        ad_link = manifest.ad_links.get(r["ad_id"])
        mpaths = ad_link.relative_paths if ad_link is not None else ()
        statuses = evaluate_visual_compliance(mpaths, manifest, cache)
        needs_insp = (not statuses) or any(
            s != InspectionStatus.INSPECTED for s in statuses
        )
        results.append(
            VisualConstraintPair(
                case_id=cid,
                scope_id=r["scope_id"],
                ad_id=r["ad_id"],
                limit_id=r["limit_id"],
                effective_on=date.fromisoformat(r["effective_on"]),
                reported_on=date.fromisoformat(r["reported_on"]),
                reason=r["reason"],
                media_paths=mpaths,
                inspection_statuses=statuses,
                requires_inspection=needs_insp,
            )
        )
    return results
