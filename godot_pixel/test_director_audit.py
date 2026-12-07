import json
import subprocess
from pathlib import Path

from director_audit import audit
from qc.auto_qc import audit_rendered_video, strict_offline_qc
from render_night_stop import find_ffmpeg

ISSUE_FIELDS = {"shot", "shot_id", "start_frame", "end_frame", "code", "severity", "detail"}


def test_audit_flags_repeated_empty_hold():
    stage = {'fps': 24, 'total_frames': 624, 'shots': [
        {'id': 'A', 'start_frame': 0, 'end_frame': 312, 'camera': {'landscape': {'zoom': 1, 'x': 0, 'y': 0}}, 'actors': [], 'props': [], 'events': []},
        {'id': 'B', 'start_frame': 312, 'end_frame': 624, 'camera': {'landscape': {'zoom': 1, 'x': 0, 'y': 0}}, 'actors': [{'id': 'lin'}], 'props': [], 'events': []},
    ]}
    report = audit(stage)
    assert report['shots'] == 2
    assert report['unique_landscape_cameras'] == 1
    assert {(x['shot'], x['code']) for x in report['issues']} == {
        ('A', 'long_hold'), ('A', 'empty_beat'), ('B', 'long_hold'), ('B', 'same_camera_consecutive')}


def test_narrative_audit_requires_intent_and_tracks_axis_and_causality():
    camera = {'landscape': {'zoom': 1, 'x': 0, 'y': 0},
              'portrait': {'zoom': 1, 'x': 70, 'y': 0}}
    shots = [
        {'id': 'A', 'start_frame': 0, 'end_frame': 72, 'camera': camera,
         'actors': [], 'props': [], 'events': [],
         'direction': {'intent': 'establish', 'beat': 'hears sound', 'subject': 'lin',
                       'screen_side': 'left', 'setup': ['recorder']}},
        {'id': 'B', 'start_frame': 72, 'end_frame': 144, 'camera': camera,
         'actors': [], 'props': [], 'events': [],
         'direction': {'intent': 'reaction', 'beat': 'turns', 'subject': 'lin',
                       'screen_side': 'right', 'payoff': ['recorder', 'unknown']}},
    ]
    report = audit({'fps': 24, 'total_frames': 144, 'shots': shots}, narrative=True)
    assert report['direction_coverage'] == 1
    assert ('B', 'possible_axis_jump') in {(i['shot'], i['code']) for i in report['issues']}
    assert [i['cue'] for i in report['issues'] if i['code'] == 'payoff_without_setup'] == ['unknown']
    assert not any(i['code'].startswith('missing_') for i in report['issues'])


def test_audit_flags_back_turned_to_threat():
    camera = {'landscape': {'zoom': 1, 'x': 0, 'y': 0}}
    shots = [{
        'id': 'S01', 'start_frame': 0, 'end_frame': 48, 'camera': camera,
        'actors': [
            {'id': 'a', 'tracks': [{'from': [120, 296], 'facing': 1, 'action': 'aim'}]},
            {'id': 'b', 'tracks': [{'from': [280, 296], 'facing': 1, 'action': 'aim'}]},
        ],
        'props': [], 'events': [],
    }]
    report = audit({'fps': 24, 'total_frames': 48, 'shots': shots})
    assert ('S01', 'back_turned_to_threat') in {(i['shot'], i['code']) for i in report['issues']}


def test_audit_flags_overlap_order_flip_and_air_slash():
    camera = {'landscape': {'zoom': 1, 'x': 0, 'y': 0}}
    shot = {
        'id': 'S', 'start_frame': 0, 'end_frame': 10, 'camera': camera,
        'actors': [
            {'id': 'a', 'tracks': [
                {'start_frame': 0, 'end_frame': 10, 'action': 'walk', 'facing': 1, 'from': [0, 100], 'to': [100, 100]},
            ]},
            {'id': 'b', 'tracks': [
                {'start_frame': 0, 'end_frame': 10, 'action': 'idle', 'facing': -1, 'from': [48, 100], 'to': [48, 100]},
            ]},
        ],
        'props': [],
        'events': [{'frame': 0, 'op': 'effect', 'kind': 'slash_arc'}],
    }
    report = audit({'fps': 24, 'total_frames': 10, 'shots': [shot]})
    codes = {item['code'] for item in report['issues']}
    assert 'same_lane_overlap' in codes
    assert 'x_order_flip' in codes
    assert 'air_slash' in codes
    assert any('隔空砍人' in item.get('detail', '') for item in report['issues'])


