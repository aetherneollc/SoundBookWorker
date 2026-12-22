"""Turn idle roadside placeholders into driver POV only while a driver is seated."""
import json
from pathlib import Path
import shutil

SOURCE = Path(__file__).resolve().parent / "library" / "vehicles" / "wasteland_suv"


def direct_drive(stage, shot, library, text):
    if (shot.get("scene_id") != "desert_grand_highway" or shot.get("props") or
            shot.get("events") or shot.get("camera_locked") or shot.get("coverage") or
            shot.get("drive_fpv") or shot.get("is_credits") or len(shot.get("actors", [])) != 1):
        return False
    actor = shot["actors"][0]
    tracks = actor.get("tracks", [])
    if len(tracks) != 1 or tracks[0]["action"] != "idle" or tracks[0]["from"] != tracks[0]["to"]:
        return False
    vehicle = "wasteland_suv"
    for key in ("input_world_snapshot", "exit_world_snapshot"):
        snap = shot.get(key) or {}
        driver = snap.get("vehicles", {}).get(vehicle, {}).get("occupants", {}).get("driver_left")
        person = snap.get("actors", {}).get(driver, {})
        if not driver or driver == actor["id"] or person.get("vehicle_id") != vehicle or person.get("posture") != "seated":
            return False
    from make_stage5_drive_sample import _make_fpv_scene
    from PIL import Image
    library = Path(library)
    sid = "drive_wasteland_desert"
    target = library / "vehicles" / vehicle
    try:
        for name in ("cockpit.png", "wheel_hands_rot_sheet.png"):
            with Image.open(SOURCE / name) as image:
                image.verify()
        meta = json.loads((SOURCE / "vehicle.json").read_text(encoding="utf8"))
        if meta.get("mode") != "car_fpv" or not isinstance(meta.get("horizon_y"), int):
            return False
        if not target.exists():
            shutil.copytree(SOURCE, target)
        for name in ("vehicle.json", "cockpit.png", "wheel_hands_rot_sheet.png"):
            if not (target / name).is_file():
                return False
        scene = library / "scenes" / sid / "scene.json"
        if not scene.exists():
            _make_fpv_scene(library / "scenes", sid, vehicle, "car_fpv", "desert_day", 9.0, True)
        spec = json.loads(scene.read_text(encoding="utf8"))["drive_fpv"]
        if spec["vehicle_id"] != vehicle or not (scene.parent / "bg.png").is_file():
            return False
    except (OSError, ValueError, KeyError):
        return False
    shot.update(scene_id=sid, scene_state={}, actors=[], drive_fpv=dict(spec),
                camera={"landscape": dict(zoom=1, x=0, y=120), "portrait": dict(zoom=1, x=70, y=0)})
    return True
