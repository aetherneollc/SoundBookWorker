"""Compile a localized episode manifest into the Godot Pixel stage contract."""

import argparse
import json
import math
import os
from pathlib import Path

try:
    from timeline_common import build_voice_locked_timeline, frame
except ModuleNotFoundError:
    from renderer.timeline_common import build_voice_locked_timeline, frame


FPS = 24
ASPECT_SIZES = {"landscape": (1280, 720), "portrait": (720, 1280)}
SETS = {"duty_station", "service_hall", "equipment_room"}
CAMERAS = {"establish", "action", "insert", "reaction"}
ACTORS = {"linlan", "chen"}
FOCUS = ACTORS | {"radio", "card_reader", "door_A", "recorder"}
ACTIONS = {"idle", "walk", "turn", "reach", "use", "react"}
EVENT_FIELDS = {
    "prop_transfer": {"prop", "from", "to"},
    "prop_use": {"prop", "actor", "target"},
    "set_state": {"target", "state"},
    "radio_call": set(),
    "recorder_reveal": set(),
    "alarm": set(),
}


def finite(value, field):
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
        raise ValueError(f"{field} must be a finite number")
    return value


def adapt_actor(actor):
    if not isinstance(actor, dict) or actor.get("id") not in ACTORS:
        raise ValueError("actor must use the linlan or chen asset")
    if actor.get("action") not in ACTIONS or type(actor.get("facing")) is not int or actor["facing"] not in (-1, 1):
        raise ValueError(f"unsupported action or facing for {actor['id']}")
    x_from = finite(actor.get("x_from"), "x_from")
    x_to = finite(actor.get("x_to"), "x_to")
    if not 24 <= x_from <= 536 or not 24 <= x_to <= 536:
        raise ValueError("actor positions must be inside the stage (24 to 536)")
    return {"id": actor["id"], "x_from": x_from, "x_to": x_to,
            "facing": actor["facing"], "action": actor["action"]}


def adapt_event(event, start, end):
    op = event.get("op") if isinstance(event, dict) else None
    fields = EVENT_FIELDS.get(op)
    if fields is None or any(not isinstance(event.get(field), str) for field in fields):
        raise ValueError(f"invalid pixel event: {op}")
    at = finite(event.get("at"), "event.at")
    if not 0 <= at < 1:
        raise ValueError("event.at must be in [0, 1)")
    return {"frame": min(end - 1, start + round((end - start) * at)),
            "op": op, **{field: event[field] for field in fields}}


def adapt_shot(shot, index, start, end):
    intent = shot.get("pixel")
    if not isinstance(intent, dict) or not intent:
        raise ValueError(f"shot {index + 1} is missing pixel direction")
    set_id = intent.get("set_id")
    focus = intent.get("focus")
    camera = intent.get("camera")
    if set_id not in SETS or focus not in FOCUS:
        raise ValueError(f"unsupported set or focus for shot {index + 1}")
    if not isinstance(camera, dict) or any(camera.get(aspect) not in CAMERAS for aspect in ASPECT_SIZES):
        raise ValueError(f"shot {index + 1} needs a camera for both orientations")
    actors = [adapt_actor(actor) for actor in intent.get("actors", [])]
    if not 1 <= len(actors) <= len(ACTORS) or len({actor['id'] for actor in actors}) != len(actors):
        raise ValueError(f"shot {index + 1} needs one or two distinct actors")
    events = [adapt_event(event, start, end) for event in intent.get("events", [])]
    return {
        "id": f"S{index + 1:03}", "start_frame": start, "end_frame": end,
        "set_id": set_id, "focus": focus, "camera": camera,
        "actors": actors, "events": sorted(events, key=lambda event: event["frame"]),
    }


def local_file(value, root):
    path = Path(value)
    resolved = (root / path).resolve()
    if not resolved.is_relative_to(root) or not resolved.is_file():
        raise ValueError(f"missing or out-of-workspace media: {path.name}")
    return str(resolved)


