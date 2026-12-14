"""Exercise the packed Godot player against real side-view costume rows."""
from pathlib import Path
import shutil
import subprocess

from PIL import Image
import pytest

from render_pixel_story import make_project_v2


def test_combat_side_poses_are_grounded_and_connected(tmp_path):
    godot = shutil.which("godot_console") or shutil.which("godot") or shutil.which("godot4")
    if not godot:
        pytest.skip("requires Godot 4")
    make_project_v2(tmp_path, 320, 180)
    probe = tmp_path / "posecheck.gd"
    probe.write_text("""extends SceneTree
func _init():
    var player = load("res://story_player_v2.gd").new()
    player.library = OS.get_cmdline_user_args()[0]
    var cast := {"tao_xuanqing":"peachwood_sword", "faceless_clerk":"yao_claw", "lin_mo":""}
    for id in cast:
        var actor = player._prepare_character(id)
        for action in ["aim", "slash", "parry", "hit", "dodge_back"]:
            if id == "lin_mo" and action != "dodge_back":
                continue
            for i in int(actor.actions[action].frames):
                var img = player._actor_image(actor, action, i, "side", false, Color.WHITE, cast[id])
                var mirrored = player._actor_image(actor, action, i, "side", true, Color.WHITE, cast[id]).duplicate()
                mirrored.flip_x()
                assert(img.get_data() == mirrored.get_data())
                img.save_png("res://%s-%s-%d.png" % [id, action, i])
    player.free()
    quit()
""", encoding="utf8")
    result = subprocess.run(
        [godot, "--headless", "--path", str(tmp_path), "--quit-after", "1", "-s", probe.name,
         "--", str(Path(__file__).parent / "library")],
        capture_output=True, timeout=45, check=True,
    )
    assert b"SCRIPT ERROR" not in result.stdout + result.stderr
    frames = sorted(tmp_path.glob("*.png"))
    assert len(frames) == 66
    for path in frames:
        role, action, number = path.stem.split("-")
        with Image.open(path) as img:
            alpha = img.getchannel("A")
            pixels = {(x, y) for x in range(img.width) for y in range(img.height) if alpha.getpixel((x, y))}
            assert max(y for _, y in pixels) == 92, path.name
            feet = [x for x, y in pixels if y >= 80]
            if action == "slash" and number == "3":
                assert max(feet) - min(feet) >= 27, path.name
            if role == "tao_xuanqing" and action in {"aim", "slash", "parry"}:
                assert all(img.getpixel((x, y))[0] < 85 for x, y in pixels
                           if 56 <= x <= 68 and 61 <= y <= 66), path.name
            pending = [pixels.pop()]
            while pending:
                x, y = pending.pop()
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        p = x + dx, y + dy
                        if p in pixels:
                            pending.append(p)
                            pixels.remove(p)
            assert not pixels, path.name
