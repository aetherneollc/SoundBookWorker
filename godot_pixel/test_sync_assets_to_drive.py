"""Inventory, preview, and incremental upload tests for sync_assets_to_drive."""

import io
import json
import subprocess
from pathlib import Path

import pytest
from PIL import Image

import sync_assets_to_drive as sync


def _index(inventory: sync.Inventory) -> dict[str, dict[str, set[str]]]:
    return inventory.index()


def _ids(index, universe: str, category: str) -> set[str]:
    return set(index.get(universe, {}).get(category, ()))


def _owners(index, asset_id: str, category: str) -> set[str]:
    return {universe for universe, categories in index.items() if asset_id in categories.get(category, ())}


@pytest.fixture(scope="module")
def library_inventory():
    return sync.scan_library()


def test_real_library_universes_do_not_mix(library_inventory):
    index = _index(library_inventory)
    for universe in ("urban", "ming", "apocalypse"):
        assert any(index.get(universe, {}).values()), universe

    assert _owners(index, "lin_mo", "characters") == {"urban"}
    assert _owners(index, "tao_xuanqing", "characters") == {"urban"}
    assert _owners(index, "faceless_clerk", "characters") == {"urban"}
    assert _owners(index, "peachwood_sword", "weapons") == {"urban"}
    assert _owners(index, "yao_claw", "weapons") == {"urban"}
    assert _owners(index, "ming_soldier_v3", "characters") == {"ming"}
    assert _owners(index, "apoc_survivor_v3", "characters") == {"apocalypse"}
    assert _owners(index, "wasteland_suv", "vehicles") == {"apocalypse"}

    urban_only = {"lin_mo", "tao_xuanqing", "faceless_clerk", "peachwood_sword", "yao_claw"}
    for universe in ("ming", "apocalypse", "shared"):
        flat = {asset_id for names in index.get(universe, {}).values() for asset_id in names}
        assert urban_only.isdisjoint(flat)
    ming_flat = {asset_id for names in index["ming"].values() for asset_id in names}
    apoc_flat = {asset_id for names in index["apocalypse"].values() for asset_id in names}
    urban_flat = {asset_id for names in index["urban"].values() for asset_id in names}
    assert "ming_soldier_v3" not in urban_flat | apoc_flat
    assert "apoc_survivor_v3" not in urban_flat | ming_flat
    assert "wasteland_suv" not in urban_flat | ming_flat
    # A scene listed by two themes still has one home. moto is an urban token, not an apocalypse native.
    assert _owners(index, "urban_konbini_night", "maps") == {"urban"}
    assert _owners(index, "moto_rider", "characters") == {"urban"}


