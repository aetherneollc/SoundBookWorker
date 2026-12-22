"""Compile contact-driven, seekable scene effects from finished world tracks."""

from copy import deepcopy
import json
from pathlib import Path

import numpy as np
from PIL import Image


SCENES = Path(__file__).resolve().parent / "library" / "scenes"


def _bounds(folder, item):
    """Measure an authored overlay without treating its interaction point as a surface."""
    if item.get("rect"):
        return list(item["rect"])
    if not item.get("pos"):
        return None
    size = item.get("size")
    if not size and item.get("file"):
        try:
            with Image.open(folder / Path(item["file"]).name) as image:
                size = image.size
        except OSError:
            return None
    if size:
        return [*item["pos"], *size]


def _pane_candidates(folder, doc):
    """Follow continuous window jambs in the elevation just above the far walking lane."""
    anchors = doc.get("anchors", {})
    windows = [a["x"] for key, a in anchors.items() if "window" in key and "x" in a]
    storefront = doc.get("template") == "street_storefront"
    glow = any(item.get("kind") == "window_glow" for item in doc.get("ambient", []))
    # A rectangular highlight or a lamp alone is not evidence of glass.
    if not windows and not (storefront and glow):
        return []
    far = doc.get("lanes", {}).get("far", 0)
    if far < 90:
        return []
    try:
        with Image.open(folder / "bg.png") as image:
            if list(image.size) != doc.get("size"):
                return []
            band = np.asarray(image.convert("L"), dtype=np.int16)[far-72:far-18]
    except OSError:
        return []
    if len(band) != 54:
        return []
    edges = np.flatnonzero((np.abs(np.diff(band, axis=1)) > 24).mean(axis=0) >= .75)
    groups = np.split(edges, np.flatnonzero(np.diff(edges) > 6) + 1)
    panes = []
    for left, right in zip(groups, groups[1:]):
        x, stop = int(left[-1]) + 2, int(right[0]) - 1
        if not 23 <= stop-x <= 86:
            continue
        if windows and not any(x <= wx < stop for wx in windows):
            continue
        # Leave opaque kick plates, lintels and the frame itself intact.
        if band[:, x:stop].mean() > 58:
            panes.append([x, far-60, stop-x, 42])
    return panes


def _profile(folder, doc, seq):
    obstacles = []
    for key, state in doc.get("states", {}).items():
        if "door" not in key and "window" not in key:
            continue
        overlay = state.get("values", {}).get("open") or {}
        rect = _bounds(folder, overlay)
        if rect:
            obstacles.append(dict(kind="door" if "door" in key else "window", rect=rect,
                                  state=key, material=state.get("material", "solid")))
    for item in doc.get("occluders", []):
        rect = _bounds(folder, item)
        if rect:
            obstacles.append(dict(kind="occluder", rect=rect, material=item.get("material", "solid")))
    for key, anchor in doc.get("anchors", {}).items():
        rect = _bounds(folder, anchor)
        if rect and any(word in key for word in ("door", "window", "cover", "barrier", "glass")):
            material = anchor.get("material", "glass" if "glass" in key else "solid")
            obstacles.append(dict(kind=key, rect=rect, material=material))
    seq.setdefault("scene_obstacles", doc.get("scene_obstacles", obstacles))
    if "glass_panels" not in seq:
        panes = [o["rect"] for o in seq["scene_obstacles"] if o.get("material") == "glass"]
        if "glass_panels" in doc:
            panes = doc["glass_panels"]
        elif not panes:
            panes = _pane_candidates(folder, doc)
        if panes:
            seq["glass_panels"] = panes
    floor = doc.get("ground_y") or doc.get("lanes", {}).get("far")
    if seq.get("glass_panels") and floor:
        seq.setdefault("glass_base_y", doc.get("glass_base_y", floor))

    rain = "rain" in seq.get("weather", []) or any(e.get("kind") == "rain" for e in doc.get("ambient", []))
    wet = seq.get("wet_ground", doc.get("wet_ground", rain or seq.get("atmosphere") == "rain_neon"))
    if wet and floor:
        seq.setdefault("wet_ground_y", doc.get("wet_ground_y", floor))
    if seq.get("wet_ground_y") and doc.get("shelter_rects"):
        seq.setdefault("shelter_rects", doc["shelter_rects"])
    elif not seq.get("wet_ground_y") and doc.get("wet_ground") is False and any(
            e.get("kind") == "dust_haze" for e in doc.get("ambient", [])):
        seq.setdefault("loose_ground_y", floor)


def prepare_scenes(play):
    """Resolve scene defaults on a private copy. Explicit lists (including []) win."""
    prepared = deepcopy(play)
    for seq in prepared.get("sequences", []):
        name = seq.get("place")
        if not name or seq.get("type", "scene") != "scene" or not seq.get("auto_environment", True):
            continue
        if Path(name).name != name or name == "..":
            continue
        folder = SCENES / name
        try:
            doc = json.loads((folder / "scene.json").read_text(encoding="utf8"))
        except (OSError, ValueError):
            continue  # Director reports missing or invalid scene assets.
        _profile(folder, doc, seq)
    return prepared


def _inside(x, y, rect):
    left, top, width, height = rect
    return left <= x < left + width and top <= y < top + height


