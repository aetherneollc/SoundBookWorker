#!/usr/bin/env python3
"""Render cinematic acceptance previews for a character / prop GLB (Blender 4.x).

    blender --background --factory-startup --python tools/blender/render_previews.py -- \
        --in linlan.glb --out-dir previews/linlan [--style configs/styles/cinematic_scifi.json] \
        [--expressions] [--samples 24] [--size 768] [--engine auto|cycles|eevee|workbench]

Outputs ``front.png``, ``three_quarter.png``, ``side.png``, ``back.png``,
``silhouette.png`` (pure black on light), ``silhouette_40px.png``,
``face.png``, ``hand.png``, optional ``expr_<shape>.png`` +
``expressions_sheet.png``, an acceptance ``contact_sheet.png`` (labeled when
PIL is importable inside Blender, unlabeled numpy composite otherwise) and
``preview_manifest.json``. Cycles CPU with low samples + OpenImageDenoise is
the default; EEVEE and Workbench are fallbacks.
Prints one ``BLENDER_RESULT <json>`` line.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
import traceback
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector

PREFERRED_EXPRESSIONS = ["jawOpen", "mouthFunnel", "mouthSmile", "mouthFrown", "eyeBlink",
                         "browDown", "browUp", "browInnerUp", "mouthSurprise", "mouthTense"]
DEFAULT_LIGHTS = {"key": "#E8F0F4", "fill": "#79858F", "rim": "#C6D6DC", "bg": "#344554", "floor": "#2A3846",
                  "silhouette_bg": "#E6ECEF"}


def emit(payload: dict) -> None:
    print("BLENDER_RESULT " + json.dumps(payload, sort_keys=True, default=str), flush=True)


def log(msg: str) -> None:
    print(f"[render_previews] {msg}", flush=True)


def parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser(prog="render_previews.py")
    ap.add_argument("--in", dest="inp", required=True, nargs="+")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--lineup", action="store_true",
                    help="render all --in GLBs side by side (A-pose) into silhouette_lineup.png + beauty_lineup.png")
    ap.add_argument("--labels", nargs="*", default=[], help="lineup labels, one per --in")
    ap.add_argument("--style")
    ap.add_argument("--expressions", action="store_true")
    ap.add_argument("--samples", type=int, default=24)
    ap.add_argument("--size", type=int, default=768, help="full-body render height in pixels")
    ap.add_argument("--engine", default="auto", choices=["auto", "cycles", "eevee", "workbench"])
    return ap.parse_args(argv)


def resolve(p: str) -> Path:
    q = Path(p)
    return q if q.is_absolute() else Path.cwd() / q


def op_kwargs(op, **kw) -> dict:
    try:
        props = set(op.get_rna_type().properties.keys())
    except Exception:
        return kw
    return {k: v for k, v in kw.items() if k in props}


def hex_lin(h: str) -> tuple[float, float, float]:
    s = h.strip().lstrip("#")
    out = []
    for i in (0, 2, 4):
        c = int(s[i:i + 2], 16) / 255.0
        out.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return tuple(out)  # type: ignore[return-value]


# --------------------------------------------------------------------------- scene

class Studio:
    def __init__(self, args, palette: dict):
        self.args = args
        self.pal = palette
        self.scene = bpy.context.scene
        self.engine = None
        self.objects = [o for o in bpy.data.objects if o.type == "MESH"]
        self.arm = next((o for o in bpy.data.objects if o.type == "ARMATURE"), None)
        self.pivot = bpy.data.objects.new("PreviewPivot", None)
        self.scene.collection.objects.link(self.pivot)
        for o in list(bpy.data.objects):
            if o is not self.pivot and o.parent is None and o.type in {"MESH", "ARMATURE", "EMPTY"}:
                mw = o.matrix_world.copy()
                o.parent = self.pivot
                o.matrix_parent_inverse = Matrix.Identity(4)
                o.matrix_world = mw
        bpy.context.view_layer.update()
        self.lo, self.hi = self.bounds()
        self.center = (self.lo + self.hi) * 0.5
        self.height = max(1e-3, self.hi.z - self.lo.z)
        cam_data = bpy.data.cameras.new("PreviewCam")
        cam_data.sensor_fit = "VERTICAL"
        cam_data.sensor_height = 24.0
        cam_data.clip_start = 0.01
        cam_data.clip_end = 200.0
        self.cam = bpy.data.objects.new("PreviewCam", cam_data)
        self.scene.collection.objects.link(self.cam)
        self.scene.camera = self.cam
        self.build_world()
        self.build_lights()
        self.floor = self.build_floor()

    def bounds(self) -> tuple[Vector, Vector]:
        dg = bpy.context.evaluated_depsgraph_get()
        lo = Vector((1e9, 1e9, 1e9))
        hi = Vector((-1e9, -1e9, -1e9))
        for o in self.objects:
            ev = o.evaluated_get(dg)
            me = ev.to_mesh()
            M = ev.matrix_world
            for v in me.vertices:
                p = M @ v.co
                lo = Vector((min(lo.x, p.x), min(lo.y, p.y), min(lo.z, p.z)))
                hi = Vector((max(hi.x, p.x), max(hi.y, p.y), max(hi.z, p.z)))
            ev.to_mesh_clear()
        if lo.x > hi.x:
            return Vector((-0.5, -0.5, 0.0)), Vector((0.5, 0.5, 1.0))
        return lo, hi

    def build_world(self) -> None:
        world = bpy.data.worlds.new("PreviewWorld")
        world.use_nodes = True
        bg = next(n for n in world.node_tree.nodes if n.type == "BACKGROUND")
        bg.inputs["Color"].default_value = (*hex_lin(self.pal["bg"]), 1.0)
        bg.inputs["Strength"].default_value = 0.6
        self.scene.world = world
        self.world_bg = bg

    def add_area(self, name: str, color_hex: str, energy: float, loc: Vector, size: float):
        data = bpy.data.lights.new(name, "AREA")
        data.energy = energy
        data.color = hex_lin(color_hex)
        data.size = size
        obj = bpy.data.objects.new(name, data)
        obj.location = loc
        direction = self.center - loc
        obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        self.scene.collection.objects.link(obj)
        return obj

    def build_lights(self) -> None:
        h = self.height
        c = self.center
        s = h / 1.75
        self.lights = [
            self.add_area("Key", self.pal["key"], 420.0 * s * s, c + Vector((-1.6, -2.2, 1.3)) * s, 1.6 * s),
            self.add_area("Fill", self.pal["fill"], 140.0 * s * s, c + Vector((2.2, -1.6, 0.2)) * s, 2.4 * s),
            self.add_area("Rim", self.pal["rim"], 520.0 * s * s, c + Vector((1.2, 2.4, 1.0)) * s, 1.0 * s),
            self.add_area("RimL", self.pal["rim"], 300.0 * s * s, c + Vector((-1.8, 2.0, 0.6)) * s, 0.8 * s),
        ]

    def build_floor(self):
        size = max(4.0, self.height * 4.0)
        verts = [(-size, -size, self.lo.z), (size, -size, self.lo.z), (size, size, self.lo.z), (-size, size, self.lo.z)]
        me = bpy.data.meshes.new("PreviewFloor")
        me.from_pydata(verts, [], [(0, 1, 2, 3)])
        obj = bpy.data.objects.new("PreviewFloor", me)
        self.scene.collection.objects.link(obj)
        mat = bpy.data.materials.new("PreviewFloorMat")
        mat.use_nodes = True
        bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
        bsdf.inputs["Base Color"].default_value = (*hex_lin(self.pal["floor"]), 1.0)
        bsdf.inputs["Roughness"].default_value = 0.85
        me.materials.append(mat)
        return obj

    # ---- engines
    def configure_engine(self, choice: str) -> str:
        sc = self.scene
        order = {"auto": ["cycles", "eevee", "workbench"], "cycles": ["cycles", "eevee", "workbench"],
                 "eevee": ["eevee", "workbench"], "workbench": ["workbench"]}[choice]
        for eng in order:
            try:
                if eng == "cycles":
                    sc.render.engine = "CYCLES"
                    sc.cycles.device = "CPU"
                    sc.cycles.samples = max(1, self.args.samples)
                    sc.cycles.preview_samples = max(1, self.args.samples)
                    sc.cycles.max_bounces = 4
                    try:
                        sc.cycles.use_denoising = True
                        sc.cycles.denoiser = "OPENIMAGEDENOISE"
                    except Exception:
                        sc.cycles.use_denoising = False
                elif eng == "eevee":
                    names = [i.identifier for i in sc.render.bl_rna.properties["engine"].enum_items]
                    sc.render.engine = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in names else "BLENDER_EEVEE"
                else:
                    sc.render.engine = "BLENDER_WORKBENCH"
                    sc.display.shading.light = "STUDIO"
                    sc.display.shading.color_type = "MATERIAL"
                self.engine = eng
                return eng
            except Exception as exc:
                log(f"engine {eng} unavailable: {exc}")
        raise RuntimeError("no render engine available")

    def color_management(self, silhouette: bool = False) -> None:
        vs = self.scene.view_settings
        try:
            vs.view_transform = "Standard" if silhouette else "AgX"
            # AgX washes mid-bright skin toward gray; keep skin below its shoulder.
            vs.exposure = 0.0 if silhouette else -0.4
            if not silhouette:
                # Higher-contrast looks crush hair/skull crevices to #000000.
                for look in ("AgX - Medium Low Contrast", "None"):
                    try:
                        vs.look = look
                        break
                    except Exception:
                        continue
            else:
                vs.look = "None"
        except Exception:
            pass

    # ---- camera
    def frame(self, target: Vector, frame_height: float, focal: float, elevation: float = 0.04,
              side: Vector = Vector((0.0, -1.0, 0.0))) -> None:
        cam = self.cam
        cam.data.lens = focal
        dist = (frame_height * 0.5) * focal / 12.0
        loc = target + side.normalized() * dist + Vector((0.0, 0.0, elevation * dist))
        cam.location = loc
        cam.rotation_euler = (target - loc).to_track_quat("-Z", "Y").to_euler()
        cam.data.clip_start = max(0.005, dist * 0.02)

    def set_resolution(self, w: int, h: int) -> None:
        r = self.scene.render
        r.resolution_x = int(w)
        r.resolution_y = int(h)
        r.resolution_percentage = 100
        r.image_settings.file_format = "PNG"
        r.image_settings.color_mode = "RGBA"

    def render(self, path: Path) -> Path:
        self.scene.render.filepath = str(path)
        try:
            bpy.ops.render.render(write_still=True)
        except Exception as exc:
            if self.engine == "workbench":
                raise
            log(f"render with {self.engine} failed ({exc}); falling back")
            self.configure_engine("eevee" if self.engine == "cycles" else "workbench")
            bpy.ops.render.render(write_still=True)
        return path

    def rotate(self, deg: float) -> None:
        self.pivot.rotation_euler = (0.0, 0.0, math.radians(deg))
        bpy.context.view_layer.update()

    def bone_world(self, name: str) -> Vector | None:
        if self.arm is None or name not in self.arm.data.bones:
            return None
        return self.arm.matrix_world @ self.arm.data.bones[name].head_local


# --------------------------------------------------------------------------- images

def load_rgba(path: Path) -> np.ndarray:
    img = bpy.data.images.load(str(path), check_existing=False)
    w, h = img.size
    px = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(px)
    bpy.data.images.remove(img)
    return np.flipud(px.reshape(h, w, 4))


def save_rgba(arr: np.ndarray, path: Path) -> Path:
    h, w = arr.shape[:2]
    img = bpy.data.images.new(path.stem, w, h, alpha=True)
    img.pixels.foreach_set(np.flipud(arr).astype(np.float32).ravel())
    img.filepath_raw = str(path)
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)
    return path


def resample(arr: np.ndarray, w: int, h: int) -> np.ndarray:
    ys = (np.arange(h) * arr.shape[0] / h).astype(np.int64).clip(0, arr.shape[0] - 1)
    xs = (np.arange(w) * arr.shape[1] / w).astype(np.int64).clip(0, arr.shape[1] - 1)
    return arr[ys][:, xs]


def fit_cell(arr: np.ndarray, cw: int, ch: int, bg) -> np.ndarray:
    h, w = arr.shape[:2]
    s = min(cw / w, ch / h)
    nw, nh = max(1, int(w * s)), max(1, int(h * s))
    small = resample(arr, nw, nh)
    cell = np.empty((ch, cw, 4), dtype=np.float32)
    cell[:] = (*bg, 1.0)
    y0, x0 = (ch - nh) // 2, (cw - nw) // 2
    a = small[:, :, 3:4]
    cell[y0:y0 + nh, x0:x0 + nw, :3] = small[:, :, :3] * a + cell[y0:y0 + nh, x0:x0 + nw, :3] * (1 - a)
    return cell


def area_downsample_alpha(alpha: np.ndarray, out_h: int) -> np.ndarray:
    ys, xs = np.nonzero(alpha > 0.5)
    if ys.size == 0:
        return np.zeros((out_h, out_h), dtype=np.float32)
    crop = alpha[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    h, w = crop.shape
    out_w = max(1, int(round(w * out_h / h)))
    yi = (np.arange(h) * out_h // h)
    xi = (np.arange(w) * out_w // w)
    acc = np.zeros((out_h, out_w), dtype=np.float64)
    cnt = np.zeros((out_h, out_w), dtype=np.float64)
    np.add.at(acc, (yi[:, None], xi[None, :]), crop)
    np.add.at(cnt, (yi[:, None], xi[None, :]), 1.0)
    return (acc / np.maximum(cnt, 1)).astype(np.float32)


def compose_sheet(tiles: list[tuple[str, Path]], out: Path, cols: int, cw: int, ch: int,
                  bg=(0.13, 0.16, 0.2), title: str = "") -> dict:
    rows = math.ceil(len(tiles) / cols)
    label_h = 28
    try:
        from PIL import Image, ImageDraw, ImageFont  # type: ignore

        sheet = Image.new("RGB", (cols * cw, rows * (ch + label_h) + (36 if title else 0)),
                          tuple(int(c * 255) for c in bg))
        draw = ImageDraw.Draw(sheet)
        try:
            font = ImageFont.truetype("DejaVuSans.ttf", 18)
        except Exception:
            font = ImageFont.load_default()
        top = 0
        if title:
            draw.text((10, 8), title, fill=(220, 230, 236), font=font)
            top = 36
        for i, (label, path) in enumerate(tiles):
            im = Image.open(path).convert("RGBA")
            im.thumbnail((cw, ch))
            x = (i % cols) * cw
            y = top + (i // cols) * (ch + label_h)
            cell = Image.new("RGBA", (cw, ch), tuple(int(c * 255) for c in bg) + (255,))
            cell.alpha_composite(im, ((cw - im.width) // 2, (ch - im.height) // 2))
            sheet.paste(cell.convert("RGB"), (x, y))
            draw.text((x + 8, y + ch + 4), label, fill=(220, 230, 236), font=font)
        sheet.save(out)
        return {"path": str(out), "labeled": True}
    except ImportError:
        pass
    sheet = np.empty((rows * ch, cols * cw, 4), dtype=np.float32)
    sheet[:] = (*bg, 1.0)
    for i, (_label, path) in enumerate(tiles):
        cell = fit_cell(load_rgba(path), cw, ch, bg)
        r, c = divmod(i, cols)
        sheet[r * ch:(r + 1) * ch, c * cw:(c + 1) * cw] = cell
    save_rgba(sheet, out)
    return {"path": str(out), "labeled": False}


# --------------------------------------------------------------------------- lineup

LINEUP_ARM_DROP_DEG = 62.0


def a_pose(arm) -> None:
    """Lower T-pose arms so neighbouring silhouettes do not merge."""
    for bone, deg in (("upperarm_l", LINEUP_ARM_DROP_DEG), ("upperarm_r", -LINEUP_ARM_DROP_DEG)):
        pb = arm.pose.bones.get(bone)
        if pb is None:
            continue
        M = pb.matrix.copy()
        head = M.translation.copy()
        pb.matrix = Matrix.Translation(head) @ Matrix.Rotation(math.radians(deg), 4, "Y") @ \
            Matrix.Translation(-head) @ M
        bpy.context.view_layer.update()


def render_lineup(args, palette: dict, out_dir: Path, t0: float) -> int:
    paths = [resolve(p) for p in args.inp]
    for p in paths:
        if not p.is_file():
            raise FileNotFoundError(p)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    op = bpy.ops.import_scene.gltf
    groups = []
    for p in paths:
        before = set(bpy.data.objects)
        op(**op_kwargs(op, filepath=str(p), bone_heuristic="BLENDER"))
        new = [o for o in bpy.data.objects if o not in before]
        arm = next((o for o in new if o.type == "ARMATURE"), None)
        if arm is not None:
            arm.data.pose_position = "POSE"
            a_pose(arm)
        groups.append((p, new))
    dg = bpy.context.evaluated_depsgraph_get()
    spans = []
    for _p, objs in groups:
        xs = []
        for o in objs:
            if o.type != "MESH":
                continue
            ev = o.evaluated_get(dg)
            me = ev.to_mesh()
            xs.extend((ev.matrix_world @ v.co).x for v in me.vertices)
            ev.to_mesh_clear()
        spans.append((min(xs), max(xs)) if xs else (-0.4, 0.4))
    gap = 0.22
    cursor = 0.0
    placed = []
    for (p, objs), (lo, hi) in zip(groups, spans):
        dx = cursor - lo
        for o in objs:
            if o.parent is None:
                o.location.x += dx
        placed.append({"input": str(p), "x_center": round(cursor + (hi - lo) * 0.5, 4)})
        cursor += (hi - lo) + gap
    total_w = cursor - gap
    for o in bpy.data.objects:
        if o.parent is None:
            o.location.x -= total_w * 0.5
    for item in placed:
        item["x_center"] = round(item["x_center"] - total_w * 0.5, 4)
    bpy.context.view_layer.update()

    st = Studio(args, palette)
    engine = st.configure_engine(args.engine)
    H = int(args.size)
    W = int(H * 2.2)
    st.set_resolution(W, H)
    frame_h = max(st.height * 1.1, (st.hi.x - st.lo.x) * 1.06 * H / W)
    target = Vector((0.0, st.center.y, st.lo.z + st.height * 0.5))

    st.color_management()
    st.frame(target, frame_h, 50.0, elevation=0.06)
    beauty = st.render(out_dir / "beauty_lineup.png")

    st.floor.hide_render = True
    st.scene.render.film_transparent = True
    st.color_management(silhouette=True)
    st.frame(target, frame_h, 50.0, elevation=0.0)
    bgc = np.array(hex_lin(palette["silhouette_bg"]), dtype=np.float32)
    bgc = np.where(bgc <= 0.0031308, bgc * 12.92, 1.055 * np.power(bgc, 1 / 2.4) - 0.055)
    rows = []
    alpha = None
    for view, turn in (("front", 0.0), ("side", -90.0)):
        for _p, objs in groups:
            for o in objs:
                if o.parent == st.pivot:
                    o.rotation_mode = "XYZ"
                    o.rotation_euler.z = math.radians(turn)
        bpy.context.view_layer.update()
        raw = st.render(out_dir / f"_lineup_{view}_raw.png")
        rgba = load_rgba(raw)
        raw.unlink(missing_ok=True)
        a = rgba[:, :, 3]
        if alpha is None:
            alpha = a
        ys = np.nonzero(a.max(axis=1) > 0.5)[0]
        y0, y1 = (max(0, ys.min() - 24), min(len(a), ys.max() + 24)) if ys.size else (0, len(a))
        row = np.empty((y1 - y0, a.shape[1], 4), dtype=np.float32)
        row[:, :, :3] = bgc[None, None, :] * (1.0 - a[y0:y1, :, None])
        row[:, :, 3] = 1.0
        rows.append(row)
    sep = np.empty((6, W, 4), dtype=np.float32)
    sep[:] = (0.55, 0.6, 0.64, 1.0)
    sil_path = save_rgba(np.concatenate([rows[0], sep, rows[1]], axis=0), out_dir / "silhouette_lineup.png")

    # Per-character 40 px-tall silhouette fill profile, for readability comparisons.
    cols = (alpha > 0.5).any(axis=0)
    runs, start = [], None
    for x, on in enumerate(list(cols) + [False]):
        if on and start is None:
            start = x
        elif not on and start is not None:
            runs.append((start, x))
            start = None
    profiles = []
    for (x0, x1) in runs:
        small = area_downsample_alpha(alpha[:, x0:x1], 40)
        profiles.append({"px_range": [int(x0), int(x1)], "width_px_at_40": int(small.shape[1]),
                         "fill_ratio": round(float((small > 0.5).mean()), 4),
                         "row_widths": [int(v) for v in (small > 0.5).sum(axis=1)]})
    labels = list(args.labels) if len(args.labels) == len(paths) else [p.stem for p in paths]
    manifest = {"ok": True, "mode": "lineup", "engine": st.engine, "blender_version": bpy.app.version_string,
                "inputs": [str(p) for p in paths], "labels": labels, "placement": placed,
                "arm_drop_deg": LINEUP_ARM_DROP_DEG, "silhouette_lineup": str(sil_path),
                "beauty_lineup": str(beauty), "silhouette_profiles": profiles,
                "seconds": round(time.time() - t0, 2)}
    (out_dir / "lineup_manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    emit({"ok": True, "mode": "lineup", "out_dir": str(out_dir), "engine": engine,
          "silhouette_lineup": str(sil_path), "beauty_lineup": str(beauty),
          "separate_silhouettes": len(profiles), "seconds": manifest["seconds"]})
    return 0


# --------------------------------------------------------------------------- main

def main() -> int:
    t0 = time.time()
    try:
        args = parse_args()
        out_dir = resolve(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        palette = dict(DEFAULT_LIGHTS)
        if args.style:
            style = json.loads(resolve(args.style).read_text(encoding="utf-8"))
            pal = style.get("palette", {})
            palette.update({"bg": pal.get("secondary", palette["bg"]), "rim": pal.get("neutral_light", palette["rim"]),
                            "fill": pal.get("neutral_mid", palette["fill"]),
                            "silhouette_bg": pal.get("neutral_light", palette["silhouette_bg"])})
        if args.lineup:
            return render_lineup(args, palette, out_dir, t0)
        if len(args.inp) != 1:
            raise ValueError("pass exactly one --in unless --lineup is set")
        inp = resolve(args.inp[0])
        if not inp.is_file():
            raise FileNotFoundError(inp)

        bpy.ops.wm.read_factory_settings(use_empty=True)
        op = bpy.ops.import_scene.gltf
        op(**op_kwargs(op, filepath=str(inp), bone_heuristic="BLENDER"))
        st = Studio(args, palette)
        engine = st.configure_engine(args.engine)
        st.color_management()
        H = int(args.size)
        W = int(H * 2 / 3)
        frame_h = st.height * 1.12
        if st.arm is None:
            footprint = math.hypot(st.hi.x - st.lo.x, st.hi.y - st.lo.y)
            frame_h = max(frame_h, footprint * 1.08 * H / W)
        target = Vector((st.center.x, st.center.y, st.lo.z + st.height * 0.5))
        st.set_resolution(W, H)

        renders: dict[str, str] = {}
        for name, deg in (("front", 0.0), ("three_quarter", -45.0), ("side", -90.0), ("back", 180.0)):
            st.rotate(deg)
            st.frame(target, frame_h, 50.0, elevation=0.06)
            renders[name] = str(st.render(out_dir / f"{name}.png"))
            log(f"rendered {name}")

        # silhouette: transparent film, no floor, alpha composited to pure black on light
        st.rotate(0.0)
        st.floor.hide_render = True
        st.scene.render.film_transparent = True
        st.color_management(silhouette=True)
        st.frame(target, frame_h, 50.0, elevation=0.0)
        raw = st.render(out_dir / "_silhouette_raw.png")
        rgba = load_rgba(raw)
        alpha = rgba[:, :, 3]
        bgc = np.array(hex_lin(palette["silhouette_bg"]), dtype=np.float32)
        bgc = np.where(bgc <= 0.0031308, bgc * 12.92, 1.055 * np.power(bgc, 1 / 2.4) - 0.055)
        sil = np.empty_like(rgba)
        sil[:, :, :3] = bgc[None, None, :] * (1.0 - alpha[:, :, None])
        sil[:, :, 3] = 1.0
        renders["silhouette"] = str(save_rgba(sil, out_dir / "silhouette.png"))
        small = area_downsample_alpha(alpha, 40)
        s40 = np.empty((small.shape[0], small.shape[1], 4), dtype=np.float32)
        s40[:, :, :3] = bgc[None, None, :] * (1.0 - small[:, :, None])
        s40[:, :, 3] = 1.0
        renders["silhouette_40px"] = str(save_rgba(s40, out_dir / "silhouette_40px.png"))
        silhouette_metrics = {"height_px": int(small.shape[0]), "width_px": int(small.shape[1]),
                              "fill_ratio": round(float((small > 0.5).mean()), 4),
                              "row_widths": [int(x) for x in (small > 0.5).sum(axis=1)]}
        raw.unlink(missing_ok=True)
        st.scene.render.film_transparent = False
        st.floor.hide_render = False
        st.color_management()

        # close-ups
        head = st.bone_world("Head")
        face_target = (head + Vector((0.0, 0.0, 0.085))) if head is not None else \
            Vector((st.center.x, st.center.y, st.hi.z - st.height * 0.065))
        st.set_resolution(H // 2 + 128, H // 2 + 128)
        st.frame(face_target, max(0.3, st.height * 0.17), 85.0, elevation=0.02)
        renders["face"] = str(st.render(out_dir / "face.png"))
        hand = st.bone_world("hand_l")
        if hand is not None:
            tip = st.bone_world("middle_02_l") or hand
            hand_target = (hand + tip) * 0.5
        else:
            hand_target = Vector((st.hi.x - st.height * 0.06, st.center.y, st.lo.z + st.height * 0.8))
        st.frame(hand_target, max(0.2, st.height * 0.14), 85.0, elevation=0.25)
        renders["hand"] = str(st.render(out_dir / "hand.png"))

        expressions: dict[str, str] = {}
        sheet_expr = None
        if args.expressions:
            keyed = [o for o in st.objects if o.data.shape_keys is not None]
            names: list[str] = []
            for o in keyed:
                for kb in o.data.shape_keys.key_blocks[1:]:
                    if kb.name not in names:
                        names.append(kb.name)
            ordered = [n for n in PREFERRED_EXPRESSIONS if n in names] + \
                      [n for n in names if n not in PREFERRED_EXPRESSIONS]
            ordered = ordered[:10]
            if ordered:
                st.set_resolution(384, 384)
                st.frame(face_target, max(0.26, st.height * 0.15), 85.0, elevation=0.02)
                for n in ordered:
                    for o in keyed:
                        for kb in o.data.shape_keys.key_blocks[1:]:
                            kb.value = 1.0 if kb.name == n else 0.0
                    bpy.context.view_layer.update()
                    expressions[n] = str(st.render(out_dir / f"expr_{n}.png"))
                for o in keyed:
                    for kb in o.data.shape_keys.key_blocks[1:]:
                        kb.value = 0.0
                sheet_expr = compose_sheet([(n, Path(p)) for n, p in expressions.items()],
                                           out_dir / "expressions_sheet.png", 5, 384, 384,
                                           title=f"{inp.stem} expressions")

        tiles = [(k, Path(renders[k])) for k in ("front", "three_quarter", "side", "back",
                                                  "silhouette", "silhouette_40px", "face", "hand")]
        sheet = compose_sheet(tiles, out_dir / "contact_sheet.png", 4, W // 2 + 64, H // 2 + 96,
                              title=f"{inp.stem} acceptance ({engine})")
        manifest = {"ok": True, "input": str(inp), "engine": st.engine, "samples": args.samples,
                    "blender_version": bpy.app.version_string,
                    "bounds": {"min": list(st.lo), "max": list(st.hi), "height": st.height},
                    "renders": renders, "expressions": expressions, "silhouette_40px": silhouette_metrics,
                    "contact_sheet": sheet, "expressions_sheet": sheet_expr,
                    "seconds": round(time.time() - t0, 2)}
        (out_dir / "preview_manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False),
                                                       encoding="utf-8")
        emit({"ok": True, "out_dir": str(out_dir), "engine": st.engine, "renders": len(renders),
              "expressions": len(expressions), "contact_sheet": sheet,
              "manifest": str(out_dir / "preview_manifest.json"), "seconds": manifest["seconds"]})
        return 0
    except Exception as exc:
        traceback.print_exc()
        emit({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        return 1


if __name__ == "__main__":
    sys.exit(main())
