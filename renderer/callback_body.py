#!/usr/bin/env python3
"""Print the JSON body of the render callback.

    python renderer/callback_body.py succeeded|failed

JOB_ID names the job; OUTPUT_KEY the film when it succeeded. Characters made for this film
(pixel_cast_report.json, written by renderer/pixel_cast.py) are reported either way: they are
paid for and already in the store, so the panel should know them even when the render failed.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def body(status: str, report: Path = Path("pixel_cast_report.json")) -> dict:
    out: dict = {"job_id": os.environ.get("JOB_ID", ""), "status": status}
    if status == "succeeded":
        out["output_key"] = os.environ.get("OUTPUT_KEY", "")
    else:
        out["error"] = "workflow failed; inspect GitHub Actions logs"
    try:
        made = json.loads(report.read_text(encoding="utf-8")).get("made") or []
    except (OSError, ValueError):
        made = []
    if made:
        out["pixel_characters"] = made
    return out


if __name__ == "__main__":
    print(json.dumps(body(sys.argv[1] if len(sys.argv) > 1 else "failed"), ensure_ascii=False))
