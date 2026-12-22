"""Conservative, deterministic landscape framing pass for the compiled stage.

Retain authored camera moves, dialogue timing, actor tracks and all claims.
Only replace a crop when the proposed view passes a second geometry check.
"""
from __future__ import annotations

from pathlib import Path

from qc import stage_visibility as vis


def _beat(shot, play):
    si, bi = shot.get("scene_index", -1), shot.get("beat_index", -1)
    scenes = play.get("sequences", [])
    if isinstance(si, int) and 0 <= si < len(scenes):
        beats = scenes[si].get("beats", [])
        if isinstance(bi, int) and 0 <= bi < len(beats):
            return beats[bi]
    return {}


def _subjects(shot, beat, cues):
    """Include principal performers even when the sequence has no narration."""
    names = set((shot.get("coverage") or {}).get("subjects", []))
    if not names and (beat.get("act") or beat.get("do")) in {"duel", "strike", "turn", "use", "draw_blade"}:
        names.update(beat[k] for k in ("who", "with", "at") if isinstance(beat.get(k), str))
    timed = []
    for cue in cues:
        claim = cue.get("claims") or {}
        if claim.get("event") not in {"enter", "leave", "arrive"}:
            tokens = set(claim.get("visible") or [])
            tokens.add(claim.get("speaker") or cue.get("speaker"))
            tokens -= {None, ""}
            if tokens and vis._shot_span(cue):
                timed.append((*vis._shot_span(cue), tokens))
    return names, timed


def _boxes(stage, shot, names, timed, library, cache):
    actors = {a["id"]: a for a in shot.get("actors", []) if a.get("id")}
    metas = {name: vis._load_character(library, vis._actor_char_id(stage, actor), cache)
             for name, actor in actors.items()}
    props = shot.get("props") or []
    result = []
    entrance = (shot.get("coverage") or {}).get("purpose") == "entrance"
    for frame in range(*vis._shot_span(shot)):
        active = set() if entrance and frame != shot["end_frame"] - 1 else names.copy()
        for start, end, tokens in timed:
            if start <= frame < end:
                active.update(tokens)
        if not active:
            continue
        poses = {name: vis._pose(actor, frame, shot) for name, actor in actors.items()}
        boxes = {name: vis._body_box(*poses[name][:2], meta) for name, meta in metas.items()
                 if name in active}
        for name in sorted(active - actors.keys()):
            prop = vis._find_prop(props, name)
            if prop:
                anchor, _ = vis._prop_anchor(prop, actors, poses, metas, {}, shot, frame)
                if anchor:
                    meta = vis._load_prop(library, prop.get("prop_id") or name, cache)
                    boxes[name] = vis._prop_box(meta, *anchor)
        result.append((frame, poses, boxes))
    return result


def _framing(shot, master, samples):
    """Check every frame of named coverage, including short tracks between QC samples."""
    insert = shot["camera"]["landscape"].get("face_insert") or {}
    clipped, tight = {}, {}
    for frame, poses, boxes in samples:
        x, y, w, h = vis._window(shot, frame, master, poses)
        elapsed = frame - shot["start_frame"] - insert.get("offset", 0)
        for name, (bx, by, bw, bh) in boxes.items():
            if name in poses and 0 <= elapsed < insert.get("frames", 0):
                # A deliberate face insert needs the head, not the whole body.
                bh = min(bh, 26)
            margin = min(bx - x, by - y, x + w - bx - bw, y + h - by - bh)
            if margin < 0:
                area = vis._intersect((bx, by, bw, bh), (x, y, w, h))
                if not area or area[2] * area[3] < bw * bh * vis.VISIBLE_MIN:
                    clipped.setdefault(name, frame)
            if margin < 2:
                tight.setdefault(name, frame)
    return [{"shot_id": shot["id"], "code": "subject_cropped" if name in clipped else "tight_margin",
             "detail": f"{name} at frame {clipped.get(name, frame)}"}
            for name, frame in tight.items()]