def _bare(shot_id, start, end, **extra):
    shot = {
        "id": shot_id,
        "start_frame": start,
        "end_frame": end,
        "scene_id": "yard",
        "camera": {"landscape": {"zoom": 1, "x": start, "y": 0}},
        "actors": [{"id": "lin", "tracks": [{"from": [40, 80], "to": [40, 80], "facing": 1, "action": "idle"}]}],
        "props": [],
        "events": [],
    }
    shot.update(extra)
    return shot


def _stage(shots, **extra):
    stage = {"fps": 24, "total_frames": shots[-1]["end_frame"], "shots": shots}
    stage.update(extra)
    return stage


def _by_code(report, code):
    return [item for item in report["issues"] if item["code"] == code]


def _assert_shape(item):
    assert ISSUE_FIELDS <= set(item)
    assert item["shot"] == item["shot_id"]
    assert item["severity"] in {"blocker", "warning"}
    assert item["detail"]


def test_empty_hold_does_not_duplicate_empty_beat_and_flags_prop_still():
    still = {
        "id": "P", "start_frame": 0, "end_frame": 120, "scene_id": "yard",
        "camera": {"landscape": {"zoom": 1, "x": 0, "y": 0}},
        "actors": [], "props": [{"id": "lantern"}], "events": [],
    }
    report = audit(_stage([still]))
    assert {item["code"] for item in report["issues"]} == {"empty_hold_too_long"}
    _assert_shape(report["issues"][0])
    assert report["issues"][0]["severity"] == "warning"
    still["intentional_hold"] = True
    assert audit(_stage([still]))["issues"] == []


def test_era_asset_violation_blocks_only_in_production(monkeypatch, tmp_path):
    def fake_validate(stage, theme, library, mode="production"):
        assert theme == "ming"
        assert Path(library) == tmp_path
        assert mode in {"production", "demo"}
        return [f"{stage['shots'][0]['id']} rifle is out of era"]

    monkeypatch.setattr("asset_era_gate.validate_stage_assets", fake_validate)
    stage = _stage([_bare("S01", 0, 24)], theme_id="ming")
    blocked = audit(stage, output_mode="production", library_root=tmp_path)
    era = _by_code(blocked, "era_asset_violation")
    assert len(era) == 1
    _assert_shape(era[0])
    assert era[0]["shot_id"] == "S01"
    assert era[0]["severity"] == "blocker"
    warned = audit(stage, output_mode="demo", library_root=tmp_path)
    assert _by_code(warned, "era_asset_violation")[0]["severity"] == "warning"


def test_debug_caption_blocks_production_and_caption_bounds_always_block():
    shot = _bare("S", 0, 24)
    stage = _stage([shot], captions=[
        {"start_frame": 0, "end_frame": 12, "text": "debug: FPS", "kind": "debug"},
    ])
    blocked = audit(stage, output_mode="production")
    debug = _by_code(blocked, "debug_caption_in_production")
    assert len(debug) == 1
    _assert_shape(debug[0])
    assert debug[0]["severity"] == "blocker"
    assert debug[0]["shot_id"] == "S"
    assert _by_code(audit(stage, output_mode="demo"), "debug_caption_in_production") == []

    stage["captions"] = [{"start_frame": 0, "end_frame": 80, "text": "too late"}]
    bounds = _by_code(audit(stage, output_mode="demo"), "caption_out_of_bounds")
    assert len(bounds) == 1
    _assert_shape(bounds[0])
    assert bounds[0]["severity"] == "blocker"
    missing = _stage([shot], captions=[{"text": "no range"}])
    assert _by_code(audit(missing), "caption_out_of_bounds")[0]["severity"] == "blocker"


