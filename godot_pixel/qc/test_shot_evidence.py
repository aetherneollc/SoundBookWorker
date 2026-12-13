"""Per-shot evidence export and the failed-render callback that carries QC issues."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

PIXEL = Path(__file__).resolve().parents[1]
WORKER = PIXEL.parent
sys.path.insert(0, str(PIXEL))
sys.path.insert(0, str(WORKER / "renderer"))

import callback_body  # noqa: E402
from qc.shot_evidence import (  # noqa: E402
    build_shot_expectations,
    export_shot_evidence,
    find_ffmpeg,
    sample_frames,
)

EXAMPLE_CAPTION = "西巷的净水泵停了。这箱里是备用滤芯。"


def _claims_stage() -> dict:
    return {
        "cast": {
            "hero": {"char_id": "apoc_survivor_v3"},
            "keeper": {"char_id": "apoc_keeper"},
        },
        "props": {"crate": {"prop_id": "wasteland_filter_case"}},
        "shots": [
            {
                "id": "beat_00_establish_wide",
                "scene_index": 0,
                "beat_index": 0,
                "scene_id": "apoc_highway_outpost",
                "start_frame": 0,
                "end_frame": 96,
                "actors": [{"id": "hero"}, {"id": "keeper"}],
                "props": [{"id": "crate", "holder": "hero"}],
                "events": [{"frame": 40, "op": "prop_take"}],
            },
            {
                "id": "beat_09_credits",
                "is_credits": True,
                "narrative_role": "credits",
                "scene_index": 1,
                "beat_index": 0,
                "scene_id": "apoc_highway_outpost",
                "start_frame": 96,
                "end_frame": 144,
                "actors": [],
            },
        ],
        "captions": [
            {
                "start_frame": 8,
                "end_frame": 80,
                "text": EXAMPLE_CAPTION,
                "claims": {
                    "scene_index": 0,
                    "beat_index": 0,
                    "shot_id": "beat_00_establish_wide",
                    "speaker": None,
                    "visible": ["hero", "keeper"],
                    "held": {},
                    "event": "prop_take",
                },
            },
            {
                "start_frame": 100,
                "end_frame": 130,
                "text": "感谢观看",
                "claims": {"shot_id": "beat_09_credits", "visible": [], "event": None},
            },
        ],
    }


def test_build_shot_expectations_uses_caption_claims():
    doc = build_shot_expectations(_claims_stage(), job_id="job-7")
    assert doc["schema_version"] == 1
    assert doc["job_id"] == "job-7"
    assert [shot["shot_id"] for shot in doc["shots"]] == ["beat_00_establish_wide"]
    shot = doc["shots"][0]
    assert shot["scene_index"] == 0
    assert shot["beat_index"] == 0
    assert shot["scene_id"] == "apoc_highway_outpost"
    assert shot["captions"] == [EXAMPLE_CAPTION]
    assert shot["expectations"] == [
        "画面场景应符合 apoc_highway_outpost",
        "画面中应完整可见角色：hero, keeper",
        "画面中应可见关键事件：prop_take",
    ]
    assert shot["frames"] == {
        "start": "beat_00_establish_wide_start.jpg",
        "mid": "beat_00_establish_wide_mid.jpg",
        "end": "beat_00_establish_wide_end.jpg",
    }


def test_build_shot_expectations_without_claims_uses_shot_cast_and_props():
    stage = _claims_stage()
    for cue in stage["captions"]:
        cue.pop("claims", None)
    stage["shots"][0]["actors"].append({"id": "extra_not_in_cast"})
    stage["shots"][0]["props"].append({"id": "unknown_prop"})
    stage["shots"][0]["events"].append({"frame": 4, "op": "card"})
    stage["shots"][0].pop("scene_index")
    stage["shots"][0].pop("beat_index")
    doc = build_shot_expectations(stage, job_id="job-8")
    assert [shot["shot_id"] for shot in doc["shots"]] == ["beat_00_establish_wide"]
    shot = doc["shots"][0]
    assert shot["scene_index"] == 0
    assert shot["beat_index"] == 0
    assert shot["captions"] == [EXAMPLE_CAPTION]
    assert shot["expectations"] == [
        "画面场景应符合 apoc_highway_outpost",
        "画面中应完整可见角色：hero, keeper",
        "画面中应可见道具：crate",
        "画面中 hero 应手持 crate",
        "画面中应可见关键事件：prop_take",
    ]


def test_claims_name_speaker_held_prop_and_indexes_when_the_shot_omits_them():
    stage = {
        "cast": {"hero": {"char_id": "apoc_survivor_v3"}, "keeper": {"char_id": "apoc_keeper"}},
        "props": {"crate": {"prop_id": "wasteland_filter_case"}},
        "shots": [{
            "id": "beat 02/handoff",
            "scene_id": "apoc_highway_outpost",
            "start_frame": 0,
            "end_frame": 48,
            "actors": [{"id": "hero"}],
            "events": [{"op": "card"}],
        }],
        "captions": [{
            "text": "滤芯给我。",
            "claims": {
                "scene_index": 3,
                "beat_index": 2,
                "shot_id": "beat 02/handoff",
                "speaker": "keeper",
                "visible": ["hero", "crate", "sign"],
                "held": {"hero": "crate"},
                "event": "prop_take",
            },
        }],
    }
    shot = build_shot_expectations(stage)["shots"][0]
    assert shot["shot_id"] == "beat 02/handoff"
    assert shot["scene_index"] == 3
    assert shot["beat_index"] == 2
    assert shot["frames"]["start"] == "beat_02_handoff_start.jpg"
    assert shot["expectations"] == [
        "画面场景应符合 apoc_highway_outpost",
        "画面中应完整可见角色：hero",
        "画面中应可见说话角色：keeper",
        "画面中应可见道具：crate",
        "画面中应可见：sign",
        "画面中 hero 应手持 crate",
        "画面中应可见关键事件：prop_take",
    ]


def test_sample_frames_sit_inside_the_shot():
    assert sample_frames(0, 100) == {"start": 15, "mid": 50, "end": 85}
    assert sample_frames(0, 48) == {"start": 7, "mid": 24, "end": 41}
    short = sample_frames(10, 13)
    assert set(short) == {"start", "mid", "end"}
    assert all(10 < frame < 12 for frame in short.values())


def test_export_shot_evidence_writes_original_size_jpegs(tmp_path):
    video = tmp_path / "clip.mp4"
    encoder = _write_color_clip(video)
    stage = _claims_stage()
    stage["fps"] = 24
    stage["shots"][0]["end_frame"] = 48
    out = tmp_path / "shots"
    doc = export_shot_evidence(stage, video, out, ffmpeg=encoder, job_id="job-7")
    written = json.loads((out / "expectations.json").read_text(encoding="utf-8"))
    assert written == doc
    assert written["job_id"] == "job-7"
    names = []
    for shot in written["shots"]:
        names.extend(shot["frames"].values())
    assert names == [
        "beat_00_establish_wide_start.jpg",
        "beat_00_establish_wide_mid.jpg",
        "beat_00_establish_wide_end.jpg",
    ]
    assert not list(out.glob("*credits*"))
    for name in names:
        path = out / name
        assert path.is_file()
        assert _jpeg_size(path) == (64, 48)


def test_failed_callback_reads_qc_issues_and_keeps_the_old_fields(tmp_path, monkeypatch):
    monkeypatch.setenv("JOB_ID", "job-9")
    monkeypatch.delenv("OUTPUT_KEY", raising=False)
    issues = tmp_path / "qc_issues.json"
    long_detail = "柱" * 500
    issues.write_text(json.dumps([
        {
            "shot": "beat_00_establish_wide",
            "shot_id": "beat_00_establish_wide",
            "scene_index": 0,
            "beat_index": "1",
            "code": "actor_occluded_by_foreground",
            "detail": "柱子挡住了 hero",
            "severity": "blocker",
            "start_frame": 4,
        },
        "decode_ok is false",
        {"code": "prop_mismatch", "detail": long_detail, "scene_index": 2, "beat_index": 3},
    ], ensure_ascii=False), encoding="utf-8")
    failed = callback_body.body("failed", tmp_path / "none.json", tmp_path / "no.log", qc_issues=issues)
    assert failed["job_id"] == "job-9"
    assert failed["status"] == "failed"
    assert failed["error"].startswith("workflow failed")
    assert "output_key" not in failed
    assert "pixel_characters" not in failed
    assert failed["qc_issues"] == [
        {
            "shot_id": "beat_00_establish_wide",
            "scene_index": 0,
            "beat_index": 1,
            "code": "actor_occluded_by_foreground",
            "detail": "柱子挡住了 hero",
        },
        {
            "shot_id": "",
            "scene_index": 0,
            "beat_index": 0,
            "code": "offline_qc",
            "detail": "decode_ok is false",
        },
        {
            "shot_id": "",
            "scene_index": 2,
            "beat_index": 3,
            "code": "prop_mismatch",
            "detail": ("柱" * (callback_body.MAX_QC_DETAIL - 1)) + "…",
        },
    ]
    assert "severity" not in failed["qc_issues"][0]
    succeeded = callback_body.body("succeeded", tmp_path / "none.json", qc_issues=issues)
    assert succeeded["status"] == "succeeded"
    assert "qc_issues" not in succeeded
    assert "qc_issues" not in callback_body.body(
        "failed", tmp_path / "none.json", tmp_path / "no.log", qc_issues=tmp_path / "missing.json",
    )
    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    assert "qc_issues" not in callback_body.body(
        "failed", tmp_path / "none.json", tmp_path / "no.log", qc_issues=broken,
    )


def test_qc_issues_are_capped(tmp_path):
    rows = [
        {"shot_id": f"beat_{index:02d}", "scene_index": index, "beat_index": 0,
         "code": "expectation_failed", "detail": "x" * 400}
        for index in range(120)
    ]
    path = tmp_path / "qc_issues.json"
    path.write_text(json.dumps(rows), encoding="utf-8")
    loaded = callback_body.load_qc_issues(path)
    assert loaded is not None
    assert len(loaded) <= callback_body.MAX_QC_ISSUES
    assert len(json.dumps(loaded, ensure_ascii=False).encode("utf-8")) <= callback_body.MAX_QC_BYTES
    assert all(len(item["detail"]) <= callback_body.MAX_QC_DETAIL for item in loaded)
    assert all(set(item) == {"shot_id", "scene_index", "beat_index", "code", "detail"} for item in loaded)


def _write_color_clip(dest: Path) -> str:
    """A 2 second 64x48 clip. Uses a lavfi-capable ffmpeg when the compositor build has none."""
    command = [
        "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=red:s=64x48:r=24:d=2",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-frames:v", "48",
        str(dest),
    ]
    candidates = [find_ffmpeg()]
    try:
        from imageio_ffmpeg import get_ffmpeg_exe
        bundled = get_ffmpeg_exe()
        if bundled not in candidates:
            candidates.append(bundled)
    except Exception:
        pass
    errors = []
    for encoder in candidates:
        result = subprocess.run([encoder, *command], capture_output=True, text=True)
        if result.returncode == 0 and dest.is_file() and dest.stat().st_size > 100:
            return encoder
        errors.append(result.stderr[-400:])
        dest.unlink(missing_ok=True)
    raise AssertionError("could not encode a test mp4\n" + "\n".join(errors))


def _jpeg_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:2] == b"\xff\xd8"
    index = 2
    while index + 9 < len(data):
        if data[index] != 0xFF:
            index += 1
            continue
        marker = data[index + 1]
        if marker in (0xC0, 0xC1, 0xC2):
            height = int.from_bytes(data[index + 5:index + 7], "big")
            width = int.from_bytes(data[index + 7:index + 9], "big")
            return width, height
        if marker in (0xD8, 0xD9):
            index += 2
            continue
        if index + 4 > len(data):
            break
        length = int.from_bytes(data[index + 2:index + 4], "big")
        if length < 2:
            break
        index += 2 + length
    raise AssertionError(f"{path.name} is not a sized JPEG")
