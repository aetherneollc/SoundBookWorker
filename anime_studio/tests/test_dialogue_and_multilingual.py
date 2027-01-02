"""Unit tests for IndexTTS-2.5 default batching, ranked fallbacks, multilingual prompts, filter recovery, and pipeline order."""
from __future__ import annotations

import json
import subprocess
import sys
import zipfile
from pathlib import Path
from unittest.mock import MagicMock

import imageio_ffmpeg
import pytest

from anime_studio import mnn_tts_batch
from anime_studio.animate import animate_shots, compose_motion_prompt
from anime_studio.audio_tools import decide_native
from anime_studio.budget import BudgetLedger
from anime_studio.colab_tts import export_tts_bundle
from anime_studio.dialogue import (
    TTS_FALLBACK_ORDER,
    _load_chosen_engine,
    _pick_minimax_voice,
    _resolve_speaker_refs,
    _run_local_indextts_batch,
    _synth_with_fallback,
    process_dialogue,
)
from anime_studio.gflow import AnimeGFlowError, ContentPolicy, NeedsReconcile, classify_error
from anime_studio.pipeline import run_pipeline, write_pilot_manifest
from anime_studio.schema import (
    Bible,
    BudgetConfig,
    CharacterSpec,
    DialogueLine,
    Shot,
    ShotPlan,
    validate_manifest,
)
from anime_studio.state import AssetRecord, StateStore
from anime_studio.voice import _max_expected_duration
from renderer.gflow_client import GFlowError


def _make_wav(path: Path, *, duration_s: float = 0.5, sr: int = 22050) -> Path:
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            ff, "-y", "-nostdin",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration_s}:sample_rate={sr}",
            "-ac", "1", str(path),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
        timeout=60,
    )
    return path


def test_default_tts_is_local_indextts_and_fallback_order(tmp_path: Path) -> None:
    manifest = validate_manifest({
        "version": 1,
        "renderer": "gflow_anime",
        "title": "Demo",
        "scenes": [{"scene_number": 1, "title": "S1", "beat": "rain"}],
    })
    assert manifest["anime"]["audio"]["tts"] == "local_indextts"
    assert manifest["anime"]["preset"] == "custom"
    assert manifest["anime"]["product_placement"] is None

    pilot_path = write_pilot_manifest(tmp_path / "pilot.json")
    pilot_doc = json.loads(pilot_path.read_text(encoding="utf-8"))
    assert pilot_doc["anime"]["audio"]["tts"] == "local_indextts"

    assert _load_chosen_engine(tmp_path, None) == "local_indextts"
    assert _load_chosen_engine(tmp_path, "IndexTTS-2.5") == "local_indextts"
    assert _load_chosen_engine(tmp_path, "gemini-2.5-pro") == "gemini_25_pro"
    assert TTS_FALLBACK_ORDER == (
        "local_indextts",
        "indextts",
        "gemini_38",
        "minimax",
        "gemini_25_pro",
    )