def test_narrative_after_chapter_end_blocks_production_unless_credits():
    shots = [_bare("A", 0, 24, chapter_end=True), _bare("B", 24, 48)]
    blocked = audit(_stage(shots), output_mode="production")
    late = _by_code(blocked, "narrative_after_chapter_end")
    assert len(late) == 1
    _assert_shape(late[0])
    assert late[0]["shot_id"] == "B"
    assert late[0]["severity"] == "blocker"
    assert late[0]["start_frame"] == 24 and late[0]["end_frame"] == 48
    credits = [_bare("A", 0, 24, chapter_end=True), _bare("B", 24, 48, is_credits=True)]
    assert _by_code(audit(_stage(credits), output_mode="production"), "narrative_after_chapter_end") == []
    assert _by_code(audit(_stage(shots), output_mode="demo"), "narrative_after_chapter_end") == []


def test_actor_vanished_is_a_warning_unless_an_exit_is_marked():
    actor = {"id": "lin", "tracks": [{"from": [100, 200], "to": [100, 200], "facing": 1, "action": "idle"}]}
    present = _bare("A", 0, 24, actors=[actor])
    missing = _bare("B", 24, 48, actors=[])
    returned = _bare("C", 48, 72, actors=[actor])
    report = audit(_stage([present, missing, returned]), output_mode="production")
    vanished = _by_code(report, "actor_vanished")
    assert len(vanished) == 1
    _assert_shape(vanished[0])
    assert vanished[0]["shot_id"] == "B"
    assert vanished[0]["severity"] == "warning"
    present["events"] = [{"op": "exit", "actor": "lin"}]
    assert _by_code(audit(_stage([present, missing, returned]), output_mode="production"), "actor_vanished") == []


def test_unexplained_view_jump_warns_without_a_mount_or_reason():
    combat = _bare("A", 0, 24, shot_type="side_scroll_combat")
    drive = _bare("B", 24, 48, shot_type="fpv_drive")
    report = audit(_stage([combat, drive]))
    jump = _by_code(report, "unexplained_view_jump")
    assert len(jump) == 1
    _assert_shape(jump[0])
    assert jump[0]["shot_id"] == "B"
    assert jump[0]["severity"] == "warning"
    drive["transition_reason"] = "gets in the car"
    assert _by_code(audit(_stage([combat, drive])), "unexplained_view_jump") == []
    drive.pop("transition_reason")
    combat["events"] = [{"op": "vehicle_mount", "actor": "lin"}]
    assert _by_code(audit(_stage([combat, drive])), "unexplained_view_jump") == []


def test_strict_offline_qc_blocks_only_on_blocker_severity(tmp_path):
    shot = {
        "id": "S", "start_frame": 0, "end_frame": 144,
        "camera": {"landscape": {"zoom": 1, "x": 0, "y": 0}},
        "actors": [], "props": [], "events": [],
    }
    stage = {"fps": 24, "total_frames": 144, "output_mode": "production", "shots": [shot], "captions": []}
    (tmp_path / "stage.json").write_text(json.dumps(stage), encoding="utf-8")
    qc_path = tmp_path / "qc.json"
    qc_path.write_text(json.dumps({"decode_ok": True}), encoding="utf-8")
    warned = strict_offline_qc(tmp_path, qc_path)
    assert warned["ok"] is True
    assert warned["blockers"] == []
    assert warned["failed_shot_ids"] == []
    assert warned["video_qc"] is None
    assert any(item["code"] == "empty_beat" and item["severity"] == "warning" for item in warned["warnings"])

    stage["captions"] = [{"start_frame": 0, "end_frame": 24, "text": "debug: FPS", "kind": "debug"}]
    (tmp_path / "stage.json").write_text(json.dumps(stage), encoding="utf-8")
    blocked = strict_offline_qc(tmp_path, qc_path)
    assert blocked["ok"] is False
    assert blocked["failed_shot_ids"] == ["S"]
    assert any(item["code"] == "debug_caption_in_production" and item["severity"] == "blocker" for item in blocked["blockers"])
    assert all(item["severity"] != "blocker" for item in blocked["warnings"])