def _proposals(shot, master, samples):
    cam = shot["camera"]["landscape"]
    zoom = cam.get("zoom", 1)
    if "face_insert" in cam:
        yield {k: v for k, v in cam.items() if k != "face_insert"}
    for z in dict.fromkeys((zoom, 1)):
        width, height = vis.VIEW_W // z, vis.VIEW_H // z
        if width > master[0] or height > master[1]:
            continue
        # Try preserving the tracking offset before considering a fixed wide shot.
        anchor = cam.get("follow")
        for tracking in ([True, False] if anchor and cam.get("follow_from") else [False]):
            bounds = []
            for _, poses, boxes in samples:
                dx = dy = 0
                if tracking and anchor in poses:
                    dx = poses[anchor][0] - cam["follow_from"][0]
                    dy = poses[anchor][1] - cam["follow_from"][1]
                bounds.extend((x - dx, y - dy, x + w - dx, y + h - dy)
                              for x, y, w, h in boxes.values())
            if not bounds:
                continue
            left, top, right, bottom = zip(*bounds)
            x = round((min(left) + max(right) - width) / 2)
            y = round((min(top) + max(bottom) - height) / 2)
            candidate = {"zoom": z, "x": max(0, min(x, master[0] - width)),
                         "y": max(0, min(y, master[1] - height))}
            if tracking:
                candidate.update(follow=anchor, follow_from=cam["follow_from"])
            yield candidate


def _protected(shot, beat, cam):
    special = set(cam) - {"zoom", "x", "y", "follow", "follow_from", "pan_from", "pan_to", "face_insert"}
    return (special or shot.get("closeup_plate") or beat.get("camera") or shot.get("camera_locked")
            or cam.get("zoom", 1) not in (1, 2)
            or (not shot.get("coverage") and (("pan_to" in cam and not shot.get("generated_pan")) or "follow" in cam or
                                              "face_insert" in cam or beat.get("wide"))))


def _geometry(stage, library, cache, shots, captions):
    # Use the existing production geometry rules. PNG integrity and art-family
    # checks are handled separately by render validation and do not depend on a crop.
    issues = []
    vis._check_caption_claims(stage, library, cache, shots, captions, issues)
    vis._check_foreground_occlusion(stage, library, cache, shots, captions, issues)
    return issues


def repair_stage(stage, play, library_root):
    """Mutate only landscape framing. Report remaining blockers for the production caller."""
    library = Path(library_root) if library_root is not None else None
    cache = {}
    shots = stage.get("shots", [])
    captions = stage.get("captions", [])
    before = _geometry(stage, library, cache, shots, captions)
    needs_repair = {issue["shot_id"] for issue in before if issue["code"] in
                    {"caption_speaker_offscreen", "caption_claim_not_visible"}}
    checked, repairs, residual = 0, [], []
    for shot in shots:
        cam = shot.get("camera", {}).get("landscape")
        if not (cam and shot.get("id") and vis._ordinary_landscape(shot) and vis._shot_span(shot)):
            continue
        beat = _beat(shot, play)
        cues = [cue for cue in captions if vis._shots_for_claim([shot], cue, cue.get("claims") or {})]
        names, timed = _subjects(shot, beat, cues)
        if not names and not timed:
            continue
        scene = vis._load_scene(library, shot.get("scene_id", ""), cache)
        master = vis._master_size(scene)
        samples = _boxes(stage, shot, names, timed, library, cache)
        checked += 1
        expected = set((shot.get("coverage") or {}).get("subjects", []))
        absent = expected - {actor.get("id") for actor in shot.get("actors", [])}
        if absent:
            issue = {"shot_id": shot["id"], "code": "missing_subject",
                     "detail": ", ".join(sorted(absent))}
            before.append(issue)
            residual.append(issue)
            continue
        issues = _framing(shot, master, samples)
        before.extend(issues)
        if not issues and shot["id"] not in needs_repair:
            continue
        if play.get("performance_gate") is not False and not _protected(shot, beat, cam):
            for proposal in _proposals(shot, master, samples):
                trial = {**shot, "camera": {**shot["camera"], "landscape": proposal}}
                findings = _framing(trial, master, samples)
                findings.extend(_geometry(stage, library, cache, [trial], cues))
                if not findings and proposal != cam:
                    shot["camera"]["landscape"] = proposal
                    repairs.append({"shot_id": shot["id"], "before": cam, "after": proposal})
                    break
        residual.extend(_framing(shot, master, samples))
    after = _geometry(stage, library, cache, shots, captions)
    # A caption can cross a cut. Roll back if the full-stage evaluation finds a new violation.
    if repairs and any(item not in before for item in after):
        original = {row["shot_id"]: row["before"] for row in repairs}
        for shot in shots:
            if shot.get("id") in original:
                shot["camera"]["landscape"] = original[shot["id"]]
        repairs.clear()
        residual = [row for row in before if row["code"] in {"subject_cropped", "tight_margin", "missing_subject"}]
        after = _geometry(stage, library, cache, shots, captions)
    warnings = [row for row in residual if row["code"] == "tight_margin"]
    after.extend(row for row in residual if row["code"] != "tight_margin")
    if stage.get("output_mode") in {"demo", "debug"}:
        warnings.extend(after)
        after = []
    report = {"ok": not after, "checked_shots": checked, "before": before,
              "repairs": repairs, "blockers": after, "warnings": warnings}
    stage["performance_gate"] = report
    return report


