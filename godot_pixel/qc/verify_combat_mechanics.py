#!/usr/bin/env python3
"""Mechanical combat verifier: checks causal shot->hit timing, knockback >=2px, die collapse, and armed combatants."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

from spatial_solver import collect_spacing_issues


def verify_combat_stage(stage: dict, stage_dir: Path) -> dict:
    issues: list[str] = []
    shots = stage.get("shots", [])
    lib = stage_dir / stage.get("library", "pixel_library")
    cast = stage.get("cast", {})

    muzzle_count = 0
    hit_track_count = 0
    die_track_count = 0

    for shot in shots:
        events = shot.get("events", [])
        muzzles = [ev for ev in events if ev.get("op") == "effect" and ev.get("kind") == "muzzle_flash"]
        impacts = [
            ev for ev in events
            if ev.get("op") == "effect"
            and ev.get("kind") in ("hit_sparks", "explosion", "wall_ricochet", "parry_sparks", "blood_burst")
        ]

        # 1. Every muzzle_flash must cause a body hit, ricochet, parry, or explosion within <= 2 frames
        for mz in muzzles:
            muzzle_count += 1
            mf = int(mz["frame"])
            if not any(0 <= int(imp["frame"]) - mf <= 2 for imp in impacts):
                issues.append(f"{shot['id']}: muzzle_flash at frame {mf} has no causal hit within 2 frames")

        # 2. In a shot with muzzle_flash / slash_arc, whoever attacks must hold a weapon. Someone
        # who is only shot at, runs or lies dead may be empty-handed.
        if muzzles or any(ev.get("kind") == "slash_arc" for ev in events):
            held = {p.get("holder") for p in shot.get("props", []) if p.get("holder")}
            attacks = {"shoot", "shoot_rifle", "aim", "aim_rifle", "slash", "parry"}
            for actor in shot.get("actors", []):
                fights = any(tr.get("action") in attacks for tr in actor.get("tracks", []))
                if fights and actor["id"] not in held:
                    issues.append(f"{shot['id']}: combatant {actor['id']} holds no weapon prop")

        # 3. Every hit track must displace target by >= 2px; die tracks must end collapsed
        for actor in shot.get("actors", []):
            aid = actor["id"]
            cid = cast.get(aid, {}).get("char_id")
            # One flinch may be several tracks end to end: the frames it is held on as the blow
            # lands (hit-stop) and then the rest of it. The knockback is measured over all of them.
            tracks = actor.get("tracks", [])
            for index, tr in enumerate(tracks):
                if tr["action"] != "hit" or (index and tracks[index - 1]["action"] == "hit"):
                    continue
                last = index
                while last + 1 < len(tracks) and tracks[last + 1]["action"] == "hit":
                    last += 1
                hit_track_count += 1
                dx = abs(int(tracks[last]["to"][0]) - int(tr["from"][0]))
                if dx < 2:
                    issues.append(f"{shot['id']}/{aid}: hit knockback {dx}px < 2px")
            for tr in tracks:
                if tr["action"] == "hit":
                    continue
                elif tr["action"] == "die":
                    die_track_count += 1
                    if cid:
                        c_dir = lib / "characters" / cid
                        meta = json.loads((c_dir / "character.json").read_text(encoding="utf-8"))
                        sheet = np.asarray(Image.open(c_dir / "sheet.png").convert("RGBA"))
                        cw, ch = meta["cell"]
                        stand_h = int(meta["height_px"])
                        die_spec = meta["actions"]["die"]
                        row = die_spec["directions"]["side"]["row"]
                        col = die_spec["frames"] - 1
                        tile = sheet[row * ch : (row + 1) * ch, col * cw : (col + 1) * cw]
                        ys = np.nonzero(tile[..., 3] == 255)[0]
                        die_h = int(ys.max() - ys.min() + 1) if len(ys) else ch
                        if die_h > stand_h * 0.72:
                            issues.append(f"{shot['id']}/{aid}: die collapse height {die_h}px vs standing {stand_h}px")

        # 4. miss / dodge / parry must not stamp a false hit on the defender.
        # A parry also has to throw parry_sparks on that same frame.
        marked = [
            ev for ev in events
            if ev.get("outcome") in ("miss", "dodge", "parry")
        ]
        actors_by_id = {actor.get("id"): actor for actor in shot.get("actors", [])}
        parry_frames = set()
        for ev in marked:
            frame = int(ev["frame"])
            outcome = ev.get("outcome")
            target = ev.get("target")
            if outcome == "parry":
                parry_frames.add(frame)
            actor = actors_by_id.get(target)
            if isinstance(actor, dict):
                for tr in actor.get("tracks", []):
                    if tr.get("action") != "hit":
                        continue
                    start = int(tr.get("start_frame", frame))
                    end = int(tr.get("end_frame", frame))
                    if start <= frame < end:
                        issues.append(
                            f"{shot['id']}: {outcome} at frame {frame} gives {target} a false hit reaction"
                        )
                        break
            if any(
                other.get("kind") == "hit_flash" and other.get("actor") == target and int(other.get("frame", -1)) == frame
                for other in events
            ):
                issues.append(f"{shot['id']}: {outcome} at frame {frame} still flashes a hit on {target}")
        for frame in sorted(parry_frames):
            if not any(ev.get("kind") == "parry_sparks" and int(ev.get("frame", -1)) == frame for ev in events):
                issues.append(f"{shot['id']}: parry at frame {frame} does not emit parry_sparks")

        for item in collect_spacing_issues(shot, melee_lo=24, melee_hi=42):
            issues.append(f"{shot['id']}: {item['detail']}")

    return {
        "ok": not issues,
        "issues": issues,
        "muzzle_flashes": muzzle_count,
        "hit_tracks": hit_track_count,
        "die_tracks": die_track_count,
    }


if __name__ == "__main__":
    sp = Path(sys.argv[1])
    st = json.loads(sp.read_text(encoding="utf-8"))
    res = verify_combat_stage(st, sp.parent)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    raise SystemExit(0 if res["ok"] else 1)
