"""Measure staged video, without counting a camera pan as character animation.

Run python qc/performance_audit.py film.mp4 [--stage stage.json] [--out audit.json].
Requires OpenCV and NumPy. Review hints only: weather, lighting and effects also
produce residual motion. Scale is a background registration estimate between
shot midpoints; disjoint views and low-texture images yield null.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np


def _fit(src, dst, shape):
    if len(src) < 12:
        return None
    matrix, mask = cv2.estimateAffinePartial2D(src, dst, ransacReprojThreshold=2)
    if matrix is None or mask.sum() < max(10, len(src) * .45):
        return None
    # A small moving sprite cannot establish global camera motion.
    coverage = np.ptp(src[mask.ravel() == 1], axis=0)
    if min(coverage / np.array(shape[::-1])) < .28:
        return None
    return matrix


def scale_ratio(prev, curr):
    detector = cv2.SIFT_create(nfeatures=700)
    a, da = detector.detectAndCompute(prev, None)
    b, db = detector.detectAndCompute(curr, None)
    if da is None or db is None or len(db) < 2:
        return None
    matches = [m for m, n in cv2.BFMatcher().knnMatch(da, db, k=2)
               if m.distance < .73 * n.distance]
    src = np.float32([a[m.queryIdx].pt for m in matches])
    dst = np.float32([b[m.trainIdx].pt for m in matches])
    matrix = _fit(src, dst, curr.shape)
    if matrix is None:
        return None
    return round(float(np.linalg.norm(matrix[0, :2])), 3)


def motion(prev, curr):
    """Return raw and camera-compensated changed fractions; unknown is None."""
    def changed(a, b):
        return float(np.mean(cv2.absdiff(a, b) > 30))

    raw = changed(prev, curr)
    if raw == 0:
        return raw, 0.
    points = cv2.goodFeaturesToTrack(prev, 160, .01, 6)
    if points is None:
        return raw, None
    dest, status, _ = cv2.calcOpticalFlowPyrLK(prev, curr, points, None)
    ok = status.ravel() == 1
    matrix = _fit(points[ok, 0], dest[ok, 0], curr.shape)
    if matrix is None:
        return raw, None
    size = curr.shape[::-1]
    valid = cv2.warpAffine(np.full_like(prev, 255), matrix, size) == 255
    if valid.mean() < .65:
        return raw, None
    registered = cv2.warpAffine(prev, matrix, size)
    return raw, changed(registered[valid], curr[valid])


def _sample(frame):
    h, w = frame.shape[:2]
    # Ignore captions at the foot and most title overlays at the top.
    crop = frame[int(h * .08):int(h * .85)]
    return cv2.cvtColor(cv2.resize(crop, (480, round(480 * len(crop) / w)),
                                   interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)


def audit(video, stage):
    capture = cv2.VideoCapture(str(video))
    try:
        if not capture.isOpened():
            raise ValueError(f"Cannot open {video}")
        fps = float(stage["fps"])
        if fps <= 0 or abs(capture.get(cv2.CAP_PROP_FPS) - fps) > .05:
            raise ValueError("Video and stage FPS disagree")
        step = max(1, round(fps / 6))
        cursor = 0
        rows = []
        last_mid = last_scene = None
        for shot in stage["shots"]:
            start, end = shot["start_frame"], shot["end_frame"]
            if start < cursor or end <= start:
                raise ValueError(f"Invalid frame range for {shot['id']}")
            midpoint = (start + end) // 2
            prev = mid = None
            residuals = []
            run = longest = comparisons = 0
            hold_start = None
            while cursor < end:
                i = cursor
                cursor += 1
                if not capture.grab():
                    raise ValueError(f"Video ends before stage frame {i}")
                if i < start or shot.get("is_credits"):
                    continue
                if i != midpoint and (i - start) % step:
                    continue
                ok, frame = capture.retrieve()
                if not ok:
                    raise ValueError(f"Cannot decode frame {i}")
                gray = _sample(frame)
                if i == midpoint:
                    mid = gray
                if (i - start) % step:
                    continue
                if prev is not None:
                    raw, residual = motion(prev, gray)
                    comparisons += 1
                    run = run + step if raw < .002 else 0
                    if run > longest:
                        longest = run
                        hold_start = round((i - run) / fps, 3)
                    if residual is not None:
                        residuals.append(residual)
                prev = gray
            if shot.get("is_credits"):
                last_mid = None
                continue
            scene = shot.get("scene_id")
            ratio = None
            if last_mid is not None and last_scene == scene:
                ratio = scale_ratio(last_mid, mid)
            last_mid, last_scene = mid, scene
            rows.append({
                "id": shot["id"], "start_s": round(start / fps, 3),
                "longest_still_s": round(longest / fps, 3), "still_start_s": hold_start,
                "scale_vs_previous": ratio,
                "motion_pairs": len(residuals), "sample_pairs": comparisons,
                "residual_motion_pct_p90": round(float(np.percentile(residuals, 90)) * 100, 3)
                if residuals else None,
            })
        if not rows:
            raise ValueError("No non-credit shots")
        ratios = [r["scale_vs_previous"] for r in rows if r["scale_vs_previous"] is not None]
        return {"summary": {
            "shots": len(rows), "sample_step_frames": step,
            "matched_transitions": len(ratios),
            "scale_changes_15pct": sum(x >= 1.15 or x <= 1/1.15 for x in ratios),
            "still_2s": [r["id"] for r in rows if r["longest_still_s"] >= 2],
        }, "shots": rows}
    finally:
        capture.release()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("--stage", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    stage_path = args.stage or args.video.with_name("stage.json")
    report = audit(args.video, json.loads(stage_path.read_text(encoding="utf-8-sig")))
    if args.out:
        if args.out.resolve() in {args.video.resolve(), stage_path.resolve()}:
            parser.error("--out must differ from the input video and stage")
        args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report["summary"]))
    else:
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
