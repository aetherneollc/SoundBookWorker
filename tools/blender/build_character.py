#!/usr/bin/env python3
"""Headless Blender 4.x (4.2 / 4.5 LTS) cinematic character builder.

    blender --background --factory-startup --python tools/blender/build_character.py -- \
        --recipe tools/blender/character_recipes.json --character linlan \
        --style configs/styles/cinematic_scifi.json --out out/linlan.glb [--report out/linlan.json]

Pipeline (all inside one Blender process):

1. Import the Quaternius ``Superhero_{Female,Male}_FullBody.gltf`` with the
   ``BLENDER`` bone heuristic so the 65-bone skeleton (10 fingers included)
   round-trips with identical joint rest transforms and UAL1/UAL2 clips
   drive it directly.
2. Sculpt proportions as rest-pose *mesh* scaling fields weighted by bone
   vertex groups (skeleton untouched), then planar facial shaping.
3. Build separate layered garment shells (smoothed body-region duplicates,
   skirt/collar extrusions, belts, straps, plates, attachments), clear them
   against skin and inner layers, Solidify + Bevel, transfer weights with a
   ``DATA_TRANSFER`` modifier (POLYINTERP_NEAREST), limit to 4 influences,
   normalize, and bind with an ``Armature`` modifier.
4. Delete body faces well inside clothing (generous margins at seams).
5. Fit Quaternius hair rigidly to ``Head``; add 10 facial shape keys.
6. Assign Style Bible PBR materials, run a 6-pose penetration/deformation
   check, scale to ``height_m`` at the armature object, ground at z=0
   (glTF y=0) and export a self-contained GLB plus a JSON report.

Every run prints a single ``BLENDER_RESULT <json>`` line for
``tools/m7/blender_run.py``.
"""
from __future__ import annotations

import argparse
import colorsys
import json
import math
import struct
import sys
import time
import traceback
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BASE_DIR = ROOT / "media" / "assets3d" / "cc0" / "quaternius_universal_base_characters"
BASE_FILES = {"female": "Superhero_Female_FullBody.gltf", "male": "Superhero_Male_FullBody.gltf"}
# Authored crown anchors in Blender space (glTF y-up converted to z-up).
HEAD_ANCHORS = {"female": Vector((0.0, 0.0, 1.656)), "male": Vector((0.0, -0.005, 1.699))}
EXPECTED_BONES = 65
MAX_INFLUENCES = 4
# Shell triangles before Solidify (which roughly doubles them); keeps a full
# character inside the 8k-25k triangle budget.
SHELL_BUDGET = {"upper": 1700, "lower": 1100, "boots": 700}
# Lower-face hinge rotation for jawOpen; ~2.2 cm chin drop on the scaled characters.
JAW_OPEN_RAD = 0.285

BLEND_SHAPES = [
    "jawOpen", "mouthFunnel", "mouthSmile", "mouthFrown", "eyeBlink",
    "browDown", "browUp", "browInnerUp", "mouthSurprise", "mouthTense",
]

FINGER_PREFIX = ("index_", "middle_", "pinky_", "ring_", "thumb_")
ARM_BONES = {"upperarm_l", "upperarm_r", "lowerarm_l", "lowerarm_r"}
TORSO_BONES = {"root", "pelvis", "spine_01", "spine_02", "spine_03", "clavicle_l", "clavicle_r"}
LEG_BONES = {"thigh_l", "thigh_r", "calf_l", "calf_r"}
FOOT_BONES = {"foot_l", "foot_r", "ball_l", "ball_r", "ball_leaf_l", "ball_leaf_r"}

HARD_CATEGORIES = {"painted_metal", "bare_metal", "rubber", "emissive", "glass", "matte_plastic"}
SPECULAR = {"skin": 0.22, "fabric": 0.22, "rubber": 0.2, "painted_metal": 0.5, "bare_metal": 0.5,
            "emissive": 0.3, "matte_plastic": 0.35, "glass": 0.5, "stone": 0.25, "wood": 0.25}

POSES = [
    ("rest_tpose", []),
    ("arms_raised_135", [("upperarm_l", "Y", -45.0), ("upperarm_r", "Y", 45.0)]),
    ("elbows_bent_120", [("lowerarm_l", "Z", -120.0), ("lowerarm_r", "Z", 120.0)]),
    ("torso_twist_40", [("spine_01", "Z", 13.34), ("spine_02", "Z", 13.33), ("spine_03", "Z", 13.33)]),
    ("deep_knee_bend_95", [("thigh_l", "X", -60.0), ("thigh_r", "X", -60.0),
                           ("calf_l", "X", 95.0), ("calf_r", "X", 95.0)]),
    ("walk_stride", [("spine_02", "Z", 6.0), ("upperarm_l", "Y", 70.0), ("upperarm_r", "Y", -70.0),
                     ("thigh_l", "X", -30.0), ("calf_l", "X", 12.0),
                     ("thigh_r", "X", 22.0), ("calf_r", "X", 40.0)]),
    ("idle_stance", [("spine_01", "Z", 3.0), ("upperarm_l", "Y", 62.0), ("upperarm_r", "Y", -62.0),
                     ("thigh_l", "X", -7.0), ("calf_l", "X", 6.0), ("thigh_r", "X", 5.0),
                     ("thigh_l", "Y", -3.0), ("thigh_r", "Y", 3.0)]),
]
# Trousers must never show through a skirted coat in these poses; in deep squats a long
# skinned coat cannot follow the thighs, so layer pokes elsewhere are informational.
LAYER_GATED_POSES = {"rest_tpose", "idle_stance", "walk_stride"}


class BuildError(RuntimeError):
    pass


# --------------------------------------------------------------------------- utils

def emit(payload: dict) -> None:
    print("BLENDER_RESULT " + json.dumps(payload, sort_keys=True, default=str), flush=True)


def log(msg: str) -> None:
    print(f"[build_character] {msg}", flush=True)


def parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser(prog="build_character.py")
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--character", required=True)
    ap.add_argument("--style", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--report")
    ap.add_argument("--base-dir")
    ap.add_argument("--skip-pose-check", action="store_true")
    ap.add_argument("--strict", action="store_true", help="fail when the pose check fails")
    ap.add_argument("--save-blend", help="optional debug .blend path")
    return ap.parse_args(argv)


def resolve(path: str | Path) -> Path:
    p = Path(path)
    return p if p.is_absolute() else (Path.cwd() / p)


def clamp(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else hi if x > hi else x


def smoothstep(e0: float, e1: float, x: float) -> float:
    if e0 == e1:
        return 1.0 if x >= e1 else 0.0
    t = clamp((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def gauss2(dx: float, dz: float, rx: float, rz: float) -> float:
    return math.exp(-((dx / rx) ** 2 + (dz / rz) ** 2))


def hex_to_srgb(h: str) -> tuple[float, float, float]:
    s = h.strip().lstrip("#")
    if len(s) != 6:
        raise BuildError(f"bad hex color {h!r}")
    return tuple(int(s[i:i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]


def srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def hex_to_linear(h: str, alpha: float = 1.0) -> tuple[float, float, float, float]:
    r, g, b = (srgb_to_linear(c) for c in hex_to_srgb(h))
    return (r, g, b, alpha)


def op_kwargs(op, **kw) -> dict:
    """Drop keyword arguments the running Blender's operator does not know."""
    try:
        props = set(op.get_rna_type().properties.keys())
    except Exception:
        return kw
    return {k: v for k, v in kw.items() if k in props}


def link(obj: bpy.types.Object) -> None:
    bpy.context.scene.collection.objects.link(obj)


def world_verts(obj) -> list[Vector]:
    M = obj.matrix_world
    return [M @ v.co for v in obj.data.vertices]


def set_world_verts(obj, coords: list[Vector]) -> None:
    Mi = obj.matrix_world.inverted()
    flat: list[float] = []
    for c in coords:
        lc = Mi @ c
        flat.extend((lc.x, lc.y, lc.z))
    obj.data.vertices.foreach_set("co", flat)
    obj.data.update()


def vertex_weights(obj) -> list[dict[str, float]]:
    names = {vg.index: vg.name for vg in obj.vertex_groups}
    return [{names[g.group]: g.weight for g in v.groups if g.weight > 1e-5 and g.group in names}
            for v in obj.data.vertices]


def dominant(wd: dict[str, float]) -> str:
    return max(wd.items(), key=lambda kv: kv[1])[0] if wd else ""


def is_hand(name: str) -> bool:
    return name in ("hand_l", "hand_r") or name.startswith(FINGER_PREFIX)


def triangle_count(me) -> int:
    return int(sum(max(0, len(p.vertices) - 2) for p in me.polygons))


def obj_from_bm(name: str, bm: bmesh.types.BMesh) -> bpy.types.Object:
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    link(obj)
    return obj


def obj_from_pydata(name: str, verts, faces) -> bpy.types.Object:
    bm = bmesh.new()
    bv = [bm.verts.new(v) for v in verts]
    for f in faces:
        try:
            bm.faces.new([bv[i] for i in f])
        except ValueError:
            pass
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    return obj_from_bm(name, bm)


def apply_modifiers(obj) -> None:
    """Bake the modifier stack into the mesh without operator context."""
    if not obj.modifiers:
        return
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    me = bpy.data.meshes.new_from_object(ev, preserve_all_data_layers=True, depsgraph=dg)
    old = obj.data
    obj.modifiers.clear()
    obj.data = me
    me.name = old.name
    if old.users == 0:
        bpy.data.meshes.remove(old)


def set_all_smooth(obj) -> None:
    me = obj.data
    me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    me.update()


def mark_sharp_by_angle(obj, angle_deg: float) -> None:
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    thr = math.radians(angle_deg)
    for f in bm.faces:
        f.smooth = True
    for e in bm.edges:
        e.smooth = (not e.is_manifold) or e.calc_face_angle(0.0) < thr
    bm.to_mesh(obj.data)
    bm.free()


def decimate_to(obj, max_tris: int) -> None:
    tris = triangle_count(obj.data)
    if max_tris <= 0 or tris <= max_tris:
        return
    m = obj.modifiers.new("Decimate", "DECIMATE")
    m.decimate_type = "COLLAPSE"
    m.ratio = max_tris / tris
    m.use_symmetry = True
    m.symmetry_axis = "X"
    apply_modifiers(obj)


def solidify_bevel(obj, thickness: float, bevel: float, sharp_deg: float = 40.0, segments: int = 1) -> None:
    mark_sharp_by_angle(obj, 60.0)
    if thickness > 0:
        m = obj.modifiers.new("Solidify", "SOLIDIFY")
        m.thickness = thickness
        m.offset = 1.0
        # Even offset shoots spikes out of sliver triangles left by decimation.
        m.use_even_offset = False
        m.use_rim = True
        if hasattr(m, "use_quality_normals"):
            m.use_quality_normals = True
    if bevel > 0:
        b = obj.modifiers.new("Bevel", "BEVEL")
        b.width = bevel
        b.segments = max(1, int(segments))
        b.limit_method = "ANGLE"
        b.angle_limit = math.radians(sharp_deg)
        b.use_clamp_overlap = True
        b.harden_normals = True
    apply_modifiers(obj)
    mark_sharp_by_angle(obj, 55.0)


def circular_smooth(vals: list[float], passes: int) -> list[float]:
    n = len(vals)
    for _ in range(passes):
        vals = [0.25 * vals[i - 1] + 0.5 * vals[i] + 0.25 * vals[(i + 1) % n] for i in range(n)]
    return vals


def circular_fill(vals: list) -> list[float]:
    """Fill ``None`` bins by linear interpolation between the nearest known bins around the ring."""
    n = len(vals)
    known = [i for i, v in enumerate(vals) if v is not None]
    if not known:
        raise BuildError("collar: neck loop has no samples")
    out = list(vals)
    for i in range(n):
        if out[i] is not None:
            continue
        prev = max((k for k in known if k < i), default=known[-1] - n)
        nxt = min((k for k in known if k > i), default=known[0] + n)
        t = (i - prev) / max(1, nxt - prev)
        out[i] = vals[prev % n] * (1.0 - t) + vals[nxt % n] * t
    return out


def bvh_from_obj(obj) -> BVHTree:
    co = world_verts(obj)
    polys = [tuple(p.vertices) for p in obj.data.polygons]
    return BVHTree.FromPolygons(co, polys)


def outer_hit(bvh: BVHTree, origin: Vector, direction: Vector,
              first_max: float = 0.05, chain_gap: float = 0.02) -> float:
    """Distance to the outer surface of a thin shell along ``direction``.

    Follows successive hits as long as they stay within ``chain_gap`` so the
    inner and outer faces of a solidified garment are both crossed, but a
    distant limb on the same ray is ignored.
    """
    o = origin.copy()
    travelled = 0.0
    last = -1.0
    for i in range(8):
        hit, _n, _idx, dist = bvh.ray_cast(o, direction, first_max if i == 0 else chain_gap)
        if hit is None:
            break
        travelled += dist
        last = travelled
        o = hit + direction * 1e-4
        travelled += 1e-4
    return last


def import_gltf(path: Path) -> list[bpy.types.Object]:
    before = set(bpy.data.objects)
    op = bpy.ops.import_scene.gltf
    op(**op_kwargs(op, filepath=str(path), bone_heuristic="BLENDER", merge_vertices=False,
                   import_shading="NORMALS"))
    return [o for o in bpy.data.objects if o not in before]


# --------------------------------------------------------------------------- validation

def validate_recipe_colors(recipe: dict, style: dict) -> list[str]:
    issues: list[str] = []
    forbidden = [hex_to_srgb(f["hex"]) for f in style.get("palette", {}).get("forbidden_colors", [])]

    def check(hexcol: str, role: str, category: str = "") -> None:
        r, g, b = hex_to_srgb(hexcol)
        h, s, v = colorsys.rgb_to_hsv(r, g, b)
        hue = h * 360.0
        if max(r, g, b) < 0.035:
            issues.append(f"{role} {hexcol}: pure/near black")
        if s > 0.22 and 70.0 <= hue <= 170.0:
            issues.append(f"{role} {hexcol}: green family")
        if s > 0.3 and 38.0 <= hue < 70.0:
            issues.append(f"{role} {hexcol}: yellow hazard family")
        if category != "emissive" and s > 0.55 and v > 0.55 and (hue < 15.0 or hue > 345.0):
            issues.append(f"{role} {hexcol}: alert red used as wardrobe")
        if role.startswith("skin") and max(r, g, b) > 0.86:
            issues.append(f"{role} {hexcol}: overexposed skin")
        for fr in forbidden:
            if math.dist((r, g, b), fr) < 0.06:
                issues.append(f"{role} {hexcol}: too close to forbidden color")

    check(recipe["skin"]["color"], "skin")
    check(recipe["hair"]["color"], "hair")
    if recipe["hair"].get("streak_color"):
        check(recipe["hair"]["streak_color"], "hair_streak")
    check(recipe.get("eyebrow_color", recipe["hair"]["color"]), "eyebrows")
    for name, m in recipe.get("materials", {}).items():
        check(m["color"], f"material:{name}", m.get("category", ""))
    return issues


# --------------------------------------------------------------------------- rig + face

class Rig:
    def __init__(self, arm, body):
        self.arm = arm
        M = arm.matrix_world
        self.bone = {b.name: M @ b.head_local for b in arm.data.bones}
        self.L: dict[str, float] = {}
        self.X: dict[str, float] = {}
        self.center_y = self.bone["spine_02"].y
        self.refresh(body)

    def refresh(self, body) -> None:
        B = self.bone
        zs = [c.z for c in world_verts(body)]
        self.L.update({
            "ground": min(zs), "top": max(zs),
            "ankle": B["foot_l"].z, "knee": B["calf_l"].z,
            "mid_thigh": (B["thigh_l"].z + B["calf_l"].z) * 0.5,
            "thigh_top": B["thigh_l"].z, "hip": B["pelvis"].z,
            "waist": (B["spine_01"].z + B["spine_02"].z) * 0.5,
            "chest": B["spine_03"].z, "shoulder": B["upperarm_l"].z,
            "neck": B["neck_01"].z, "head_base": B["Head"].z,
        })
        self.X.update({"wrist": abs(B["hand_l"].x), "elbow": abs(B["lowerarm_l"].x),
                       "shoulder": abs(B["upperarm_l"].x)})

    def z(self, spec) -> float:
        if isinstance(spec, (int, float)):
            return float(spec)
        if isinstance(spec, str):
            return self.L[spec]
        name, off = spec
        return self.L[name] + float(off)


class Face:
    def __init__(self, rig: Rig, co: list[Vector], w: list[dict], eyes_obj):
        head = [co[i] for i, wd in enumerate(w) if wd.get("Head", 0.0) >= 0.5]
        if len(head) < 50:
            raise BuildError("could not isolate head vertices from the Head vertex group")
        self.top = max(c.z for c in head)
        self.front_y = min(c.y for c in head)
        self.back_y = max(c.y for c in head)
        self.center_y = 0.5 * (self.front_y + self.back_y)
        self.half_w = max(abs(c.x) for c in head)
        eco = world_verts(eyes_obj) if eyes_obj is not None else []
        left = [c for c in eco if c.x > 0]
        right = [c for c in eco if c.x < 0]
        if left and right:
            el = sum(left, Vector()) / len(left)
            er = sum(right, Vector()) / len(right)
            self.eye_l, self.eye_r = el, er
            self.eye_z = 0.5 * (el.z + er.z)
            self.eye_y = min(c.y for c in eco)
            self.half_ipd = 0.5 * (el.x - er.x)
            self.eye_rad = max(0.008, 0.5 * (max(c.x for c in left) - min(c.x for c in left)))
        else:
            height = self.top - rig.L["neck"]
            self.eye_z = self.top - 0.45 * height
            self.eye_y = self.front_y + 0.02
            self.half_ipd = 0.032
            self.eye_rad = 0.014
            self.eye_l = Vector((self.half_ipd, self.eye_y, self.eye_z))
            self.eye_r = Vector((-self.half_ipd, self.eye_y, self.eye_z))
        span = self.top - self.eye_z
        self.chin_z = self.eye_z - span * 1.02
        self.mouth_z = self.eye_z - (self.eye_z - self.chin_z) * 0.64
        self.mouth_half = self.half_ipd * 0.62
        rig.L["eye"] = self.eye_z

    def front(self, p: Vector) -> float:
        return smoothstep(self.eye_y + 0.04, self.eye_y, p.y)


def apply_fields(co: list[Vector], w: list[dict], fields: list) -> None:
    for groups, pivot, scale, falloff in fields:
        for i, p in enumerate(co):
            wd = w[i]
            ws = 0.0
            for g, k in groups.items():
                ws += wd.get(g, 0.0) * k
            if ws <= 1e-4:
                continue
            ws = min(1.0, ws)
            if falloff is not None:
                ws *= falloff(p)
                if ws <= 1e-4:
                    continue
            d = p - pivot
            co[i] = p + Vector((d.x * (scale.x - 1.0), d.y * (scale.y - 1.0), d.z * (scale.z - 1.0))) * ws


def proportion_fields(rig: Rig, prop: dict) -> tuple[list, Matrix]:
    B = rig.bone
    fields = []
    head_xform = Matrix.Identity(4)
    s = float(prop.get("head", 1.0))
    if abs(s - 1.0) > 1e-4:
        pivot = B["Head"].copy()
        fields.append(({"Head": 1.0, "neck_01": 0.3}, pivot, Vector((s, s, s)), None))
        head_xform = Matrix.Translation(pivot) @ Matrix.Scale(s, 4) @ Matrix.Translation(-pivot)
    s = float(prop.get("shoulders", 1.0))
    if abs(s - 1.0) > 1e-4:
        sl, sr = B["upperarm_l"].copy(), B["upperarm_r"].copy()

        def fall_sh(p, sl=sl, sr=sr):
            return max(0.0, 1.0 - min((p - sl).length, (p - sr).length) / 0.22)
        fields.append(({"clavicle_l": 1.0, "clavicle_r": 1.0, "upperarm_l": 1.0, "upperarm_r": 1.0, "spine_03": 0.35},
                       Vector((0.0, B["spine_03"].y, B["upperarm_l"].z)),
                       Vector((s, 1.0, 1.0 + (s - 1.0) * 0.25)), fall_sh))
    s = float(prop.get("chest_depth", 1.0))
    if abs(s - 1.0) > 1e-4:
        fields.append(({"spine_02": 0.6, "spine_03": 1.0, "clavicle_l": 0.4, "clavicle_r": 0.4},
                       Vector((0.0, B["spine_03"].y, 0.0)), Vector((1.0 + (s - 1.0) * 0.4, s, 1.0)), None))
    s = float(prop.get("waist", 1.0))
    if abs(s - 1.0) > 1e-4:
        fields.append(({"spine_01": 1.0, "spine_02": 0.35, "pelvis": 0.25},
                       Vector((0.0, B["spine_01"].y, 0.0)), Vector((s, s, 1.0)), None))
    s = float(prop.get("hips", 1.0))
    if abs(s - 1.0) > 1e-4:
        tl, tr = B["thigh_l"].copy(), B["thigh_r"].copy()

        def fall_hip(p, tl=tl, tr=tr):
            return max(0.0, 1.0 - min((p - tl).length, (p - tr).length) / 0.3)
        fields.append(({"pelvis": 1.0, "thigh_l": 0.6, "thigh_r": 0.6},
                       Vector((0.0, B["pelvis"].y, 0.0)), Vector((s, 1.0 + (s - 1.0) * 0.5, 1.0)), fall_hip))
    return fields, head_xform


def sculpt_face(co: list[Vector], w: list[dict], face: Face, params: dict) -> None:
    cheek = float(params.get("cheekbone", 0.0))
    jaw = float(params.get("jaw_width", 1.0))
    chin = float(params.get("chin_forward", 0.0))
    brow = float(params.get("brow", 0.0))
    for i, p in enumerate(co):
        hw = w[i].get("Head", 0.0)
        if hw <= 0.01:
            continue
        fr = face.front(p)
        d = Vector()
        for s in (1.0, -1.0):
            g = gauss2(p.x - s * face.half_ipd * 1.25, p.z - (face.eye_z - 0.024), 0.022, 0.016)
            g *= smoothstep(face.center_y, face.eye_y, p.y)
            d.x += s * cheek * g
            d.y -= cheek * 0.35 * g
            gb = gauss2(p.x - s * face.half_ipd, p.z - (face.eye_z + 0.02), 0.028, 0.011) * fr
            d.y -= brow * gb
        if abs(jaw - 1.0) > 1e-4:
            m = smoothstep(face.mouth_z + 0.01, face.chin_z + 0.01, p.z) * smoothstep(face.back_y, face.center_y, p.y)
            d.x += p.x * (jaw - 1.0) * m
        d.y -= chin * gauss2(p.x, p.z - (face.chin_z + 0.012), 0.02, 0.014) * fr
        co[i] = p + d * hw


# --------------------------------------------------------------------------- shape keys

def shape_deltas(p: Vector, hw: float, face: Face) -> dict[str, Vector]:
    out = {k: Vector() for k in BLEND_SHAPES}
    if hw <= 0.01:
        return out
    fr = face.front(p)
    if fr <= 1e-3:
        return out
    k = hw * fr
    lateral = smoothstep(face.half_w * 0.95, face.half_w * 0.55, abs(p.x))

    # jawOpen: rotate the lower face about a pivot near the jaw hinge.
    jm = k * lateral * smoothstep(face.mouth_z + 0.002, face.mouth_z - 0.010, p.z)
    jaw = Vector()
    if jm > 0:
        pivot = Vector((0.0, face.center_y + 0.01, face.mouth_z + 0.035))
        rel = p - pivot
        a = JAW_OPEN_RAD
        rot = Vector((rel.x, rel.y * math.cos(a) - rel.z * math.sin(a), rel.y * math.sin(a) + rel.z * math.cos(a)))
        jaw = (rot - rel) * jm + Vector((0.0, 0.0, -0.003)) * jm
    # Upper lip lifts slightly so the open mouth reads as a cavity, not a lowered chin.
    ul = k * gauss2(p.x, p.z - (face.mouth_z + 0.006), face.mouth_half * 1.2, 0.006)
    out["jawOpen"] = jaw + Vector((0.0, 0.0, 0.0025)) * ul

    mm = k * gauss2(p.x, p.z - face.mouth_z, face.mouth_half * 1.35, 0.016)
    funnel = Vector((-p.x * 0.45, -0.008, -(p.z - face.mouth_z) * 0.25)) * mm
    out["mouthFunnel"] = funnel
    out["mouthTense"] = Vector((p.x * 0.08, 0.002, -(p.z - face.mouth_z) * 0.45)) * mm

    smile = Vector()
    frown = Vector()
    for s in (1.0, -1.0):
        cm = k * gauss2(p.x - s * face.mouth_half, p.z - face.mouth_z, 0.018, 0.016)
        smile += Vector((s * 0.0075, 0.004, 0.0095)) * cm
        frown += Vector((s * 0.002, 0.001, -0.009)) * cm
        # Cheeks bunch up under the eyes in a real smile.
        ck = k * gauss2(p.x - s * face.half_ipd * 1.15, p.z - (face.eye_z - 0.03), 0.018, 0.014)
        smile += Vector((0.0, -0.0015, 0.003)) * ck
    out["mouthSmile"] = smile
    out["mouthFrown"] = frown
    out["mouthSurprise"] = out["jawOpen"] * 0.85 + funnel * 0.55

    blink = Vector()
    bdown = Vector()
    bup = Vector()
    binner = Vector()
    r = face.eye_rad
    for s, eye in ((1.0, face.eye_l), (-1.0, face.eye_r)):
        lat = gauss2(p.x - eye.x, 0.0, r * 1.35, 1.0)
        dz = p.z - eye.z
        if 0.0 <= dz <= r * 1.5:
            m = k * lat * (1.0 - dz / (r * 1.5))
            blink += Vector((0.0, -0.002, -(dz + r * 0.1) * 0.95)) * m
        elif -r * 1.1 <= dz < 0.0:
            m = k * lat * (1.0 + dz / (r * 1.1))
            blink += Vector((0.0, 0.0, -dz * 0.35)) * m
        bm = k * gauss2(p.x - s * face.half_ipd, p.z - (eye.z + r * 1.8), 0.032, 0.017)
        im = k * gauss2(p.x - s * face.half_ipd * 0.45, p.z - (eye.z + r * 1.8), 0.014, 0.014)
        bdown += Vector((-s * 0.003, -0.0015, -0.0065)) * bm + Vector((-s * 0.0025, -0.001, -0.0035)) * im
        # Arch: the brow lifts most over the pupil and a little less at the tail.
        arch = gauss2(p.x - s * face.half_ipd * 1.05, 0.0, 0.026, 1.0)
        bup += Vector((0.0, -0.001, 0.0065 + 0.0045 * arch)) * bm
        binner += Vector((0.0, 0.0, 0.009)) * im
    out["eyeBlink"] = blink
    out["browDown"] = bdown
    out["browUp"] = bup
    out["browInnerUp"] = binner
    return out


def build_shape_keys(obj, face: Face, amp: dict[str, float] | None = None) -> list[str]:
    co = world_verts(obj)
    w = vertex_weights(obj)
    R = obj.matrix_world.to_3x3().inverted()
    if obj.data.shape_keys is None:
        obj.shape_key_add(name="Basis", from_mix=False)
    deltas = [shape_deltas(p, w[i].get("Head", 0.0), face) for i, p in enumerate(co)]
    if amp is not None:
        for name in BLEND_SHAPES:
            amp[name] = max(amp.get(name, 0.0), max((d[name].length for d in deltas), default=0.0))
        amp["jaw_drop"] = max(amp.get("jaw_drop", 0.0), max((-d["jawOpen"].z for d in deltas), default=0.0))
    base_local = [v.co.copy() for v in obj.data.vertices]
    for name in BLEND_SHAPES:
        key = obj.shape_key_add(name=name, from_mix=False)
        flat: list[float] = []
        for i, b in enumerate(base_local):
            c = b + R @ deltas[i][name]
            flat.extend((c.x, c.y, c.z))
        key.data.foreach_set("co", flat)
        key.value = 0.0
    return [kb.name for kb in obj.data.shape_keys.key_blocks]


# --------------------------------------------------------------------------- materials

class Materials:
    def __init__(self, style: dict, recipe: dict, char_id: str):
        self.rules = style["material_rules"]
        self.recipe = recipe
        self.char_id = char_id
        self.cache: dict[str, bpy.types.Material] = {}
        self.categories: dict[str, str] = {}

    def principled(self, name: str):
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        nt = mat.node_tree
        bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
        return mat, nt, bsdf

    @staticmethod
    def set_in(node, names, value) -> None:
        for n in names:
            if n in node.inputs:
                node.inputs[n].default_value = value
                return

    def configure(self, bsdf, category: str, color_hex: str, bias: float = 0.0) -> None:
        rule = self.rules[category]
        bsdf.inputs["Base Color"].default_value = hex_to_linear(color_hex)
        bsdf.inputs["Roughness"].default_value = clamp(float(rule["roughness"]) + clamp(bias, -0.2, 0.2), 0.05, 1.0)
        bsdf.inputs["Metallic"].default_value = float(rule["metallic"])
        self.set_in(bsdf, ("Specular IOR Level", "Specular"), SPECULAR.get(category, 0.35))
        if category == "emissive":
            self.set_in(bsdf, ("Emission Color", "Emission"), hex_to_linear(color_hex))
            self.set_in(bsdf, ("Emission Strength",), float(rule.get("emissive_strength", 1.0)))
        else:
            self.set_in(bsdf, ("Emission Strength",), 0.0)

    def get(self, key: str) -> bpy.types.Material:
        if key in self.cache:
            return self.cache[key]
        spec = self.recipe["materials"][key]
        cat = spec["category"]
        if cat not in self.rules:
            raise BuildError(f"material {key}: unknown Style Bible category {cat!r}")
        mat, _nt, bsdf = self.principled(f"{self.char_id}_{key}")
        self.configure(bsdf, cat, spec["color"], float(spec.get("roughness_bias", 0.0)))
        if spec.get("roughness") is not None:
            bsdf.inputs["Roughness"].default_value = clamp(float(spec["roughness"]), 0.05, 1.0)
        self.cache[key] = mat
        self.categories[mat.name] = cat
        return mat

    def category_of(self, key: str) -> str:
        return self.recipe["materials"][key]["category"]

    @staticmethod
    def find_image(mat, want_normal: bool = False):
        if mat is None or not mat.use_nodes:
            return None
        for n in mat.node_tree.nodes:
            if n.type != "TEX_IMAGE" or n.image is None:
                continue
            nm = n.image.name.lower()
            is_normal = "normal" in nm
            if "rough" in nm:
                continue
            if is_normal == want_normal:
                return n.image
        return None

    @staticmethod
    def remap_image(src, name: str, target_hex: str, max_srgb: float,
                    lo: float = 0.72, hi: float = 1.08, keep_chroma: float = 0.15,
                    streak_hex: str | None = None, streak: float = 0.0, floor: float = 0.03):
        w, h = src.size
        if w == 0 or h == 0:
            return None
        px = np.empty(w * h * 4, dtype=np.float32)
        src.pixels.foreach_get(px)
        px = px.reshape(-1, 4)
        rgb = px[:, :3]
        lum = rgb @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
        mx = rgb.max(axis=1)
        mn = rgb.min(axis=1)
        sat = np.where(mx > 1e-4, (mx - mn) / np.maximum(mx, 1e-4), 0.0)
        skinish = (rgb[:, 0] >= rgb[:, 1]) & (rgb[:, 1] >= rgb[:, 2]) & (sat > 0.12) & (sat < 0.75) & (px[:, 3] > 0.5)
        ref = lum[skinish] if skinish.sum() > 256 else lum[px[:, 3] > 0.5]
        med = float(np.median(ref)) if ref.size else float(np.median(lum))
        med = max(med, 1e-3)
        ratio = np.clip(lum / med, lo, hi)[:, None]
        target = np.array(hex_to_srgb(target_hex), dtype=np.float32)[None, :]
        out = target * ratio
        if keep_chroma > 0:
            ref_rgb = rgb[skinish].mean(axis=0) if skinish.sum() > 256 else rgb.mean(axis=0)
            chroma = rgb * (target / np.maximum(ref_rgb[None, :], 1e-3))
            out = out * (1.0 - keep_chroma) + chroma * keep_chroma
        if streak_hex and streak > 0:
            sc = np.array(hex_to_srgb(streak_hex), dtype=np.float32)[None, :]
            m = np.clip((lum / med - 1.0) * 4.0, 0.0, 1.0)[:, None] * streak
            out = out * (1.0 - m) + sc * ratio * m
        out = np.clip(out, floor, max_srgb)
        res = np.concatenate([out, px[:, 3:4]], axis=1).astype(np.float32).ravel()
        img = bpy.data.images.new(name, w, h, alpha=True)
        img.pixels.foreach_set(res)
        try:
            img.pack()
        except Exception:
            pass
        return img

    def textured(self, name: str, category: str, color_hex: str, base_img, normal_img,
                 roughness: float | None = None, specular: float | None = None):
        mat, nt, bsdf = self.principled(name)
        self.configure(bsdf, category, color_hex)
        if roughness is not None:
            bsdf.inputs["Roughness"].default_value = roughness
        if specular is not None:
            self.set_in(bsdf, ("Specular IOR Level", "Specular"), specular)
        if base_img is not None:
            tex = nt.nodes.new("ShaderNodeTexImage")
            tex.image = base_img
            tex.location = (-500, 250)
            nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        if normal_img is not None:
            try:
                normal_img.colorspace_settings.name = "Non-Color"
            except Exception:
                pass
            ntex = nt.nodes.new("ShaderNodeTexImage")
            ntex.image = normal_img
            ntex.location = (-700, -200)
            nmap = nt.nodes.new("ShaderNodeNormalMap")
            nmap.location = (-350, -200)
            nmap.inputs["Strength"].default_value = float(self.rules[category].get("normal_strength", 0.25))
            nt.links.new(ntex.outputs["Color"], nmap.inputs["Color"])
            nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
        self.categories[mat.name] = category
        return mat

    def skin(self, original):
        sk = self.recipe["skin"]
        base = self.find_image(original)
        normal = self.find_image(original, want_normal=True)
        img = self.remap_image(base, f"T_{self.char_id}_skin", sk["color"], float(sk.get("max_srgb", 0.84)),
                               lo=float(sk.get("range_lo", 0.72)), hi=float(sk.get("range_hi", 1.08))) if base else None
        return self.textured(f"{self.char_id}_skin", "skin", sk["color"], img, normal,
                             roughness=float(sk.get("roughness", self.rules["skin"]["roughness"])),
                             specular=float(sk.get("specular", SPECULAR["skin"])))

    def hair(self, original):
        hr = self.recipe["hair"]
        base = self.find_image(original)
        normal = self.find_image(original, want_normal=True)
        img = None
        if base is not None:
            img = self.remap_image(base, f"T_{self.char_id}_hair", hr["color"], 0.72, lo=0.6, hi=1.25,
                                   keep_chroma=0.0, streak_hex=hr.get("streak_color"),
                                   streak=float(hr.get("streak_amount", 0.0)), floor=0.085)
        return self.textured(f"{self.char_id}_hair", "fabric", hr["color"], img, normal, roughness=0.78, specular=0.22)

    def solid(self, name: str, category: str, color_hex: str, roughness: float | None = None):
        mat, _nt, bsdf = self.principled(f"{self.char_id}_{name}")
        self.configure(bsdf, category, color_hex)
        if roughness is not None:
            bsdf.inputs["Roughness"].default_value = roughness
        self.categories[mat.name] = category
        return mat


def assign_material(obj, mat) -> None:
    obj.data.materials.clear()
    obj.data.materials.append(mat)
    obj.data.polygons.foreach_set("material_index", [0] * len(obj.data.polygons))


# --------------------------------------------------------------------------- garments

def boundary_loops(bm) -> list[tuple[list, list]]:
    bedges = [e for e in bm.edges if e.is_boundary]
    adj: dict = {}
    for e in bedges:
        a, b = e.verts
        adj.setdefault(a, []).append(e)
        adj.setdefault(b, []).append(e)
    seen: set = set()
    loops = []
    for e0 in bedges:
        if e0 in seen:
            continue
        start = e0.verts[0]
        verts = [start]
        edges = []
        cur, edge = start, e0
        while True:
            seen.add(edge)
            edges.append(edge)
            nxt = edge.other_vert(cur)
            if nxt is start:
                break
            verts.append(nxt)
            cand = [x for x in adj.get(nxt, []) if x not in seen]
            if not cand:
                break
            cur, edge = nxt, cand[0]
        if len(verts) >= 3:
            loops.append((verts, edges))
    return loops


def resample_loop(pts: list[Vector], spacing: float, smooth: int = 0) -> list[Vector]:
    """Evenly resample a closed polyline (drops duplicate / near-zero segments)."""
    n = len(pts)
    seg = [(pts[(i + 1) % n] - pts[i]).length for i in range(n)]
    total = sum(seg)
    count = max(8, int(round(total / max(spacing, 1e-4))))
    out, i, acc = [], 0, 0.0
    for k in range(count):
        d = total * k / count
        while i < n - 1 and acc + seg[i] < d:
            acc += seg[i]
            i += 1
        t = 0.0 if seg[i] < 1e-9 else (d - acc) / seg[i]
        out.append(pts[i].lerp(pts[(i + 1) % n], clamp(t, 0.0, 1.0)))
    for _ in range(smooth):
        out = [out[k].lerp((out[k - 1] + out[(k + 1) % count]) * 0.5, 0.5) for k in range(count)]
    return out


def loop_center(verts) -> Vector:
    return sum((v.co for v in verts), Vector()) / max(1, len(verts))


def remove_small_islands(bm, min_faces: int = 24) -> None:
    seen: set = set()
    kill = []
    for f in bm.faces:
        if f in seen:
            continue
        stack = [f]
        seen.add(f)
        island = []
        while stack:
            g = stack.pop()
            island.append(g)
            for e in g.edges:
                for h in e.link_faces:
                    if h not in seen:
                        seen.add(h)
                        stack.append(h)
        if len(island) < min_faces:
            kill.extend(island)
    if kill:
        bmesh.ops.delete(bm, geom=kill, context="FACES")
    loose = [v for v in bm.verts if not v.link_faces]
    if loose:
        bmesh.ops.delete(bm, geom=loose, context="VERTS")


def smooth_shell(bm, iters: int, boundary_iters: int = 4) -> None:
    interior = [v for v in bm.verts if not v.is_boundary]
    for _ in range(max(0, iters)):
        bmesh.ops.smooth_vert(bm, verts=interior, factor=0.5, use_axis_x=True, use_axis_y=True, use_axis_z=True)
    bverts = [v for v in bm.verts if v.is_boundary]
    for _ in range(boundary_iters):
        new = {}
        for v in bverts:
            nb = [e.other_vert(v).co for e in v.link_edges if e.is_boundary]
            if len(nb) == 2:
                new[v] = v.co.lerp((nb[0] + nb[1]) * 0.5, 0.5)
        for v, c in new.items():
            v.co = c


def extrude_rings(bm, edges, rings: int, ring_fn) -> list:
    cur = list(edges)
    created = []
    for k in range(1, rings + 1):
        res = bmesh.ops.extrude_edge_only(bm, edges=cur)
        nv = [g for g in res["geom"] if isinstance(g, bmesh.types.BMVert)]
        nvs = set(nv)
        for v in nv:
            v.co = ring_fn(v.co.copy(), k)
        cur = [g for g in res["geom"] if isinstance(g, bmesh.types.BMEdge) and all(x in nvs for x in g.verts)]
        created.extend(nv)
    return created


def tube_object(name: str, points: list[Vector], closed: bool, half_n: float, half_b: float,
                outward_ref: Vector | None = None, sides: int = 4,
                scales: list[float] | None = None) -> bpy.types.Object | None:
    n = len(points)
    if n < 3:
        return None
    verts: list[Vector] = []
    faces: list[tuple] = []
    prev = None
    for i, p in enumerate(points):
        sc = scales[i] if scales is not None else 1.0
        if closed:
            t = points[(i + 1) % n] - points[i - 1]
        else:
            t = points[min(i + 1, n - 1)] - points[max(i - 1, 0)]
        if t.length < 1e-9:
            t = Vector((1.0, 0.0, 0.0))
        t.normalize()
        if outward_ref is not None:
            ref = p - outward_ref
        elif prev is not None:
            ref = prev
        else:
            ref = Vector((0.0, 0.0, 1.0)) if abs(t.z) < 0.9 else Vector((1.0, 0.0, 0.0))
        nrm = ref - t * ref.dot(t)
        if nrm.length < 1e-9:
            nrm = Vector((0.0, 0.0, 1.0)) - t * t.z
        nrm.normalize()
        prev = nrm
        b = t.cross(nrm)
        if sides == 4:
            for sn, sb in ((1, 1), (-1, 1), (-1, -1), (1, -1)):
                verts.append(p + nrm * (sn * half_n * sc) + b * (sb * half_b * sc))
        else:
            for k in range(sides):
                a = 2.0 * math.pi * k / sides
                verts.append(p + nrm * (math.cos(a) * half_n * sc) + b * (math.sin(a) * half_b * sc))
    segs = n if closed else n - 1
    for i in range(segs):
        j = (i + 1) % n
        for k in range(sides):
            k2 = (k + 1) % sides
            faces.append((i * sides + k, j * sides + k, j * sides + k2, i * sides + k2))
    if not closed:
        faces.append(tuple(range(sides - 1, -1, -1)))
        faces.append(tuple((n - 1) * sides + k for k in range(sides)))
    return obj_from_pydata(name, verts, faces)


def box_object(name: str, center: Vector, size, xa: Vector, ya: Vector, za: Vector):
    hx, hy, hz = (float(s) * 0.5 for s in size)
    verts = [center + xa * (sx * hx) + ya * (sy * hy) + za * (sz * hz)
             for sz in (-1, 1) for sy in (-1, 1) for sx in (-1, 1)]
    faces = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    return obj_from_pydata(name, verts, faces)


class GarmentBuilder:
    def __init__(self, rig: Rig, body, mats: Materials, weight_src=None, bone_names: set[str] | None = None):
        self.rig = rig
        self.body = body
        self.mats = mats
        self.weight_src = weight_src
        self.bone_names = bone_names or set()
        self.weighted: set[str] = set()
        self.rigid: set[str] = set()
        self.weight_from: dict[str, bpy.types.Object] = {}
        self.co = world_verts(body)
        self.w = vertex_weights(body)
        self.dom = [dominant(wd) for wd in self.w]
        R = body.matrix_world.to_3x3()
        self.nrm = [(R @ v.normal).normalized() for v in body.data.vertices]
        self.body_bvh = BVHTree.FromPolygons(self.co, [tuple(p.vertices) for p in body.data.polygons])
        self.layers: list[tuple[str, BVHTree]] = []
        self.by_name: dict[str, bpy.types.Object] = {}
        self.cloth: list[bpy.types.Object] = []
        self.hard: list[bpy.types.Object] = []
        self.covers: list = []
        self.info: list[dict] = []
        self.skirts: dict[str, tuple[float, float, float]] = {}
        self.lower_names: list[str] = []

    # ---- region extraction
    def extract(self, name: str, mask: list[bool], min_island: int = 24):
        bm = bmesh.new()
        bm.from_mesh(self.body.data)
        bm.transform(self.body.matrix_world)
        bm.verts.ensure_lookup_table()
        kill = [f for f in bm.faces if not all(mask[v.index] for v in f.verts)]
        bmesh.ops.delete(bm, geom=kill, context="FACES")
        for layer in list(bm.verts.layers.deform.values()):
            bm.verts.layers.deform.remove(layer)
        for layer in list(bm.verts.layers.shape.values()):
            bm.verts.layers.shape.remove(layer)
        # The body is imported unwelded (UV seams are open cracks); weld so seams do
        # not become spurious hem/cuff loops or tears in the garment.
        bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-4)
        remove_small_islands(bm, min_island)
        if not bm.faces:
            bm.free()
            raise BuildError(f"garment {name}: empty region")
        return bm

    def layer_top(self, loc: Vector, n: Vector) -> float:
        top = 0.0
        o = loc + n * 1e-4
        for _name, bvh in self.layers:
            h = outer_hit(bvh, o, n)
            if h > top:
                top = h
        return top

    def clear_shell(self, bm, offset: float, clearance: float, extra=None) -> None:
        for v in bm.verts:
            loc, n, _i, _d = self.body_bvh.find_nearest(v.co)
            if loc is None:
                continue
            n = n.normalized()
            need = max(offset, self.layer_top(loc, n) + clearance)
            if extra is not None:
                need += extra(v.co)
            d = (v.co - loc).dot(n)
            if d < need:
                v.co += n * (need - d)

    def weight_shell(self, obj, smooth_iters: int = 3) -> None:
        """Weight a single-sided shell so Solidify copies identical weights to both
        faces; separately transferred inner/outer weights tear the thin rims."""
        if self.weight_src is None:
            return
        transfer_weights(obj, self.weight_src, self.bone_names)
        if obj.name in self.skirts:
            cut, hem, blend = self.skirts[obj.name]
            blend_to_bone(obj, "pelvis", lambda p, cut=cut, hem=hem, blend=blend: blend * smoothstep(cut + 0.04, hem, p.z))
        smooth_weights(obj, self.bone_names, iters=int(smooth_iters))
        enforce_weights(obj, self.weight_src, self.bone_names)
        self.weighted.add(obj.name)

    def orient_outward(self, bm) -> None:
        bm.normal_update()
        votes = 0
        faces = list(bm.faces)[:: max(1, len(bm.faces) // 400)]
        for f in faces:
            c = f.calc_center_median()
            loc, _n, _i, _d = self.body_bvh.find_nearest(c)
            if loc is not None:
                votes += 1 if f.normal.dot(c - loc) >= 0 else -1
        if votes < 0:
            bmesh.ops.reverse_faces(bm, faces=bm.faces[:])
            bm.normal_update()

    def finish(self, name: str, bm, mat_key: str, thickness: float, bevel: float,
               hard: bool | None = None, layer: bool = True, budget: int = 0, weight_smooth: int = 3,
               bevel_segments: int = 1):
        self.orient_outward(bm)
        obj = obj_from_bm(name, bm)
        t_raw = triangle_count(obj.data)
        decimate_to(obj, budget)
        t_dec = triangle_count(obj.data)
        self.weight_shell(obj, weight_smooth)
        cat = self.mats.category_of(mat_key)
        is_hard = (cat in HARD_CATEGORIES) if hard is None else hard
        solidify_bevel(obj, thickness, bevel, sharp_deg=35.0 if is_hard else 50.0, segments=bevel_segments)
        log(f"  {name}: shell {t_raw} -> decimated {t_dec} -> solid {triangle_count(obj.data)} tris")
        assign_material(obj, self.mats.get(mat_key))
        (self.hard if is_hard else self.cloth).append(obj)
        self.by_name[name] = obj
        if layer:
            self.layers.append((name, bvh_from_obj(obj)))
        self.info.append({"name": name, "material": mat_key, "category": cat,
                          "triangles": triangle_count(obj.data), "vertices": len(obj.data.vertices)})
        return obj

    # ---- masks
    def mask_upper(self, g: dict, margin: float = 0.0) -> list[bool]:
        L, X = self.rig.L, self.rig.X
        hem = self.rig.z(g.get("hem", ["hip", -0.03])) + margin
        top = L["neck"] + float(g.get("neck_extra", 0.01)) - margin * 1.2
        sleeves = g.get("sleeves", "wrist")
        xmax = {"wrist": X["wrist"] - float(g.get("cuff_gap", 0.02)),
                "elbow": X["elbow"] + 0.02,
                "short": X["shoulder"] + 0.1}.get(sleeves)
        neck = self.rig.bone["neck_01"]
        neck_r = float(g.get("neck_radius", 0.085))
        climb = float(g.get("neck_climb", 0.04))
        out = []
        for i, p in enumerate(self.co):
            d = self.dom[i]
            # Shoulder tops sit near neck height, so the cut is radial around the
            # neck column; a flat z cut lets the neckline wander over the shoulders.
            # Neck-weighted trapezius skin outside the column is kept up to ``climb`` so
            # broad male necklines close in on the neck instead of stopping mid-shoulder.
            radial = math.hypot(p.x - neck.x, p.y - neck.y)
            below_top = p.z <= top or (radial > neck_r and p.z <= top + (climb if d == "neck_01" else 0.12))
            ok = hem <= p.z and below_top and d != "Head" and not is_hand(d) and d not in FOOT_BONES
            if ok:
                if xmax is None:
                    ok = d not in ARM_BONES and abs(p.x) <= X["shoulder"] + 0.01 - margin
                else:
                    ok = abs(p.x) <= xmax - margin * 1.4
            out.append(ok)
        return out

    def mask_lower(self, g: dict, margin: float = 0.0) -> list[bool]:
        top = self.rig.z(g.get("top", ["waist", 0.02])) - margin
        bottom = self.rig.z(g.get("bottom", ["ankle", 0.05])) + margin
        allowed = LEG_BONES | {"pelvis", "spine_01", "root"}
        return [bottom <= p.z <= top and self.dom[i] in allowed and abs(p.x) < self.rig.X["elbow"]
                for i, p in enumerate(self.co)]

    def mask_boots(self, g: dict, margin: float = 0.0) -> list[bool]:
        top = self.rig.z(g.get("top", ["ankle", 0.12])) - margin
        allowed = LEG_BONES | FOOT_BONES
        return [p.z <= top and self.dom[i] in allowed for i, p in enumerate(self.co)]

    # ---- garment types
    def build_upper(self, g: dict):
        name = g["name"]
        bm = self.extract(name, self.mask_upper(g))
        smooth_shell(bm, int(g.get("smooth", 6)))
        lift = float(g.get("shoulder_lift", 0.0))
        X, L = self.rig.X, self.rig.L
        cy = self.rig.center_y
        skirt_spec = g.get("skirt") or {}
        hem_clear = float(skirt_spec.get("clearance", 0.0))
        hem_z = self.rig.z(g.get("hem", ["hip", -0.03]))
        extra = None
        if lift > 0 or hem_clear > 0:
            def extra(p, lift=lift, hem_clear=hem_clear, hem_z=hem_z):
                best = 0.0
                if lift > 0:
                    for s in (1.0, -1.0):
                        best = max(best, gauss2(p.x - s * X["shoulder"] * 0.85, p.z - (L["shoulder"] + 0.03), 0.09, 0.07))
                # Skirted coats gain room over the upper thighs before the skirt starts.
                return lift * best + hem_clear * smoothstep(L["hip"] + 0.05, hem_z, p.z)
        offset = float(g.get("offset", 0.01))
        clearance = float(g.get("clearance", 0.003))
        self.clear_shell(bm, offset, clearance, extra)

        loops = boundary_loops(bm)
        skirt = g.get("skirt")
        if skirt and loops:
            verts, edges = min(loops, key=lambda le: loop_center(le[0]).z)
            cut = loop_center(verts).z
            hem = self.rig.z(skirt["to"])
            rings = max(1, int(skirt.get("rings", 4)))
            flare = float(skirt.get("flare", 0.1))
            hem_clear = float(skirt.get("clearance", 0.0))
            step = (cut - hem) / rings

            def ring(co, k, cy=cy, flare=flare, rings=rings, step=step, cut=cut, hem_clear=hem_clear):
                t0 = (k - 1) / rings
                t1 = k / rings
                f = (1.0 + flare * t1) / (1.0 + flare * t0)
                rl = math.hypot(co.x, co.y - cy)
                if rl > 1e-6:
                    f += hem_clear * (t1 - t0) / rl
                return Vector((co.x * f, cy + (co.y - cy) * f, cut - step * k))
            created = extrude_rings(bm, edges, rings, ring)
            if hem_clear > 0:
                self.clear_skirt_rings(created, cut, hem, offset, clearance, hem_clear)
            self.skirts[name] = (cut, hem, float(skirt.get("pelvis_blend", 0.6)))
            loops = boundary_loops(bm)

        collar = g.get("collar")
        neck_loop = None
        if collar and loops:
            verts, _edges = max(loops, key=lambda le: loop_center(le[0]).z)
            neck_loop = [v.co.copy() for v in verts]

        trim_loops: list[tuple[list[Vector], Vector, float, bool]] = []
        trims = g.get("trims")
        thickness = float(g.get("thickness", 0.005))
        wanted = set(trims.get("loops", [])) if trims else set()
        if trims and loops:
            by_z = sorted(loops, key=lambda le: loop_center(le[0]).z)
            if "hem" in wanted:
                trim_loops.append(([v.co.copy() for v in by_z[0][0]], loop_center(by_z[0][0]), thickness, False))
            if "collar" in wanted and neck_loop is None:
                trim_loops.append(([v.co.copy() for v in by_z[-1][0]], loop_center(by_z[-1][0]), thickness, False))
            if "cuffs" in wanted:
                for verts, _e in loops:
                    if abs(loop_center(verts).x) > X["elbow"]:
                        trim_loops.append(([v.co.copy() for v in verts], loop_center(verts), thickness, False))

        obj = self.finish(name, bm, g["material"], thickness, 0.0,
                          budget=int(g.get("budget", SHELL_BUDGET["upper"])),
                          weight_smooth=int(g.get("weight_smooth", 3)))
        collar_obj = None
        if neck_loop is not None:
            collar_obj, top_pts, top_ctr, collar_t = self.build_stand_collar(
                name, neck_loop, collar, thickness, collar.get("material") or g["material"])
            if trims and "collar" in wanted:
                trim_loops.append((top_pts, top_ctr, collar_t, True))
        if trim_loops:
            tw = float(trims.get("width", 0.012)) * 0.5
            tt = float(trims.get("thickness", 0.003)) * 0.5
            for idx, (pts, ctr, push, on_collar) in enumerate(trim_loops):
                pts = resample_loop(pts, 0.018, smooth=3)
                pushed = []
                for p in pts:
                    rel = Vector((p.x - ctr.x, p.y - ctr.y, 0.0))
                    pushed.append(p + rel.normalized() * (push + tt) if rel.length > 1e-6 else p)
                t = tube_object(f"{name}_trim_{idx}", pushed, True, tt, tw, outward_ref=ctr)
                if t is not None:
                    self.finish_primitive(t, trims["material"], bevel=0.001, rigid_ok=False)
                    self.weight_from[t.name] = collar_obj if on_collar else obj
        if g.get("masks_body", True):
            self.covers.append(self.mask_upper(g, margin=0.05))
        self.attachments(g, default_target=name)
        return obj

    def clear_skirt_rings(self, created, cut: float, hem: float, offset: float, clearance: float,
                          hem_clear: float) -> None:
        """Inflate each skirt ring uniformly about the body column so every vertex keeps
        ``hem_clear`` (ramped toward the hem) above skin and the garments beneath it."""
        cy = self.rig.center_y
        rings: dict[float, list] = {}
        for v in created:
            rings.setdefault(round(v.co.z, 5), []).append(v)
        prev = 1.0
        for z, verts in sorted(rings.items(), reverse=True):
            t = clamp((cut - z) / max(1e-6, cut - hem), 0.0, 1.0)
            need_gap = max(offset, clearance + hem_clear * t)
            scale = prev
            for v in verts:
                rel = Vector((v.co.x, v.co.y - cy, 0.0))
                rl = rel.length
                if rl < 1e-6:
                    continue
                d = rel / rl
                hit = self.outermost(Vector((0.0, cy, z)) + d * 1.0, -d)
                if hit is None:
                    continue
                surf = 1.0 - hit[2]
                scale = max(scale, (surf + need_gap) / rl)
            if scale > 1.0:
                for v in verts:
                    v.co.x *= scale
                    v.co.y = cy + (v.co.y - cy) * scale
            prev = scale
            log(f"  skirt ring z={z:.3f}: clearance scale {scale:.3f}")

    def build_stand_collar(self, owner: str, loop_pts: list[Vector], spec: dict, shell_thickness: float,
                           mat_key: str):
        """A separate stand collar built from even angular rings around the neck axis.

        The base ring follows the (heavily smoothed) neckline just below the garment edge
        and sits outside it, so the irregular shell border stays hidden; the upper rings
        taper toward the neck at a fixed skin gap and an optional front notch forms lapels.
        Returns (object, top-ring points, top-ring center, collar thickness).
        """
        B = self.rig.bone
        nb, hd = B["neck_01"], B["Head"]
        n = int(spec.get("segments", 40))
        rings = max(2, int(spec.get("rings", 5)))
        height = float(spec.get("height", 0.04))
        gap = float(spec.get("gap", 0.007))
        clr = float(spec.get("clearance", 0.003))
        top_scale = float(spec.get("top_scale", 0.95))
        hug = clamp(float(spec.get("hug", 0.5)), 0.0, 1.0)
        roll = float(spec.get("roll", 0.0015))
        level = float(spec.get("level", 0.5))
        drop = float(spec.get("drop", 0.008))
        thickness = float(spec.get("thickness", shell_thickness))
        lap = spec.get("lapel") or {}
        lap_depth = float(lap.get("depth", 0.0))
        lap_turn = float(lap.get("turn", 0.0))
        lap_angle = math.radians(float(lap.get("angle", 50.0)))
        two_pi = 2.0 * math.pi

        def axis(z: float) -> Vector:
            t = clamp((z - nb.z) / max(1e-6, hd.z - nb.z), -0.5, 1.5)
            p = nb.lerp(hd, t)
            return Vector((p.x, p.y, z))

        def direction(a: float) -> Vector:
            return Vector((math.sin(a), -math.cos(a), 0.0))

        zmin: list = [None] * n
        for p in loop_pts:
            c = axis(p.z)
            a = math.atan2(p.x - c.x, -(p.y - c.y)) % two_pi
            k = int(a / two_pi * n) % n
            zmin[k] = p.z if zmin[k] is None else min(zmin[k], p.z)
        raw = circular_fill(zmin)
        zs = circular_smooth(raw, 10)
        lift = max(0.0, max(zs[k] - raw[k] for k in range(n)))
        z_base = [zs[k] - lift - drop for k in range(n)]
        mean_base = sum(z_base) / n

        angles = [two_pi * i / n for i in range(n)]
        front_w = [smoothstep(lap_angle, 0.0, min(a, two_pi - a)) if lap_depth > 0 or lap_turn > 0 else 0.0
                   for a in angles]
        z_top = [z_base[i] + (mean_base - z_base[i]) * level + height - lap_depth * front_w[i] for i in range(n)]
        ring_z = [[z_base[i] + (z_top[i] - z_base[i]) * (k / rings) for i in range(n)] for k in range(rings + 1)]

        def required(a: float, z: float):
            c = axis(z)
            d = direction(a)
            hit, nrm, _idx, dist = self.body_bvh.ray_cast(c, d, 0.3)
            if hit is None:
                return None
            # Garment depth is measured along the skin normal: a horizontal ray grazes
            # sloped trapezius shells and reports their whole width as thickness.
            nrm = nrm.normalized()
            if nrm.dot(d) < 0:
                nrm = -nrm
            return dist + max(gap, self.layer_top(hit, nrm) + clr)

        req = [[required(angles[i], ring_z[k][i]) for i in range(n)] for k in range(rings + 1)]
        base_req = circular_fill(req[0])
        top_req = circular_fill(req[rings])
        r0 = circular_smooth(base_req, 8)
        rt_skin = circular_smooth(top_req, 8)
        # ``hug`` pulls the top edge from the tapered base radius toward the neck-skin gap,
        # so a base that rides out over the trapezius still closes neatly around the neck.
        rt = []
        for i in range(n):
            lo = min(rt_skin[i], r0[i])
            tapered = r0[i] * top_scale
            rt.append(clamp(lo + max(0.0, tapered - lo) * (1.0 - hug), lo, r0[i]))

        radii = []
        for k in range(rings + 1):
            t = k / rings
            e = t * t * (3.0 - 2.0 * t)
            row = [r0[i] + (rt[i] - r0[i]) * e + roll * math.sin(math.pi * t) + lap_turn * front_w[i] * t * t
                   for i in range(n)]
            ratios = [req[k][i] / row[i] for i in range(n) if req[k][i] is not None and row[i] > 1e-6]
            s = max([1.0] + ratios)
            radii.append([r * s for r in row])

        bm = bmesh.new()
        grid = [[bm.verts.new(axis(ring_z[k][i]) + direction(angles[i]) * radii[k][i]) for i in range(n)]
                for k in range(rings + 1)]
        for k in range(rings):
            for i in range(n):
                j = (i + 1) % n
                bm.faces.new((grid[k][i], grid[k][j], grid[k + 1][j], grid[k + 1][i]))
        top_pts = [v.co.copy() for v in grid[rings]]
        top_ctr = axis(sum(z_top) / n)
        obj = self.finish(f"{owner}_collar", bm, mat_key, thickness, float(spec.get("bevel", 0.0018)),
                          hard=False, budget=0, weight_smooth=4, bevel_segments=2)
        move_group_weight(obj, "Head", "neck_01")
        log(f"  {owner}_collar: base r {min(r0):.3f}-{max(r0):.3f}, top r {min(rt):.3f}-{max(rt):.3f}, "
            f"height {height:.3f}, {n}x{rings} even rings")
        return obj, [p + Vector((0.0, 0.0, -float(spec.get("trim_drop", 0.006)))) for p in top_pts], top_ctr, thickness

    def build_lower(self, g: dict):
        name = g["name"]
        bm = self.extract(name, self.mask_lower(g))
        smooth_shell(bm, int(g.get("smooth", 5)))
        taper = float(g.get("taper", 1.0))
        if taper < 1.0:
            B = self.rig.bone
            knee, ankle = self.rig.L["knee"], self.rig.L["ankle"]
            for v in bm.verts:
                t = smoothstep(knee, ankle, v.co.z)
                if t <= 0:
                    continue
                side = "l" if v.co.x > 0 else "r"
                a, b = B[f"calf_{side}"], B[f"foot_{side}"]
                u = clamp((a.z - v.co.z) / max(1e-6, a.z - b.z), 0.0, 1.0)
                axis = a.lerp(b, u)
                k = 1.0 - (1.0 - taper) * t
                v.co.x = axis.x + (v.co.x - axis.x) * k
                v.co.y = axis.y + (v.co.y - axis.y) * k
        self.clear_shell(bm, float(g.get("offset", 0.007)), float(g.get("clearance", 0.003)))
        thickness = float(g.get("thickness", 0.004))
        obj = self.finish(name, bm, g["material"], thickness, 0.0,
                          budget=int(g.get("budget", SHELL_BUDGET["lower"])))
        self.lower_names.append(name)
        if g.get("masks_body", True):
            self.covers.append(self.mask_lower(g, margin=0.05))
        self.attachments(g, default_target=name)
        return obj

    def build_boots(self, g: dict):
        name = g["name"]
        bm = self.extract(name, self.mask_boots(g))
        smooth_shell(bm, int(g.get("smooth", 6)), boundary_iters=6)
        self.clear_shell(bm, float(g.get("offset", 0.009)), float(g.get("clearance", 0.003)))
        cuff = float(g.get("cuff", 1.0))
        if cuff > 1.0:
            for verts, edges in boundary_loops(bm):
                c = loop_center(verts)
                if c.z < self.rig.L["ankle"]:
                    continue
                f = cuff ** 0.5

                def cring(co, k, c=c, f=f):
                    return Vector((c.x + (co.x - c.x) * f, c.y + (co.y - c.y) * f, co.z + 0.008))
                extrude_rings(bm, edges, 2, cring)
        thickness = float(g.get("thickness", 0.006))
        sole = g.get("sole")
        sole_bm = None
        if sole:
            sole_bm = bm.copy()
            sole_bm.normal_update()
            kill = [f for f in sole_bm.faces if f.normal.z > -0.55]
            bmesh.ops.delete(sole_bm, geom=kill, context="FACES")
            remove_small_islands(sole_bm, 4)
        budget = int(g.get("budget", SHELL_BUDGET["boots"]))
        obj = self.finish(name, bm, g["material"], thickness, 0.0, hard=True, budget=budget)
        if sole_bm is not None and sole_bm.faces:
            for v in sole_bm.verts:
                v.co.z -= thickness
            sobj = obj_from_bm(f"{name}_sole", sole_bm)
            decimate_to(sobj, budget // 4)
            self.weight_shell(sobj)
            solidify_bevel(sobj, float(sole.get("thickness", 0.014)), 0.0, sharp_deg=35.0)
            assign_material(sobj, self.mats.get(sole["material"]))
            self.hard.append(sobj)
            self.by_name[sobj.name] = sobj
            self.info.append({"name": sobj.name, "material": sole["material"], "category": "rubber",
                              "triangles": triangle_count(sobj.data), "vertices": len(sobj.data.vertices)})
        elif sole_bm is not None:
            sole_bm.free()
        if g.get("masks_body", True):
            self.covers.append(self.mask_boots(g, margin=0.04))
        return obj

    def outermost(self, origin: Vector, direction: Vector, max_dist: float = 2.0):
        """First hit of a ray cast from outside against skin and every built layer."""
        best = None
        for bvh in [self.body_bvh] + [b for _n, b in self.layers]:
            hit, n, _i, dist = bvh.ray_cast(origin, direction, max_dist)
            if hit is not None and (best is None or dist < best[2]):
                best = (hit, n, dist)
        return best

    def build_belt(self, g: dict):
        # Body edges near the pelvis are ~3 cm, too coarse to cut a belt band from
        # skin faces, so the band is wrapped around the outermost surface instead.
        name = g["name"]
        bz = self.rig.z(g["z"])
        h = float(g.get("height", 0.045))
        clr = float(g.get("clearance", 0.004))
        cy = self.rig.center_y
        n_seg = 56
        radii = []
        for k in range(n_seg):
            a = 2.0 * math.pi * k / n_seg
            d = Vector((math.sin(a), -math.cos(a), 0.0))
            r = 0.0
            for dz in (-0.5, -0.25, 0.0, 0.25, 0.5):
                c = Vector((0.0, cy, bz + dz * h))
                hit = self.outermost(c + d * 1.0, -d)
                if hit is not None:
                    r = max(r, 1.0 - hit[2])
            radii.append(r)
        if max(radii) <= 0:
            raise BuildError(f"garment {name}: no surface around z={bz:.3f}")
        mean_r = sum(radii) / len(radii)
        radii = [r if r > 0 else mean_r for r in radii]
        for _ in range(6):
            radii = [max(radii[k], 0.5 * (radii[k - 1] + radii[(k + 1) % n_seg])) for k in range(n_seg)]
        bm = bmesh.new()
        rows = (bz - 0.5 * h, bz + 0.5 * h)
        ring = []
        for z in rows:
            row = []
            for k in range(n_seg):
                a = 2.0 * math.pi * k / n_seg
                r = radii[k] + clr
                row.append(bm.verts.new((math.sin(a) * r, cy - math.cos(a) * r, z)))
            ring.append(row)
        for k in range(n_seg):
            k2 = (k + 1) % n_seg
            bm.faces.new((ring[0][k], ring[0][k2], ring[1][k2], ring[1][k]))
        obj = self.finish(name, bm, g["material"], float(g.get("thickness", 0.006)), 0.0015, hard=True)
        self.rigid.add(name)
        self.attachments(g, default_target=name)
        return obj

    def build_strap(self, g: dict):
        name = g["name"]
        a = Vector((float(g["from"]["x"]), self.rig.z(g["from"]["z"])))
        b = Vector((float(g["to"]["x"]), self.rig.z(g["to"]["z"])))
        ab = b - a
        side = Vector((-ab.y, ab.x)).normalized()
        hw = float(g.get("width", 0.03)) * 0.5
        clr = float(g.get("clearance", 0.004))
        cy = self.rig.center_y
        n_len, across = 28, (-1.0, 0.0, 1.0)
        bm = bmesh.new()
        grid = []
        for i in range(n_len + 1):
            q = a + ab * (i / n_len)
            row = []
            for s in across:
                p2 = q + side * (s * hw)
                hit = self.outermost(Vector((p2.x, cy - 1.0, p2.y)), Vector((0.0, 1.0, 0.0)))
                if hit is None:
                    bm.free()
                    raise BuildError(f"garment {name}: strap leaves the body at x={p2.x:.3f} z={p2.y:.3f}")
                row.append(Vector((p2.x, hit[0].y - clr, p2.y)))
            grid.append(row)
        for _ in range(3):
            for s in range(len(across)):
                ys = [grid[i][s].y for i in range(n_len + 1)]
                for i in range(1, n_len):
                    grid[i][s].y = min(ys[i], 0.5 * (ys[i - 1] + ys[i + 1]))
        bv = [[bm.verts.new(p) for p in row] for row in grid]
        for i in range(n_len):
            for s in range(len(across) - 1):
                bm.faces.new((bv[i][s], bv[i + 1][s], bv[i + 1][s + 1], bv[i][s + 1]))
        return self.finish(name, bm, g["material"], float(g.get("thickness", 0.005)), 0.0012, hard=True)

    def build_plate(self, g: dict):
        name = g["name"]
        s = 1.0 if g.get("side", "left") == "left" else -1.0
        B = self.rig.bone
        sh = B["upperarm_l" if s > 0 else "upperarm_r"]
        center = Vector((sh.x * 0.92, sh.y, self.rig.L["shoulder"] + 0.035))
        r = float(g.get("radius", 0.09))
        allowed = {"clavicle_l", "clavicle_r", "upperarm_l", "upperarm_r", "spine_03"}
        mask = [(p - center).length <= r and self.nrm[i].z > -0.1 and self.dom[i] in allowed
                for i, p in enumerate(self.co)]
        bm = self.extract(name, mask, min_island=8)
        smooth_shell(bm, 6, boundary_iters=6)
        self.clear_shell(bm, float(g.get("offset", 0.0)), float(g.get("clearance", 0.006)))
        obj = self.finish(name, bm, g["material"], float(g.get("thickness", 0.012)), 0.003, hard=True)
        self.rigid.add(name)
        return obj

    # ---- attachments
    def finish_primitive(self, obj, mat_key: str, bevel: float = 0.003, layer: bool = False,
                         rigid_ok: bool = True):
        b = obj.modifiers.new("Bevel", "BEVEL")
        b.width = bevel
        b.segments = 2
        b.limit_method = "ANGLE"
        b.angle_limit = math.radians(35.0)
        b.use_clamp_overlap = True
        b.harden_normals = True
        apply_modifiers(obj)
        mark_sharp_by_angle(obj, 40.0)
        assign_material(obj, self.mats.get(mat_key))
        cat = self.mats.category_of(mat_key)
        (self.hard if cat in HARD_CATEGORIES else self.cloth).append(obj)
        if rigid_ok and max(obj.dimensions) < 0.25:
            self.rigid.add(obj.name)
        self.by_name[obj.name] = obj
        if layer:
            self.layers.append((obj.name, bvh_from_obj(obj)))
        self.info.append({"name": obj.name, "material": mat_key, "category": cat,
                          "triangles": triangle_count(obj.data), "vertices": len(obj.data.vertices)})
        return obj

    def place_box(self, spec: dict, default_target: str | None):
        name = spec["name"]
        z = self.rig.z(spec["z"])
        B = self.rig.bone
        axis_pt = B[spec["axis"]] if spec.get("axis") in B else Vector((0.0, self.rig.center_y, 0.0))
        center = Vector((axis_pt.x, axis_pt.y, z))
        if "angle" in spec:
            a = math.radians(float(spec["angle"]))
            d = Vector((math.sin(a), -math.cos(a), 0.0))
            lat = Vector((math.cos(a), math.sin(a), 0.0))
        else:
            d, lat = {"front": (Vector((0, -1, 0)), Vector((1, 0, 0))),
                      "back": (Vector((0, 1, 0)), Vector((-1, 0, 0))),
                      "left": (Vector((1, 0, 0)), Vector((0, 1, 0))),
                      "right": (Vector((-1, 0, 0)), Vector((0, -1, 0)))}[spec.get("face", "front")]
        origin = center + d * 1.0 + lat * float(spec.get("x", 0.0))
        target = spec.get("target", default_target)
        bvhs = [bvh for nm, bvh in self.layers if target in (None, "outer") or nm == target]
        best = None
        for bvh in bvhs:
            hit, n, _i, dist = bvh.ray_cast(origin, -d, 2.0)
            if hit is not None and (best is None or dist < best[2]):
                best = (hit, n, dist)
        if best is None:
            log(f"attachment {name}: no surface hit, skipped")
            return None
        hit, n, _ = best
        n = n.normalized()
        if n.dot(d) < 0:
            n = -n
        up = Vector((0.0, 0.0, 1.0))
        xa = up.cross(n)
        if xa.length < 1e-6:
            xa = lat.copy()
        xa.normalize()
        za = n.cross(xa).normalized()
        size = spec["size"]
        c = hit + n * (float(size[1]) * 0.5 - 0.001)
        obj = box_object(name, c, size, xa, n, za)
        return self.finish_primitive(obj, spec["material"], bevel=min(0.004, float(min(size)) * 0.3), layer=True)

    def attachments(self, g: dict, default_target: str | None) -> None:
        for spec in g.get("attachments", []):
            self.place_box(spec, default_target)

    def build(self, g: dict):
        t = g["type"]
        log(f"garment {g.get('name')} ({t})")
        if t == "upper":
            return self.build_upper(g)
        if t == "lower":
            return self.build_lower(g)
        if t == "boots":
            return self.build_boots(g)
        if t == "belt":
            return self.build_belt(g)
        if t == "strap":
            return self.build_strap(g)
        if t == "plate":
            return self.build_plate(g)
        if t == "box":
            return self.place_box(g, g.get("target"))
        raise BuildError(f"unknown garment type {t!r}")


# --------------------------------------------------------------------------- weights

def transfer_weights(dst, src, bone_names: set[str]) -> dict:
    dst.vertex_groups.clear()
    for vg in src.vertex_groups:
        if vg.name in bone_names:
            dst.vertex_groups.new(name=vg.name)
    mod = dst.modifiers.new("WeightTransfer", "DATA_TRANSFER")
    mod.object = src
    mod.use_object_transform = True
    mod.use_vert_data = True
    mod.data_types_verts = {"VGROUP_WEIGHTS"}
    mod.vert_mapping = "POLYINTERP_NEAREST"
    mod.layers_vgroup_select_src = "ALL"
    mod.layers_vgroup_select_dst = "NAME"
    mod.mix_mode = "REPLACE"
    mod.mix_factor = 1.0
    apply_modifiers(dst)
    for opname, kw in (("vertex_group_limit_total", {"group_select_mode": "ALL", "limit": MAX_INFLUENCES}),
                       ("vertex_group_normalize_all", {"group_select_mode": "ALL", "lock_active": False})):
        try:
            with bpy.context.temp_override(object=dst, active_object=dst,
                                           selected_objects=[dst], selected_editable_objects=[dst]):
                getattr(bpy.ops.object, opname)(**kw)
        except Exception as exc:  # enforced in Python below either way
            log(f"{opname} on {dst.name} skipped: {exc}")
    return enforce_weights(dst, src, bone_names)


def _weight_matrix(obj, bone_names: set[str]) -> tuple[list[str], np.ndarray]:
    names = [vg.name for vg in obj.vertex_groups if vg.name in bone_names]
    col = {vg.index: names.index(vg.name) for vg in obj.vertex_groups if vg.name in bone_names}
    W = np.zeros((len(obj.data.vertices), len(names)), dtype=np.float64)
    for v in obj.data.vertices:
        for g in v.groups:
            c = col.get(g.group)
            if c is not None:
                W[v.index, c] = g.weight
    return names, W


def _write_weights(obj, names: list[str], W: np.ndarray) -> None:
    for c, n in enumerate(names):
        vg = obj.vertex_groups.get(n) or obj.vertex_groups.new(name=n)
        col = W[:, c]
        nz = np.nonzero(col > 1e-4)[0]
        z = np.nonzero(col <= 1e-4)[0]
        if len(z):
            vg.remove([int(i) for i in z])
        for i in nz:
            vg.add([int(i)], float(col[i]), "REPLACE")


def smooth_weights(obj, bone_names: set[str], iters: int = 3, factor: float = 0.5) -> None:
    """Laplacian smoothing of skin weights along mesh edges."""
    if iters <= 0 or not obj.data.edges:
        return
    names, W = _weight_matrix(obj, bone_names)
    if not names:
        return
    n = len(W)
    e = np.empty(len(obj.data.edges) * 2, dtype=np.int64)
    obj.data.edges.foreach_get("vertices", e)
    e = e.reshape(-1, 2)
    deg = np.bincount(e.ravel(), minlength=n).astype(np.float64)
    deg[deg == 0] = 1.0
    for _ in range(iters):
        acc = np.zeros_like(W)
        np.add.at(acc, e[:, 0], W[e[:, 1]])
        np.add.at(acc, e[:, 1], W[e[:, 0]])
        W = W * (1.0 - factor) + (acc / deg[:, None]) * factor
    s = W.sum(axis=1, keepdims=True)
    W = np.where(s > 1e-8, W / np.maximum(s, 1e-8), W)
    _write_weights(obj, names, W)


def make_rigid(obj, bone_names: set[str]) -> None:
    """Give every vertex the object's mean weights so small hard parts move as one piece."""
    names, W = _weight_matrix(obj, bone_names)
    if not names or not len(W):
        return
    mean = W.mean(axis=0)
    order = np.argsort(-mean)[:MAX_INFLUENCES]
    keep = np.zeros_like(mean)
    keep[order] = mean[order]
    if keep.sum() <= 0:
        return
    keep /= keep.sum()
    _write_weights(obj, names, np.tile(keep, (len(W), 1)))


def enforce_weights(obj, src, bone_names: set[str]) -> dict:
    names = {vg.index: vg.name for vg in obj.vertex_groups}
    removals: dict[int, list[int]] = {}
    unweighted = []
    for v in obj.data.vertices:
        items = [(g.group, g.weight) for g in v.groups if g.weight > 1e-4 and names.get(g.group) in bone_names]
        items.sort(key=lambda t: -t[1])
        keep = items[:MAX_INFLUENCES]
        total = sum(wt for _g, wt in keep)
        keep_ids = {g for g, _w in keep}
        for g in v.groups:
            if g.group not in keep_ids:
                removals.setdefault(g.group, []).append(v.index)
            elif total > 0:
                g.weight = g.weight / total
        if total <= 0:
            unweighted.append(v.index)
    for gi, ids in removals.items():
        obj.vertex_groups[gi].remove(ids)
    if unweighted:
        fallback_nearest_weights(obj, src, unweighted, bone_names)
    return {"unweighted_fixed": len(unweighted)}


def fallback_nearest_weights(obj, src, ids: list[int], bone_names: set[str]) -> None:
    sco = world_verts(src)
    sw = vertex_weights(src)
    from mathutils.kdtree import KDTree
    kd = KDTree(len(sco))
    for i, c in enumerate(sco):
        kd.insert(c, i)
    kd.balance()
    M = obj.matrix_world
    for vi in ids:
        _c, si, _d = kd.find(M @ obj.data.vertices[vi].co)
        items = sorted(((n, w) for n, w in sw[si].items() if n in bone_names), key=lambda t: -t[1])[:MAX_INFLUENCES]
        total = sum(w for _n, w in items) or 1.0
        for n, w in items:
            vg = obj.vertex_groups.get(n) or obj.vertex_groups.new(name=n)
            vg.add([vi], w / total, "REPLACE")


def blend_to_bone(obj, bone: str, factor_fn) -> None:
    """Pull long hems toward one bone so they swing as a panel instead of splitting per leg."""
    tgt = obj.vertex_groups.get(bone) or obj.vertex_groups.new(name=bone)
    M = obj.matrix_world
    for v in obj.data.vertices:
        t = factor_fn(M @ v.co)
        if t <= 0.0:
            continue
        for g in v.groups:
            g.weight *= (1.0 - t)
        cur = next((g.weight for g in v.groups if g.group == tgt.index), 0.0)
        tgt.add([v.index], cur + t, "REPLACE")


def move_group_weight(obj, src: str, dst: str) -> None:
    sg = obj.vertex_groups.get(src)
    if sg is None:
        return
    tg = obj.vertex_groups.get(dst) or obj.vertex_groups.new(name=dst)
    moved = []
    for v in obj.data.vertices:
        w = next((g.weight for g in v.groups if g.group == sg.index), 0.0)
        if w <= 0.0:
            continue
        cur = next((g.weight for g in v.groups if g.group == tg.index), 0.0)
        tg.add([v.index], cur + w, "REPLACE")
        moved.append(v.index)
    if moved:
        sg.remove(moved)


def bind_rigid(obj, arm, bone: str = "Head") -> None:
    obj.vertex_groups.clear()
    vg = obj.vertex_groups.new(name=bone)
    vg.add(list(range(len(obj.data.vertices))), 1.0, "REPLACE")
    parent_to_armature(obj, arm)


def parent_to_armature(obj, arm) -> None:
    mw = obj.matrix_world.copy()
    obj.parent = arm
    obj.matrix_parent_inverse = arm.matrix_world.inverted()
    obj.matrix_world = mw
    for m in [m for m in obj.modifiers if m.type == "ARMATURE"]:
        obj.modifiers.remove(m)
    mod = obj.modifiers.new("Armature", "ARMATURE")
    mod.object = arm
    mod.use_vertex_groups = True


def weight_report(obj, bone_names: set[str]) -> dict:
    names = {vg.index: vg.name for vg in obj.vertex_groups}
    over = bad_sum = zero = foreign = 0
    for v in obj.data.vertices:
        ws = [(names.get(g.group), g.weight) for g in v.groups if g.weight > 1e-4]
        if len(ws) > MAX_INFLUENCES:
            over += 1
        if not ws:
            zero += 1
            continue
        if any(n not in bone_names for n, _w in ws):
            foreign += 1
        if abs(sum(w for _n, w in ws) - 1.0) > 0.02:
            bad_sum += 1
    return {"vertices": len(obj.data.vertices), "over_4_influences": over, "non_normalized": bad_sum,
            "unweighted": zero, "non_bone_groups": foreign,
            "ok": over == 0 and bad_sum == 0 and zero == 0 and foreign == 0}


# --------------------------------------------------------------------------- body masking

def mask_body(body, covers: list[list[bool]]) -> int:
    if not covers:
        return 0
    n = len(body.data.vertices)
    covered = [any(c[i] for c in covers) for i in range(n)]
    bm = bmesh.new()
    bm.from_mesh(body.data)
    bm.verts.ensure_lookup_table()
    kill = [f for f in bm.faces if all(covered[v.index] for v in f.verts)]
    count = len(kill)
    if kill:
        bmesh.ops.delete(bm, geom=kill, context="FACES")
        loose = [v for v in bm.verts if not v.link_faces]
        if loose:
            bmesh.ops.delete(bm, geom=loose, context="VERTS")
    bm.to_mesh(body.data)
    bm.free()
    body.data.update()
    return count


# --------------------------------------------------------------------------- hair

def build_hair(recipe: dict, base: str, base_dir: Path, rig: Rig, face: Face, head_xform: Matrix,
               arm, mats: Materials, char_id: str) -> list[bpy.types.Object]:
    hr = recipe["hair"]
    path = base_dir / hr["file"]
    if not path.is_file():
        raise BuildError(f"hair asset missing: {path}")
    objs = [o for o in import_gltf(path) if o.type == "MESH"]
    for o in list(bpy.data.objects):
        if o.type == "EMPTY" and not o.children and o.name.startswith(Path(hr["file"]).stem):
            bpy.data.objects.remove(o)
    if not objs:
        raise BuildError(f"hair asset {path.name} has no mesh")
    original_mat = objs[0].active_material
    hair = []
    src_base = hr.get("source_base", base)
    shift = HEAD_ANCHORS[base] - HEAD_ANCHORS[src_base] if src_base != base else Vector()
    crown = rig.bone["Head"] + Vector((0.0, 0.0, 0.1))
    scale = hr.get("scale", [1.0, 1.0, 1.0])
    S = Matrix.Diagonal(Vector((float(scale[0]), float(scale[1]), float(scale[2]), 1.0)))
    fit = Matrix.Translation(crown) @ S @ Matrix.Translation(-crown) @ head_xform @ Matrix.Translation(shift)
    trim = rig.z(hr["trim_below"]) if hr.get("trim_below") is not None else None
    sweep = float(hr.get("sweep_back", 0.0))
    for o in objs:
        mw = o.matrix_world.copy()
        o.parent = None
        o.data.transform(mw)
        o.matrix_world = Matrix.Identity(4)
        o.data.transform(fit)
        if o.data.shape_keys:
            o.shape_key_clear()
        bm = bmesh.new()
        bm.from_mesh(o.data)
        if sweep:
            for v in bm.verts:
                v.co.y += sweep * clamp((v.co.z - face.eye_z) / 0.12, 0.0, 1.0)
        if trim is not None:
            dead = [v for v in bm.verts if v.co.z < trim]
            if dead:
                bmesh.ops.delete(bm, geom=dead, context="VERTS")
        remove_small_islands(bm, 6)
        bm.to_mesh(o.data)
        bm.free()
        o.name = f"{char_id}_hair"
        hair.append(o)
    mat = mats.hair(original_mat)
    for o in hair:
        assign_material(o, mat)
        set_all_smooth(o)
        bind_rigid(o, arm, "Head")

    pt = hr.get("ponytail")
    if pt:
        anchor = Vector((0.0, face.back_y, face.eye_z)) + Vector(pt.get("anchor", [0, 0, 0]))
        ctrl = [anchor + Vector(p) for p in pt["points"]]
        radii_c = [float(r) for r in pt["radii"]]
        pts, radii = catmull(ctrl, radii_c, 6)
        tail = tube_object(f"{char_id}_ponytail", pts, False, 1.0, 1.0, sides=10, scales=radii)
        if tail is not None:
            mark_sharp_by_angle(tail, 80.0)
            set_all_smooth(tail)
            assign_material(tail, mat)
            bind_rigid(tail, arm, "Head")
            hair.append(tail)
            tie_key = pt.get("tie_material")
            if tie_key:
                t0 = (pts[1] - pts[0]).normalized()
                ref = Vector((1.0, 0.0, 0.0))
                u = (ref - t0 * ref.dot(t0)).normalized()
                v = t0.cross(u)
                rr = radii[1] * 1.15
                ring_pts = [pts[1] + (u * math.cos(a) + v * math.sin(a)) * rr
                            for a in (2.0 * math.pi * i / 16 for i in range(16))]
                tie = tube_object(f"{char_id}_hair_tie", ring_pts, True, 0.004, 0.006, outward_ref=pts[1])
                if tie is not None:
                    set_all_smooth(tie)
                    assign_material(tie, mats.get(tie_key))
                    bind_rigid(tie, arm, "Head")
                    hair.append(tie)
    return hair


def catmull(pts: list[Vector], radii: list[float], sub: int) -> tuple[list[Vector], list[float]]:
    P = [pts[0]] + pts + [pts[-1]]
    R = [radii[0]] + radii + [radii[-1]]
    out, rout = [], []
    for i in range(1, len(P) - 2):
        p0, p1, p2, p3 = P[i - 1], P[i], P[i + 1], P[i + 2]
        for k in range(sub):
            t = k / sub
            t2, t3 = t * t, t * t * t
            out.append(0.5 * ((2.0 * p1) + (p2 - p0) * t + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2
                              + (3.0 * p1 - p0 - 3.0 * p2 + p3) * t3))
            rout.append(R[i] + (R[i + 1] - R[i]) * t)
    out.append(pts[-1].copy())
    rout.append(radii[-1])
    return out, rout


# --------------------------------------------------------------------------- pose check

def eval_mesh(obj):
    dg = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    me = ev.to_mesh()
    M = ev.matrix_world.copy()
    R = M.to_3x3()
    co = [M @ v.co for v in me.vertices]
    nr = [(R @ v.normal).normalized() for v in me.vertices]
    polys = [tuple(p.vertices) for p in me.polygons]
    edges = [tuple(e.vertices) for e in me.edges]
    ev.to_mesh_clear()
    return co, nr, polys, edges


def reset_pose(arm) -> None:
    for pb in arm.pose.bones:
        pb.matrix_basis = Matrix.Identity(4)
    bpy.context.view_layer.update()


def apply_pose(arm, spec) -> None:
    reset_pose(arm)
    for bone, axis, deg in spec:
        pb = arm.pose.bones.get(bone)
        if pb is None:
            continue
        M = pb.matrix.copy()
        head = M.translation.copy()
        R = Matrix.Rotation(math.radians(deg), 4, axis)
        pb.matrix = Matrix.Translation(head) @ R @ Matrix.Translation(-head) @ M
        bpy.context.view_layer.update()


def layer_samples(inner, outer) -> list[tuple[int, float]]:
    """Inner-garment vertices whose outward normal meets ``outer`` within 5 cm (call at rest)."""
    ico, inr, _p, _e = eval_mesh(inner)
    oco, _onr, opolys, _oe = eval_mesh(outer)
    bvh = BVHTree.FromPolygons(oco, opolys)
    out = []
    for vi in range(0, len(ico), max(1, len(ico) // 4000)):
        hit, _n, _i, dist = bvh.ray_cast(ico[vi] + inr[vi] * 1e-4, inr[vi], 0.05)
        if hit is not None:
            out.append((vi, dist))
    return out


def layer_pokes(inner, outer, samples: list[tuple[int, float]]) -> list[list[float]]:
    """Posed positions of samples whose inner garment ends up outside ``outer``."""
    ico, inr, _p, _e = eval_mesh(inner)
    oco, _onr, opolys, _oe = eval_mesh(outer)
    bvh = BVHTree.FromPolygons(oco, opolys)
    hits = []
    for vi, _d in samples:
        p, n = ico[vi], inr[vi]
        behind, _hn, _i, depth = bvh.ray_cast(p - n * 1e-4, -n, 0.03)
        if behind is None or depth <= 0.002:
            continue
        ahead, _an, _ai, _ad = bvh.ray_cast(p + n * 1e-4, n, 0.08)
        if ahead is None:
            hits.append([round(p.x, 3), round(p.y, 3), round(p.z, 3), round(depth, 4)])
    return hits


def pose_check(arm, body, garments: list, layer_pairs: list | None = None) -> dict:
    reset_pose(arm)
    pairs = [(a, b, layer_samples(a, b)) for a, b in (layer_pairs or [])]
    reset_pose(arm)
    bco, bnr, _bp, _be = eval_mesh(body)
    rest = []
    for g in garments:
        co, _nr, polys, edges = eval_mesh(g)
        rest.append({"obj": g, "bvh": BVHTree.FromPolygons(co, polys),
                     "edges": edges, "len": [(co[a] - co[b]).length for a, b in edges]})
    stride = max(1, len(bco) // 6000)
    tested: list[tuple[int, int, float]] = []
    for vi in range(0, len(bco), stride):
        best = None
        for gi, r in enumerate(rest):
            hit, _n, _i, dist = r["bvh"].ray_cast(bco[vi] + bnr[vi] * 1e-4, bnr[vi], 0.05)
            if hit is not None and (best is None or dist < best[1]):
                best = (gi, dist)
        if best is not None:
            tested.append((vi, best[0], best[1]))
    results = []
    for pname, spec in POSES:
        apply_pose(arm, spec)
        pco, pnr, _p, _e = eval_mesh(body)
        posed = []
        stretch_max = 0.0
        stretched = 0
        total_edges = 0
        stretch_by_garment: dict[str, int] = {}
        for r in rest:
            co, _nr, polys, edges = eval_mesh(r["obj"])
            posed.append(BVHTree.FromPolygons(co, polys))
            if len(edges) == len(r["edges"]):
                for (a, b), l0 in zip(edges, r["len"]):
                    if l0 < 1e-6:
                        continue
                    ratio = (co[a] - co[b]).length / l0
                    total_edges += 1
                    stretch_max = max(stretch_max, ratio)
                    if ratio > 1.6:
                        stretched += 1
                        nm = r["obj"].name
                        stretch_by_garment[nm] = stretch_by_garment.get(nm, 0) + 1
        pokes = 0
        max_depth = 0.0
        per_garment: dict[str, int] = {}
        for vi, gi, _d0 in tested:
            if vi >= len(pco):
                continue
            p, n = pco[vi], pnr[vi]
            hit, _hn, _i, depth = posed[gi].ray_cast(p - n * 1e-4, -n, 0.03)
            if hit is None:
                continue
            outward, _on, _oi, _od = posed[gi].ray_cast(p + n * 1e-4, n, 0.08)
            if outward is None and depth > 0.002:
                pokes += 1
                max_depth = max(max_depth, depth)
                nm = rest[gi]["obj"].name
                per_garment[nm] = per_garment.get(nm, 0) + 1
        ratio = pokes / max(1, len(tested))
        stretch_ratio = stretched / max(1, total_edges)
        limit = 0.005 if pname == "rest_tpose" else 0.03
        layer: dict[str, int] = {}
        layer_points: list[list[float]] = []
        layer_tested = 0
        for inner, outer, samples in pairs:
            layer_tested += len(samples)
            hits = layer_pokes(inner, outer, samples)
            layer[f"{inner.name}>{outer.name}"] = len(hits)
            layer_points.extend(hits[:8])
        layer_total = sum(layer.values())
        layer_ratio = layer_total / max(1, layer_tested)
        layer_ok = layer_total == 0 if pname in LAYER_GATED_POSES else True
        passed = ratio <= limit and stretch_ratio <= 0.01 and layer_ok
        results.append({"pose": pname, "tested_vertices": len(tested), "poke_vertices": pokes,
                        "poke_ratio": round(ratio, 5), "max_poke_depth_m": round(max_depth, 4),
                        "poke_by_garment": per_garment, "stretch_by_garment": stretch_by_garment,
                        "layer_tested_vertices": layer_tested, "layer_poke_vertices": layer_total,
                        "layer_poke_ratio": round(layer_ratio, 5), "layer_pokes": layer,
                        "layer_poke_points": layer_points,
                        "max_edge_stretch": round(stretch_max, 3),
                        "overstretched_edge_ratio": round(stretch_ratio, 5), "passed": passed})
    reset_pose(arm)
    return {"poses": results, "passed": all(r["passed"] for r in results)}


# --------------------------------------------------------------------------- export + glb validation

def read_glb_json(path: Path) -> dict:
    data = path.read_bytes()
    magic, _ver, _length = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF":
        raise BuildError(f"{path} is not a GLB")
    clen, _ctype = struct.unpack_from("<II", data, 12)
    return json.loads(data[20:20 + clen].decode("utf-8"))


def validate_glb(out: Path, source_gltf: Path) -> dict:
    doc = read_glb_json(out)
    src = json.loads(source_gltf.read_text(encoding="utf-8"))
    src_joints = {src["nodes"][j]["name"]: src["nodes"][j] for j in src["skins"][0]["joints"]}
    skins = doc.get("skins", [])
    joints = {}
    if skins:
        joints = {doc["nodes"][j]["name"]: doc["nodes"][j] for j in skins[0]["joints"]}
    mismatched = []
    for name, sn in src_joints.items():
        dn = joints.get(name)
        if dn is None:
            mismatched.append(name)
            continue
        q0 = sn.get("rotation", [0, 0, 0, 1])
        q1 = dn.get("rotation", [0, 0, 0, 1])
        t0 = sn.get("translation", [0, 0, 0])
        t1 = dn.get("translation", [0, 0, 0])
        if abs(sum(a * b for a, b in zip(q0, q1))) < 0.9995 or math.dist(t0, t1) > 2e-4:
            mismatched.append(name)
    tris = 0
    targets: dict[str, list[str]] = {}
    for m in doc.get("meshes", []):
        for prim in m.get("primitives", []):
            if "indices" in prim and prim.get("mode", 4) == 4:
                tris += doc["accessors"][prim["indices"]]["count"] // 3
        names = (m.get("extras") or {}).get("targetNames")
        if names:
            targets[m.get("name", "")] = names
    return {"skins": len(skins), "joint_count": len(joints), "joint_names_match": set(joints) == set(src_joints),
            "rest_mismatched_joints": mismatched, "skeleton_rest_match": not mismatched and len(joints) == EXPECTED_BONES,
            "triangles": tris, "materials": len(doc.get("materials", [])), "images": len(doc.get("images", [])),
            "morph_targets": targets}


def export_glb(out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    op = bpy.ops.export_scene.gltf
    op(**op_kwargs(op, filepath=str(out), export_format="GLB", use_selection=False,
                   export_apply=False, export_skins=True, export_morph=True, export_morph_normal=False,
                   export_animations=False, export_yup=True, export_texcoords=True, export_normals=True,
                   export_tangents=False, export_materials="EXPORT", export_image_format="AUTO",
                   export_cameras=False, export_lights=False, export_extras=False,
                   export_all_influences=False, export_def_bones=False,
                   export_rest_position_armature=True, export_vertex_color="NONE"))


# --------------------------------------------------------------------------- main

def build(args: argparse.Namespace) -> dict:
    t0 = time.time()
    recipe_doc = json.loads(resolve(args.recipe).read_text(encoding="utf-8"))
    style = json.loads(resolve(args.style).read_text(encoding="utf-8"))
    chars = recipe_doc.get("characters", {})
    if args.character not in chars:
        raise BuildError(f"character {args.character!r} not in recipe ({', '.join(sorted(chars))})")
    recipe = chars[args.character]
    issues = validate_recipe_colors(recipe, style)
    if issues:
        raise BuildError("recipe violates the Style Bible: " + "; ".join(issues))
    base = recipe["base"]
    base_dir = resolve(args.base_dir) if args.base_dir else (ROOT / recipe_doc["base_dir"] if recipe_doc.get("base_dir") else DEFAULT_BASE_DIR)
    src_path = base_dir / BASE_FILES[base]
    if not src_path.is_file():
        raise BuildError(f"base character missing: {src_path}")
    char_id = args.character

    bpy.ops.wm.read_factory_settings(use_empty=True)
    imported = import_gltf(src_path)
    arms = [o for o in imported if o.type == "ARMATURE"]
    if len(arms) != 1:
        raise BuildError(f"expected one armature in {src_path.name}, got {len(arms)}")
    arm = arms[0]
    arm.name = f"{char_id}_Armature"
    arm.data.pose_position = "POSE"
    bone_names = {b.name for b in arm.data.bones}
    if len(bone_names) != EXPECTED_BONES:
        raise BuildError(f"expected {EXPECTED_BONES} bones, found {len(bone_names)}")
    meshes = [o for o in imported if o.type == "MESH"]
    body = max(meshes, key=lambda o: len(o.data.vertices))
    # The source file ships an unskinned helper Icosphere below the feet; it breaks grounding.
    removed_helpers = []
    for o in list(meshes):
        if o is not body and not o.vertex_groups:
            removed_helpers.append(o.name)
            meshes.remove(o)
            bpy.data.objects.remove(o)
    if removed_helpers:
        log(f"removed unskinned helper meshes: {removed_helpers}")
    brows = next((o for o in meshes if o is not body and "brow" in o.name.lower()), None)
    eyes = next((o for o in meshes if o is not body and o is not brows and "eye" in o.name.lower()), None)
    if eyes is None:
        rest = [o for o in meshes if o not in (body, brows)]
        eyes = rest[0] if rest else None
    body.name = f"{char_id}_body"
    for o in meshes:
        if o.data.shape_keys:
            o.shape_key_clear()

    rig = Rig(arm, body)
    fields, head_xform = proportion_fields(rig, recipe.get("proportions", {}))
    for o in meshes:
        co = world_verts(o)
        apply_fields(co, vertex_weights(o), fields)
        set_world_verts(o, co)
    rig.refresh(body)

    bco, bw = world_verts(body), vertex_weights(body)
    face = Face(rig, bco, bw, eyes)
    sculpt_face(bco, bw, face, recipe.get("face", {}))
    set_world_verts(body, bco)
    if brows is not None:
        brc = world_verts(brows)
        sculpt_face(brc, [{"Head": 1.0}] * len(brc), face, {"brow": recipe.get("face", {}).get("brow", 0.0)})
        set_world_verts(brows, brc)
    rig.refresh(body)

    mats = Materials(style, recipe, char_id)
    weight_src = body.copy()
    weight_src.data = body.data.copy()
    weight_src.modifiers.clear()
    weight_src.parent = None
    weight_src.matrix_world = body.matrix_world.copy()
    weight_src.name = "_weight_source"
    link(weight_src)

    gb = GarmentBuilder(rig, body, mats, weight_src, bone_names)
    for g in recipe.get("garments", []):
        gb.build(g)
    garments = gb.cloth + gb.hard
    weights_info = {}
    for g in garments:
        if g.name in gb.weighted:
            weights_info[g.name] = enforce_weights(g, weight_src, bone_names)
        elif g.name in gb.weight_from:
            weights_info[g.name] = transfer_weights(g, gb.weight_from[g.name], bone_names)
            smooth_weights(g, bone_names, iters=4)
            weights_info[g.name]["weights_from"] = gb.weight_from[g.name].name
        else:
            weights_info[g.name] = transfer_weights(g, weight_src, bone_names)
            smooth_weights(g, bone_names, iters=2)
        if g.name in gb.rigid:
            make_rigid(g, bone_names)
            weights_info[g.name]["rigid"] = True
        weights_info[g.name].update(enforce_weights(g, weight_src, bone_names))
        parent_to_armature(g, arm)

    masked = mask_body(body, gb.covers)
    log(f"masked {masked} hidden body faces")

    original_body_mat = body.active_material
    skin = mats.skin(original_body_mat)
    assign_material(body, skin)
    if "sharp_edge" in body.data.attributes:
        body.data.attributes.remove(body.data.attributes["sharp_edge"])
    set_all_smooth(body)
    if brows is not None:
        assign_material(brows, mats.solid("eyebrows", "fabric", recipe.get("eyebrow_color", recipe["hair"]["color"]), 0.82))
        set_all_smooth(brows)

    hair = build_hair(recipe, base, base_dir, rig, face, head_xform, arm, mats, char_id)

    amp: dict[str, float] = {}
    shape_keys = {body.name: build_shape_keys(body, face, amp)}
    if brows is not None:
        shape_keys[brows.name] = build_shape_keys(brows, face, amp)

    bpy.data.objects.remove(weight_src)

    pose = {"skipped": True, "passed": None}
    if not args.skip_pose_check:
        pairs = [(gb.by_name[lo], gb.by_name[sk]) for sk in gb.skirts for lo in gb.lower_names
                 if lo in gb.by_name and sk in gb.by_name]
        pose = pose_check(arm, body, garments, pairs)

    all_meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    weights = {o.name: weight_report(o, bone_names) for o in all_meshes}

    reset_pose(arm)
    ground = min(min(c.z for c in eval_mesh(o)[0]) for o in all_meshes if o.data.vertices)
    crown = max(c.z for c in eval_mesh(body)[0])
    height = float(recipe["height_m"])
    scale = height / max(1e-6, crown - ground)
    arm.scale = (scale, scale, scale)
    arm.location = (0.0, 0.0, -ground * scale)
    bpy.context.view_layer.update()
    final_min = min(min(c.z for c in eval_mesh(o)[0]) for o in all_meshes if o.data.vertices)
    final_top = max(c.z for c in eval_mesh(body)[0])

    if args.save_blend:
        bpy.ops.wm.save_as_mainfile(filepath=str(resolve(args.save_blend)), check_existing=False)

    for o in all_meshes:
        o.data.name = o.name
    out = resolve(args.out)
    export_glb(out)
    glb = validate_glb(out, src_path)

    report = {
        "ok": True,
        "character": char_id,
        "display_name": recipe.get("display_name", char_id),
        "base": base,
        "blender_version": bpy.app.version_string,
        "out": str(out),
        "bytes": out.stat().st_size,
        "height_m": round(final_top - final_min, 4),
        "target_height_m": height,
        "ground_z": round(final_min, 5),
        "armature_scale": round(scale, 6),
        "bone_count": len(bone_names),
        "triangles": glb["triangles"],
        "triangles_by_object": {o.name: triangle_count(o.data) for o in all_meshes},
        "garments": gb.info,
        "hair_objects": [o.name for o in hair],
        "masked_body_faces": masked,
        "shape_keys": shape_keys,
        "shape_key_amplitude_m": {k: round(v * scale, 4) for k, v in amp.items()},
        "layer_gated_poses": sorted(LAYER_GATED_POSES),
        "materials": mats.categories,
        "weights": weights,
        "weights_ok": all(w["ok"] for w in weights.values()),
        "weight_transfer": weights_info,
        "pose_check": pose,
        "glb": glb,
        "seconds": round(time.time() - t0, 2),
    }
    problems = []
    if not glb["skeleton_rest_match"]:
        problems.append("exported skeleton does not match the Quaternius 65-bone rest pose")
    if len(shape_keys.get(body.name, [])) < len(BLEND_SHAPES) + 1:
        problems.append("missing facial shape keys")
    if not report["weights_ok"]:
        problems.append("bone weight integrity check failed")
    if pose.get("passed") is False:
        problems.append("extreme pose penetration check failed")
    report["problems"] = problems
    report["report_path"] = str(resolve(args.report)) if args.report else None
    if args.report:
        rp = resolve(args.report)
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    if args.strict and problems:
        raise BuildError("; ".join(problems))
    return report


def main() -> int:
    try:
        args = parse_args()
        report = build(args)
    except SystemExit:
        raise
    except Exception as exc:
        traceback.print_exc()
        emit({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        return 1
    summary = {k: report[k] for k in ("ok", "character", "out", "bytes", "height_m", "triangles", "bone_count",
                                      "masked_body_faces", "weights_ok", "problems", "seconds")}
    summary["shape_key_count"] = max((len(v) - 1 for v in report["shape_keys"].values()), default=0)
    summary["pose_check_passed"] = report["pose_check"].get("passed")
    summary["skeleton_rest_match"] = report["glb"]["skeleton_rest_match"]
    summary["report"] = report["report_path"]
    emit(summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
