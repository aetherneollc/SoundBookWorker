#!/usr/bin/env python3
"""Genuine Multimodal Vision QC: compares rendered keyframes against user reference images."""

from __future__ import annotations

import base64
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "asset_pipeline") not in sys.path:
    sys.path.insert(0, str(ROOT / "asset_pipeline"))

from providers import gemini_client, siliconflow_client  # noqa: E402

REF_IMAGES = [
    Path(r"C:/Users/Hero1/.gemini/antigravity/brain/9f59a12b-c7f7-48cd-b779-b3ffb55a1aed/.user_uploaded/media_1796352685994_2e93b61d.jpg"),
    Path(r"C:/Users/Hero1/.gemini/antigravity/brain/9f59a12b-c7f7-48cd-b779-b3ffb55a1aed/.user_uploaded/media_1796352701978_728f6853.jpg"),
]

VISION_PROMPT = """You are a strict pixel-art animation director.
The first 2 images are the user's aesthetic reference bars (rich hand-crafted 16-bit pixel backgrounds, atmospheric depth, unified pixel grid, expressive readable characters and motorcycles).
The final image is a contact sheet / keyframe strip from our rendered output.
Evaluate the rendered output honestly and strictly (do NOT inflate scores). Return ONLY valid JSON with keys:
{
  "background_art": <float 0-10>,
  "character_vehicle_art": <float 0-10>,
  "combat_impact": <float 0-10>,
  "perspective_grounding": <float 0-10>,
  "overall_score": <float 0-10>,
  "issues_found": [<short concrete defect strings if any>]
}"""


def _b64_png(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode("ascii")


def _call_gemini_vision(images: list[Path]) -> dict:
    key = gemini_client.load_gemini_key()
    url, headers, _ = gemini_client.build_endpoint(model="gemini-2.5-flash", api_key=key)
    parts = [
        {"inlineData": {"mimeType": "image/jpeg" if p.suffix.lower() in (".jpg", ".jpeg") else "image/png", "data": _b64_png(p)}}
        for p in images
    ]
    parts.append({"text": VISION_PROMPT})
    payload = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
    }
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=60) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    txt = body["candidates"][0]["content"]["parts"][0]["text"]
    result = json.loads(txt)
    result["provider"] = "gemini-2.5-flash"
    return result


def _call_siliconflow_vlm(images: list[Path]) -> dict:
    import time
    keys = siliconflow_client.load_keys()
    if not keys:
        raise RuntimeError("No ModelHub API key available for Vision QC (set MODELHUB_API_KEY)")
    chat_url = f"{siliconflow_client.load_base_url()}/chat/completions"
    content: list[dict] = []
    for p in images:
        mime = "image/jpeg" if p.suffix.lower() in (".jpg", ".jpeg") else "image/png"
        content.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{_b64_png(p)}"}})
    content.append({"type": "text", "text": VISION_PROMPT})
    last_err: Exception | None = None
    model_id = "auto/multimodal-free"
    for key in keys[:2]:
        payload = {
            "model": model_id,
            "messages": [{"role": "user", "content": content}],
            "temperature": 0.2,
            "max_tokens": 512,
            "enable_thinking": False,
            "response_format": {"type": "json_object"},
        }
        req = urllib.request.Request(
            chat_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                used_model = resp.headers.get("x-modelhub-model") or model_id
                body = json.loads(resp.read().decode("utf-8"))
            raw = body["choices"][0]["message"]["content"].strip()
            if raw.startswith("```"):
                raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()
            result = json.loads(raw)
            result["provider"] = used_model
            return result
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last_err = exc
            time.sleep(0.5)
    raise RuntimeError(f"Vision QC unavailable via ModelHub {model_id}: {last_err}")


def evaluate_image(target_image: Path) -> dict:
    imgs = [p for p in REF_IMAGES if p.is_file()] + [target_image]
    try:
        return _call_gemini_vision(imgs)
    except Exception as exc:
        print(f"[warn] Gemini Vision QC fallback ({type(exc).__name__}): trying SiliconFlow VLM")
        return _call_siliconflow_vlm(imgs)


if __name__ == "__main__":
    target = Path(sys.argv[1])
    print(json.dumps(evaluate_image(target), ensure_ascii=False, indent=2))
