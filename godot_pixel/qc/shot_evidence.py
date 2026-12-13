"""Per-shot stills and the expectations a later vision check reads.

After a pixel film is encoded, each non-credits shot contributes three
full-size JPEG frames (15%, 50% and 85% through the shot, so the stills
miss the black frames and cuts at the very start and end) plus one
Chinese expectation list. The list is derived only from the stage: the
shot, the captions that belong to it (and their ``claims``), and the
stage cast and props.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

SCHEMA_VERSION = 1
FRAME_FRACTIONS = (("start", 0.15), ("mid", 0.50), ("end", 0.85))
# Story events a picture can be asked to show. Cards, fades and other
# editorial ops are not claims about what is in the frame.
KEY_EVENT_OPS = {
    "attack",
    "board",
    "duel",
    "enter_seq",
    "exit_seq",
    "leave",
    "prop_drop",
    "prop_place",
    "prop_put",
    "prop_state",
    "prop_take",
    "prop_transfer",
    "prop_use",
    "unboard",
}
_UNSAFE_SHOT = re.compile(r"[^A-Za-z0-9._-]+")
_BEAT_INDEX = re.compile(r"beat_(\d+)")


def safe_shot_id(shot_id: str) -> str:
    token = _UNSAFE_SHOT.sub("_", str(shot_id or "").strip()).strip("._")
    return token or "shot"


def find_ffmpeg(explicit: str | Path | None = None) -> str:
    """ffmpeg from an explicit path, PATH, or the Remotion compositor build."""
    if explicit:
        candidate = Path(explicit)
        if candidate.is_file():
            return str(candidate)
        found = shutil.which(str(explicit))
        if found:
            return found
        raise FileNotFoundError(f"ffmpeg not found: {explicit}")
    found = shutil.which("ffmpeg")
    if found:
        return found
    roots = [Path(__file__).resolve().parents[2], Path.cwd()]
    patterns = (
        "node_modules/@remotion/compositor-*/ffmpeg.exe",
        "node_modules/@remotion/compositor-*/ffmpeg",
    )
    for root in roots:
        for pattern in patterns:
            for match in sorted(root.glob(pattern)):
                if match.is_file():
                    return str(match)
    try:
        from imageio_ffmpeg import get_ffmpeg_exe
    except ImportError:
        get_ffmpeg_exe = None
    if get_ffmpeg_exe is not None:
        try:
            bundled = get_ffmpeg_exe()
        except Exception:
            bundled = ""
        if bundled and Path(bundled).is_file():
            return bundled
    raise FileNotFoundError(
        "ffmpeg not found on PATH, in @remotion/compositor, or via imageio-ffmpeg"
    )


def sample_frames(start: int, end: int) -> dict[str, int]:
    """Frame numbers at 15%, 50% and 85% of [start, end).

    ``end`` is exclusive, matching stage shot ranges. The samples stay off
    the first and last frame whenever the shot is longer than two frames.
    """
    return {name: _sample_frame(start, end, fraction) for name, fraction in FRAME_FRACTIONS}


def build_shot_expectations(stage: dict, job_id: str = "") -> dict:
    """Chinese per-shot expectations. Pure: it only reads ``stage``."""
    if not job_id:
        job_id = str(stage.get("job_id") or "")
    cast_ids = _cast_ids(stage)
    prop_ids = _prop_ids(stage)
    shots = []
    used_names: set[str] = set()
    for index, shot in enumerate(_story_shots(stage)):
        shot_id = _shot_id(shot, index)
        captions = _captions_for(stage, shot, shot_id)
        claim_rows = [cue["claims"] for cue in captions if isinstance(cue.get("claims"), dict)]
        safe = _unique_safe_id(shot_id, used_names)
        shots.append({
            "shot_id": shot_id,
            "scene_index": _pick_index(shot, claim_rows, "scene_index", shot_id),
            "beat_index": _pick_index(shot, claim_rows, "beat_index", shot_id),
            "scene_id": str(shot.get("scene_id") or ""),
            "captions": _caption_texts(captions),
            "expectations": _expectations(shot, claim_rows, cast_ids, prop_ids),
            "frames": _frame_names(safe),
        })
    return {"schema_version": SCHEMA_VERSION, "job_id": job_id, "shots": shots}


def export_shot_evidence(
    stage: dict,
    video_path: Path,
    out_dir: Path,
    *,
    ffmpeg: str | Path | None = None,
    job_id: str = "",
) -> dict:
    """Write start/mid/end JPEGs and ``expectations.json`` under ``out_dir``."""
    video = Path(video_path)
    if not video.is_file():
        raise FileNotFoundError(f"rendered video not found: {video}")
    manifest = build_shot_expectations(stage, job_id=job_id)
    shots = _story_shots(stage)
    if len(shots) != len(manifest["shots"]):
        raise RuntimeError("shot evidence manifest does not match the stage")
    destination = Path(out_dir)
    destination.mkdir(parents=True, exist_ok=True)
    encoder = find_ffmpeg(ffmpeg)
    fps = stage.get("fps") or 24
    try:
        fps = int(fps)
    except (TypeError, ValueError):
        fps = 24
    if fps <= 0:
        fps = 24
    for shot, row in zip(shots, manifest["shots"]):
        start = _as_int(shot.get("start_frame"), 0)
        end = _as_int(shot.get("end_frame"), start)
        chosen = sample_frames(start, end)
        for name, filename in row["frames"].items():
            _extract_frame(encoder, video, chosen[name], fps, destination / filename)
    payload = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    (destination / "expectations.json").write_text(payload, encoding="utf-8")
    return manifest


def _story_shots(stage: dict) -> list[dict]:
    shots = []
    for shot in stage.get("shots") or []:
        if isinstance(shot, dict) and not _is_credits(shot):
            shots.append(shot)
    return shots


def _is_credits(shot: dict) -> bool:
    if shot.get("is_credits") is True:
        return True
    if str(shot.get("narrative_role") or "") == "credits":
        return True
    if str(shot.get("shot_type") or "") == "credits":
        return True
    token = str(shot.get("id") or shot.get("shot_id") or "").lower()
    return token == "credits" or token.endswith("_credits") or token.endswith("-credits")


def _shot_id(shot: dict, index: int) -> str:
    raw = shot.get("id") or shot.get("shot_id") or f"shot_{index:02d}"
    text = str(raw).strip()
    return text or f"shot_{index:02d}"


def _unique_safe_id(shot_id: str, used: set[str]) -> str:
    safe = safe_shot_id(shot_id)
    if safe not in used:
        used.add(safe)
        return safe
    number = 2
    while f"{safe}_{number}" in used:
        number += 1
    unique = f"{safe}_{number}"
    used.add(unique)
    return unique


def _frame_names(safe: str) -> dict[str, str]:
    return {name: f"{safe}_{name}.jpg" for name, _fraction in FRAME_FRACTIONS}


def _captions_for(stage: dict, shot: dict, shot_id: str) -> list[dict]:
    start = shot.get("start_frame")
    end = shot.get("end_frame")
    matched = []
    for cue in stage.get("captions") or []:
        if not isinstance(cue, dict):
            continue
        claims = cue.get("claims") if isinstance(cue.get("claims"), dict) else None
        claim_shot = str(claims.get("shot_id") or "").strip() if claims else ""
        if claim_shot:
            if claim_shot == shot_id:
                matched.append(cue)
            continue
        cue_start, cue_end = cue.get("start_frame"), cue.get("end_frame")
        if (
            isinstance(start, int) and not isinstance(start, bool)
            and isinstance(end, int) and not isinstance(end, bool)
            and isinstance(cue_start, int) and not isinstance(cue_start, bool)
            and isinstance(cue_end, int) and not isinstance(cue_end, bool)
            and cue_start < end and cue_end > start
        ):
            matched.append(cue)
    return matched


def _caption_texts(captions: list[dict]) -> list[str]:
    texts = []
    for cue in captions:
        text = str(cue.get("text") or cue.get("caption") or "").strip()
        if text and text not in texts:
            texts.append(text)
    return texts


def _expectations(shot: dict, claim_rows: list[dict], cast_ids: list[str], prop_ids: list[str]) -> list[str]:
    lines = []
    scene_id = str(shot.get("scene_id") or "").strip()
    if scene_id:
        lines.append(f"画面场景应符合 {scene_id}")
    characters, props, other, speaker, held, events = _claimed_picture(shot, claim_rows, cast_ids, prop_ids)
    if characters:
        lines.append("画面中应完整可见角色：" + ", ".join(characters))
    if speaker:
        lines.append(f"画面中应可见说话角色：{speaker}")
    if props:
        lines.append("画面中应可见道具：" + ", ".join(props))
    if other:
        lines.append("画面中应可见：" + ", ".join(other))
    for actor, prop in held.items():
        lines.append(f"画面中 {actor} 应手持 {prop}")
    if events:
        lines.append("画面中应可见关键事件：" + ", ".join(events))
    return lines


def _claimed_picture(
    shot: dict,
    claim_rows: list[dict],
    cast_ids: list[str],
    prop_ids: list[str],
) -> tuple[list[str], list[str], list[str], str, dict[str, str], list[str]]:
    cast_set = set(cast_ids)
    prop_set = set(prop_ids)
    if claim_rows:
        visible = _unique(_claim_list(claim_rows, "visible"))
        speaker = ""
        for claims in claim_rows:
            raw = claims.get("speaker")
            if isinstance(raw, str) and raw.strip():
                speaker = raw.strip()
                break
        held = _claim_held(claim_rows)
        events = _unique(item for item in (_claim_event(claims) for claims in claim_rows) if item)
    else:
        visible = _shot_actors(shot, cast_set)
        speaker = ""
        held = _shot_held(shot, cast_set)
        events = _shot_events(shot)
        for prop in _shot_prop_ids(shot):
            if prop not in visible and (not prop_set or prop in prop_set):
                visible.append(prop)
    characters, props, other = _split_visible(visible, cast_set, prop_set, from_claims=bool(claim_rows))
    if not claim_rows:
        # Actors and held props are already named. Ground props stay on the prop line.
        characters = [item for item in characters if item in cast_set or not cast_set]
        props = [item for item in props if not prop_set or item in prop_set]
    return characters, props, other, speaker, held, events


def _split_visible(
    visible: list[str],
    cast_ids: set[str],
    prop_ids: set[str],
    *,
    from_claims: bool,
) -> tuple[list[str], list[str], list[str]]:
    if from_claims and not cast_ids and not prop_ids:
        return list(visible), [], []
    characters, props, other = [], [], []
    for item in visible:
        if item in cast_ids or (not from_claims and not cast_ids and item not in prop_ids):
            characters.append(item)
        elif item in prop_ids or (not from_claims and not prop_ids):
            props.append(item)
        elif from_claims:
            other.append(item)
    return characters, props, other


def _claim_list(claim_rows: list[dict], key: str) -> list[str]:
    values = []
    for claims in claim_rows:
        raw = claims.get(key) or []
        if isinstance(raw, str):
            raw = [raw]
        if not isinstance(raw, list):
            continue
        for item in raw:
            text = str(item).strip()
            if text:
                values.append(text)
    return values


def _claim_event(claims: dict) -> str:
    raw = claims.get("event")
    if not isinstance(raw, str):
        return ""
    return raw.strip()


def _claim_held(claim_rows: list[dict]) -> dict[str, str]:
    held: dict[str, str] = {}
    for claims in claim_rows:
        raw = claims.get("held") or {}
        if not isinstance(raw, dict):
            continue
        for actor, prop in raw.items():
            actor_id = str(actor).strip()
            prop_id = str(prop).strip() if prop is not None else ""
            if actor_id and prop_id and actor_id not in held:
                held[actor_id] = prop_id
    return held


def _shot_actors(shot: dict, cast_ids: set[str]) -> list[str]:
    actors = []
    for actor in shot.get("actors") or []:
        if isinstance(actor, dict):
            actor_id = str(actor.get("id") or actor.get("role") or "").strip()
        else:
            actor_id = str(actor).strip()
        if not actor_id:
            continue
        if cast_ids and actor_id not in cast_ids:
            continue
        if actor_id not in actors:
            actors.append(actor_id)
    return actors


def _shot_prop_ids(shot: dict) -> list[str]:
    props = []
    for prop in shot.get("props") or []:
        if isinstance(prop, dict):
            prop_id = str(prop.get("id") or prop.get("prop_id") or "").strip()
        else:
            prop_id = str(prop).strip()
        if prop_id and prop_id not in props:
            props.append(prop_id)
    return props


def _shot_held(shot: dict, cast_ids: set[str]) -> dict[str, str]:
    held: dict[str, str] = {}
    for prop in shot.get("props") or []:
        if not isinstance(prop, dict):
            continue
        actor = str(prop.get("holder") or prop.get("owner_actor") or "").strip()
        prop_id = str(prop.get("id") or prop.get("prop_id") or "").strip()
        if not actor or not prop_id or actor in held:
            continue
        if cast_ids and actor not in cast_ids:
            continue
        held[actor] = prop_id
    return held


def _shot_events(shot: dict) -> list[str]:
    events = []
    for event in shot.get("events") or []:
        if not isinstance(event, dict):
            continue
        op = str(event.get("op") or event.get("action") or "").strip()
        if op in KEY_EVENT_OPS and op not in events:
            events.append(op)
    return events


def _cast_ids(stage: dict) -> list[str]:
    cast = stage.get("cast") or {}
    if isinstance(cast, dict):
        return [str(key) for key in cast if str(key).strip()]
    if isinstance(cast, list):
        ids = []
        for item in cast:
            if isinstance(item, dict):
                actor_id = str(item.get("id") or item.get("role") or "").strip()
            else:
                actor_id = str(item).strip()
            if actor_id and actor_id not in ids:
                ids.append(actor_id)
        return ids
    return []


def _prop_ids(stage: dict) -> list[str]:
    props = stage.get("props") or {}
    if isinstance(props, dict):
        return [str(key) for key in props if str(key).strip()]
    if isinstance(props, list):
        ids = []
        for item in props:
            if isinstance(item, dict):
                prop_id = str(item.get("id") or item.get("prop_id") or "").strip()
            else:
                prop_id = str(item).strip()
            if prop_id and prop_id not in ids:
                ids.append(prop_id)
        return ids
    return []


def _pick_index(shot: dict, claim_rows: list[dict], key: str, shot_id: str) -> int:
    if key in shot:
        parsed = _as_int(shot.get(key), None)
        if parsed is not None:
            return parsed
    for claims in claim_rows:
        if key in claims:
            parsed = _as_int(claims.get(key), None)
            if parsed is not None:
                return parsed
    if key == "beat_index":
        match = _BEAT_INDEX.match(shot_id)
        if match:
            return int(match.group(1))
    return 0


def _as_int(value, default: int | None) -> int | None:
    if isinstance(value, bool) or value is None:
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return default
    return default


def _sample_frame(start: int, end: int, fraction: float) -> int:
    if end <= start:
        return max(0, start)
    last = end - 1
    frame = start + int((end - start) * fraction + 0.5)
    frame = min(max(frame, start), last)
    if last - start >= 2:
        frame = min(max(frame, start + 1), last - 1)
    return frame


def _unique(values) -> list[str]:
    seen = []
    for value in values:
        if value not in seen:
            seen.append(value)
    return seen


def _extract_frame(ffmpeg: str, video: Path, frame: int, fps: int, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    seconds = max(0, int(frame)) / fps
    subprocess.run(
        [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-ss", f"{seconds:.6f}",
            "-i", str(video),
            "-frames:v", "1",
            "-q:v", "2",
            str(dest),
        ],
        check=True,
    )
    if not dest.is_file() or dest.stat().st_size < 100:
        raise RuntimeError(f"ffmpeg did not write {dest.name}")
