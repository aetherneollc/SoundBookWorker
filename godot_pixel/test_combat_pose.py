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
        [godot, "--headless", "--log-file", str(tmp_path / "pose.log"), "--path", str(tmp_path), "--quit-after", "1", "-s", probe.name,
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


def test_auto_stance_grounding_and_conservative_fallback(tmp_path):
    godot = shutil.which("godot_console") or shutil.which("godot") or shutil.which("godot4")
    if not godot:
        pytest.skip("requires Godot 4")
    make_project_v2(tmp_path, 320, 180)
    probe = tmp_path / "autocheck.gd"
    probe.write_text("""extends SceneTree
func _init():
    var player = load("res://story_player_v2.gd").new()
    var helper = load("res://combat_pose.gd")
    player.library = OS.get_cmdline_user_args()[0]
    var cast := {
        "apoc_survivor_v3": ["aim_rifle", "shoot_rifle"],
        "apoc_raider_v3": ["aim_rifle", "shoot_rifle"],
        "ming_soldier_v3": ["aim"],
        "qing_bannerman_v3": ["aim", "aim_rifle", "shoot_rifle"],
    }
    for id in cast:
        var actor = player._prepare_character(id)
        var plans = actor.get("combat_fit", {})
        assert(plans.keys().size() == cast[id].size())
        var folder = player.library.path_join("characters").path_join(id)
        var sheet = Image.load_from_file(folder.path_join("sheet.png"))
        sheet.convert(Image.FORMAT_RGBA8)
        var raw = player._slice_action_sheet(sheet, actor.actions, actor.cell)
        for action in cast[id]:
            var plan = plans[action]
            for i in actor.frames[action].side.size():
                var img = actor.frames[action].side[i].image
                var old = raw[action].side[i].image
                var top = Rect2i(0, 0, actor.cell.x, plan.join)
                assert(img.get_region(top).get_data() == old.get_region(top).get_data())
                var sole = helper._sole(img, actor.foot.y)
                assert(sole.position.y == actor.foot.y)
                assert(sole.size.x >= helper._sole(old, actor.foot.y).size.x + 3)
                for v in actor.variant_frames:
                    if action in actor.variant_actions.get(v, []):
                        var posed = actor.variant_frames[v][action].side[i].image
                        assert(helper._sole(posed, actor.foot.y) == sole)
        for action in ["walk", "hit", "stagger", "die", "slash", "parry"]:
            if raw.has(action):
                for i in raw[action].side.size():
                    assert(actor.frames[action].side[i].image.get_data() == raw[action].side[i].image.get_data())
        if id == "qing_bannerman_v3":
            assert(plans.aim.source != "walk") # hanging accessory in this costume
        var meta = player._read_json(folder.path_join("character.json"))
        actor.frames = raw
        actor.erase("combat_fit")
        actor.actions.walk.erase("grounded_frames")
        if actor.actions.has("slash"):
            actor.actions.slash.erase("grounded_frames")
        helper.prepare(actor, meta)
        assert(actor.get("combat_fit", {}).is_empty())
    print("AUTO_STANCE_OK")
    player.free()
    quit()
""", encoding="utf8")
    result = subprocess.run(
        [godot, "--headless", "--log-file", str(tmp_path / "pose.log"), "--path", str(tmp_path), "--quit-after", "1", "-s", probe.name,
         "--", str(Path(__file__).parent / "library")],
        capture_output=True, timeout=45, check=True,
    )
    output = result.stdout + result.stderr
    assert b"SCRIPT ERROR" not in output and b"AUTO_STANCE_OK" in output, output.decode(errors="replace")