def _exposed(seq, x, y):
    return y >= seq["wet_ground_y"] and not any(_inside(x, y, r) for r in seq.get("shelter_rects", []))


def _solid_at(seq, shot, x, y, frame):
    states = dict(shot.get("scene_state", {}))
    for event in shot.get("events", []):
        if event.get("op") == "scene_state" and event["frame"] <= frame:
            states[event["target"]] = event["state"]
    return any(item.get("material") != "glass" and states.get(item.get("state")) != "open"
               and _inside(x, y, item["rect"]) for item in seq.get("scene_obstacles", []))


def compile_interactions(stage, play):
    sequences = play.get("sequences", [])
    broken = {}
    for shot in stage["shots"]:
        # Restore the original footfall events before recompiling a cached shot.
        for index, event in shot.pop("wet_footfalls", []):
            shot["events"].insert(index, event)
        shot.pop("wet_ground_y", None)
        shot.pop("broken_glass", None)
        shot.pop("interactions", None)
        idx = shot.get("scene_index", -1)
        if not 0 <= idx < len(sequences) or shot.get("is_credits"):
            continue
        seq = sequences[idx]
        if seq.get("place") and seq["place"] != shot["scene_id"]:
            continue  # An insert or a driving view has a different coordinate system.
        wet = bool(seq.get("wet_ground_y"))
        if wet:
            shot["wet_ground_y"] = int(seq["wet_ground_y"])
        panes = seq.get("glass_panels", [])
        key = (idx, shot["scene_id"])
        prior = broken.setdefault(key, {})
        if prior:
            shot["broken_glass"] = list(prior.values())
        cues = []
        start, end = shot["start_frame"], shot["end_frame"]
        beats = seq.get("beats", [])
        b = shot.get("beat_index", -1)
        beat = beats[b] if 0 <= b < len(beats) else {}
        footfalls = []
        for index, ev in enumerate(shot.get("events", [])):
            t = ev["frame"]
            if wet and ev.get("kind") == "dust_puff":
                x, y, w, h = ev["rect"]
                if _exposed(seq, x+w//2, y+h):
                    footfalls.append((index, ev))
            if (ev.get("kind") == "slash_arc" and beat.get("result") == "dodge") or ev.get("kind") == "wall_ricochet":
                x, y, w, h = ev["rect"]
                # Contact is on the upper sweep, above the pivot.
                arc = ev["kind"] == "slash_arc"
                cx, cy = x + w // 2, y + h // (6 if arc else 2)
                impact = min(t + (2 if arc else 0), end-1)
                if _solid_at(seq, shot, cx, cy, impact):
                    if arc:
                        cues.append(dict(kind="grit", frame=impact, x=cx, y=cy))
                    continue
                for n, (px, py, pw, ph) in enumerate(panes):
                    if n in prior or not (px <= cx < px+pw and py <= cy < py+ph):
                        continue
                    cue = dict(kind="glass_break", frame=impact, x=cx, y=cy,
                               rect=panes[n], ground=seq.get("glass_base_y", py+ph))
                    prior[n] = cue
                    cues.append(cue)
                    break
            if ev.get("op") == "prop_move" and ev.get("consume"):
                prop = next((p for p in shot.get("props", []) if p["id"] == ev["prop"]), {})
                if prop.get("state") == "burning":
                    x, y = ev["to"]
                    cues.append(dict(kind="flare", frame=min(end-1, t+ev["frames"]), x=x, y=y))
        if wet or seq.get("loose_ground_y"):
            for actor in shot.get("actors", []):
                tracks = actor.get("tracks", [])
                for index, track in enumerate(tracks):
                    # A braking scuff requires significant travel followed by an actual stop.
                    # Don't synthesize a footfall just because the camera cuts mid-stride.
                    braking = (track["action"] in {"walk", "run"} and index+1 < len(tracks)
                               and tracks[index+1]["action"] in {"idle", "talk", "aim", "use"}
                               and abs(track["to"][0]-track["from"][0]) >= 40)
                    landing = track.get("hop") and track["action"] in {"dodge_back", "die", "hit", "leap", "jump"}
                    if not (landing or braking):
                        continue
                    x, y = track["to"]
                    t = min(end-1, track["end_frame"]-1)
                    if wet and not _exposed(seq, x, y):
                        continue
                    if not wet and y < seq["loose_ground_y"]:
                        continue
                    kind = "splash" if wet else "grit"
                    if t >= start and not any(c["kind"] == kind and abs(t-c["frame"]) < 6 and abs(x-c["x"]) < 24 for c in cues):
                        cues.append(dict(kind=kind, frame=t, x=x, y=y, heavy=track["action"] == "die", light=braking))
        if footfalls:
            shot["wet_footfalls"] = [[i, ev] for i, ev in footfalls]
            for i, ev in reversed(footfalls):
                shot["events"].pop(i)
            for _, ev in footfalls:
                x, y, w, h = ev["rect"]
                x, y, t = x+w//2, y+h, ev["frame"]
                if not any(c["kind"] == "splash" and abs(t-c["frame"]) < 6 and abs(x-c["x"]) < 24 for c in cues):
                    cues.append(dict(kind="splash", frame=t, x=x, y=y, heavy=False, light=True))
        if cues:
            shot["interactions"] = sorted(cues, key=lambda c: c["frame"])
