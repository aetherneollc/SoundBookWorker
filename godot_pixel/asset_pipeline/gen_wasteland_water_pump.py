"""Build the original two-state West Alley water-pump sprite atlas."""

from pathlib import Path

from PIL import Image, ImageDraw

CELL = (58, 58)
SUPERSAMPLE = 4
FRAMES = 6
DESTINATION = Path(__file__).resolve().parents[1] / "library" / "props" / "wasteland_water_pump" / "sheet.png"


def cell(running_frame: int | None) -> Image.Image:
    factor = SUPERSAMPLE
    image = Image.new("RGBA", (CELL[0] * factor, CELL[1] * factor))
    draw = ImageDraw.Draw(image)

    def box(bounds, color, outline=None):
        draw.rounded_rectangle(tuple(round(value * factor) for value in bounds), radius=factor,
                               fill=color, outline=outline, width=factor)

    def line(points, color, width=1):
        draw.line([(round(x * factor), round(y * factor)) for x, y in points],
                  fill=color, width=round(width * factor), joint="curve")

    def oval(bounds, fill, outline=None):
        draw.ellipse(tuple(round(value * factor) for value in bounds), fill, outline, width=factor)

    # The pump is a patched iron fixture bolted to a ground plate, with a visibly separate tap.
    box((9, 52, 45, 56), "#524638", "#211d18")
    box((16, 38, 34, 53), "#62584a", "#241d16")
    line(((20, 39), (20, 51)), "#988470")
    box((10, 15, 38, 43), "#5c5548", "#231f1a")
    box((13, 17, 35, 40), "#7a6e5a", "#433a2f")
    box((15, 21, 32, 37), "#5d574c", "#4a4236")
    for y in (25, 29, 33):
        line(((18, y), (28, y)), "#36322a")
        line(((18, y + 1), (28, y + 1)), "#827662")
    for x, y in ((14, 18), (34, 18), (14, 38), (34, 38)):
        oval((x, y, x + 2, y + 2), "#a1947a", "#29251f")
    line(((13, 26), (16, 28), (14, 33)), "#9a6445")
    line(((31, 34), (33, 32), (33, 29)), "#9a6445")
    box((18, 9, 33, 16), "#6b6253", "#353026")
    oval((20, 3, 32, 15), "#c5b59a", "#342d24")
    oval((22, 5, 30, 13), "#8d8b7a")
    line(((26, 10), (29, 7) if running_frame is not None else (23, 11)), "#382f28")
    line(((38, 24), (48, 24), (51, 27), (51, 33)), "#322d26", 6)
    line(((38, 23), (48, 23), (50, 26), (50, 32)), "#8e826e", 2.5)
    box((46, 32, 54, 35), "#665e50", "#2d2821")
    box((28, 44, 33, 50), "#393128")
    status = "#b3ca7b" if running_frame is not None else "#b26845"
    oval((29, 45, 32, 48), status)
    if running_frame is not None:
        line(((50, 36), (51, 42), (50, 49)), "#649a98", 2)
        line(((51, 37), (52, 43), (51, 48)), "#adc6b9", 1)
        drop_y = 44 + running_frame % 4 * 2
        oval((48, drop_y, 50, drop_y + 2), "#a5c4be")
        oval((47 - running_frame % 2, 53, 54 + running_frame % 2, 55), "#769b8f")
    import numpy as np
    src = np.asarray(image, dtype=np.float32)
    alpha = src[:, :, 3:4] / 255.0
    premul = np.concatenate([src[:, :, :3] * alpha, src[:, :, 3:4]], axis=2)
    small = np.asarray(
        Image.fromarray(np.clip(np.rint(premul), 0, 255).astype(np.uint8), "RGBA").resize(
            CELL, Image.Resampling.BOX
        ),
        dtype=np.float32,
    )
    a = small[:, :, 3:4] / 255.0
    rgb = np.where(a > 1e-3, small[:, :, :3] / np.maximum(a, 1e-3), 0.0)
    solid = small[:, :, 3] >= 112.0
    out = np.zeros((CELL[1], CELL[0], 4), dtype=np.uint8)
    out[solid, :3] = np.clip(np.rint(rgb[solid]), 0, 255).astype(np.uint8)
    out[solid, 3] = 255
    padded = np.pad(solid, 1, constant_values=False)
    rim = (padded[:-2, 1:-1] | padded[2:, 1:-1] | padded[1:-1, :-2] | padded[1:-1, 2:]) & ~solid
    out[rim] = (0x21, 0x1D, 0x18, 255)
    return Image.fromarray(out, "RGBA")


def main() -> None:
    sheet = Image.new("RGBA", (FRAMES * CELL[0], 2 * CELL[1]))
    sheet.paste(cell(None), (0, 0))
    for index in range(FRAMES):
        sheet.paste(cell(index), (index * CELL[0], CELL[1]))
    DESTINATION.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(DESTINATION)


if __name__ == "__main__":
    main()
