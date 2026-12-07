"""The character factory without the network: what it plans to film, and how frames are picked."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

PIPELINE = Path(__file__).resolve().parent
sys.path.insert(0, str(PIPELINE))

import gen_traced_character as tracer  # noqa: E402
import make_character  # noqa: E402


def _casting(name: str) -> dict:
    return json.loads((PIPELINE / "casting" / f"{name}.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- the plan

def test_a_support_gunman_is_five_clips_all_holding_the_gun():
    jobs = make_character.wanted_clips(_casting("apoc_raider_v3"))
    assert [job["file"] for job in jobs] == [
        "assault_rifle.shoot.mp4", "assault_rifle.walk.mp4", "assault_rifle.hit.mp4", "assault_rifle.fall.mp4",
        "assault_rifle.kneel.mp4"]
    assert all(job["reference"] == "reference.assault_rifle.png" for job in jobs)
    assert all("rifle" in job["prompt"] and "magenta" in job["prompt"] for job in jobs)
    assert [job["moving"] for job in jobs] == [False, True, False, False, False]


def test_a_lead_gets_the_everyday_actions_and_the_whole_fight():
    jobs = make_character.wanted_clips(_casting("ming_soldier_v3"))
    plain = [job["file"] for job in jobs if job["sheet"] == "base"]
    armed = [job["file"] for job in jobs if job["sheet"] == "ming_saber"]
    assert plain == ["look.mp4", "stride.mp4", "run.mp4", "talk.mp4", "pickup.mp4", "kneel.mp4"]
    assert armed == [f"ming_saber.{name}.mp4" for name in ("guard", "slash", "parry", "dodge", "run", "hit", "fall")]
    # A fall needs room behind the figure, a cut or a shot room in front.
    place = {job["file"]: job["place"] for job in jobs}
    assert place["ming_saber.fall.mp4"] > 0.5 > place["ming_saber.slash.mp4"]


def test_someone_never_seen_unarmed_has_the_weapon_look_as_the_plain_sheet():
    casting = _casting("qing_bannerman_v3")
    jobs = make_character.wanted_clips(casting)
    sheets = make_character.sheet_spec(casting, jobs, {job["file"] for job in jobs})
    assert sheets["ming_saber"] == {}                      # repeats the plain sheet: no second sabre is pasted in
    assert {"idle", "aim", "slash", "parry", "walk", "hit", "stagger", "die"} <= set(sheets["base"])
    assert set(sheets["matchlock_gun"]) == {"idle", "draw_weapon", "aim_rifle", "shoot_rifle"}
    # A clip that failed its check gives no actions.
    without = make_character.sheet_spec(casting, jobs, {job["file"] for job in jobs} - {"ming_saber.slash.mp4"})
    assert "slash" not in without["base"]


def test_the_prompt_speaks_of_the_right_person_and_weapon():
    casting = _casting("qing_bannerman_v3")
    by_file = {job["file"]: job["prompt"] for job in make_character.wanted_clips(casting)}
    assert "The warrior" in by_file["ming_saber.slash.mp4"] and "sabre" in by_file["ming_saber.slash.mp4"]
    assert "fires one shot" in by_file["matchlock_gun.shoot.mp4"] and "musket" in by_file["matchlock_gun.shoot.mp4"]
    woman = make_character.wording({"gender": "f"})
    assert (woman["he"], woman["his"], woman["Who"]) == ("she", "her", "The woman")


# ---------------------------------------------------------------- frames picked from motion

def _clip(moves: list[tuple[int, int]], frames: int = 60, fps: float = 12.0) -> tracer.Clip:
    """A clip of a standing block figure that shifts an arm during the given [first, last) spans."""
    clip = tracer.Clip.__new__(tracer.Clip)
    clip.scale, clip.static, clip.source_fps = 1.0, True, fps
    clip.cells, clip.contact = [], []
    for index in range(frames):
        cell = np.zeros((tracer.CELL_H, tracer.CELL_W, 4), dtype=np.uint8)
        cell[18:93, 48:64] = (90, 110, 70, 255)                       # body, feet on row 92
        moving = next((span for span in moves if span[0] <= index < span[1]), None)
        reach = 0 if moving is None else 6 + 3 * (index - moving[0])
        cell[40:52, 64:64 + 4 + reach] = (200, 180, 150, 255)          # an arm that reaches out while moving
        clip.cells.append(cell)
        strip = np.zeros(tracer.CELL_W, dtype=np.float32)
        strip[48:64] = 3.0
        clip.contact.append(strip)
    clip._measure()
    return clip


def test_a_one_shot_action_is_cut_from_first_move_to_last_settle():
    clip = _clip([(10, 16), (24, 30)])       # struck, held, drawn back: one action with a pause inside
    first, last = clip.pick("burst", {})
    assert 8 <= first <= 10 and 30 <= last <= 33
    alone = clip.burst(whole=False)
    assert alone[1] <= 19, "without `whole` only the first part is taken"


def test_a_held_pose_is_the_still_end_of_the_clip():
    clip = _clip([(5, 20)])
    first, last = clip.pick("settled", {"count": 10})
    assert (first, last) == (50, 60)
    assert clip.pick("rest", {}) == (0, 5)


def test_a_hit_is_cut_into_the_jolt_and_the_recovery():
    clip = _clip([(6, 30)])
    jolt, recovery = clip.pick("flinch", {}), clip.pick("recover", {})
    assert jolt[1] == recovery[0], "the two halves meet"
    assert jolt[1] - jolt[0] <= round(0.6 * clip.source_fps)


def test_an_action_that_ends_a_step_away_hands_the_step_to_the_track():
    clip = _clip([(6, 14)])
    # He ends eight pixels behind where he started: the floor contact has moved with him.
    for index in range(14, 60):
        clip.cells[index] = np.roll(clip.cells[index], -8, axis=1)
        clip.contact[index] = np.roll(clip.contact[index], -8)
    clip._measure()
    row = tracer.cut_action(clip, {"static": True, "pick": "burst"})
    assert row["end_shift_px"] == -8
    # The cells give the step back evenly, so a track that covers -8 px puts every frame where it was.
    first, last = row["cells"][0], row["cells"][-1]
    assert np.nonzero(first[60, :, 3])[0].min() == np.nonzero(last[60, :, 3])[0].min()


def test_speed_limits_keep_an_action_inside_the_film_rate():
    clip = _clip([(4, 52)], fps=24.0)
    row = tracer.cut_action(clip, {"static": True, "pick": "burst", "max_s": 0.75})
    assert row["fps"] <= 24.0 and len(row["cells"]) <= 18
    assert abs(len(row["cells"]) / row["fps"] - 0.75) < 0.05


def test_the_frame_a_blow_lands_on_is_the_furthest_reach():
    clip = _clip([(10, 20)])
    row = tracer.cut_action(clip, {"static": True, "pick": "burst"})
    assert tracer.contact_frame(row["cells"], "front") == 20 - 1 - tracer.Clip.pick(clip, "burst", {})[0]


# ---------------------------------------------------------------- reference pictures

def _figure(path: Path, flip: bool = False, second: bool = False) -> Path:
    picture = np.zeros((400, 320, 3), dtype=np.uint8)
    picture[:] = (230, 20, 200)
    picture[60:340, 140:180] = (90, 110, 70)          # body
    picture[60:100, 150:190] = (220, 180, 150)         # head with a nose to the right
    if second:
        picture[200:340, 40:70] = (60, 60, 90)
    image = Image.fromarray(picture)
    (image.transpose(Image.FLIP_LEFT_RIGHT) if flip else image).save(path)
    return path


def test_a_reference_must_be_one_whole_figure_on_a_flat_backdrop(tmp_path):
    assert make_character.figure_problems(_figure(tmp_path / "good.png")) == []
    crowd = make_character.figure_problems(_figure(tmp_path / "two.png", second=True))
    assert any("more than the one figure" in problem for problem in crowd)
    noisy = np.asarray(Image.open(tmp_path / "good.png")).copy()
    noisy[:, :160] = (40, 90, 40)
    Image.fromarray(noisy).save(tmp_path / "split.png")
    assert any("flat" in problem for problem in make_character.figure_problems(tmp_path / "split.png"))


def test_an_edit_that_mirrors_the_figure_is_caught(tmp_path):
    base = _figure(tmp_path / "base.png")
    assert not make_character.turned_around(base, _figure(tmp_path / "same.png"))
    assert make_character.turned_around(base, _figure(tmp_path / "mirrored.png", flip=True))


def test_the_stage_picture_stands_the_figure_where_the_clip_needs_room(tmp_path):
    base = _figure(tmp_path / "base.png")
    left = Image.open(make_character.stage_picture(base, 0.42, tmp_path / "left.png")).convert("RGB")
    right = Image.open(make_character.stage_picture(base, 0.64, tmp_path / "right.png")).convert("RGB")
    assert left.size == right.size == make_character.STAGE_SIZE

    def columns(image):
        pixels = np.asarray(image).astype(int)
        return np.nonzero((np.abs(pixels - pixels[2, 2]).sum(-1) > 150).any(0))[0]

    assert columns(left).mean() < make_character.STAGE_SIZE[0] * 0.5 < columns(right).mean()
    rows = np.nonzero((np.abs(np.asarray(left).astype(int) - np.asarray(left).astype(int)[2, 2]).sum(-1) > 150).any(1))[0]
    share = (rows.max() - rows.min() + 1) / make_character.STAGE_SIZE[1]
    assert abs(share - make_character.FIGURE_SHARE) < 0.03