def caption_cues(captions, total_frames):
    end = 0
    normalized = []
    for cue in sorted(captions, key=lambda item: (item["from"], item["to"])):
        start = max(end, cue["from"])
        next_end = min(total_frames, cue["to"])
        if start < next_end and cue["text"].strip():
            normalized.append({"start_frame": start, "end_frame": next_end, "text": cue["text"]})
            end = next_end
    return normalized


def build_pixel_stage(doc, media_root, library_dir=None, stage_path=None):
    if doc.get("pixel_stage_version") == 3:
        # A screenplay: who does what where, in words. godot_pixel/screenplay.py directs it.
        import sys
        pixel_root = str(Path(__file__).resolve().parent.parent / "godot_pixel")
        if pixel_root not in sys.path:
            sys.path.insert(0, pixel_root)
        from screenplay import stage_from_manifest
        return stage_from_manifest(doc, Path(media_root), stage_path)
    if doc.get("pixel_stage_version") == 2:
        try:
            from renderer.pixel_stage_v2 import compile_stage_v2
        except ModuleNotFoundError:
            from pixel_stage_v2 import compile_stage_v2
        return compile_stage_v2(doc, media_root, library_dir=library_dir, stage_path=stage_path)
    if doc.get("version") != 1 or doc.get("renderer") != "godot_pixel" or doc.get("pixel_stage_version") != 1:
        raise ValueError("only Godot Pixel manifest version 1 is supported")
    aspect = doc.get("orientation")
    if aspect not in ASPECT_SIZES or (doc.get("width"), doc.get("height")) != ASPECT_SIZES[aspect] or doc.get("fps") != FPS:
        raise ValueError("invalid Godot Pixel orientation, size, or frame rate")
    shots = doc.get("shots")
    if not isinstance(shots, list) or not 1 <= len(shots) <= 300:
        raise ValueError("expected 1 to 300 Godot Pixel shots")

    # The download and synthesis steps have already resolved trusted R2 keys and
    # rendered speech. Measure these exact clips to synchronize both orientations.
    tracks = []
    for item in doc.get("audio_tracks", []):
        if not item.get("file"):
            raise ValueError("Godot Pixel audio is missing after download/synthesis")
        tracks.append({**item, "file": local_file(item["file"], media_root)})
    subtitle = doc.get("subtitle")
    if subtitle:
        subtitle = {"file": local_file(subtitle["file"], media_root)}
    _, captions = build_voice_locked_timeline(
        {**doc, "subtitle": subtitle, "skip_intro": True}, shots, tracks, FPS,
        hold_authored_span=True, advance_silent_scenes=True,
    )

    end = 0
    clock = 0.0
    compiled = []
    for index, shot in enumerate(shots):
        duration = finite(shot.get("duration"), "shot.duration")
        if not 0 < duration <= 300:
            raise ValueError("pixel shot duration must be positive and at most 300 seconds")
        clock += duration
        start, end = end, max(end + 1, frame(clock, FPS))
        compiled.append(adapt_shot(shot, index, start, end))
    if end > 60 * 60 * FPS:
        raise ValueError("Godot Pixel episode exceeds the one-hour stage limit")

    for track in tracks:
        track["file"] = Path(track["file"]).relative_to(media_root).as_posix()
        track.setdefault("start_ms", 0)
        for key in ("fade_in", "fade_out"):
            if key in track:
                track[key] = min(end / FPS, track[key])

    return {
        "renderer": "godot_pixel", "schema_version": 1, "fps": FPS,
        "total_frames": end, "shots": compiled,
        "audio_tracks": [
            {key: track[key] for key in ("file", "start_ms", "volume", "loop", "fade_in", "fade_out") if key in track}
            for track in tracks
        ],
        "captions": caption_cues(captions, end),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("stage", type=Path)
    parser.add_argument("--library", type=Path, default=None)
    args = parser.parse_args()
    doc = json.loads(args.manifest.read_text(encoding="utf-8"))
    library = args.library
    if library is None and os.environ.get("PIXEL_LIBRARY_DIR"):
        library = Path(os.environ["PIXEL_LIBRARY_DIR"])
    stage = build_pixel_stage(doc, args.manifest.resolve().parent, library, args.stage)
    args.stage.write_text(json.dumps(stage, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