def test_real_library_categories_are_populated(library_inventory):
    index = _index(library_inventory)
    totals = {category: set() for category in sync.CATEGORIES}
    for categories in index.values():
        for category, names in categories.items():
            totals.setdefault(category, set()).update(names)
    for category in sync.CATEGORIES:
        assert totals[category], category

    leads = {
        asset.asset_id for asset in library_inventory.assets
        if asset.category == "characters" and asset.role_tier == "lead"
    }
    assert {"lin_mo", "tao_xuanqing", "apoc_survivor_v3", "apoc_survivor", "ming_soldier_v3", "ming_soldier"} <= leads
    faceless = next(asset for asset in library_inventory.assets if asset.asset_id == "faceless_clerk")
    assert faceless.role_tier == "creature"
    lin_mo = next(asset for asset in library_inventory.assets if asset.asset_id == "lin_mo" and asset.category == "characters")
    assert lin_mo.contract["ok"] is True
    assert lin_mo.contract["grip_chest"] is True
    assert lin_mo.contract["grip_forward"] is True
    elias = next(asset for asset in library_inventory.assets if asset.asset_id == "elias_dao" and asset.category == "characters")
    assert elias.contract["ok"] is False

    assert {"phone_handset", "flashlight", "talisman_paper", "luopan"} <= _ids(index, "urban", "props")
    assert "peachwood_sword" not in _ids(index, "urban", "props")
    assert "yao_claw" not in _ids(index, "urban", "props")
    assert {"ming_saber", "matchlock_gun"} <= _ids(index, "ming", "weapons")
    assert {"assault_rifle", "fpv_hands_rifle"} <= _ids(index, "apocalypse", "weapons")
    assert "wasteland_suv_side" in _ids(index, "apocalypse", "vehicles")
    assert "ming_ferry_departing" in _ids(index, "ming", "vehicles")
    assert "jdm_coupe" in _ids(index, "urban", "vehicles") or "jdm_coupe_side" in _ids(index, "urban", "vehicles")

    assert "konbini_night" in _ids(index, "urban", "maps")
    assert "konbini_night" in _ids(index, "urban", "buildings")
    assert "cafe_interior" in _ids(index, "urban", "buildings")
    assert "street_shops_day" in _ids(index, "urban", "buildings")
    assert "ming_city_wall_rain" in _ids(index, "ming", "buildings")
    assert "ming_city_wall_rain" in _ids(index, "ming", "maps")
    assert "iso_ming_walled_city" in _ids(index, "ming", "buildings")
    assert "ming_gate_bar" in _ids(index, "ming", "buildings")
    assert {"apoc_highway_outpost", "iso_wasteland_stronghold", "wasteland_water_pump"} <= _ids(index, "apocalypse", "buildings")
    assert "apoc_highway_outpost" in _ids(index, "apocalypse", "maps")

    assert "talisman_burst" in _ids(index, "urban", "effects")
    assert "explosion_pack" in _ids(index, "shared", "effects")
    assert "hearth_fire" in _ids(index, "shared", "effects")
    eyes = next(asset for asset in library_inventory.assets if asset.asset_id == "ming_soldier_v3_eyes")
    assert eyes.category == "effects" and eyes.universe == "ming" and "closeup" in eyes.tags
    assert "rain_loop" in _ids(index, "shared", "sfx")
    assert "bgm_cyber_night" in _ids(index, "urban", "sfx")
    assert "bgm_ming_siege" in _ids(index, "ming", "sfx")
    assert "bgm_wasteland_pulse" in _ids(index, "apocalypse", "sfx")


def test_classify_custom_slug_and_aliases():
    themes = sync.ThemeIndex()
    assert sync.classify_universe({"universe": "harbor_fog"}, "crate", themes) == "harbor_fog"
    assert sync.classify_universe({"world": "neon_port"}, "crate", themes) == "neon_port"
    assert sync.classify_universe({"world": "modern"}, "peachwood_sword", themes) == "urban"
    assert sync.classify_universe({"world": "universal"}, "explosion_pack", themes) == "shared"
    assert sync.classify_universe({"world": "apocalypse", "era": "modern"}, "sport_moto", themes) == "apocalypse"
    assert sync.classify_universe({}, "ming_soldier_v3", themes) == "ming"
    assert sync.classify_universe({}, "wasteland_suv", themes) == "apocalypse"
    assert sync.classify_universe({}, "qing_bannerman", themes) == "ming"
    assert sync.classify_universe({"universe": "shared"}, "chair", themes) == "shared"
    themes.sfx["rain_loop"] = {"urban", "ming", "apocalypse"}
    assert sync.classify_universe({"kind": "sfx", "role": "audio"}, "rain_loop", themes) == "shared"
    themes.sfx["bgm_cyber_night"] = {"urban"}
    assert sync.classify_universe({"kind": "sfx", "role": "audio"}, "bgm_cyber_night", themes) == "urban"


def test_contract_fallback_accepts_schema_and_grips(tmp_path):
    folder = tmp_path / "hero"
    (folder / "variants").mkdir(parents=True)
    missing = sync.character_contract({"schema_version": 1, "variants": []}, folder)
    assert missing["ok"] is False and missing["source"] == "fallback"
    ready = sync.character_contract({"schema_version": 2, "variants": ["grip_chest", "grip_forward"]}, folder)
    assert ready["ok"] is True
    assert ready["grip_chest"] is True and ready["grip_forward"] is True


