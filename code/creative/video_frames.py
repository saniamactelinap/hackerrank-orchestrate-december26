"""Reproducible OpenCV video frame extraction aligned with video_segment_metrics."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import cv2
import numpy as np

from code.schemas import VideoSegmentMetric


@dataclass(frozen=True)
class ExtractedFrame:
    path: Path
    frame_index: int
    timestamp_ms: int
    label: str
    aligned_segment_ids: tuple[str, ...] = ()


def extract_video_frames(
    video_path: Path,
    output_dir: Path,
    *,
    video_segments: Sequence[VideoSegmentMetric] = (),
    max_frames: int = 8,
    min_frame_diff: float = 2.0,
) -> list[ExtractedFrame]:
    """Extract timestamped representative keyframes from an MP4 without modifying the source."""
    if not video_path.is_file():
        raise FileNotFoundError(f"Video file not found: {video_path}")

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"Failed to open video stream: {video_path}")

    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if fps <= 0 or total_frames <= 0:
            return []
        duration_ms = int((total_frames / fps) * 1000)

        # Build candidate timestamps: segment midpoints/starts + uniform coverage
        candidate_ts: dict[int, list[str]] = {}
        for seg in video_segments:
            mid = min(max(0, (seg.segment_start_ms + seg.segment_end_ms) // 2), max(0, duration_ms - 50))
            candidate_ts.setdefault(mid, []).append(seg.segment_report_id)
            start = min(max(0, seg.segment_start_ms), max(0, duration_ms - 50))
            candidate_ts.setdefault(start, []).append(seg.segment_report_id)

        uniform_count = max(3, min(max_frames, 6))
        if duration_ms > 0:
            for i in range(uniform_count):
                ts = int((i * (duration_ms - 50)) / max(1, uniform_count - 1))
                candidate_ts.setdefault(ts, [])

        # Convert timestamps to unique frame indices sorted chronologically
        seen_frames: dict[int, tuple[int, tuple[str, ...]]] = {}
        for ts_ms, seg_ids in sorted(candidate_ts.items()):
            fidx = min(total_frames - 1, max(0, int(round((ts_ms / 1000.0) * fps))))
            if fidx not in seen_frames:
                seen_frames[fidx] = (ts_ms, tuple(sorted(set(seg_ids))))
            elif seg_ids:
                prev_ts, prev_sids = seen_frames[fidx]
                seen_frames[fidx] = (prev_ts, tuple(sorted(set(prev_sids) | set(seg_ids))))

        output_dir.mkdir(parents=True, exist_ok=True)
        extracted: list[ExtractedFrame] = []
        last_gray: np.ndarray | None = None
        seen_seg_ids: set[str] = set()

        for fidx in sorted(seen_frames.keys()):
            if len(extracted) >= max_frames:
                break
            ts_ms, seg_ids = seen_frames[fidx]
            cap.set(cv2.CAP_PROP_POS_FRAMES, fidx)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue

            gray = cv2.cvtColor(cv2.resize(frame, (160, 160)), cv2.COLOR_BGR2GRAY)
            has_unseen_seg = any(sid not in seen_seg_ids for sid in seg_ids)
            if last_gray is not None and not has_unseen_seg:
                diff = float(np.mean(np.abs(frame_diff := (gray.astype(np.float32) - last_gray.astype(np.float32)))))
                del frame_diff
                if diff < min_frame_diff:
                    continue

            out_path = output_dir / f"frame_{fidx:05d}_{ts_ms}ms.jpg"
            cv2.imwrite(str(out_path), frame)
            last_gray = gray
            seen_seg_ids.update(seg_ids)
            seg_note = f" (segments: {','.join(seg_ids)})" if seg_ids else ""
            extracted.append(
                ExtractedFrame(
                    path=out_path,
                    frame_index=fidx,
                    timestamp_ms=ts_ms,
                    label=f"Frame {fidx} at {ts_ms}ms{seg_note}",
                    aligned_segment_ids=seg_ids,
                )
            )
        return extracted
    finally:
        cap.release()
