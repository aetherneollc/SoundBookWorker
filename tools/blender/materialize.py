#!/usr/bin/env python3
"""Map any third-party GLB onto the Style Bible material categories (Blender 4.x).

    blender --background --factory-startup --python tools/blender/materialize.py -- \
        --in prop.glb --style configs/styles/cinematic_scifi.json --out prop_styled.glb \
        [--default-category painted_metal] [--report report.json]

Each material is classified into one of ``matte_plastic``, ``painted_metal``,
``bare_metal``, ``fabric``, ``rubber``, ``skin``, ``glass``, ``stone``,
``wood`` or ``emissive`` from its name and PBR values. Forbidden colors (green
walls, yellow hazard, pure black, saturated blue screens, decorative alert red)
are replaced in factors and in base color textures, roughness/metallic come
from the category rule, and emission is limited to the emissive category.
Prints one ``BLENDER_RESULT <json>`` line.
"""
from __future__ import annotations

import argparse
import colorsys
import json
import math
import re
import sys
import traceback
from pathlib import Path

import bpy
import numpy as np

CATEGORIES = ("matte_plastic", "painted_metal", "bare_metal", "fabric", "rubber",
              "skin", "glass", "stone", "wood", "emissive")

KEYWORDS: list[tuple[str, str]] = [
    ("emissive", r"emiss|emit|glow|light|lamp|led|neon|screen|display|monitor|indicator|hologram"),
    ("glass", r"glass|visor|window|lens|windshield|transparent|crystal|screen_cover"),
    ("skin", r"skin|face|body|head|hand|flesh"),
    ("rubber", r"rubber|tire|tyre|seal|gasket|grip|boot|sole|hose|cable"),
    ("fabric", r"cloth|fabric|cotton|textile|uniform|seat|cushion|canvas|leather|strap|jacket|pants|shirt|coat"),
    ("stone", r"stone|concrete|rock|brick|marble|granite|asphalt|cement"),
    ("wood", r"wood|plank|oak|pine|timber|bark"),
    ("bare_metal", r"chrome|steel|iron|alumin|alu_|metal_bare|bare|brushed|bolt|screw|pipe|rail|trim"),
    ("painted_metal", r"paint|metal|frame|door|panel_metal|hull|armor|armour|plate"),
    ("matte_plastic", r"plastic|polymer|housing|casing|case|shell|panel|wall"),
]

SPECULAR = {"skin": 0.32, "fabric": 0.22, "rubber": 0.2, "painted_metal": 0.5, "bare_metal": 0.5,
            "emissive": 0.3, "matte_plastic": 0.35, "glass": 0.5, "stone": 0.25, "wood": 0.25}


def emit(payload: dict) -> None:
    print("BLENDER_RESULT " + json.dumps(payload, sort_keys=True, default=str), flush=True)


def log(msg: str) -> None:
    print(f"[materialize] {msg}", flush=True)


def parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser(prog="materialize.py")
    ap.add_argument("--in", dest="inp", required=True)
    ap.add_argument("--style", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--default-category", default="painted_metal", choices=CATEGORIES)
    ap.add_argument("--report")
    ap.add_argument("--keep-textures", action="store_true",
                    help="keep roughness/metallic textures instead of rule constants")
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


def hex_to_srgb(h: str) -> tuple[float, float, float]:
    s = h.strip().lstrip("#")
    return tuple(int(s[i:i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]


def s2l(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def l2s(c: float) -> float:
    c = max(0.0, min(1.0, c))
    return c * 12.92 if c <= 0.0031308 else 1.055 * c ** (1.0 / 2.4) - 0.055


def to_hex(rgb) -> str:
    return "#" + "".join(f"{int(round(max(0.0, min(1.0, c)) * 255)):02X}" for c in rgb[:3])


class Palette:
    def __init__(self, style: dict):
        pal = style.get("palette", {})
        self.primary = hex_to_srgb(pal.get("primary", "#141D29"))
        self.secondary = hex_to_srgb(pal.get("secondary", "#344554"))
        self.neutral_mid = hex_to_srgb(pal.get("neutral_mid", "#79858F"))
        self.accent = hex_to_srgb(pal.get("accent_normal", "#44C8E2"))
        self.alert = hex_to_srgb(pal.get("accent_alert", "#EF4237"))
        self.forbidden = [(f.get("name", f["hex"]), hex_to_srgb(f["hex"])) for f in pal.get("forbidden_colors", [])]
        self.lifted_black = self.primary

    def violation(self, rgb, category: str, allow_alert: bool = False) -> str | None:
        r, g, b = rgb[:3]
        h, s, v = colorsys.rgb_to_hsv(r, g, b)
        hue = h * 360.0
        if category != "emissive" and max(r, g, b) < 0.05:
            return "pure black"
        if s > 0.25 and 75.0 <= hue <= 165.0 and v > 0.12:
            return "green"
        if s > 0.35 and 38.0 <= hue < 70.0 and v > 0.35:
            return "yellow hazard"
        if s > 0.7 and 215.0 <= hue <= 235.0 and v > 0.7 and category != "emissive":
            return "saturated blue screen"
        if not allow_alert and s > 0.55 and v > 0.5 and (hue < 12.0 or hue > 348.0):
            return "decorative alert red"
        if category == "skin" and v > 0.88:
            return "overexposed skin"
        for name, fr in self.forbidden:
            if math.dist((r, g, b), fr) < 0.05:
                return name
        return None

    def replacement(self, rgb, category: str, rule_hex: str) -> tuple[float, float, float]:
        """Keep the value structure, move the hue into the blue-gray family."""
        r, g, b = rgb[:3]
        _h, _s, v = colorsys.rgb_to_hsv(r, g, b)
        tr, tg, tb = hex_to_srgb(rule_hex)
        th, ts, tv = colorsys.rgb_to_hsv(tr, tg, tb)
        if category == "emissive":
            return self.accent
        if category == "skin":
            return colorsys.hsv_to_rgb(th, min(ts, 0.3), min(v, 0.8, tv + 0.1))
        nv = max(0.09, min(0.85, 0.5 * v + 0.5 * tv))
        return colorsys.hsv_to_rgb(th, min(ts, 0.35), nv)


def classify(name: str, base_srgb, metallic: float, roughness: float, emission_strength: float,
             emission_lum: float, alpha: float, transmission: float, default: str) -> tuple[str, str]:
    low = name.lower()
    for cat, pattern in KEYWORDS:
        if re.search(pattern, low):
            if cat == "painted_metal" and metallic > 0.75 and roughness < 0.4:
                return "bare_metal", f"name:{pattern.split('|')[0]}+pbr"
            if cat == "emissive" and emission_strength * emission_lum <= 1e-3 and "screen" not in low and "light" in low:
                continue
            return cat, f"name~{cat}"
    if emission_strength * emission_lum > 0.05:
        return "emissive", "emission"
    if transmission > 0.5 or alpha < 0.6:
        return "glass", "transmission/alpha"
    if metallic >= 0.6:
        return ("bare_metal" if roughness < 0.4 else "painted_metal"), "metallic"
    # roughness 1.0 is the glTF default when the factor is absent (e.g. Kenney colormap
    # atlases), so it is not evidence of a rough fabric/rubber surface.
    if roughness >= 0.999:
        return default, "default (roughness unspecified)"
    r, g, b = base_srgb[:3]
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    if roughness > 0.85 and v < 0.2:
        return "rubber", "dark+rough"
    if 15.0 <= h * 360.0 <= 40.0 and 0.25 <= s <= 0.6 and roughness > 0.6 and v < 0.6:
        return "wood", "warm+rough"
    if roughness > 0.85:
        return "fabric", "very rough"
    return default, "default"


def get_in(node, names):
    for n in names:
        if n in node.inputs:
            return node.inputs[n]
    return None


def base_color_image(bsdf):
    sock = bsdf.inputs.get("Base Color")
    if sock is None or not sock.is_linked:
        return None, None
    seen = set()
    stack = [sock.links[0].from_node]
    while stack:
        n = stack.pop()
        if n in seen:
            continue
        seen.add(n)
        if n.type == "TEX_IMAGE" and n.image is not None:
            return n, n.image
        for inp in n.inputs:
            for lk in inp.links:
                stack.append(lk.from_node)
    return None, None


def image_stats_and_fix(img, pal: Palette, category: str, rule_hex: str,
                        fix: bool = True) -> tuple[dict, object | None]:
    """Return mean sRGB color and a recolored copy when forbidden pixels exist."""
    w, h = img.size
    if w == 0 or h == 0:
        return {"mean": (0.5, 0.5, 0.5)}, None
    px = np.empty(w * h * 4, dtype=np.float32)
    try:
        img.pixels.foreach_get(px)
    except Exception:
        return {"mean": (0.5, 0.5, 0.5)}, None
    px = px.reshape(-1, 4)
    rgb = px[:, :3]
    if img.is_float:
        rgb = np.where(rgb <= 0.0031308, rgb * 12.92, 1.055 * np.power(np.clip(rgb, 0, 1), 1 / 2.4) - 0.055)
    mean = tuple(float(x) for x in rgb.mean(axis=0))
    mx = rgb.max(axis=1)
    mn = rgb.min(axis=1)
    v = mx
    s = np.where(mx > 1e-5, (mx - mn) / np.maximum(mx, 1e-5), 0.0)
    r, g, b = rgb[:, 0], rgb[:, 1], rgb[:, 2]
    d = np.maximum(mx - mn, 1e-5)
    hue = np.where(mx == r, ((g - b) / d) % 6.0, np.where(mx == g, (b - r) / d + 2.0, (r - g) / d + 4.0)) * 60.0
    green = (s > 0.25) & (hue >= 75) & (hue <= 165) & (v > 0.12)
    yellow = (s > 0.35) & (hue >= 38) & (hue < 70) & (v > 0.35)
    black = (v < 0.03) & (category != "emissive")
    bad = green | yellow | black
    frac = float(bad.mean())
    stats = {"mean": mean, "forbidden_pixel_fraction": round(frac, 5)}
    if frac < 0.002 or not fix:
        return stats, None
    tr, tg, tb = hex_to_srgb(rule_hex)
    th, ts, _tv = colorsys.rgb_to_hsv(tr, tg, tb)
    tint = np.array(colorsys.hsv_to_rgb(th, min(ts, 0.35), 1.0), dtype=np.float32)
    lum = rgb @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
    fixed = rgb.copy()
    repl = np.clip(tint[None, :] * np.clip(lum, 0.09, 0.85)[:, None], 0.0, 1.0)
    fixed[green | yellow] = repl[green | yellow]
    lift = np.array(pal.lifted_black, dtype=np.float32)
    fixed[black] = np.maximum(fixed[black], lift[None, :] * 0.6)
    out = np.concatenate([fixed, px[:, 3:4]], axis=1).astype(np.float32).ravel()
    new = bpy.data.images.new(f"{img.name}_styled", w, h, alpha=True)
    new.pixels.foreach_set(out)
    try:
        new.pack()
    except Exception:
        pass
    return stats, new


def process_material(mat, rules: dict, pal: Palette, default: str, keep_textures: bool) -> dict:
    if not mat.use_nodes:
        mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None) or nt.nodes.new("ShaderNodeOutputMaterial")
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    base_sock = bsdf.inputs["Base Color"]
    factor = tuple(base_sock.default_value)
    base_srgb = tuple(l2s(c) for c in factor[:3])
    tex_node, img = base_color_image(bsdf)
    img_stats = None
    if img is not None:
        img_stats, _ = image_stats_and_fix(img, pal, "", "#344554", fix=False)
        base_srgb = tuple(img_stats["mean"])
    metallic = float(bsdf.inputs["Metallic"].default_value)
    roughness = float(bsdf.inputs["Roughness"].default_value)
    es = get_in(bsdf, ("Emission Strength",))
    ec = get_in(bsdf, ("Emission Color", "Emission"))
    e_strength = float(es.default_value) if es is not None else 0.0
    e_col = tuple(ec.default_value)[:3] if ec is not None else (0.0, 0.0, 0.0)
    e_lum = 0.2126 * e_col[0] + 0.7152 * e_col[1] + 0.0722 * e_col[2]
    if ec is not None and ec.is_linked:
        e_lum = max(e_lum, 0.5)
    alpha_in = get_in(bsdf, ("Alpha",))
    alpha = float(alpha_in.default_value) if alpha_in is not None else 1.0
    tr_in = get_in(bsdf, ("Transmission Weight", "Transmission"))
    transmission = float(tr_in.default_value) if tr_in is not None else 0.0

    category, reason = classify(mat.name, base_srgb, metallic, roughness, e_strength, e_lum,
                                alpha, transmission, default)
    rule = rules[category]
    rule_hex = rule["color"]
    changes: list[str] = []
    is_alert = bool(re.search(r"alert|warn|danger|alarm|critical", mat.name.lower()))

    if img is None:
        viol = pal.violation(base_srgb, category, allow_alert=(category == "emissive" and is_alert))
        if viol:
            new = pal.replacement(base_srgb, category, rule_hex)
            base_sock.default_value = (s2l(new[0]), s2l(new[1]), s2l(new[2]), factor[3] if len(factor) > 3 else 1.0)
            changes.append(f"base color {to_hex(base_srgb)} -> {to_hex(new)} ({viol})")
            base_srgb = new
    else:
        stats, fixed = image_stats_and_fix(img, pal, category, rule_hex)
        if fixed is not None:
            tex_node.image = fixed
            changes.append(f"texture {img.name}: recolored {stats['forbidden_pixel_fraction']:.2%} forbidden pixels")
        viol = pal.violation(tuple(l2s(c) for c in factor[:3]), category) if max(factor[:3]) < 0.999 else None
        if viol:
            base_sock.default_value = (1.0, 1.0, 1.0, factor[3] if len(factor) > 3 else 1.0)
            changes.append(f"base color factor reset ({viol})")

    for sock_name, value in (("Roughness", float(rule["roughness"])), ("Metallic", float(rule["metallic"]))):
        sock = bsdf.inputs[sock_name]
        if sock.is_linked and not keep_textures:
            for lk in list(sock.links):
                nt.links.remove(lk)
            changes.append(f"{sock_name.lower()} texture -> rule constant")
        if not sock.is_linked:
            if abs(sock.default_value - value) > 1e-3:
                changes.append(f"{sock_name.lower()} {sock.default_value:.2f} -> {value:.2f}")
            sock.default_value = value
    spec = get_in(bsdf, ("Specular IOR Level", "Specular"))
    if spec is not None and not spec.is_linked:
        spec.default_value = SPECULAR.get(category, 0.35)

    if category == "emissive":
        color = pal.alert if is_alert else hex_to_srgb(rule_hex)
        if ec is not None:
            if ec.is_linked:
                for lk in list(ec.links):
                    nt.links.remove(lk)
            ec.default_value = (s2l(color[0]), s2l(color[1]), s2l(color[2]), 1.0)
        if es is not None:
            es.default_value = float(rule.get("emissive_strength", 1.0))
        changes.append(f"emission -> {to_hex(color)} x{rule.get('emissive_strength', 1.0)}")
    else:
        if es is not None and es.default_value > 0:
            changes.append("emission removed")
            es.default_value = 0.0
        if ec is not None and ec.is_linked:
            for lk in list(ec.links):
                nt.links.remove(lk)

    if category == "glass":
        if alpha_in is not None and not alpha_in.is_linked:
            alpha_in.default_value = min(alpha, 0.55)
        if hasattr(mat, "surface_render_method"):
            mat.surface_render_method = "BLENDED"
        elif hasattr(mat, "blend_method"):
            mat.blend_method = "BLEND"

    for n in nt.nodes:
        if n.type == "NORMAL_MAP":
            n.inputs["Strength"].default_value = min(1.0, max(float(rule.get("normal_strength", 0.25)), 0.0) * 2.5)

    return {"material": mat.name, "category": category, "reason": reason,
            "base_color": to_hex(base_srgb), "textured": img is not None,
            "metallic": float(rule["metallic"]), "roughness": float(rule["roughness"]), "changes": changes}


def main() -> int:
    try:
        args = parse_args()
        style = json.loads(resolve(args.style).read_text(encoding="utf-8"))
        rules = style["material_rules"]
        missing = [c for c in CATEGORIES if c not in rules]
        if missing:
            raise RuntimeError(f"style bible lacks material rules: {missing}")
        pal = Palette(style)
        inp = resolve(args.inp)
        if not inp.is_file():
            raise FileNotFoundError(inp)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        op = bpy.ops.import_scene.gltf
        op(**op_kwargs(op, filepath=str(inp), bone_heuristic="BLENDER"))
        mats = {}
        for obj in bpy.data.objects:
            if obj.type != "MESH":
                continue
            for slot in obj.material_slots:
                if slot.material is not None:
                    mats[slot.material.name] = slot.material
        results = [process_material(m, rules, pal, args.default_category, args.keep_textures)
                   for m in mats.values()]
        unassigned = [o.name for o in bpy.data.objects if o.type == "MESH" and not any(s.material for s in o.material_slots)]
        if unassigned:
            fallback = bpy.data.materials.new(f"style_{args.default_category}")
            fallback.use_nodes = True
            for o in bpy.data.objects:
                if o.name in unassigned:
                    o.data.materials.append(fallback)
            results.append(process_material(fallback, rules, pal, args.default_category, args.keep_textures))
        out = resolve(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        ex = bpy.ops.export_scene.gltf
        ex(**op_kwargs(ex, filepath=str(out), export_format="GLB", use_selection=False, export_apply=False,
                       export_skins=True, export_morph=True, export_animations=True, export_yup=True,
                       export_materials="EXPORT", export_image_format="AUTO", export_cameras=False,
                       export_lights=False))
        counts: dict[str, int] = {}
        for r in results:
            counts[r["category"]] = counts.get(r["category"], 0) + 1
        report = {"ok": True, "in": str(inp), "out": str(out), "bytes": out.stat().st_size,
                  "blender_version": bpy.app.version_string, "materials": results,
                  "category_counts": counts, "changed": sum(1 for r in results if r["changes"])}
        if args.report:
            rp = resolve(args.report)
            rp.parent.mkdir(parents=True, exist_ok=True)
            rp.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        emit({k: report[k] for k in ("ok", "in", "out", "bytes", "category_counts", "changed")}
             | {"material_count": len(results)})
        return 0
    except Exception as exc:
        traceback.print_exc()
        emit({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        return 1


if __name__ == "__main__":
    sys.exit(main())
