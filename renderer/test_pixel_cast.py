"""renderer/pixel_cast.py: a screenplay's cast is completed from the store or made, never guessed."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "renderer"))
sys.path.insert(0, str(ROOT / "godot_pixel"))
sys.path.insert(0, str(ROOT / "godot_pixel" / "asset_pipeline"))

import callback_body  # noqa: E402
import make_character  # noqa: E402
import pixel_cast  # noqa: E402
import screenplay  # noqa: E402

PLAY = json.loads((ROOT / "godot_pixel" / "screenplays" / "apocalypse_ch1.json").read_text(encoding="utf-8"))


@pytest.fixture()
def bare_library(tmp_path, monkeypatch):
    """A checkout whose library has no characters yet, and a folder standing in for the store."""
    library = tmp_path / "library"
    (library / "characters").mkdir(parents=True)
    (library / "props").mkdir()
    store = tmp_path / "store"
    monkeypatch.setattr(pixel_cast, "LIBRARY", library)
    monkeypatch.setattr(pixel_cast, "register", lambda char_id: None)
    monkeypatch.setattr(pixel_cast, "car_for", lambda entry: None)
    monkeypatch.setenv("PIXEL_LIBRARY_STORE", str(store))
    monkeypatch.setattr(pixel_cast, "CLAIM_SETTLE", 0.0)
    return library, store


def _manifest(cast: dict) -> dict:
    return {"renderer": "godot_pixel", "pixel_stage_version": 3, "screenplay": {**PLAY, "cast": cast}}


def test_the_story_says_which_actions_a_new_character_needs():
    hero, raider = screenplay.needs(PLAY, "hero"), screenplay.needs(PLAY, "raider")
    assert {"talk", "run", "pickup_low", "crouch_cover"} <= hero, "he speaks, runs for the door, searches, takes cover"
    assert "talk" in raider and "pickup_low" not in raider, "the raider speaks but never picks anything up"
    assert screenplay.needs(PLAY, "nobody") == set()


def test_only_the_clips_the_story_uses_are_filmed():
    base = {"char_id": "x", "appearance": "a man", "grade": "lead", "unarmed": True,
            "loadouts": [{"prop": "assault_rifle", "kind": "rifle", "weapon": "a rifle"}]}
    everything = {job["file"] for job in make_character.wanted_clips(base)}
    silent_guard = {job["file"] for job in make_character.wanted_clips({**base, "needs": []})}
    talker = {job["file"] for job in make_character.wanted_clips({**base, "needs": ["talk", "crouch_cover"]})}
    assert silent_guard == {"look.mp4", "stride.mp4", "assault_rifle.shoot.mp4", "assault_rifle.walk.mp4",
                            "assault_rifle.hit.mp4", "assault_rifle.fall.mp4"}
    assert talker - silent_guard == {"talk.mp4", "assault_rifle.kneel.mp4"}, "cover is taken with the rifle in hand"
    assert silent_guard < everything and talker < everything


def test_a_first_take_is_cheap_and_a_second_is_the_better_model():
    cheap, better = make_character.takes_for("economy")
    assert "hailuo-02-fast" in cheap["model"] and better["model"] == make_character.VIDEO_MODEL
    first, again = make_character.takes_for("standard")
    assert first["model"] == again["model"] == make_character.VIDEO_MODEL
    assert first["options"]["negative_prompt"] and again["options"]["cfg_scale"] == 0.65, "a retake is not the cached take"


def test_a_casting_is_written_from_the_description_and_the_story():
    entry = {"char": "apoc_scout_x1", "name": "斜坡上的少年", "weapon": "assault_rifle",
             "casting": {"appearance": "A thin boy of sixteen in a patched coat.", "gender": "m", "tags": ["末日"]}}
    casting = pixel_cast.casting_for("raider", entry, PLAY)
    assert casting["char_id"] == "apoc_scout_x1" and casting["meta"]["world"] == "apocalypse"
    assert casting["loadouts"] == [{"prop": "assault_rifle", **pixel_cast.WEAPONS["assault_rifle"]}]
    assert casting["unarmed"] is False, "a supporting character who carries a weapon is only drawn armed"
    assert "talk" in casting["needs"] and casting["video"] == "economy"
    assert casting["seed"] == pixel_cast.casting_for("raider", entry, PLAY)["seed"], "the same person every time"
    with pytest.raises(SystemExit, match="no wording"):
        pixel_cast.casting_for("raider", {**entry, "weapon": "laser_lance"}, PLAY)


def test_a_character_made_earlier_comes_back_from_the_store(bare_library, tmp_path):
    library, store = bare_library
    real = ROOT / "godot_pixel" / "library" / "characters" / "apoc_raider_v3"
    shutil.copytree(real, library / "characters" / "apoc_raider_v3")
    package = pixel_cast.pack_library("apoc_raider_v3", tmp_path / "out.zip")
    pixel_cast.Store().put(package, pixel_cast.library_key("apoc_raider_v3"))
    shutil.rmtree(library / "characters" / "apoc_raider_v3")

    report = pixel_cast.ensure(_manifest({"raider": {"char": "apoc_raider_v3", "weapon": "assault_rifle"}}), tmp_path / "work")

    assert report["fetched"] == ["apoc_raider_v3"] and report["made"] == []
    assert (library / "characters" / "apoc_raider_v3" / "sheet.png").read_bytes() == (real / "sheet.png").read_bytes()
    assert (store / "pixel_library" / "characters" / "apoc_raider_v3" / "library.zip").is_file()


def test_someone_new_is_made_once_and_put_in_the_store(bare_library, tmp_path, monkeypatch):
    library, store = bare_library
    real = ROOT / "godot_pixel" / "library" / "characters" / "apoc_raider_v3"
    made_calls = []

    def fake_make(role_id, entry, play):
        made_calls.append(entry["char"])
        shutil.copytree(real, library / "characters" / entry["char"])
        return {"char_id": entry["char"], "name": entry["name"], "library_key": pixel_cast.library_key(entry["char"]),
                "source_key": pixel_cast.source_key(entry["char"])}

    monkeypatch.setattr(pixel_cast, "make", fake_make)
    cast = {"scout": {"char": "apoc_scout_x1", "name": "少年", "casting": {"appearance": "A thin boy."}}}
    first = pixel_cast.ensure(_manifest(cast), tmp_path / "work")
    assert [made["char_id"] for made in first["made"]] == ["apoc_scout_x1"]
    assert (store / "pixel_library" / "characters" / "apoc_scout_x1" / "library.zip").is_file()
    assert (store / "pixel_library" / "characters" / "apoc_scout_x1" / "source.zip").is_file()

    shutil.rmtree(library / "characters" / "apoc_scout_x1")          # the next film runs on a fresh checkout
    second = pixel_cast.ensure(_manifest(cast), tmp_path / "work2")
    assert second["fetched"] == ["apoc_scout_x1"] and made_calls == ["apoc_scout_x1"], "it is not paid for twice"


def test_two_renders_of_one_film_make_a_character_once(bare_library, tmp_path, monkeypatch):
    library, store_folder = bare_library
    real = ROOT / "godot_pixel" / "library" / "characters" / "apoc_raider_v3"
    monkeypatch.setattr(pixel_cast, "CLAIM_SETTLE", 0.0)
    monkeypatch.setattr(pixel_cast, "CLAIM_POLL", 0.0)
    store = pixel_cast.Store()
    assert pixel_cast.claim(store, "apoc_scout_x1"), "the landscape render claims the new character"
    assert not pixel_cast.claim(store, "apoc_scout_x1"), "the portrait render finds it claimed"

    # While the portrait render waits, the landscape render stores the package.
    polls = []

    def arrive(_seconds):
        polls.append(1)
        shutil.copytree(real, library / "characters" / "apoc_scout_x1")
        store.put(pixel_cast.pack_library("apoc_scout_x1", tmp_path / "made.zip"), pixel_cast.library_key("apoc_scout_x1"))
        shutil.rmtree(library / "characters" / "apoc_scout_x1")

    monkeypatch.setattr(pixel_cast.time, "sleep", arrive)
    monkeypatch.setattr(pixel_cast, "make", lambda *args: pytest.fail("the waiting render must not make it too"))
    cast = {"scout": {"char": "apoc_scout_x1", "name": "少年", "casting": {"appearance": "A thin boy."}}}
    report = pixel_cast.ensure(_manifest(cast), tmp_path / "work")
    assert report["fetched"] == ["apoc_scout_x1"] and report["made"] == [] and polls


def test_a_making_that_fails_gives_up_its_claim(bare_library, tmp_path, monkeypatch):
    monkeypatch.setattr(pixel_cast, "CLAIM_SETTLE", 0.0)

    def broken(*args):
        raise SystemExit("no usable reference picture")

    monkeypatch.setattr(pixel_cast, "make", broken)
    cast = {"scout": {"char": "apoc_scout_x1", "name": "少年", "casting": {"appearance": "A thin boy."}}}
    with pytest.raises(SystemExit, match="reference picture"):
        pixel_cast.ensure(_manifest(cast), tmp_path / "work")
    assert pixel_cast.claim(pixel_cast.Store(), "apoc_scout_x1"), "the next render may try again at once"


def test_a_character_nobody_has_and_nobody_describes_is_refused(bare_library, tmp_path):
    with pytest.raises(SystemExit, match="apoc_ghost"):
        pixel_cast.ensure(_manifest({"ghost": {"char": "apoc_ghost"}}), tmp_path / "work")


def test_a_package_cannot_write_outside_the_library(bare_library, tmp_path):
    import zipfile
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as archive:
        archive.writestr("characters/../../evil.txt", "x")
    with pytest.raises(SystemExit, match="unexpected entry"):
        pixel_cast.unpack_library(bad)


def test_the_callback_tells_the_panel_about_new_characters(tmp_path, monkeypatch):
    monkeypatch.setenv("JOB_ID", "job-1")
    monkeypatch.setenv("OUTPUT_KEY", "renders/job-1/output.mp4")
    report = tmp_path / "report.json"
    report.write_text(json.dumps({"made": [{"char_id": "apoc_scout_x1"}], "fetched": []}), encoding="utf-8")
    done = callback_body.body("succeeded", report)
    assert done == {"job_id": "job-1", "status": "succeeded", "output_key": "renders/job-1/output.mp4",
                    "pixel_characters": [{"char_id": "apoc_scout_x1"}]}
    failed = callback_body.body("failed", report)
    assert failed["status"] == "failed" and failed["pixel_characters"], "a character is reported even if the render failed"
    assert "pixel_characters" not in callback_body.body("succeeded", tmp_path / "none.json")
