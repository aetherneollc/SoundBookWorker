"""Compile contact-driven, seekable scene effects from finished world tracks."""


def compile_interactions(stage, play):
    sequences = play.get("sequences", [])
    broken = {}
    for shot in stage["shots"]:
        shot.pop("wet_ground_y", None)
        shot.pop("broken_glass", None)
        shot.pop("interactions", None)
        idx = shot.get("scene_index", -1)
        if not 0 <= idx < len(sequences) or shot.get("is_credits"):
            continue
        seq = sequences[idx]
        wet = shot.get("atmosphere") == "rain_neon"
        if wet and seq.get("wet_ground_y"):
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
        for ev in shot.get("events", []):
            t = ev["frame"]
            if ev.get("kind") == "slash_arc" and beat.get("result") == "dodge":
                x, y, w, h = ev["rect"]
                # Contact is on the upper sweep, above the pivot.
                cx, cy = x + w // 2, y + h // 6
                for n, (px, py, pw, ph) in enumerate(panes):
                    if n in prior or not (px <= cx < px+pw and py <= cy < py+ph):
                        continue
                    cue = dict(kind="glass_break", frame=min(t+2, end-1), x=cx, y=cy,
                               rect=panes[n], ground=seq.get("glass_base_y", py+ph))
                    prior[n] = cue
                    cues.append(cue)
                    break
            if ev.get("op") == "prop_move" and ev.get("consume"):
                prop = next((p for p in shot.get("props", []) if p["id"] == ev["prop"]), {})
                if prop.get("state") == "burning":
                    x, y = ev["to"]
                    cues.append(dict(kind="flare", frame=min(end-1, t+ev["frames"]), x=x, y=y))
        if wet:
            for actor in shot.get("actors", []):
                for track in actor.get("tracks", []):
                    if not track.get("hop") or track["action"] not in {"dodge_back", "die", "hit", "leap", "jump"}:
                        continue
                    x, y = track["to"]
                    t = min(end-1, track["end_frame"]-1)
                    if t >= start and not any(c["kind"] == "splash" and abs(t-c["frame"]) < 6 and abs(x-c["x"]) < 24 for c in cues):
                        cues.append(dict(kind="splash", frame=t, x=x, y=y, heavy=track["action"] == "die"))
        if cues:
            shot["interactions"] = sorted(cues, key=lambda c: c["frame"])