def test_previews_stay_crisp(tmp_path):
    sheet = tmp_path / "sheet.png"
    image = Image.new("RGBA", (4, 2), (0, 0, 0, 0))
    image.putpixel((0, 0), (255, 0, 0, 255))
    image.putpixel((1, 0), (0, 0, 255, 255))
    image.save(sheet)
    meta = {"cell": [2, 2], "actions": {"idle": {"frames": 2, "directions": {"side": {"row": 0}}}}}
    preview = sync.render_preview(sheet, meta, "crop3x")
    assert preview.size == (6, 6)
    assert preview.getpixel((0, 0)) == (255, 0, 0, 255)
    assert preview.getpixel((2, 0)) == (255, 0, 0, 255)
    assert preview.getpixel((3, 0)) == (0, 0, 255, 255)

    plate = tmp_path / "bg.png"
    Image.new("RGBA", (960, 180), (8, 16, 24, 255)).save(plate)
    scaled = sync.render_preview(plate, {}, "scene")
    assert scaled.size == (480, 90)
    assert scaled.getpixel((0, 0)) == (8, 16, 24, 255)


def test_export_dir_writes_valid_png_previews_and_manifest(tmp_path, library_inventory):
    destination = tmp_path / "export"
    manifest_path = sync.export_inventory(library_inventory, destination)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest_path.name == "manifest.json"
    for universe in ("urban", "ming", "apocalypse"):
        assert manifest["counts"][universe]
        assert (destination / "universes" / universe).is_dir()
    assert (destination / "universes" / "urban" / "characters" / "lin_mo" / "meta.json").is_file()
    assert (destination / "universes" / "urban" / "maps" / "konbini_night" / "meta.json").is_file()
    assert (destination / "universes" / "urban" / "buildings" / "konbini_night" / "meta.json").is_file()
    assert (destination / "universes" / "shared" / "effects" / "explosion_pack" / "meta.json").is_file()

    previews = list(destination.rglob("preview.png"))
    assert previews
    universes_with_preview = set()
    for preview in previews:
        data = preview.read_bytes()
        assert data.startswith(b"\x89PNG\r\n\x1a\n")
        relative = preview.relative_to(destination)
        assert relative.parts[0] == "universes"
        with Image.open(io.BytesIO(data)) as image:
            assert image.size[0] > 0 and image.size[1] > 0
            if relative.parts[2] in {"maps", "buildings"}:
                assert image.size[0] <= 480
        universes_with_preview.add(relative.parts[1])
    assert {"urban", "ming", "apocalypse"} <= universes_with_preview


def test_video_scanner_language_and_universe(tmp_path):
    root = tmp_path / "output" / "screenplays"
    names = {
        "urban_pilot_ep1_en.mp4": ("urban", "en"),
        "urban_pilot_ep1.mp4": ("urban", "zh"),
        "urban_pilot_ep1_ja.mp4": ("urban", "ja"),
        "urban_pilot_ep1_ko.mp4": ("urban", "ko"),
    }
    for name in names:
        folder = root / Path(name).stem
        folder.mkdir(parents=True)
        (folder / name).write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 16)
    (root / "ming_ch1.mp4").write_bytes(b"mp4-ming")
    (root / "apoc_road.mp4").write_bytes(b"mp4-apoc")
    (root / "wasteland_dawn_en.mp4").write_bytes(b"mp4-waste")
    (root / "apocalypse_10min.mp4").write_bytes(b"mp4-long")
    (root / "urban_pilot_ep1").mkdir(exist_ok=True)
    (root / "urban_pilot_ep1" / "cut.mp4").write_bytes(b"mp4-cut")
    shot_cache = root / "apocalypse_10min" / "shot_cache"
    shot_cache.mkdir(parents=True)
    (shot_cache / "S001.mp4").write_bytes(b"shot")
    found = {video.video_id: video for video in sync.scan_videos(tmp_path / "output")}
    for name, (universe, language) in names.items():
        video = found[Path(name).stem]
        assert video.universe == universe
        assert video.language == language
        assert video.size > 0
        assert video.title
    assert found["ming_ch1"].universe == "ming" and found["ming_ch1"].language == "en"
    assert found["apoc_road"].universe == "apocalypse"
    assert found["wasteland_dawn_en"].universe == "apocalypse"
    assert found["wasteland_dawn_en"].language == "en"
    assert found["apocalypse_10min"].universe == "apocalypse"
    assert found["cut"].universe == "urban" and found["cut"].language == "en"
    assert "S001" not in found


