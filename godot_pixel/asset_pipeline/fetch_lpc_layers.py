#!/usr/bin/env python3
"""Download commercial-friendly (OGA-BY 3.0 / CC0 / CC-BY(-SA) / GPL) LPC spritesheet layers.

Every layer is checked against ``CREDITS.csv`` before download: a layer is fetched only if each of its
credit rows offers at least one license from ``ALLOWED_LICENSES`` and none mention a restricted
(non-commercial / no-derivatives) term.
"""

from __future__ import annotations

import csv
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "asset_pipeline" / ".cache" / "opensource_lpc"
BASE = "https://raw.githubusercontent.com/LiberatedPixelCup/Universal-LPC-Spritesheet-Character-Generator/master"

# Actions supported by LPC sheets (each PNG has 4 rows: 0=back, 1=left, 2=front, 3=right, 64x64 cells)
ANIMATIONS = ["idle", "walk", "run", "slash", "shoot", "hurt", "sit", "thrust"]

ALLOWED_LICENSES = ("OGA-BY 3.0", "CC-BY-SA 3.0", "CC-BY-SA 4.0", "CC-BY 3.0", "CC-BY 4.0", "CC0", "GPL 2.0", "GPL 3.0")
RESTRICTED_TERMS = ("-NC", "-ND", "NonCommercial", "NoDerivatives", "proprietary")

LAYERS = [
    # Bodies & Heads
    "body/bodies/male",
    "body/bodies/female",
    "head/heads/human/male",
    "head/heads/human/female",
    # Hair & Eyes (CC0)
    "hair/bob/adult",
    "hair/parted/adult",
    # Torso / Armor / Coats
    "torso/armour/plate/male",
    "torso/armour/leather/male",
    "torso/armour/legion/male",
    "torso/clothes/longsleeve/longsleeve/male",
    "torso/clothes/longsleeve/longsleeve/female",
    # Chinese armor bases: split armored skirts (甲裙/马裙), shoulder guards (护肩), gloves
    "legs/skirts/legion/male",
    "shoulders/pauldrons/male",
    "arms/hands/gloves/male",
    # Legs & Boots
    "legs/pants/male",
    "legs/pants/thin",
    "feet/boots/basic/male",
    "feet/boots/basic/thin",
    # Hats / Helmets / Masks
    "hat/helmet/armet_simple/adult",
    "hat/helmet/kettle/adult",
    "hat/cloth/hood/adult",
    "facial/glasses/shades/adult",
    "facial/masks/plain/adult",
]


def _layer_rows(credits_rows: dict[str, dict], layer: str) -> list[dict]:
    prefix = layer.rstrip("/") + "/"
    return [row for fn, row in credits_rows.items() if fn.startswith(prefix) and "/" not in fn[len(prefix):]]


def license_ok(rows: list[dict]) -> bool:
    if not rows:
        return False
    for row in rows:
        tokens = [t.strip() for t in row.get("licenses", "").split(",") if t.strip()]
        if any(term in t for t in tokens for term in RESTRICTED_TERMS):
            return False
        if not any(t.startswith(allowed) for t in tokens for allowed in ALLOWED_LICENSES):
            return False
    return True


def main() -> None:
    credits_rows: dict[str, dict] = {}
    with (CACHE / "CREDITS.csv").open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            credits_rows[row["filename"]] = row

    downloaded = 0
    skipped: list[str] = []
    for layer in LAYERS:
        rows = _layer_rows(credits_rows, layer)
        if not license_ok(rows):
            skipped.append(layer)
            continue
        available = {Path(r["filename"]).name for r in rows}
        for anim in ANIMATIONS:
            if f"{anim}.png" not in available:
                continue
            rel = f"{layer}/{anim}.png"
            dst = CACHE / "spritesheets" / rel
            if dst.is_file():
                continue
            url = f"{BASE}/spritesheets/{rel}"
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "soundbook-lpc-fetcher/1.0"})
                with urllib.request.urlopen(req, timeout=20) as resp:
                    data = resp.read()
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(data)
                downloaded += 1
            except Exception as error:  # network hiccups are non-fatal; cached layers stay usable
                print(f"warn: {rel}: {error}")
    print(f"Downloaded {downloaded} new LPC layer sheets into {CACHE / 'spritesheets'}")
    if skipped:
        print("Skipped (no commercial-friendly credit rows): " + ", ".join(skipped))


if __name__ == "__main__":
    main()
