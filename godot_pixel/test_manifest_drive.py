import manifest_drive as drive


def road():
    snap = {"actors": {"a": {"vehicle_id": "wasteland_suv", "posture": "seated"}},
            "vehicles": {"wasteland_suv": {"occupants": {"driver_left": "a"}}}}
    return {"scene_id": "desert_grand_highway", "input_world_snapshot": snap, "exit_world_snapshot": snap,
            "actors": [{"id": "b", "tracks": [{"action": "idle", "from": [20, 30], "to": [20, 30]}]}]}


def test_driver(tmp_path):
    q = road()
    assert drive.direct_drive({}, q, tmp_path, "")
    assert q["actors"] == [] and q["drive_fpv"]["cockpit"]
    assert (tmp_path / "scenes" / q["scene_id"] / "scene.json").is_file()
    assert not drive.direct_drive({}, q, tmp_path, "")


def test_skip(tmp_path, monkeypatch):
    for patch in ({"events": [{}]}, {"props": [{}]}, {"exit_world_snapshot": {}}, {"camera_locked": True}):
        assert not drive.direct_drive({}, dict(road(), **patch), tmp_path, "")
    monkeypatch.setattr(drive, "SOURCE", tmp_path)
    q = road()
    assert not drive.direct_drive({}, q, tmp_path, "")
    assert q == road()