def test_incremental_cache_skips_unchanged_uploads(tmp_path, monkeypatch):
    library = tmp_path / "library"
    folder = library / "characters" / "lin_mo"
    folder.mkdir(parents=True)
    meta = {
        "schema_version": 1,
        "char_id": "lin_mo",
        "name": "lin",
        "world": "urban",
        "era": "modern",
        "cell": [2, 2],
        "actions": {"idle": {"frames": 1, "directions": {"side": {"row": 0}}}},
    }
    (folder / "character.json").write_text(json.dumps(meta), encoding="utf-8")
    image = Image.new("RGBA", (2, 2), (255, 0, 0, 255))
    image.save(folder / "sheet.png")

    calls = []

    def fake_urlopen(request, timeout=60):
        calls.append(request.full_url)
        header = request.get_header("Authorization") or ""
        assert header.startswith("Bearer ")
        assert "panel.example" in request.full_url

        class Response:
            headers = {}

            def read(self):
                return b"{}"

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        return Response()

    monkeypatch.setattr(sync.urllib.request, "urlopen", fake_urlopen)
    inventory = sync.scan_library(library, tmp_path / "themes", tmp_path / "weapons.json", tmp_path / "library.lock.json")
    cache = sync.SyncCache(tmp_path / ".sync_assets_cache.json")
    client = sync.PanelClient("https://panel.example", "upload-token-not-for-logs")
    first = sync.sync_inventory(inventory, client, cache, force=False)
    assert first["uploaded"] >= 2
    assert first["skipped"] == 0
    urls = list(calls)
    assert any("/api/universes/urban/assets/characters/lin_mo/file/preview.png?role=preview" in url for url in urls)
    assert any("/api/universes/urban/assets/characters/lin_mo/file/sheet.png?role=sheet" in url for url in urls)
    assert any(url.rstrip("/").endswith("/api/universes/urban/assets/characters/lin_mo") for url in urls)
    calls.clear()
    second = sync.sync_inventory(inventory, client, sync.SyncCache(cache.path), force=False)
    assert second["uploaded"] == 0
    assert second["skipped"] == first["uploaded"]
    assert calls == []

    Image.new("RGBA", (2, 2), (0, 255, 0, 255)).save(folder / "sheet.png")
    changed = sync.scan_library(library, tmp_path / "themes", tmp_path / "weapons.json", tmp_path / "library.lock.json")
    third = sync.sync_inventory(changed, client, sync.SyncCache(cache.path), force=False)
    assert third["uploaded"] >= 1
    assert third["skipped"] >= 1
    assert calls
    assert all("upload-token-not-for-logs" not in url for url in calls)


