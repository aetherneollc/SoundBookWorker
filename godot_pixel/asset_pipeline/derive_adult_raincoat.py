"""Derive a taller adult silhouette from the authored raincoat sprite sheet.

The source sheet is never modified. Every action and direction uses the same
piecewise vertical mapping, so poses and hand/seat anchors stay in sync.
"""

import copy
import json
import shutil
from pathlib import Path

from PIL import Image


CELL = (72, 96)
SOURCE_SEAM = 34
TARGET_SEAM = 22
HEAD_SCALE_X = 0.80


def map_y(value: int) -> int:
    if value <= SOURCE_SEAM:
        return round(value * TARGET_SEAM / SOURCE_SEAM)
    return round(TARGET_SEAM + (value - SOURCE_SEAM) * (95 - TARGET_SEAM) / (95 - SOURCE_SEAM))


def transform_cell(cell: Image.Image) -> Image.Image:
    result = Image.new("RGBA", CELL)
    body = cell.crop((0, SOURCE_SEAM, 72, 96)).resize((72, 96 - TARGET_SEAM), Image.Resampling.NEAREST)
    result.alpha_composite(body, (0, TARGET_SEAM))
    head = cell.crop((0, 0, 72, SOURCE_SEAM))
    head = head.resize((round(72 * HEAD_SCALE_X), TARGET_SEAM), Image.Resampling.NEAREST)
    result.alpha_composite(head, ((72 - head.width) // 2, 0))
    return result


def derive(source: Path, destination: Path) -> None:
    source = source.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    original = Image.open(source / "sheet.png").convert("RGBA")
    assert original.width % CELL[0] == 0 and original.height % CELL[1] == 0
    columns, rows = original.width // CELL[0], original.height // CELL[1]
    sheet = Image.new("RGBA", original.size)
    for row in range(rows):
        for column in range(columns):
            x, y = column * CELL[0], row * CELL[1]
            sheet.alpha_composite(transform_cell(original.crop((x, y, x + 72, y + 96))), (x, y))
    sheet.save(destination / "sheet.png")
    sheet.resize((sheet.width * 2, sheet.height * 2), Image.Resampling.NEAREST).save(destination / "preview.png")

    document = copy.deepcopy(json.loads((source / "character.json").read_text(encoding="utf-8")))
    document["char_id"] = "lin_raincoat_adult"
    document["name"] = "Lin (adult proportion)"
    document["height_px"] = 93
    document["tags"] = [*document.get("tags", []), "adult proportions"]
    for action in document["actions"].values():
        for owner in [action, *action.get("directions", {}).values()]:
            for anchor in ("hand", "saddle"):
                for point in owner.get(anchor, []):
                    point[1] = map_y(point[1])
                    if point[1] <= TARGET_SEAM:
                        point[0] = round(36 + (point[0] - 36) * HEAD_SCALE_X)
    (destination / "character.json").write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for name in ("palette.json",):
        if (source / name).is_file():
            shutil.copyfile(source / name, destination / name)
    provenance = json.loads((source / "source.json").read_text(encoding="utf-8"))
    provenance["origin"] = "derived-from-user-provided"
    provenance["transform"] = f"Head 80% width, rows 0..{SOURCE_SEAM} mapped to 0..{TARGET_SEAM}; original authored pixels retained."
    (destination / "source.json").write_text(json.dumps(provenance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1] / "library" / "characters"
    derive(root / "lin_raincoat", root / "lin_raincoat_adult")