def _qc_video(ffmpeg, path: Path) -> None:
    parts = [
        ("testsrc=size=320x180:rate=24", 48),
        ("color=c=red:s=320x180:r=24", 144),
        ("color=c=blue:s=320x180:r=24", 96),
        ("color=c=black:s=320x180:r=24", 12),
        ("color=c=0x00aa44:s=320x180:r=24", 96),
    ]
    inputs = []
    graphs = []
    labels = []
    for index, (spec, frames) in enumerate(parts):
        inputs += ["-f", "lavfi", "-i", spec]
        graphs.append(f"[{index}:v]trim=end_frame={frames},setpts=PTS-STARTPTS[v{index}]")
        labels.append(f"[v{index}]")
    graphs.append("".join(labels) + f"concat=n={len(parts)}:v=1:a=0[v]")
    subprocess.run(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", *inputs,
         "-filter_complex", ";".join(graphs), "-map", "[v]",
         "-frames:v", "396", "-r", "24", "-c:v", "libx264", "-profile:v", "high", "-level", "4.1",
         "-crf", "18", "-pix_fmt", "yuv420p",
         str(path)],
        check=True,
    )


def _qc_stage():
    def shot(shot_id, start, end, **extra):
        row = {
            "id": shot_id, "start_frame": start, "end_frame": end,
            "camera": {"landscape": {"zoom": 1, "x": 0, "y": start % 40}},
            "actors": [], "props": [], "events": [],
        }
        row.update(extra)
        return row
    shots = [
        shot("S_move", 0, 48),
        shot("S_still", 48, 192),
        shot("S_hold", 192, 288, intentional_hold=True),
        shot("S_black", 288, 300),
        shot("S_credits", 300, 396, is_credits=True),
    ]
    return {"fps": 24, "total_frames": 396, "output_mode": "demo", "shots": shots}


def test_audit_rendered_video_flags_frozen_black_and_exact_frame_count(tmp_path):
    ffmpeg = find_ffmpeg()
    video = tmp_path / "episode.mp4"
    _qc_video(ffmpeg, video)
    stage = _qc_stage()
    report = audit_rendered_video(video, stage, ffmpeg)
    assert report["decoded_frames"] == 396
    assert report["frames_ok"] is True
    assert report["duration_ok"] is True
    assert report["corrupt"] is False
    frozen = [item for item in report["issues"] if item["code"] == "frozen_shot"]
    assert len(frozen) == 1
    assert frozen[0]["shot_id"] == "S_still"
    assert frozen[0]["start_frame"] == 48
    assert frozen[0]["end_frame"] == 192
    assert frozen[0]["severity"] == "blocker"
    assert {item["shot_id"] for item in report["issues"] if item["code"] == "pure_black_frame"} == {"S_black"}
    assert "S_hold" not in {item["shot_id"] for item in frozen}
    assert "S_credits" not in {item["shot_id"] for item in report["issues"] if item["code"] == "frozen_shot"}
    assert report["ok"] is False

    stage_dir = tmp_path / "stage"
    stage_dir.mkdir()
    (stage_dir / "stage.json").write_text(json.dumps(stage), encoding="utf-8")
    qc_path = stage_dir / "qc.json"
    qc_path.write_text(json.dumps({"decode_ok": True}), encoding="utf-8")
    offline = strict_offline_qc(stage_dir, qc_path, video_path=video, ffmpeg=ffmpeg)
    assert offline["ok"] is False
    assert "S_still" in offline["failed_shot_ids"]
    assert "S_black" in offline["failed_shot_ids"]
    assert offline["video_qc"]["decoded_frames"] == 396
    assert any(item["code"] == "frozen_shot" for item in offline["blockers"])

    garbage = tmp_path / "corrupt.mp4"
    garbage.write_bytes(b"not a video")
    corrupt = audit_rendered_video(garbage, {"fps": 24, "total_frames": 24, "shots": []}, ffmpeg)
    assert corrupt["ok"] is False
    assert corrupt["corrupt"] is True
    assert any(item["code"] == "corrupt_video" and item["severity"] == "blocker" for item in corrupt["blockers"])