def test_mnn_batch_worker_single_load_dedups_speakers_and_skips_unsupported_lang(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import types
    import numpy as np

    ref_a = _make_wav(tmp_path / "ref_a.wav")
    ref_b = _make_wav(tmp_path / "ref_b.wav")
    jobs_json = tmp_path / "jobs.json"
    jobs_json.write_text(
        json.dumps({
            "quant": "fp16",
            "threads": 4,
            "jobs": [
                {"id": "j1", "text": "Hello world.", "lang": "en-US", "ref_wav": str(ref_a), "out_wav": str(tmp_path / "j1.wav")},
                {"id": "j2", "text": "你好世界。", "lang": "zh-CN", "ref_wav": str(ref_a), "out_wav": str(tmp_path / "j2.wav")},
                {"id": "j3", "text": "こんにちは。", "lang": "jp", "ref_wav": str(ref_b), "out_wav": str(tmp_path / "j3.wav")},
                {"id": "j4", "text": "안녕하세요.", "lang": "ko", "ref_wav": str(ref_b), "out_wav": str(tmp_path / "j4.wav")},
            ],
        }),
        encoding="utf-8",
    )

    events: dict[str, object] = {"init": 0, "builds": [], "synths": []}

    class FakeIndexTTS:
        sample_rate = 22050

        def __init__(self, quant="fp16", threads=8, use_normalization=True):
            events["init"] = int(events["init"]) + 1  # type: ignore[arg-type]

        def build_speaker(self, path: str):
            events["builds"].append(Path(path).name)  # type: ignore[union-attr]
            return {"ref": path}

        def synthesize(self, text: str, lang: str = "zh", spk=None):
            events["synths"].append((text, lang, Path(spk["ref"]).name))  # type: ignore[union-attr]
            return np.zeros(4410, dtype=np.float32)

    fake_mnn = types.SimpleNamespace(IndexTTS=FakeIndexTTS)
    fake_sf = types.SimpleNamespace(write=lambda p, pcm, sr, subtype="PCM_16": Path(p).write_bytes(b"RIFF" + b"\x00" * 1200))
    monkeypatch.setitem(sys.modules, "index_tts_2_5_mnn", fake_mnn)
    monkeypatch.setitem(sys.modules, "soundfile", fake_sf)

    rc = mnn_tts_batch.main(["--jobs", str(jobs_json)])
    assert rc == 0
    assert events["init"] == 1
    assert events["builds"] == ["ref_a.wav", "ref_b.wav"]
    assert events["synths"] == [
        ("Hello world.", "en", "ref_a.wav"),
        ("你好世界。", "zh", "ref_a.wav"),
        ("こんにちは。", "ja", "ref_b.wav"),
    ]
    res = json.loads((tmp_path / "jobs.json.results.json").read_text(encoding="utf-8"))
    by_id = {r["id"]: r for r in res["results"]}
    assert by_id["j1"]["ok"] and by_id["j2"]["ok"] and by_id["j3"]["ok"]
    assert not by_id["j4"]["ok"] and by_id["j4"]["error"] == "unsupported_lang:ko"


def test_run_local_indextts_batch_converts_with_headroom(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    src_wav = _make_wav(tmp_path / "src.wav", duration_s=0.4, sr=22050)
    raw_out = tmp_path / "out.raw.wav"

    monkeypatch.setattr("anime_studio.dialogue._has_gpu_pytorch_indextts", lambda: None)
    monkeypatch.setattr("anime_studio.dialogue.importlib.util.find_spec", lambda name: object())

    real_run = subprocess.run

    def fake_run(cmd, **kwargs):
        if "--jobs" not in cmd:
            return real_run(cmd, **kwargs)
        jobs_path = Path(cmd[cmd.index("--jobs") + 1])
        spec = json.loads(jobs_path.read_text(encoding="utf-8"))
        out_p = Path(spec["jobs"][0]["out_wav"])
        out_p.write_bytes(src_wav.read_bytes())
        jobs_path.with_name(jobs_path.name + ".results.json").write_text(
            json.dumps({"results": [{"id": "a1", "ok": True, "out_wav": str(out_p)}]}),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr("anime_studio.dialogue.subprocess.run", fake_run)
    out = _run_local_indextts_batch(
        [{"id": "a1", "text": "hello", "lang": "en", "ref_wav": str(src_wav), "raw_out": str(raw_out)}],
        lang="en",
        ffmpeg=ff,
    )
    assert out == {"a1": (True, "indextts-2.5-mnn")}
    assert raw_out.is_file() and raw_out.stat().st_size > 1000
    pr = subprocess.run([ff, "-i", str(raw_out)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    assert "48000 Hz" in pr.stderr and "stereo" in pr.stderr


def test_synth_fallback_follows_exact_user_ranking(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    ref = _make_wav(tmp_path / "ref.wav")
    voice_dir = tmp_path / "voice"
    voice_dir.mkdir()
    bible = Bible(
        story_id="s1",
        look="l",
        palette="p",
        characters=[CharacterSpec(id="cole", name="Cole Vance", appearance="Adult man age 34", voice="Orus")],
    )
    line = DialogueLine(speaker="cole", text="Hold the line.", style="tense")
    attempts: list[str] = []

    def fake_synth(*, engine, raw_out, **kwargs):
        attempts.append(engine)
        if engine != "gemini_25_pro":
            raise RuntimeError(f"{engine} unavailable")
        _make_wav(raw_out, duration_s=0.4)
        return "gemini-2.5-pro-preview-tts"

    monkeypatch.setattr("anime_studio.dialogue._synth_with_engine", fake_synth)
    monkeypatch.setattr("anime_studio.dialogue._fal_available", lambda _: True)

    out_p, tag = _synth_with_fallback(
        primary_engine="local_indextts",
        shot_id="s01_01",
        line_index=0,
        is_native=False,
        voice_dir=voice_dir,
        line=line,
        bible=bible,
        ref_wav=ref,
        fal_tts=MagicMock(),
        gemini=MagicMock(),
        ffmpeg=ff,
        language="en",
    )
    assert attempts == ["local_indextts", "indextts", "gemini_38", "minimax", "gemini_25_pro"]
    assert tag == "gemini-2.5-pro-preview-tts"
    assert out_p.name == "s01_01_00.gemini_25_pro.a1.raw.wav"
    assert _pick_minimax_voice("cole", bible, "en") == "English_Trustworthy_Man"


def test_resolve_speaker_refs_bootstraps_via_gemini_pro_acting(tmp_path: Path) -> None:
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    bible = Bible(
        story_id="s1",
        look="l",
        palette="p",
        characters=[CharacterSpec(id="maya", name="Maya", appearance="Adult woman age 28", voice="Leda", voice_style="crisp calm")],
    )
    plan = ShotPlan(
        title="Demo",
        language="en",
        shots=[Shot(id="s01_01", scene=1, order=1, dialogue=[DialogueLine(speaker="maya", text="Copy that.")])],
    )
    calls = []

    class FakeGemini:
        def tts_pro_acting(self, text, *, voice="Kore", style="", language="zh", out_path):
            calls.append((voice, language, text))
            _make_wav(Path(out_path), duration_s=0.5)
            return Path(out_path)

    refs = _resolve_speaker_refs(plan=plan, bible=bible, out_dir=tmp_path, keep_refs={}, gemini=FakeGemini(), ffmpeg=ff)
    assert calls and calls[0][0] == "Leda" and calls[0][1] == "en"
    assert refs["maya"] is not None and refs["maya"].is_file()
    assert refs["maya"] == tmp_path / "voice_refs" / "maya.wav"


def test_multilingual_decide_native_duration_prompts_and_colab_bundle(tmp_path: Path) -> None:
    assert decide_native("<|en|>", 0.85, 1.2, target_lang="en") == "keep"
    assert decide_native("<|zh|>", 0.90, 1.2, target_lang="en") == "redub"
    assert decide_native("<|ja|>", 0.82, 1.1, target_lang="jp") == "keep"
    assert decide_native("<|ko|>", 0.88, 1.0, target_lang="ko") == "keep"
    assert decide_native("<|es|>", 0.95, 1.0, target_lang="es") == "redub"
    assert decide_native("<|en|>", 0.99, 0.2, target_lang="en") == "retry"

    en_cap = _max_expected_duration("We are moving out now, stay sharp.", 0.0, language="en")
    zh_cap = _max_expected_duration("我们现在出发，保持警惕。", 0.0, language="zh")
    assert 4.0 <= en_cap <= 7.0
    assert zh_cap > 4.0

    bible = Bible(
        story_id="squad",
        look="neon",
        palette="cyan",
        characters=[
            CharacterSpec(id="cole", name="Cole Vance", appearance="Adult man age 34 in a dark field jacket"),
            CharacterSpec(id="maya", name="Maya Chen", appearance="Adult woman age 28 in a slate tactical coat"),
        ],
    )
    shot = Shot(
        id="s01_02",
        scene=1,
        order=2,
        characters=["cole", "maya"],
        camera_move="slow push-in",
        motion_prompt="Cole Vance nods at Maya Chen under the wet overpass.",
        native_dialogue=True,
        dialogue=[DialogueLine(speaker="cole", text="Maya Chen, stay on my six.", style="calm, focused")],
    )
    prompt = compose_motion_prompt(shot, language="en", bible=bible, scrub_names=True)
    assert "natural English" in prompt
    assert "only that spoken English line" in prompt
    assert "Cole Vance" not in prompt
    assert "Maya Chen" not in prompt

    # Export Colab bundle carries language & per-job lang.
    out_dir = tmp_path / "ep"
    refs_dir = out_dir / "voice_refs"
    _make_wav(refs_dir / "cole.wav")
    (out_dir / "plan.json").write_text(json.dumps({
        "title": "Anomaly",
        "language": "en",
        "shots": [{
            "id": "s01_02", "scene": 1, "order": 2, "native_dialogue": False,
            "dialogue": [{"speaker": "cole", "text": "Move out.", "style": "urgent"}],
        }],
    }), encoding="utf-8")
    zip_p = tmp_path / "bundle.zip"
    export_tts_bundle(out_dir, zip_p)
    with zipfile.ZipFile(zip_p, "r") as zf:
        jobs = json.loads(zf.read("jobs.json").decode("utf-8"))
        assert jobs["language"] == "en"
        assert jobs["jobs"][0]["lang"] == "en"
        assert "refs/cole.wav" in zf.namelist()


def test_filter_classification_silent_retry_and_non_blocking_defer(tmp_path: Path) -> None:
    err_filter_no = GFlowError("PUBLIC_ERROR_AUDIO_FILTERED", charged="no", next_action="fix_input", exit_code=1)
    assert isinstance(classify_error(err_filter_no), ContentPolicy)

    err_people_no = GFlowError("PROMINENT_PEOPLE check failed", charged="no", next_action="fix_input", exit_code=1)
    assert isinstance(classify_error(err_people_no), ContentPolicy)

    err_filter_maybe = GFlowError("PUBLIC_ERROR_AUDIO_FILTERED", charged="maybe", next_action="reconcile", exit_code=9)
    assert isinstance(classify_error(err_filter_maybe), NeedsReconcile)

    state = StateStore(tmp_path / "state.json")
    state.meta["flow_project_id"] = "proj-1"
    for sid in ("s01_01", "s01_02", "s01_03"):
        kf = tmp_path / f"{sid}.png"
        kf.write_bytes(b"png")
        state.put(f"kf:{sid}", AssetRecord(status="done", server_path=f"/data/{sid}.jpg", local_path=str(kf)))

    seen_prompts: dict[str, list[str]] = {}

    class FakeGF:
        def get_credits(self):
            return {"credits": 1000}

        def generate_video(self, prompt, **kwargs):
            frame = kwargs["initial_frame"]
            seen_prompts.setdefault(frame, []).append(prompt)
            if frame == "/data/s01_01.jpg" and len(seen_prompts[frame]) == 1:
                raise ContentPolicy("PUBLIC_ERROR_AUDIO_FILTERED")
            if frame == "/data/s01_02.jpg":
                raise NeedsReconcile("PUBLIC_ERROR_PROMINENT_PEOPLE charged=maybe")
            return {"flow_media_id": f"vid-{Path(frame).stem}", "files": [f"/data/{Path(frame).stem}.mp4"]}

        def download_with_retry(self, result, dest, index=0):
            Path(dest).write_bytes(b"mp4")
            return Path(dest)

        def download(self, result, dest, index=0):
            return self.download_with_retry(result, dest, index=index)

    class FakeGemini:
        def score_video(self, **kwargs):
            return {
                "scores": {
                    "identity_stability": 8, "no_morphing": 8, "anatomy": 8,
                    "temporal_stability": 8, "style_match": 8, "intent_match": 8, "cleanliness": 9,
                },
                "overall": 8.1, "accept": True, "issues": [], "fix_hint": "",
            }

    plan = ShotPlan(
        title="Test",
        language="en",
        shots=[
            Shot(
                id="s01_01", scene=1, order=1, characters=["cole"], native_dialogue=True,
                dialogue=[DialogueLine(speaker="cole", text="Hold here.")],
                motion_prompt="He stands still.",
            ),
            Shot(id="s01_02", scene=1, order=2, characters=["cole"], motion_prompt="He looks up."),
            Shot(id="s01_03", scene=1, order=3, characters=[], motion_prompt="Rain falls."),
        ],
    )
    animate_shots(
        plan=plan,
        clips_dir=tmp_path / "clips",
        gf=FakeGF(),
        gemini=FakeGemini(),
        state=state,
        budget=BudgetLedger(BudgetConfig(base_model="veo-lite-lp", takes=1), state),
        job_id="j-filter",
        capabilities={"recommendations": {"i2v_input_kind": "server_path", "upscale_1080p": False}},
    )
    # Shot 1 retried silently & switched native_dialogue off for IndexTTS-2.5 redub.
    assert len(seen_prompts["/data/s01_01.jpg"]) == 2
    assert "mouths closed" in seen_prompts["/data/s01_01.jpg"][1]
    assert plan.shots[0].native_dialogue is False
    assert state.is_done("clip:s01_01", require_local=True)
    # Shot 2 deferred cleanly without blocking shot 3.
    assert state.get("clip:s01_02").status == "deferred"
    assert "reconciled_filter" in (state.get("clip:s01_02").error or "")
    assert state.is_done("clip:s01_03", require_local=True)


def test_run_pipeline_stage_all_runs_dialogue_after_anim(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    order: list[str] = []
    (tmp_path / "bible.json").write_text(json.dumps({
        "story_id": "s1", "look": "l", "palette": "p", "characters": [], "locations": [],
    }), encoding="utf-8")
    (tmp_path / "plan.json").write_text(json.dumps({
        "title": "Demo", "language": "en", "shots": [{"id": "s01_01", "scene": 1, "order": 1}],
    }), encoding="utf-8")

    monkeypatch.setattr("anime_studio.pipeline.build_bible_assets", lambda **kw: (order.append("bible"), kw["bible"])[1])
    monkeypatch.setattr("anime_studio.pipeline.synthesize_voices", lambda **kw: (order.append("legacy_voice"), kw["plan"])[1])
    monkeypatch.setattr("anime_studio.pipeline.generate_keyframes", lambda **kw: order.append("keys"))
    monkeypatch.setattr("anime_studio.pipeline.animate_shots", lambda **kw: order.append("anim"))
    monkeypatch.setattr("anime_studio.pipeline.process_dialogue", lambda **kw: (order.append(f"dialogue:{kw['engine']}"), {"line_count": 0})[1])
    monkeypatch.setattr("anime_studio.pipeline.generate_music_beds", lambda **kw: (order.append("music"), {})[1])
    monkeypatch.setattr("anime_studio.pipeline.conform_film", lambda **kw: (order.append("conform"), {"ok": True})[1])

    manifest = {
        "version": 1,
        "renderer": "gflow_anime",
        "language": "en",
        "title": "Demo",
        "scenes": [{"scene_number": 1, "title": "S1", "beat": "rain"}],
    }
    res = run_pipeline(manifest, tmp_path, stage="all", gf=MagicMock(), gemini=MagicMock())
    assert res["exit_code"] == 0
    assert "legacy_voice" not in order
    assert order == ["bible", "keys", "anim", "dialogue:local_indextts", "music", "conform"]


def test_cross_episode_bible_merge_and_asset_reuse(tmp_path: Path) -> None:
    from anime_studio.bible import build_bible_assets
    from anime_studio.director import merge_manifest_into_bible
    from anime_studio.schema import LocationSpec

    assets_dir = tmp_path / "bible"
    assets_dir.mkdir(parents=True)
    for fn in ("look_master.png", "char_shen_sheet.png", "char_shen_portrait.png", "loc_bunker.png"):
        (assets_dir / fn).write_bytes(b"PNG" + b"\x00" * 1500)

    bible = Bible(
        story_id="fortress-serial",
        look="1930s misty stone fortress",
        palette="slate blue and amber oil lamp",
        characters=[
            CharacterSpec(
                id="shen",
                name="沈砚",
                appearance="Adult man age 23",
                canonical_prompt="Adult man age 23 in grey overcoat",
                voice="Orus",
                sheet_media_id="mid-shen-sheet",
                sheet_server_path="/data/shen_sheet.png",
                sheet_local_path=str(assets_dir / "char_shen_sheet.png"),
                portrait_media_id="mid-shen-port",
                portrait_server_path="/data/shen_port.png",
                portrait_local_path=str(assets_dir / "char_shen_portrait.png"),
            )
        ],
        locations=[
            LocationSpec(
                id="bunker",
                name="bunker",
                description="oil lamp bunker",
                time_of_day="night",
                key_art_prompt="wooden map table with oil lamp",
                media_id="mid-bunker",
                server_path="/data/bunker.png",
                local_path=str(assets_dir / "loc_bunker.png"),
            )
        ],
        look_master_media_id="mid-look",
        look_master_server_path="/data/look.png",
        look_master_local_path=str(assets_dir / "look_master.png"),
        flow_project_id="proj-shared",
    )

    ep2_manifest = {
        "anime": {
            "characters": [
                {"id": "shen", "name": "沈砚", "appearance": "Should NOT overwrite"},
                {"id": "scout", "name": "周明远", "appearance": "Adult man age 29, winter scout coat"},
            ]
        },
        "scenes": [
            {"scene_number": 1, "location": "bunker", "time_of_day": "night", "beat": "returning"},
            {"scene_number": 2, "location": "rail_bridge", "time_of_day": "dawn", "beat": "ambush site"},
        ],
    }
    bible, changed = merge_manifest_into_bible(ep2_manifest, bible)
    assert changed is True
    assert [c.name for c in bible.characters] == ["沈砚", "周明远"]
    assert bible.characters[0].sheet_media_id == "mid-shen-sheet"
    assert [l.name for l in bible.locations] == ["bunker", "rail_bridge"]
    assert bible.locations[0].media_id == "mid-bunker"

    # Fresh runner StateStore: existing assets make 0 generate_image calls; ONLY new char + new loc generate!
    fresh_state = StateStore(tmp_path / "ep2_state.json")
    gen_prompts: list[str] = []

    class FakeGF:
        def generate_image(self, prompt, **kwargs):
            gen_prompts.append(prompt)
            idx = len(gen_prompts)
            return {"flow_media_id": f"new-mid-{idx}", "files": [f"/data/new_{idx}.png"]}

        def download_with_retry(self, result, dest, index=0):
            Path(dest).write_bytes(b"PNG" + b"\x00" * 1500)
            return Path(dest)

        def download(self, result, dest, index=0):
            return self.download_with_retry(result, dest, index=index)

    class FakeGemini:
        pass

    updated = build_bible_assets(
        bible=bible,
        bible_path=tmp_path / "bible.json",
        assets_dir=assets_dir,
        gf=FakeGF(),
        gemini=FakeGemini(),
        state=fresh_state,
        job_id="ep2",
    )
    # 0 calls for look_master, shen sheet, shen portrait, bunker; ONLY scout sheet (2 takes) + scout portrait (2 takes) + rail_bridge (1 take) = 5 calls.
    assert len(gen_prompts) == 5
    assert updated.look_master_media_id == "mid-look"
    assert updated.characters[0].sheet_media_id == "mid-shen-sheet"
    assert updated.characters[1].sheet_media_id is not None
    assert updated.locations[0].media_id == "mid-bunker"
    assert updated.locations[1].media_id is not None


def test_run_pytorch_indextts_batch_resolves_abs_ref_qwen_emo_bf16_and_logs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from anime_studio.dialogue import _run_pytorch_indextts_batch

    ff = imageio_ffmpeg.get_ffmpeg_exe()
    repo_dir = tmp_path / "index-tts"
    (repo_dir / ".venv").mkdir(parents=True)
    ref = _make_wav(tmp_path / "ref.wav", duration_s=0.4)
    raw_out = tmp_path / "out.wav"
    captured: dict[str, object] = {}
    real_run = subprocess.run

    def fake_run(cmd, **kwargs):
        if cmd[0] == ff:
            return real_run(cmd, **kwargs)
        script_p = Path(cmd[-3])
        jobs_p = Path(cmd[-2])
        res_p = Path(cmd[-1])
        captured["script"] = script_p.read_text(encoding="utf-8")
        captured["jobs"] = json.loads(jobs_p.read_text(encoding="utf-8"))
        out_wav = Path(captured["jobs"]["jobs"][0]["tmp_wav"])
        out_wav.write_bytes(ref.read_bytes())
        res_p.write_text(
            json.dumps({"results": [{"id": "j1", "ok": False, "error": "BoomError: test detail"}]}),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(cmd, 0, stdout="[indextts-gpu] init kwargs={}\n", stderr="")

    monkeypatch.setattr("anime_studio.dialogue.shutil.which", lambda name: "uv" if name == "uv" else None)
    monkeypatch.setattr("anime_studio.dialogue.subprocess.run", fake_run)

    rel_ref = Path(ref).name
    monkeypatch.chdir(tmp_path)
    out = _run_pytorch_indextts_batch(
        repo_dir,
        [{"id": "j1", "text": "<breath> 你好。", "ref_wav": rel_ref, "raw_out": str(raw_out), "emotion_prompt": "firm"}],
        lang="zh",
        ffmpeg=ff,
    )
    assert out["j1"][0] is False
    assert "BoomError: test detail" in out["j1"][1]
    script_src = str(captured["script"])
    assert "use_qwen_emo" in script_src
    assert "is_bf16_supported" in script_src
    job0 = captured["jobs"]["jobs"][0]  # type: ignore[index]
    assert Path(job0["ref_wav"]).is_absolute()
    assert job0["text"] == "你好。"
    stdout = capsys.readouterr().out
    assert "[indextts-gpu] init kwargs={}" in stdout
    assert "BoomError: test detail" in stdout


def test_ensure_sensevoice_models_downloads_and_respects_disable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import io
    from anime_studio import audio_tools

    fake_root = tmp_path / "repo"
    monkeypatch.setattr(audio_tools, "REPO_ROOT", fake_root)
    monkeypatch.setenv("ANIME_AUTO_DOWNLOAD_SENSEVOICE", "0")
    with pytest.raises(FileNotFoundError):
        audio_tools.ensure_sensevoice_models()

    with pytest.raises(FileNotFoundError):
        audio_tools.ensure_sensevoice_models(tmp_path / "explicit_missing")

    seen_urls: list[str] = []

    class FakeResp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    def fake_urlopen(req, timeout=300):
        seen_urls.append(req.full_url)
        return FakeResp(b"model-bytes" if req.full_url.endswith("model.int8.onnx") else b"tokens")

    monkeypatch.setenv("ANIME_AUTO_DOWNLOAD_SENSEVOICE", "1")
    monkeypatch.setattr(audio_tools.urllib.request, "urlopen", fake_urlopen)
    model_p, tokens_p = audio_tools.ensure_sensevoice_models()
    assert model_p.is_file() and model_p.read_bytes() == b"model-bytes"
    assert tokens_p.is_file() and tokens_p.read_bytes() == b"tokens"
    assert len(seen_urls) == 2
    assert any(u.endswith("/model.int8.onnx") for u in seen_urls)
    assert any(u.endswith("/tokens.txt") for u in seen_urls)
    # Second call reuses cache with no HTTP requests
    seen_urls.clear()
    assert audio_tools.ensure_sensevoice_models() == (model_p, tokens_p)
    assert seen_urls == []

