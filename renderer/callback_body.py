#!/usr/bin/env python3
"""Print the JSON body of the render callback.

    python renderer/callback_body.py succeeded|failed

JOB_ID names the job; OUTPUT_KEY the film when it succeeded. Characters made for this film
(pixel_cast_report.json, written by renderer/pixel_cast.py) are reported either way: they are
paid for and already in the store, so the panel should know them even when the render failed.
A failed pixel render says why: the pixel steps copy what they write to stderr into
pixel_error.log, and its last lines (the error itself) go into the callback's `error`.
When Offline QC wrote qc_issues.json, a failed callback also carries `qc_issues`:
a short list of {shot_id, scene_index, beat_index, code, detail}.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def reason(log: Path = Path("pixel_error.log")) -> str:
    """Why a pixel step failed: the end of what it wrote to stderr."""
    try:
        lines = [line.strip() for line in log.read_text(encoding="utf-8", errors="replace").splitlines()]
    except OSError:
        return ""
    return " | ".join([line for line in lines if line][-3:])[-600:]


# A callback has to stay small enough for the panel to accept. Details are cut
# before whole issues are dropped.
MAX_QC_ISSUES = 80
MAX_QC_DETAIL = 360
MAX_QC_BYTES = 32_000


def body(
    status: str,
    report: Path = Path("pixel_cast_report.json"),
    log: Path = Path("pixel_error.log"),
    *,
    qc_issues: Path = Path("qc_issues.json"),
) -> dict:
    out: dict = {"job_id": os.environ.get("JOB_ID", ""), "status": status}
    if status == "succeeded":
        out["output_key"] = os.environ.get("OUTPUT_KEY", "")
    else:
        why = reason(log)
        out["error"] = f"pixel render failed: {why}" if why else "workflow failed; inspect GitHub Actions logs"
        issues = load_qc_issues(qc_issues)
        if issues is not None:
            out["qc_issues"] = issues
    try:
        made = json.loads(report.read_text(encoding="utf-8")).get("made") or []
    except (OSError, ValueError):
        made = []
    if made:
        out["pixel_characters"] = made
    return out


def load_qc_issues(path: Path = Path("qc_issues.json")) -> list | None:
    """The structured QC issues on disk, or None when that file is not there.

    A file that exists but is not JSON is ignored so a failed callback can
    still be posted. Each item is reduced to the five fields the panel reads.
    """
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(raw, dict):
        for key in ("qc_issues", "structured_issues", "blockers", "issues"):
            if isinstance(raw.get(key), list):
                raw = raw[key]
                break
        else:
            return None
    if not isinstance(raw, list):
        return None
    items = [_qc_issue(item) for item in raw[:MAX_QC_ISSUES]]
    while items and len(json.dumps(items, ensure_ascii=False).encode("utf-8")) > MAX_QC_BYTES:
        items.pop()
    return items


def _qc_issue(item) -> dict:
    if not isinstance(item, dict):
        return {
            "shot_id": "",
            "scene_index": 0,
            "beat_index": 0,
            "code": "offline_qc",
            "detail": _detail(item),
        }
    return {
        "shot_id": str(item.get("shot_id") or item.get("shot") or ""),
        "scene_index": _index(item.get("scene_index")),
        "beat_index": _index(item.get("beat_index")),
        "code": str(item.get("code") or "offline_qc"),
        "detail": _detail(item.get("detail") or item.get("message") or ""),
    }


def _index(value) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return 0
    return 0


def _detail(value) -> str:
    text = str(value if value is not None else "").strip()
    if len(text) <= MAX_QC_DETAIL:
        return text
    return text[: MAX_QC_DETAIL - 1] + "…"


if __name__ == "__main__":
    print(json.dumps(body(sys.argv[1] if len(sys.argv) > 1 else "failed"), ensure_ascii=False))
