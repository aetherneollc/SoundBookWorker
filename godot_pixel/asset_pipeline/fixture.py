"""Original miniature investigator strip for offline intake and Godot verification."""

import io
import zipfile

from PIL import Image, ImageDraw


LICENSE = b"SoundStoryWriter project-original investigator fixture.\n"
ACTION_NAMES = ("idle", "walk", "turn", "reach", "use", "react")
PROFILE = {
    "grid": [18, 18],
    "spacing": [1, 1],
    "margin": [0, 0],
    "actions": {
        "idle": {"frames": [0], "fps": 6, "loop": True},
        "walk": {"frames": [1, 2], "fps": 8, "loop": True},
        "turn": {"frames": [3], "fps": 8, "loop": False},
        "reach": {"frames": [4, 5], "fps": 8, "loop": False},
        "use": {"frames": [5], "fps": 8, "loop": False},
        "react": {"frames": [6], "fps": 6, "loop": False},
    },
    "anchors": {
        "feet": [[9, 17]] * 7,
        "hand": [[12, 12], [13, 11], [11, 12], [9, 12], [14, 9], [16, 8], [13, 8]],
    },
}


def fixture_archive() -> bytes:
    palette = {
        "outline": "#23263a",
        "hair": "#4f3c53",
        "hair_light": "#7a5562",
        "face": "#efb58e",
        "jacket": "#b96960",
        "jacket_light": "#e69b77",
        "belt": "#5b4658",
        "pants": "#48455d",
        "boot": "#35374e",
    }
    strip = Image.new("RGBA", (18 * 7 + 6, 18))
    for frame in range(7):
        character = Image.new("RGBA", (18, 18))
        draw = ImageDraw.Draw(character)
        color = palette.__getitem__
        draw.polygon([(6, 2), (10, 2), (12, 4), (12, 8), (11, 9), (12, 10), (12, 14),
                      (11, 17), (7, 17), (6, 14), (5, 12), (6, 9), (5, 6), (5, 4)], fill=color("outline"))
        draw.rectangle((6, 3, 10, 5), fill=color("hair"))
        draw.line((7, 3, 9, 3), fill=color("hair_light"))
        draw.polygon([(7, 5), (10, 5), (11, 6), (11, 8), (8, 8), (7, 7)], fill=color("face"))
        draw.point((10 if frame != 3 else 8, 6), fill=color("outline"))
        draw.polygon([(7, 9), (10, 9), (11, 11), (11, 13), (7, 13), (6, 11)], fill=color("jacket"))
        draw.line((7, 10, 7, 12), fill=color("jacket_light"))
        draw.line((7, 13, 11, 13), fill=color("belt"))
        for leg, shift in [(8, -1 if frame == 1 else 1 if frame == 2 else 0),
                           (10, 1 if frame == 1 else -1 if frame == 2 else 0)]:
            draw.line((leg, 14, leg + shift, 16), fill=color("pants"), width=2)
            draw.line((leg + shift, 17, leg + shift + 1, 17), fill=color("boot"))
        hand_x, hand_y = PROFILE["anchors"]["hand"][frame]
        draw.line((10, 10, hand_x, hand_y), fill=color("outline"), width=3)
        draw.line((10, 10, hand_x, hand_y), fill=color("jacket"), width=1)
        draw.point((hand_x, hand_y), fill=color("face"))
        strip.paste(character, (frame * 19, 0))
    png = io.BytesIO()
    strip.save(png, format="PNG")
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, mode="w", compression=zipfile.ZIP_STORED) as bundle:
        bundle.writestr(zipfile.ZipInfo("sprites/investigator.png"), png.getvalue())
        bundle.writestr(zipfile.ZipInfo("LICENSE.txt"), LICENSE)
    return archive.getvalue()