def test_dry_run_does_not_print_tokens(capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("SOUNDBOOK_PANEL", "https://panel.example")
    monkeypatch.setenv("SBMCP_TOKEN", "sbmcp-should-never-appear")
    monkeypatch.setenv("CALLBACK_TOKEN", "callback-should-never-appear")
    code = sync.main(["--dry-run", "--output-dir", str(tmp_path / "no-videos")])
    assert code == 0
    captured = capsys.readouterr()
    blob = captured.out + captured.err
    assert "sbmcp-should-never-appear" not in blob
    assert "callback-should-never-appear" not in blob
    assert "urban" in captured.out
    assert "dry-run: no uploads" in captured.out


def test_duration_parser_reads_ffmpeg_stderr():
    assert sync._parse_duration_text("  Duration: 00:00:12.34, start: 0.000000") == 12.34
    assert sync._parse_duration_text("Duration: 00:03:15.80, bitrate: 1200 kb/s") == 195.8
    assert sync._parse_duration_text("Duration: 01:02:03.25") == 3723.25
    assert sync._parse_duration_text("no duration here") is None


def test_resolve_ffmpeg_uses_imageio_when_path_is_empty(monkeypatch):
    pytest.importorskip("imageio_ffmpeg")
    monkeypatch.setattr(sync.shutil, "which", lambda *_args, **_kwargs: None)
    resolved = sync.resolve_ffmpeg()
    assert resolved
    binary = Path(resolved)
    assert binary.is_file()
    assert "ffmpeg" in binary.name.lower()
    assert sync.resolve_ffprobe() is None


def test_probe_duration_prefers_ffprobe(monkeypatch, tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"mp4")
    monkeypatch.setattr(sync, "resolve_ffprobe", lambda: "ffprobe")
    seen = []

    def fake_run(command, **kwargs):
        seen.append(command[0])
        return subprocess.CompletedProcess(command, 0, "12.500\n", "")

    monkeypatch.setattr(sync.subprocess, "run", fake_run)
    assert sync.probe_duration(video) == 12.5
    assert seen == ["ffprobe"]


def test_probe_duration_parses_ffmpeg_stderr_without_ffprobe(monkeypatch, tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"not-a-real-mp4")
    monkeypatch.setattr(sync, "resolve_ffprobe", lambda: None)
    monkeypatch.setattr(sync, "resolve_ffmpeg", lambda: "ffmpeg-win-x86_64-v7.1.exe")

    def fake_run(command, **kwargs):
        assert command[0] == "ffmpeg-win-x86_64-v7.1.exe"
        assert command[1:3] == ["-hide_banner", "-i"]
        assert command[-1] == str(video)
        stderr = "Input #0, mov,mp4\n  Duration: 00:03:15.80, start: 0.000000, bitrate: 800 kb/s\n"
        return subprocess.CompletedProcess(command, 1, "", stderr)

    monkeypatch.setattr(sync.subprocess, "run", fake_run)
    assert sync.probe_duration(video) == 195.8


def test_extract_poster_falls_back_to_vframes(monkeypatch, tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"mp4")
    dest = tmp_path / "out" / "poster.png"
    monkeypatch.setattr(sync, "resolve_ffmpeg", lambda: "ffmpeg-win-x86_64-v7.1.exe")
    seen = []

    def fake_run(command, **kwargs):
        seen.append(command)
        if "-vframes" in command and command[command.index("-ss") + 1] == "2":
            Path(command[-1]).write_bytes(b"\x89PNG\r\n\x1a\n" + b"frame" * 4)
            return subprocess.CompletedProcess(command, 0, "", "")
        return subprocess.CompletedProcess(command, 1, "", "filter failed")

    monkeypatch.setattr(sync.subprocess, "run", fake_run)
    assert sync.extract_poster(video, dest) is True
    assert dest.is_file() and dest.stat().st_size > 8
    assert seen[0][0] == "ffmpeg-win-x86_64-v7.1.exe"
    assert "-vframes" in seen[1]
    assert seen[1][seen[1].index("-ss") + 1] == "2"


def test_missing_ffmpeg_skips_duration_and_poster(monkeypatch, tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"mp4")
    monkeypatch.setattr(sync, "resolve_ffprobe", lambda: None)
    monkeypatch.setattr(sync, "resolve_ffmpeg", lambda: None)
    assert sync.probe_duration(video) is None
    assert sync.extract_poster(video, tmp_path / "poster.png") is False
    inventory = sync.Inventory([], [sync.Video("clip", video, "urban", "en", "clip", 3, None)])
    lines = sync.summary_lines(inventory)
    assert "  duration: ffprobe not available" in lines
    assert "  poster: ffmpeg not available" in lines