def stage_foreground(stage, library):
    """Place free-standing set dressing outside occupied lanes in the packed copy only."""
    import json
    library = Path(library).resolve()
    if library.name != 'pixel_library' or library == (Path(__file__).parent/'library').resolve():
        return []
    changes = []
    for scene in sorted({q["scene_id"] for q in stage["shots"] if q.get("scene_id")}):
        path = (library/"scenes"/scene/"scene.json").resolve()
        if not path.is_relative_to(library) or not path.is_file():
            continue
        data = json.loads(path.read_text(encoding="utf8"))
        changed = False
        for obj in data.get("occluders", []):
            if not obj.get("movable", obj.get("id") in {"hitching_post", "plant"}) or not obj.get("size"):
                continue
            x, y = obj["pos"]
            width, height = obj["size"]
            occupied = [(min(t["from"][0],t["to"][0])-24,max(t["from"][0],t["to"][0])+24)
                        for q in stage["shots"] if q.get("scene_id")==scene
                        for a in q["actors"] for t in a["tracks"]
                        if min(t["from"][1],t["to"][1])<=obj.get("base_y", y+height)]
            def clear(left):
                return all(left+width <= lo or left >= hi for lo,hi in occupied)
            if clear(x):
                continue
            candidates = [left for left in range(4, data["size"][0]-width-3) if clear(left)]
            if not candidates:
                continue
            new = min(candidates, key=lambda left:abs(x-left))
            obj["pos"] = [new,y]
            changed = True
            changes.append(dict(scene=scene, item=obj.get("id"), old_x=x, new_x=new))
        if changed:
            tmp = path.with_suffix(".v4.tmp")
            tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
            tmp.replace(path)
    return changes

def frozen_motion(stage, audit):
    """Require a sustained contradiction, not simply a static dialogue or a held pose."""
    by_id = {shot["id"]: shot for shot in stage["shots"]}
    fps = stage["fps"]
    failures = []
    for row in audit["shots"]:
        if row["longest_still_s"] < 2 or row.get("still_start_s") is None:
            continue
        shot = by_id[row["id"]]
        lo = round(row["still_start_s"]*fps)
        hi = lo + round(row["longest_still_s"]*fps)
        for actor in shot.get("actors", []):
            moved = 0
            for t in actor["tracks"]:
                overlap = max(0, min(hi,t["end_frame"])-max(lo,t["start_frame"]))
                if overlap:
                    moved += abs(t["to"][0]-t["from"][0])*overlap/max(1,t["end_frame"]-t["start_frame"])
            if moved >= 36 and actor["id"] in shot.get("coverage", {}).get("subjects", []):
                failures.append(shot["id"])
                break
    return failures


def audit_and_retry(stage, output, cache, render_again):
    """Retry only measured freezes in moving shots. No recursion, no timing edits."""
    from qc.performance_audit import audit
    import json
    out = Path(output)
    report = audit(out, stage)
    bad = frozen_motion(stage, report)
    attempted = []
    if bad and render_again is not None:
        attempted = bad
        render_again(bad)
        report = audit(out, stage)
        bad = frozen_motion(stage, report)
    report["retried_shots"] = attempted
    report["frozen_movement"] = bad
    out.with_suffix(".performance.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    if bad:
        raise RuntimeError(f"Visible movement frozen in {bad}. See {out.with_suffix('.performance.json')}")
    return report
