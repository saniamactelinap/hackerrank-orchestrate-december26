"""Reusable, as_of-enforcing retrieval layer over all SQLite databases and briefs."""

from __future__ import annotations

import collections
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Iterable

from code.config import DatasetPaths
from code.data import ReadOnlySQLiteStore, load_all_briefs
from code.schemas import (
    ABTestArm,
    ABTestComparison,
    AdLimit,
    CampaignBrief,
    CaseEvidenceBundle,
    CaseScope,
    CreativeAsset,
    DeliveryRecord,
    MarketingRequest,
    OutcomeSnapshot,
    SecondarySnapshot,
    VideoSegmentMetric,
)

_DELIVERY_REF_RE = re.compile(r"\b(delivery_\d+)\b")


def _d(val: float | int | str | None) -> Decimal | None:
    if val is None:
        return None
    return Decimal(str(val))


def _iso(val: str | None) -> date | None:
    return date.fromisoformat(val) if val else None


class EvidenceRetriever:
    """Retrieves temporal-cutoff-safe evidence bundles from the challenge datasets."""

    def __init__(self, paths: DatasetPaths) -> None:
        self.paths = paths
        self.briefs: dict[str, CampaignBrief] = load_all_briefs(paths.campaign_briefs_dir)
        self._ads_db = ReadOnlySQLiteStore(paths.ads_db)
        self._scopes_db = ReadOnlySQLiteStore(paths.case_scopes_db)
        self._delivery_db = ReadOnlySQLiteStore(paths.delivery_report_db)
        self._outcome_db = ReadOnlySQLiteStore(paths.outcome_reports_db)
        self._secondary_db = ReadOnlySQLiteStore(paths.secondary_reports_db)
        self._limits_db = ReadOnlySQLiteStore(paths.ad_limits_db)
        self._ab_db = ReadOnlySQLiteStore(paths.ab_tests_db)
        self._video_db = ReadOnlySQLiteStore(paths.video_segment_metrics_db)

    def get_campaign_brief(self, campaign_id: str) -> CampaignBrief | None:
        return self.briefs.get(campaign_id)

    def get_case_scopes(self, case_id: str) -> list[CaseScope]:
        rows = self._scopes_db.fetch_all(
            "SELECT * FROM case_scopes WHERE case_id = ? ORDER BY scope_id", (case_id,)
        )
        return [
            CaseScope(
                scope_id=r["scope_id"],
                case_id=r["case_id"],
                country=r["country"],
                region=r["region"],
                audience=r["audience"],
                platform=r["platform"],
                channel=r["channel"],
                device=r["device"],
                os=r["os"],
                language=r["language"],
                age_band=r["age_band"],
                eligible=bool(r["eligible"]) if r["eligible"] is not None else None,
                max_spend_usd=_d(r["max_spend_usd"]),
            )
            for r in rows
        ]

    def get_deliveries_for_scopes(
        self, scope_ids: Iterable[str], as_of: date
    ) -> list[DeliveryRecord]:
        sids = list(scope_ids)
        if not sids:
            return []
        placeholders = ",".join("?" for _ in sids)
        rows = self._delivery_db.fetch_all(
            f"SELECT * FROM delivery_report WHERE scope_id IN ({placeholders}) "
            f"AND delivery_date <= ? ORDER BY delivery_id",
            (*sids, as_of.isoformat()),
        )
        return [self._row_to_delivery(r) for r in rows]

    def get_delivery_by_id(self, delivery_id: str, as_of: date) -> DeliveryRecord | None:
        r = self._delivery_db.fetch_one(
            "SELECT * FROM delivery_report WHERE delivery_id = ? AND delivery_date <= ?",
            (delivery_id, as_of.isoformat()),
        )
        return self._row_to_delivery(r) if r is not None else None

    def get_deliveries_by_ids(
        self, delivery_ids: Iterable[str], as_of: date
    ) -> dict[str, DeliveryRecord]:
        dids = list(dict.fromkeys(delivery_ids))
        if not dids:
            return {}
        placeholders = ",".join("?" for _ in dids)
        rows = self._delivery_db.fetch_all(
            f"SELECT * FROM delivery_report WHERE delivery_id IN ({placeholders}) "
            f"AND delivery_date <= ? ORDER BY delivery_id",
            (*dids, as_of.isoformat()),
        )
        return {r["delivery_id"]: self._row_to_delivery(r) for r in rows}

    def get_scopes_by_ids(self, scope_ids: Iterable[str]) -> dict[str, CaseScope]:
        sids = list(dict.fromkeys(scope_ids))
        if not sids:
            return {}
        placeholders = ",".join("?" for _ in sids)
        rows = self._scopes_db.fetch_all(
            f"SELECT * FROM case_scopes WHERE scope_id IN ({placeholders})",
            sids,
        )
        return {
            r["scope_id"]: CaseScope(
                scope_id=r["scope_id"],
                case_id=r["case_id"],
                country=r["country"],
                region=r["region"],
                audience=r["audience"],
                platform=r["platform"],
                channel=r["channel"],
                device=r["device"],
                os=r["os"],
                language=r["language"],
                age_band=r["age_band"],
                eligible=bool(r["eligible"]) if r["eligible"] is not None else None,
                max_spend_usd=_d(r["max_spend_usd"]),
            )
            for r in rows
        }

    def get_peer_deliveries_for_campaign(
        self, campaign_id: str, as_of: date
    ) -> list[DeliveryRecord]:
        peer_ads = self._ads_db.fetch_all(
            "SELECT ad_id FROM ads WHERE campaign_id = ? AND ad_source = 'peer'",
            (campaign_id,),
        )
        ad_ids = [r["ad_id"] for r in peer_ads]
        if not ad_ids:
            return []
        placeholders = ",".join("?" for _ in ad_ids)
        rows = self._delivery_db.fetch_all(
            f"SELECT * FROM delivery_report WHERE ad_id IN ({placeholders}) "
            f"AND delivery_date <= ? ORDER BY delivery_id",
            (*ad_ids, as_of.isoformat()),
        )
        return [self._row_to_delivery(r) for r in rows]

    def get_latest_outcome_reports(
        self, delivery_ids: Iterable[str], as_of: date
    ) -> tuple[dict[tuple[str, str], OutcomeSnapshot], dict[str, tuple[OutcomeSnapshot, ...]]]:
        """Return latest snapshot <= as_of per (delivery_id, event) and all funnel snapshots."""
        dids = list(dict.fromkeys(delivery_ids))
        if not dids:
            return {}, {}
        placeholders = ",".join("?" for _ in dids)
        rows = self._outcome_db.fetch_all(
            f"SELECT * FROM outcome_reports WHERE delivery_id IN ({placeholders}) "
            f"AND reported_on <= ? ORDER BY reported_on ASC, report_id ASC",
            (*dids, as_of.isoformat()),
        )
        latest: dict[tuple[str, str], OutcomeSnapshot] = {}
        funnels: dict[str, list[OutcomeSnapshot]] = collections.defaultdict(list)
        for r in rows:
            snap = OutcomeSnapshot(
                report_id=r["report_id"],
                delivery_id=r["delivery_id"],
                event=r["event"],
                stage=r["stage"],
                count=r["count"],
                reported_on=date.fromisoformat(r["reported_on"]),
                settles_on=_iso(r["settles_on"]),
                measurement_definition=r["measurement_definition"],
            )
            latest[(snap.delivery_id, snap.event)] = snap
            if snap.stage == "funnel":
                funnels[snap.delivery_id].append(snap)
        return latest, {k: tuple(v) for k, v in funnels.items()}

    def get_latest_secondary_reports(
        self, delivery_ids: Iterable[str], as_of: date
    ) -> dict[tuple[str, str], SecondarySnapshot]:
        """Return latest secondary snapshot <= as_of per (delivery_id, metric)."""
        dids = list(dict.fromkeys(delivery_ids))
        if not dids:
            return {}
        placeholders = ",".join("?" for _ in dids)
        rows = self._secondary_db.fetch_all(
            f"SELECT * FROM secondary_reports WHERE delivery_id IN ({placeholders}) "
            f"AND reported_on <= ? ORDER BY reported_on ASC, report_id ASC",
            (*dids, as_of.isoformat()),
        )
        latest: dict[tuple[str, str], SecondarySnapshot] = {}
        for r in rows:
            snap = SecondarySnapshot(
                report_id=r["report_id"],
                delivery_id=r["delivery_id"],
                metric=r["metric"],
                numerator=r["numerator"],
                denominator=r["denominator"],
                window_days=r["window_days"],
                reported_on=date.fromisoformat(r["reported_on"]),
                settles_on=_iso(r["settles_on"]),
            )
            latest[(snap.delivery_id, snap.metric)] = snap
        return latest

    def get_active_ad_limits(
        self, scope_ids: Iterable[str], as_of: date
    ) -> tuple[dict[tuple[str, str], AdLimit], dict[tuple[str, str], tuple[AdLimit, ...]]]:
        """Enforce BOTH reported_on <= as_of AND effective_on <= as_of for ad_limits."""
        sids = list(dict.fromkeys(scope_ids))
        if not sids:
            return {}, {}
        placeholders = ",".join("?" for _ in sids)
        rows = self._limits_db.fetch_all(
            f"SELECT * FROM ad_limits WHERE scope_id IN ({placeholders}) "
            f"AND reported_on <= ? AND effective_on <= ? "
            f"ORDER BY effective_on ASC, reported_on ASC, limit_id ASC",
            (*sids, as_of.isoformat(), as_of.isoformat()),
        )
        active: dict[tuple[str, str], AdLimit] = {}
        history: dict[tuple[str, str], list[AdLimit]] = collections.defaultdict(list)
        for r in rows:
            lim = AdLimit(
                limit_id=r["limit_id"],
                scope_id=r["scope_id"],
                ad_id=r["ad_id"],
                max_spend_usd=_d(r["max_spend_usd"]),
                remaining_capacity=r["remaining_capacity"],
                effective_on=date.fromisoformat(r["effective_on"]),
                reported_on=date.fromisoformat(r["reported_on"]),
                reason=r["reason"],
            )
            key = (lim.scope_id, lim.ad_id)
            active[key] = lim
            history[key].append(lim)
        return active, {k: tuple(v) for k, v in history.items()}

    def get_ads_by_ids(self, ad_ids: Iterable[str]) -> dict[str, CreativeAsset]:
        aids = list(dict.fromkeys(ad_ids))
        if not aids:
            return {}
        placeholders = ",".join("?" for _ in aids)
        rows = self._ads_db.fetch_all(
            f"SELECT * FROM ads WHERE ad_id IN ({placeholders})", aids
        )
        return {r["ad_id"]: self._row_to_creative(r) for r in rows}

    def get_ab_tests_for_deliveries(
        self, delivery_ids: Iterable[str], as_of: date
    ) -> list[ABTestComparison]:
        dids = list(dict.fromkeys(delivery_ids))
        if not dids:
            return []
        placeholders = ",".join("?" for _ in dids)
        comp_rows = self._ab_db.fetch_all(
            f"SELECT DISTINCT comparison_id FROM ab_tests "
            f"WHERE delivery_id IN ({placeholders}) AND reported_on <= ?",
            (*dids, as_of.isoformat()),
        )
        comp_ids = [r["comparison_id"] for r in comp_rows]
        if not comp_ids:
            return []
        c_ph = ",".join("?" for _ in comp_ids)
        all_rows = self._ab_db.fetch_all(
            f"SELECT * FROM ab_tests WHERE comparison_id IN ({c_ph}) AND reported_on <= ? "
            f"ORDER BY comparison_id, arm_id, delivery_id",
            (*comp_ids, as_of.isoformat()),
        )
        grouped: dict[str, dict[str, list[dict]]] = collections.defaultdict(
            lambda: collections.defaultdict(list)
        )
        for r in all_rows:
            grouped[r["comparison_id"]][r["arm_id"]].append(r)

        comparisons: list[ABTestComparison] = []
        for comp_id, arms_dict in grouped.items():
            arms: list[ABTestArm] = []
            max_date = date.min
            for arm_id, arm_rows in sorted(arms_dict.items()):
                rep = date.fromisoformat(arm_rows[0]["reported_on"])
                if rep > max_date:
                    max_date = rep
                arms.append(
                    ABTestArm(
                        comparison_id=comp_id,
                        arm_id=arm_id,
                        delivery_ids=tuple(x["delivery_id"] for x in arm_rows),
                        assignment_method=arm_rows[0]["assignment_method"],
                        changed_element=arm_rows[0]["changed_element"],
                        held_fixed=arm_rows[0]["held_fixed"],
                        reported_on=rep,
                    )
                )
            comparisons.append(
                ABTestComparison(comparison_id=comp_id, arms=tuple(arms), reported_on=max_date)
            )
        return comparisons

    def get_video_segments(
        self, delivery_ids: Iterable[str], as_of: date
    ) -> dict[str, tuple[VideoSegmentMetric, ...]]:
        dids = list(dict.fromkeys(delivery_ids))
        if not dids:
            return {}
        placeholders = ",".join("?" for _ in dids)
        rows = self._video_db.fetch_all(
            f"SELECT * FROM video_segment_metrics WHERE delivery_id IN ({placeholders}) "
            f"AND reported_on <= ? ORDER BY delivery_id, segment_start_ms ASC",
            (*dids, as_of.isoformat()),
        )
        by_del: dict[str, list[VideoSegmentMetric]] = collections.defaultdict(list)
        for r in rows:
            by_del[r["delivery_id"]].append(
                VideoSegmentMetric(
                    segment_report_id=r["segment_report_id"],
                    delivery_id=r["delivery_id"],
                    segment_start_ms=r["segment_start_ms"],
                    segment_end_ms=r["segment_end_ms"],
                    playbacks_at_start=r["playbacks_at_start"],
                    playbacks_at_end=r["playbacks_at_end"],
                    cta_clicks=r["cta_clicks"],
                    reported_on=date.fromisoformat(r["reported_on"]),
                )
            )
        return {k: tuple(v) for k, v in by_del.items()}

    def build_case_bundle(self, req: MarketingRequest) -> CaseEvidenceBundle:
        """Retrieve complete as_of-safe evidence bundle for one MarketingRequest."""
        scopes = self.get_case_scopes(req.case_id)
        scope_ids = [s.scope_id for s in scopes]
        deliveries = self.get_deliveries_for_scopes(scope_ids, req.as_of)

        # Also check explicit delivery_XXXX references in question and campaign peer deliveries
        referenced_deliveries: dict[str, DeliveryRecord] = {}
        for did in _DELIVERY_REF_RE.findall(req.question):
            d = self.get_delivery_by_id(did, req.as_of)
            if d is not None:
                referenced_deliveries[did] = d
        peer_deliveries = self.get_peer_deliveries_for_campaign(req.campaign_id, req.as_of)

        all_delivery_ids = [d.delivery_id for d in deliveries]
        all_delivery_ids.extend(referenced_deliveries.keys())
        all_delivery_ids.extend(d.delivery_id for d in peer_deliveries)

        # Fetch A/B tests first in case a comparison references additional deliveries
        ab_tests = self.get_ab_tests_for_deliveries(all_delivery_ids, req.as_of)
        for cmp in ab_tests:
            for arm in cmp.arms:
                for did in arm.delivery_ids:
                    if did not in all_delivery_ids:
                        all_delivery_ids.append(did)

        all_deliveries_map = self.get_deliveries_by_ids(all_delivery_ids, req.as_of)
        extra_scope_ids = [d.scope_id for d in all_deliveries_map.values()]
        scopes_by_id = self.get_scopes_by_ids(scope_ids + extra_scope_ids)

        latest_outcomes, funnel_snaps = self.get_latest_outcome_reports(all_delivery_ids, req.as_of)
        latest_secondaries = self.get_latest_secondary_reports(all_delivery_ids, req.as_of)
        active_limits, limit_history = self.get_active_ad_limits(scope_ids, req.as_of)
        video_segments = self.get_video_segments(all_delivery_ids, req.as_of)

        all_ad_ids = {d.ad_id for d in all_deliveries_map.values()}
        all_ad_ids.update(aid for (_, aid) in active_limits.keys())
        ads = self.get_ads_by_ids(all_ad_ids)

        del_by_scope: dict[str, list[DeliveryRecord]] = collections.defaultdict(list)
        for d in deliveries:
            del_by_scope[d.scope_id].append(d)

        return CaseEvidenceBundle(
            request=req,
            brief=self.get_campaign_brief(req.campaign_id),
            scopes=tuple(scopes),
            deliveries_by_scope={k: tuple(v) for k, v in del_by_scope.items()},
            latest_outcomes=latest_outcomes,
            all_funnel_snapshots=funnel_snaps,
            latest_secondaries=latest_secondaries,
            active_ad_limits=active_limits,
            ad_limit_history=limit_history,
            ads=ads,
            ab_tests=tuple(ab_tests),
            video_segments_by_delivery=video_segments,
            referenced_peer_deliveries=referenced_deliveries,
            campaign_peer_deliveries=tuple(peer_deliveries),
            all_deliveries_by_id=all_deliveries_map,
            scopes_by_id=scopes_by_id,
        )

    @staticmethod
    def _row_to_delivery(r: dict) -> DeliveryRecord:
        return DeliveryRecord(
            delivery_id=r["delivery_id"],
            scope_id=r["scope_id"],
            delivery_date=date.fromisoformat(r["delivery_date"]),
            impressions=r["impressions"],
            clicks=r["clicks"],
            interactions=r["interactions"],
            video_starts=r["video_starts"],
            spend_usd=Decimal(str(r["spend_usd"])),
            ad_id=r["ad_id"],
        )

    @staticmethod
    def _row_to_creative(r: dict) -> CreativeAsset:
        raw_path = (r["media_path"] or "").strip()
        paths = tuple(p.strip() for p in raw_path.splitlines() if p.strip()) if raw_path else ()
        return CreativeAsset(
            ad_id=r["ad_id"],
            campaign_id=r["campaign_id"],
            ad_copy=r["ad_copy"],
            cta=r["cta"],
            media_paths=paths,
            ad_source=r["ad_source"],
            brand=r["brand"],
        )
