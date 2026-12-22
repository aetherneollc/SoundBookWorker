from copy import deepcopy

import pytest

from performance_gate import repair_stage


def _stage(xs=(330,)):
    actors = [{"id": f"p{i}", "tracks": [{"start_frame": 0, "end_frame": 48,
               "from": [x, 145], "to": [x, 145]}]} for i, x in enumerate(xs)]
    return {"shots": [{"id": "a", "scene_id": "test", "start_frame": 0, "end_frame": 48,
                       "actors": actors, "scene_index": 0, "beat_index": 0,
                       "shot_type": "closeup_focus",
                       "camera": {"landscape": {"zoom": 2, "x": 0, "y": 70},
                                  "portrait": {"zoom": 1, "x": 0, "y": 0}},
                       "coverage": {"subjects": [a["id"] for a in actors]}}],
            "captions": [{"start_frame": 0, "end_frame": 48, "claims": {
                "shot_id": "a", "speaker": "p0", "visible": ["p0"]}}]}


def test_reframe_and_recheck_without_moving_cast_or_claims(tmp_path):
    stage = _stage()
    before = deepcopy(stage)
    report = repair_stage(stage, {}, tmp_path)
    assert report is stage["performance_gate"]
    assert report["ok"] and not report["warnings"]
    assert len(report["repairs"]) == 1
    assert "caption_speaker_offscreen" in [row["code"] for row in report["before"]]
    shot = stage["shots"][0]
    assert shot["camera"]["landscape"]["zoom"] == 2
    assert shot["camera"]["portrait"] == before["shots"][0]["camera"]["portrait"]
    assert shot["actors"] == before["shots"][0]["actors"]
    assert stage["captions"] == before["captions"]
    assert not repair_stage(stage, {}, tmp_path)["repairs"]


def test_silent_pair_needs_wider_view(tmp_path):
    stage = _stage((70, 300))
    stage["captions"] = []
    stage["shots"][0].pop("coverage")
    play = {"sequences": [{"beats": [{"act": "duel", "who": "p0", "with": "p1"}]}]}
    report = repair_stage(stage, play, tmp_path)
    assert report["ok"]
    assert report["repairs"][0]["after"]["zoom"] == 1


@pytest.mark.parametrize("reason", ["locked", "impossible", "disabled", "authored_pan"])
def test_no_unsafe_rewrite(tmp_path, reason):
    stage = _stage((70, 460)) if reason == "impossible" else _stage()
    shot = stage["shots"][0]
    if reason == "locked":
        shot["camera_locked"] = True
    if reason == "authored_pan":
        shot.pop("coverage")
        shot["camera"]["landscape"]["pan_to"] = [20, 70]
    before = deepcopy(shot)
    report = repair_stage(stage, {"performance_gate": reason != "disabled"}, tmp_path)
    assert not report["ok"] and report["blockers"]
    assert not report["repairs"] and shot == before
    stage["output_mode"] = "demo"
    report = repair_stage(stage, {"performance_gate": False}, tmp_path)
    assert report["ok"] and report["warnings"]


def test_valid_reveal_and_entrance_are_not_false_positives(tmp_path):
    stage = _stage((80,))
    stage["captions"] = []
    shot = stage["shots"][0]
    cam = shot["camera"]["landscape"]
    cam["face_insert"] = {"offset": 5, "frames": 15, "center": [80, 94]}
    assert not repair_stage(stage, {}, tmp_path)["before"]
    cam.pop("face_insert")
    shot["coverage"]["purpose"] = "entrance"
    shot["actors"][0]["tracks"][0]["from"] = [-20, 145]
    assert not repair_stage(stage, {}, tmp_path)["before"]


def test_bad_prop_claim_is_not_silently_removed(tmp_path):
    stage = _stage()
    stage["captions"][0]["claims"]["visible"].append("lost")
    report = repair_stage(stage, {}, tmp_path)
    assert not report["ok"] and not report["repairs"]
    assert any("lost" in row["detail"] for row in report["blockers"])


def test_preserve_intentional_offscreen_before_caption(tmp_path):
    stage = _stage((80,))
    shot = stage["shots"][0]
    shot.pop("coverage")
    shot["actors"][0]["tracks"][0]["from"] = [-50, 145]
    stage["captions"][0]["start_frame"] = 32
    assert not repair_stage(stage, {}, tmp_path)["before"]


def test_include_claimed_object_in_reframe(tmp_path):
    stage = _stage((80,))
    shot = stage["shots"][0]
    shot["props"] = [{"id": "case", "at": [285, 145]}]
    stage["captions"][0]["claims"]["visible"].append("case")
    report = repair_stage(stage, {}, tmp_path)
    assert report["ok"]
    assert report["repairs"][0]["after"]["zoom"] == 1


def test_missing_silent_subject_is_not_repaired_by_dropping_it(tmp_path):
    stage = _stage((80,))
    stage["captions"] = []
    stage["shots"][0]["coverage"]["subjects"].append("missing")
    report = repair_stage(stage, {}, tmp_path)
    assert not report["ok"] and report["blockers"][0]["code"] == "missing_subject"
    assert not report["repairs"]


def test_carried_prop_requires_persistent_holder_and_entry():
    from qc.stage_visibility import _carried_into_vehicle
    previous = {"props": [{"id": "box", "holder": "p"}]}
    snapshot = {"actors": {"p": {"held_prop": "box"}}}
    shot = {"input_world_snapshot": snapshot, "exit_world_snapshot": snapshot,
            "props": [{"id": "car", "state": "door_open"}],
            "events": [{"op": "prop_state", "state": "enter_seq", "prop": "car"}]}
    assert _carried_into_vehicle(previous, shot, "box")
    for change in ({"events": []}, {"exit_world_snapshot": {}}, {"actors": [{"id": "p"}]}):
        assert not _carried_into_vehicle(previous, dict(shot, **change), "box")


@pytest.mark.parametrize("cache", [None, "cached"])
def test_frozen_motion_retries_once(tmp_path, monkeypatch, cache):
    from performance_gate import audit_and_retry, frozen_motion
    stage = _stage()
    stage["fps"] = 24
    shot = stage["shots"][0]
    shot["coverage"] = {"subjects": ["p0"]}
    report = {"shots": [{"id": "a", "still_start_s": 0, "longest_still_s": 2}]}
    assert not frozen_motion(stage, report)
    shot["actors"][0]["tracks"][0]["to"][0] += 40
    reports = iter([report, {"shots": []}])
    monkeypatch.setattr("qc.performance_audit.audit", lambda *_: next(reports))
    calls = []
    result = audit_and_retry(stage, tmp_path/"out.mp4", cache, calls.append)
    assert calls == [["a"]] and not result["frozen_movement"]
