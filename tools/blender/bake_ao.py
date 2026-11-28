#!/usr/bin/env python3
"""Bake ambient occlusion into a vertex color attribute (Blender 4.x).

    blender --background --factory-startup --python tools/blender/bake_ao.py -- \
        --in model.glb --out model_ao.glb [--samples 16] [--distance 1.5] \
        [--strength 1.0] [--floor 0.35] [--name AO] [--force-fallback]

Uses Cycles on the CPU (``bake_type='AO'``, ``target='VERTEX_COLORS'``) into a
``BYTE_COLOR`` point attribute, so the result costs no texture memory and is
exported as glTF ``COLOR_0`` that Godot ``gl_compatibility`` reads directly.
When Cycles is unavailable or the bake fails, a BVH hemisphere ray-cast
fallback computes the same attribute. Existing vertex colors are multiplied in.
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
from mathutils import Vector
from mathutils.bvhtree import BVHTree


def emit(payload: dict) -> None:
    print("BLENDER_RESULT " + json.dumps(payload, sort_keys=True, default=str), flush=True)


def log(msg: str) -> None:
    print(f"[bake_ao] {msg}", flush=True)


def parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser(prog="bake_ao.py")
    ap.add_argument("--in", dest="inp", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--samples", type=int, default=16)
    ap.add_argument("--distance", type=float, default=1.5)
    ap.add_argument("--strength", type=float, default=1.0, help="0 = no darkening, 1 = full baked AO")
    ap.add_argument("--floor", type=float, default=0.35, help="minimum AO value so creases never crush to black")
    ap.add_argument("--name", default="AO", help="color attribute name (e.g. AO or Col)")
    ap.add_argument("--threads", type=int, default=0)
    ap.add_argument("--force-fallback", action="store_true")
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


def mesh_objects() -> list:
    return [o for o in bpy.data.objects if o.type == "MESH" and len(o.data.vertices) > 0]


def prepare_attributes(objs, name: str) -> dict:
    """Create the AO attribute and remember any existing active colors to multiply in."""
    previous: dict[str, np.ndarray] = {}
    for o in objs:
        me = o.data
        old = me.color_attributes.active_color
        if old is not None and old.name != name:
            n = len(me.vertices) if old.domain == "POINT" else len(me.loops)
            buf = np.empty(n * 4, dtype=np.float32)
            old.data.foreach_get("color", buf)
            buf = buf.reshape(-1, 4)
            if old.domain == "CORNER":
                pv = np.ones((len(me.vertices), 4), dtype=np.float32)
                cnt = np.zeros(len(me.vertices), dtype=np.float32)
                lv = np.empty(len(me.loops), dtype=np.int32)
                me.loops.foreach_get("vertex_index", lv)
                acc = np.zeros((len(me.vertices), 4), dtype=np.float32)
                np.add.at(acc, lv, buf)
                np.add.at(cnt, lv, 1.0)
                nz = cnt > 0
                pv[nz] = acc[nz] / cnt[nz, None]
                buf = pv
            previous[o.name] = buf
        existing = me.color_attributes.get(name)
        if existing is not None:
            me.color_attributes.remove(existing)
        attr = me.color_attributes.new(name=name, type="BYTE_COLOR", domain="POINT")
        me.color_attributes.active_color = attr
        try:
            me.color_attributes.render_color_index = me.color_attributes.active_color_index
        except Exception:
            pass
    return previous


def cycles_bake(objs, samples: int, distance: float, threads: int) -> None:
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = max(1, samples)
    if hasattr(scene.cycles, "use_denoising"):
        scene.cycles.use_denoising = False
    if threads > 0:
        scene.render.threads_mode = "FIXED"
        scene.render.threads = threads
    if scene.world is None:
        scene.world = bpy.data.worlds.new("AO_World")
    scene.world.light_settings.distance = distance
    bake = scene.render.bake
    bake.target = "VERTEX_COLORS"
    bake.use_clear = True
    bake.use_selected_to_active = False
    for o in bpy.data.objects:
        o.select_set(False)
    for o in objs:
        o.hide_render = False
        o.select_set(True)
    bpy.context.view_layer.objects.active = objs[0]
    with bpy.context.temp_override(active_object=objs[0], object=objs[0],
                                   selected_objects=objs, selected_editable_objects=objs):
        result = bpy.ops.object.bake(type="AO", target="VERTEX_COLORS", use_clear=True)
    if "FINISHED" not in result:
        raise RuntimeError(f"Cycles bake returned {result}")


def fibonacci_hemisphere(n: int) -> list[Vector]:
    dirs = []
    golden = math.pi * (3.0 - math.sqrt(5.0))
    for i in range(n):
        z = 1.0 - (i + 0.5) / n  # cosine-ish spread toward the pole
        r = math.sqrt(max(0.0, 1.0 - z * z))
        a = golden * i
        dirs.append(Vector((math.cos(a) * r, math.sin(a) * r, z)))
    return dirs


def fallback_bake(objs, rays: int, distance: float, name: str) -> dict:
    dg = bpy.context.evaluated_depsgraph_get()
    all_co: list[Vector] = []
    all_polys: list[tuple] = []
    per_obj = []
    for o in objs:
        ev = o.evaluated_get(dg)
        me = ev.to_mesh()
        M = ev.matrix_world.copy()
        R = M.to_3x3()
        co = [M @ v.co for v in me.vertices]
        nr = [(R @ v.normal).normalized() for v in me.vertices]
        base = len(all_co)
        all_co.extend(co)
        all_polys.extend(tuple(base + i for i in p.vertices) for p in me.polygons)
        same_topology = len(me.vertices) == len(o.data.vertices)
        ev.to_mesh_clear()
        per_obj.append((o, co, nr, same_topology))
    bvh = BVHTree.FromPolygons(all_co, all_polys)
    total = sum(len(co) for _o, co, _n, _s in per_obj)
    rays = int(max(6, min(rays * 4, 2_500_000 // max(1, total))))
    hemi = fibonacci_hemisphere(rays)
    for o, co, nr, same in per_obj:
        if not same:
            log(f"{o.name}: modifier changes topology; using undeformed mesh")
            M = o.matrix_world
            R = M.to_3x3()
            co = [M @ v.co for v in o.data.vertices]
            nr = [(R @ v.normal).normalized() for v in o.data.vertices]
        out = np.ones((len(co), 4), dtype=np.float32)
        for i, (p, n) in enumerate(zip(co, nr)):
            t = Vector((1.0, 0.0, 0.0)) if abs(n.x) < 0.9 else Vector((0.0, 1.0, 0.0))
            u = n.cross(t).normalized()
            v = n.cross(u)
            origin = p + n * 1e-4
            occ = 0.0
            wsum = 0.0
            for d in hemi:
                direction = u * d.x + v * d.y + n * d.z
                wgt = d.z
                wsum += wgt
                hit, _hn, _idx, dist = bvh.ray_cast(origin, direction, distance)
                if hit is not None:
                    occ += wgt * (1.0 - dist / distance) ** 0.5
            ao = 1.0 - occ / max(wsum, 1e-6)
            out[i, :3] = ao
        o.data.color_attributes[name].data.foreach_set("color", out.ravel())
    return {"rays_per_vertex": rays, "vertices": total}


def finalize(objs, name: str, previous: dict, strength: float, floor: float) -> dict:
    stats = {}
    for o in objs:
        attr = o.data.color_attributes.get(name)
        if attr is None:
            continue
        n = len(attr.data)
        buf = np.empty(n * 4, dtype=np.float32)
        attr.data.foreach_get("color", buf)
        buf = buf.reshape(-1, 4)
        ao = buf[:, :3].mean(axis=1)
        ao = 1.0 - max(0.0, min(1.0, strength)) * (1.0 - ao)
        ao = np.clip(ao, max(0.0, min(1.0, floor)), 1.0)
        col = np.repeat(ao[:, None], 3, axis=1)
        prev = previous.get(o.name)
        if prev is not None and len(prev) == n:
            col = col * prev[:, :3]
        res = np.concatenate([col, np.ones((n, 1), dtype=np.float32)], axis=1).astype(np.float32)
        attr.data.foreach_set("color", res.ravel())
        o.data.color_attributes.active_color = attr
        stats[o.name] = {"vertices": n, "ao_mean": round(float(ao.mean()), 4), "ao_min": round(float(ao.min()), 4)}
    return stats


def main() -> int:
    t0 = time.time()
    try:
        args = parse_args()
        inp = resolve(args.inp)
        if not inp.is_file():
            raise FileNotFoundError(inp)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        op = bpy.ops.import_scene.gltf
        op(**op_kwargs(op, filepath=str(inp), bone_heuristic="BLENDER"))
        objs = mesh_objects()
        if not objs:
            raise RuntimeError("no meshes in input")
        previous = prepare_attributes(objs, args.name)
        method = "cycles_cpu"
        detail: dict = {}
        if args.force_fallback:
            method = "raycast_fallback"
            detail = fallback_bake(objs, args.samples, args.distance, args.name)
        else:
            try:
                cycles_bake(objs, args.samples, args.distance, args.threads)
            except Exception as exc:
                log(f"Cycles bake failed ({exc}); using ray-cast fallback")
                method = "raycast_fallback"
                detail = {"cycles_error": str(exc)}
                detail.update(fallback_bake(objs, args.samples, args.distance, args.name))
        stats = finalize(objs, args.name, previous, args.strength, args.floor)
        out = resolve(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        ex = bpy.ops.export_scene.gltf
        ex(**op_kwargs(ex, filepath=str(out), export_format="GLB", use_selection=False, export_apply=False,
                       export_skins=True, export_morph=True, export_animations=True, export_yup=True,
                       export_materials="EXPORT", export_image_format="AUTO",
                       export_vertex_color="ACTIVE", export_colors=True,
                       export_all_vertex_colors=False, export_active_vertex_color_when_no_material=True,
                       export_cameras=False, export_lights=False))
        emit({"ok": True, "in": str(inp), "out": str(out), "bytes": out.stat().st_size, "method": method,
              "attribute": args.name, "samples": args.samples, "distance": args.distance,
              "objects": stats, "detail": detail, "seconds": round(time.time() - t0, 2)})
        return 0
    except Exception as exc:
        traceback.print_exc()
        emit({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        return 1


if __name__ == "__main__":
    sys.exit(main())
