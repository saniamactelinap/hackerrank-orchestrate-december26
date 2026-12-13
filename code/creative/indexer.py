"""Reproducible creative asset indexing over ads.sqlite and dataset/media/."""

from __future__ import annotations

import collections
import hashlib
import json
import os
from pathlib import Path

import cv2
from PIL import Image

from code.config import DatasetPaths
from code.data import ReadOnlySQLiteStore

from .models import AdMediaLink, CreativeManifest, MediaAssetMetadata, MediaType

_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
_VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv"}


def compute_file_sha256(path: Path) -> str:
    """Compute SHA-256 hex digest of a media file in read-only binary mode."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _infer_media_type(rel_path: str) -> MediaType:
    ext = Path(rel_path).suffix.lower()
    if ext in _IMAGE_EXTS:
        return MediaType.IMAGE
    if ext in _VIDEO_EXTS:
        return MediaType.VIDEO
    raise ValueError(f"Unsupported media extension for {rel_path}")


def index_media_file(
    dataset_dir: Path,
    relative_path: str,
    referenced_by_ad_ids: tuple[str, ...] = (),
) -> MediaAssetMetadata:
    """Extract read-only metadata, hash, and dimensions/duration for one media file."""
    full_path = dataset_dir / relative_path
    mtype = _infer_media_type(relative_path)
    if not full_path.is_file():
        return MediaAssetMetadata(
            relative_path=relative_path,
            media_type=mtype,
            file_exists=False,
            sha256=None,
            size_bytes=None,
            width=None,
            height=None,
            format_name=None,
            referenced_by_ad_ids=referenced_by_ad_ids,
        )

    sha256 = compute_file_sha256(full_path)
    size_bytes = full_path.stat().st_size

    if mtype == MediaType.IMAGE:
        with Image.open(full_path) as im:
            width, height = im.size
            fmt = im.format or full_path.suffix.lstrip(".").upper()
        return MediaAssetMetadata(
            relative_path=relative_path,
            media_type=mtype,
            file_exists=True,
            sha256=sha256,
            size_bytes=size_bytes,
            width=width,
            height=height,
            format_name=fmt,
            referenced_by_ad_ids=referenced_by_ad_ids,
        )

    cap = cv2.VideoCapture(str(full_path))
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    finally:
        cap.release()
    duration_ms = int(round((frame_count / fps) * 1000)) if fps > 0 else None
    return MediaAssetMetadata(
        relative_path=relative_path,
        media_type=mtype,
        file_exists=True,
        sha256=sha256,
        size_bytes=size_bytes,
        width=width,
        height=height,
        format_name=full_path.suffix.lstrip(".").upper(),
        duration_ms=duration_ms,
        fps=round(fps, 3) if fps > 0 else None,
        frame_count=frame_count,
        referenced_by_ad_ids=referenced_by_ad_ids,
    )


def build_creative_manifest(paths: DatasetPaths) -> CreativeManifest:
    """Index all ads and referenced/disk media assets without modifying any media files."""
    ads_store = ReadOnlySQLiteStore(paths.ads_db)
    ad_rows = ads_store.fetch_all(
        "SELECT ad_id, campaign_id, media_path, ad_source, brand FROM ads ORDER BY ad_id"
    )

    refs_by_path: dict[str, list[str]] = collections.defaultdict(list)
    ad_links: dict[str, AdMediaLink] = {}
    carousel_count = 0
    text_only_count = 0
    missing_paths: set[str] = set()

    for r in ad_rows:
        raw = (r["media_path"] or "").strip()
        rel_paths = tuple(p.strip() for p in raw.splitlines() if p.strip()) if raw else ()
        if not rel_paths:
            text_only_count += 1
            mtype = MediaType.TEXT_ONLY
        else:
            types = {_infer_media_type(p) for p in rel_paths}
            mtype = next(iter(types)) if len(types) == 1 else MediaType.IMAGE
            if len(rel_paths) > 1:
                carousel_count += 1

        ad_missing: list[str] = []
        for p in rel_paths:
            refs_by_path[p].append(r["ad_id"])
            if not (paths.dataset_dir / p).is_file():
                ad_missing.append(p)
                missing_paths.add(p)

        ad_links[r["ad_id"]] = AdMediaLink(
            ad_id=r["ad_id"],
            campaign_id=r["campaign_id"],
            ad_source=r["ad_source"],
            brand=r["brand"],
            media_type=mtype,
            is_carousel=len(rel_paths) > 1,
            relative_paths=rel_paths,
            missing_paths=tuple(ad_missing),
        )

    disk_paths: set[str] = set()
    if paths.media_dir.is_dir():
        for root, _, files in os.walk(paths.media_dir):
            for fn in files:
                full = Path(root) / fn
                rel = full.relative_to(paths.dataset_dir).as_posix()
                disk_paths.add(rel)

    all_asset_paths = sorted(set(refs_by_path.keys()) | disk_paths)
    assets: dict[str, MediaAssetMetadata] = {}
    img_count = 0
    vid_count = 0
    for p in all_asset_paths:
        meta = index_media_file(
            paths.dataset_dir,
            p,
            referenced_by_ad_ids=tuple(sorted(refs_by_path.get(p, ()))),
        )
        assets[p] = meta
        if meta.media_type == MediaType.IMAGE:
            img_count += 1
        elif meta.media_type == MediaType.VIDEO:
            vid_count += 1

    unreferenced = tuple(sorted(disk_paths - set(refs_by_path.keys())))
    return CreativeManifest(
        total_ads=len(ad_rows),
        total_unique_assets=len(assets),
        image_count=img_count,
        video_count=vid_count,
        carousel_ad_count=carousel_count,
        text_only_ad_count=text_only_count,
        missing_asset_paths=tuple(sorted(missing_paths)),
        unreferenced_disk_paths=unreferenced,
        assets=assets,
        ad_links=ad_links,
    )


def save_creative_manifest(manifest: CreativeManifest, output_path: Path) -> Path:
    """Write reproducible CreativeManifest JSON to disk with deterministic key sorting."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(manifest.to_dict(), indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return output_path
