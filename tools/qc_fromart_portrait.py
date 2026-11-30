#!/usr/bin/env python3
"""Check the geometry and persistent black bars of an encoded FromArt short."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np


EDGES = ("top", "bottom", "left", "right")


def matte_width(rows: np.ndarray) -> int:
    """Count edge rows with a near-black matte and a distinct inner boundary."""
    limit = max(1, round(len(rows) * .46))
    dark = np.mean(rows[:limit] <= 16, axis=1) >= .98
    clear = np.flatnonzero(~dark)
    if not len(clear):
        return 0
    width = int(clear[0])
    if width < max(3, round(len(rows) * .016)):
        return 0

    # A dark scene can have a shadow at an edge. A matte ends at a hard,
    # frame-spanning boundary, with substantially more variation just inside.
    beyond = rows[width:width + max(3, round(len(rows) * .018))]
    if np.count_nonzero(beyond > 29) < beyond.size * .18:
        return 0
    return width


def matte_edges(frame: np.ndarray) -> dict[str, float]:
    height, width = frame.shape[:2]
    reduced = cv2.resize(frame, (min(width, 360), min(height, 640)), interpolation=cv2.INTER_AREA)
    value = np.max(reduced, axis=2)
    candidates = (value, value[::-1], value.T, value.T[::-1])
    return {
        edge: round(100 * thickness / rows.shape[0], 2)
        for edge, rows in zip(EDGES, candidates)
        if (thickness := matte_width(rows))
    }


def inspect(video_path: Path, width: int, height: int) -> dict:
    if width <= 0 or height <= 0 or width * 16 != height * 9:
        raise ValueError(f"FromArt short must request 9:16, got {width}x{height}")

    capture = cv2.VideoCapture(str(video_path))
    try:
        if not capture.isOpened():
            raise ValueError(f"Cannot decode {video_path.name}")
        actual_width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        actual_height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        if (actual_width, actual_height) != (width, height):
            raise ValueError(f"Expected {width}x{height}, got {actual_width}x{actual_height}")

        sar_num = int(capture.get(cv2.CAP_PROP_SAR_NUM))
        sar_den = int(capture.get(cv2.CAP_PROP_SAR_DEN))
        if sar_num > 0 and sar_den > 0 and sar_num != sar_den:
            raise ValueError(f"FromArt short requires square pixels, got SAR {sar_num}:{sar_den}")
        fps = capture.get(cv2.CAP_PROP_FPS)
        frames = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        if fps <= 0 or frames <= 0:
            raise ValueError("Encoded video has no usable timing information")

        stride = max(1, round(fps / 4))
        sampled = 0
        streak = {edge: [] for edge in EDGES}
        for index in range(0, frames, stride):
            capture.set(cv2.CAP_PROP_POS_FRAMES, index)
            ok, frame = capture.read()
            if not ok:
                raise ValueError(f"Cannot decode frame {index} of {video_path.name}")
            sampled += 1
            edges = matte_edges(frame)
            for edge in EDGES:
                thickness = edges.get(edge)
                if thickness is None:
                    streak[edge].clear()
                    continue
                streak[edge].append((index, thickness))
                if len(streak[edge]) >= 3:
                    start = streak[edge][0][0] / fps
                    end = index / fps
                    raise ValueError(
                        f"Persistent {edge} black bar ({thickness:.1f}% of the frame) "
                        f"between {start:.2f}s and {end:.2f}s"
                    )
        return {"width": width, "height": height, "fps": fps, "frames": frames, "sampled_frames": sampled}
    finally:
        capture.release()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("video", type=Path)
    args = parser.parse_args()
    document = json.loads(args.manifest.read_text(encoding="utf-8-sig"))
    export = document.get("fromart_export") or {}
    if document.get("variant") != "life" or export.get("cut") != "short":
        return
    try:
        print("FromArt portrait QC:", json.dumps(inspect(args.video, int(document["width"]), int(document["height"]))))
    except ValueError as error:
        parser.exit(1, f"FromArt portrait QC: {error}\n")


if __name__ == "__main__":
    main()
