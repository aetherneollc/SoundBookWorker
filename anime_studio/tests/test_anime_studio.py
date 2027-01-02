"""Unit tests for anime_studio (fake gflow + fake gemini, no network)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from anime_studio.animate import animate_shots, snap_veo_duration_ceil
from anime_studio.budget import BudgetLedger
from anime_studio.conform import build_audio_duck_filtergraph, build_clip_vf
from anime_studio.gflow import (
    AnimeGFlow,
    ContentPolicy,
    Deferred,
    NeedsReconcile,
    OverCap,
    classify_error,
    download_result,
    make_idempotency_key,
)
from anime_studio.pipeline import TIME_BUDGET_EXIT_CODE, run_pipeline, write_pilot_manifest
from anime_studio.schema import (
    BudgetConfig,
    DialogueLine,
    Shot,
    ShotPlan,
    apply_dialogue_timing_and_splits,
    enforce_hero_ratio,
    validate_manifest,
)
from anime_studio.state import AssetRecord, StateStore
from renderer.gflow_client import GFlowError


def test_validate_manifest_landscape_and_portrait():
    base = {
        "version": 1,
        "renderer": "gflow_anime",
        "title": "Demo",
        "scenes": [{"scene_number": 1, "title": "S1", "beat": "rain"}],
    }
    m = validate_manifest(base)
    assert (m["width"], m["height"], m["aspect"]) == (1920, 1080, "16:9")

    p = dict(base)
    p["anime"] = {"orientation": "portrait"}
    mp = validate_manifest(p)
    assert (mp["width"], mp["height"], mp["aspect"]) == (1080, 1920, "9:16")

    with pytest.raises(ValueError):
        validate_manifest({"version": 1, "renderer": "gflow_anime", "scenes": []})


def test_duration_snap_and_dialogue_timing_split():
    assert snap_veo_duration_ceil(2.5) == 4
    assert snap_veo_duration_ceil(4.0) == 4
    assert snap_veo_duration_ceil(4.1) == 6
    assert snap_veo_duration_ceil(6.0) == 6
    assert snap_veo_duration_ceil(7.2) == 8
    assert snap_veo_duration_ceil(11.0) == 8

    shot = Shot(
        id="s01_01",
        scene=1,
        order=1,
        duration_s=4.0,
        size="WS",
        dialogue=[
            DialogueLine(speaker="a", text="line1", duration_s=4.2),
            DialogueLine(speaker="b", text="line2", duration_s=4.5),
        ],
    )
    res = apply_dialogue_timing_and_splits([shot], max_duration_s=8.0)
    assert len(res) == 2
    assert res[0].id == "s01_01"
    assert res[1].id == "s01_01_b2"
    assert res[1].angle == "reverse_over_shoulder"
    assert all(s.duration_s <= 8.0 for s in res)


def test_enforce_hero_ratio():
    shots = [Shot(id=f"s{i}", scene=1, order=i, hero=(i <= 5)) for i in range(1, 11)]
    enforce_hero_ratio(shots, 0.2)
    assert sum(1 for s in shots if s.hero) == 2


def test_error_policy_classification():
    # charged=maybe MUST map to NeedsReconcile
    err_maybe = GFlowError("timeout", charged="maybe", next_action="reconcile", exit_code=9)
    assert isinstance(classify_error(err_maybe), NeedsReconcile)

    err_yes = GFlowError("partial", charged="yes", next_action="none", exit_code=1)
    assert isinstance(classify_error(err_yes), NeedsReconcile)

    err_47 = GFlowError("quota", charged="no", next_action="wait", exit_code=47)
    assert isinstance(classify_error(err_47), Deferred)

    err_45 = GFlowError("cap", charged="no", next_action="fix_input", exit_code=45)
    assert isinstance(classify_error(err_45), OverCap)

    err_41 = GFlowError("policy", charged="no", next_action="fix_input", exit_code=41)
    assert isinstance(classify_error(err_41), ContentPolicy)


def test_gflow_never_retries_charged_maybe():
    raw_client = MagicMock()
    raw_client.generate_video.side_effect = GFlowError(
        "ambiguous", charged="maybe", next_action="reconcile", retryable=True, exit_code=9
    )
    gf = AnimeGFlow(client=raw_client, max_retries=3, sleep_fn=lambda _: None)
    with pytest.raises(NeedsReconcile):
        gf.generate_video("hi", model="veo-lite", max_credits=0, initial_frame="uuid-1")
    assert raw_client.generate_video.call_count == 1


def test_gflow_forbids_frame_plus_refs():
    gf = AnimeGFlow(client=MagicMock())
    with pytest.raises(ValueError):
        gf.generate_video("hi", initial_frame="u1", reference_images=["u2"])


def test_budget_ledger_cap_and_downgrade(tmp_path: Path):
    state = StateStore(tmp_path / "state.json")
    cfg = BudgetConfig(base_model="veo-lite", hero_model="omni-1.2-flash", max_credits=200, max_hero_shot_credits=300)
    ledger = BudgetLedger(cfg, state)

    c_norm = ledger.choose_model(hero=False)
    assert (c_norm.model, c_norm.max_credits) == ("veo-lite", 0)

    c_hero = ledger.choose_model(hero=True)
    assert (c_hero.model, c_hero.max_credits) == ("omni-1.2-flash", 200)

    ledger.record_spend(credits_before=1000, credits_after=800)
    assert ledger.spent == 200
    assert ledger.remaining == 0

    c_down = ledger.choose_model(hero=True)
    assert c_down.model == "veo-lite"
    assert c_down.max_credits == 0
    assert c_down.downgraded_reason == "film_budget_exhausted"


def test_animate_overcap_downgrades_to_veo_lite(tmp_path: Path):
    state = StateStore(tmp_path / "state.json")
    state.meta["flow_project_id"] = "proj-1"
    state.put("kf:s01_01", AssetRecord(status="done", media_id="kf-uuid", local_path=str(tmp_path / "kf.png")))
    (tmp_path / "kf.png").write_bytes(b"png")

    cfg = BudgetConfig(base_model="veo-lite", hero_model="omni-1.2-flash", max_credits=500, takes=1)
    ledger = BudgetLedger(cfg, state)

    calls = []

    class FakeGF:
        def get_credits(self):
            return {"credits": 1000}

        def generate_video(self, prompt, **kwargs):
            calls.append(kwargs)
            if kwargs["model"] == "omni-1.2-flash":
                raise OverCap("quote 400 > cap 300")
            return {"media_id": "vid-1", "files": ["dummy.mp4"]}

        def upscale_video(self, media_id, **kwargs):
            raise RuntimeError("no upscale in unit test")

        def download(self, result, dest, index=0):
            Path(dest).write_bytes(b"mp4-bytes")
            return Path(dest)

    class FakeGemini:
        def score_video(self, **kwargs):
            return {"scores": {"identity_stability": 8, "no_morphing": 8, "anatomy": 8, "temporal_stability": 8, "style_match": 8, "intent_match": 8, "cleanliness": 9}, "overall": 8.1, "accept": True, "issues": [], "fix_hint": ""}

    plan = ShotPlan(
        title="T",
        language="zh",
        shots=[Shot(id="s01_01", scene=1, order=1, duration_s=5.0, hero=True, motion_prompt="pan sky")],
    )
    animate_shots(
        plan=plan,
        clips_dir=tmp_path / "clips",
        gf=FakeGF(),
        gemini=FakeGemini(),
        state=state,
        budget=ledger,
        job_id="j1",
    )
    assert calls[0]["model"] == "omni-1.2-flash"
    assert calls[1]["model"] == "veo-lite"
    assert calls[1]["max_credits"] == 0
    rec = state.get("clip:s01_01")
    assert rec is not None and rec.status == "done" and rec.model == "veo-lite"
    assert rec.flagged and "downgraded:over_cap" in (rec.flag_reason or "")


def test_download_priority(tmp_path: Path, monkeypatch):
    used = []

    def fake_dl(entry, dest, **kwargs):
        used.append("signed")
        Path(dest).write_bytes(b"signed-ok")
        return Path(dest)

    def fake_out(sp, dest, **kwargs):
        used.append("outputs")
        Path(dest).write_bytes(b"outputs-ok")
        return Path(dest)

    monkeypatch.setattr("anime_studio.gflow.fetch_gflow_download", fake_dl)
    monkeypatch.setattr("anime_studio.gflow.fetch_gflow_output", fake_out)
    monkeypatch.setattr("anime_studio.gflow._curl_download", lambda *a, **kw: False)

    download_result(
        {"downloads": [{"url": "https://example.com/a.mp4"}], "files": ["/data/outputs/a.mp4"]},
        tmp_path / "a.mp4",
        token="tok",
    )
    assert used == ["signed"]

    used.clear()
    download_result({"files": ["/data/outputs/b.mp4"]}, tmp_path / "b.mp4", token="tok")
    assert used == ["outputs"]


def test_state_resume_skips_done(tmp_path: Path):
    s = StateStore(tmp_path / "state.json")
    f = tmp_path / "ok.png"
    f.write_bytes(b"123")
    s.put("kf:1", AssetRecord(status="done", media_id="m1", local_path=str(f)))
    s2 = StateStore(tmp_path / "state.json")
    assert s2.is_done("kf:1", require_local=True)
    assert not s2.is_done("kf:2")


def test_conform_filtergraphs():
    shot_twos_static = Shot(id="a", scene=1, order=1, cadence="twos", camera_move="static")
    vf_twos = build_clip_vf(shot_twos_static, width=1920, height=1080, fps=24, is_film=True)
    assert "fps=12,fps=24" in vf_twos
    assert "drawbox=" in vf_twos
    assert "colorbalance" not in vf_twos
    assert "noise=alls=2:allf=t" in vf_twos
    assert "vignette=angle=PI/7:eval=init" in vf_twos
    assert "setsar=1,setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709" in vf_twos

    shot_twos_pan = Shot(id="b", scene=1, order=2, cadence="twos", camera_move="slow pan right")
    vf_pan = build_clip_vf(shot_twos_pan, width=1920, height=1080, fps=24, is_film=False)
    assert "fps=12,fps=24" not in vf_pan
    assert "fps=24" in vf_pan

    from anime_studio.conform import build_bloom_filtergraph

    bloom = build_bloom_filtergraph(1920, 1080)
    assert "all_opacity=0.10" in bloom
    assert "colorchannelmixer" not in bloom

    fg, out_map = build_audio_duck_filtergraph(has_voice=True, has_music=True, has_ambience=True, total_duration=10.0)
    assert "volume=0.85" in fg
    assert "sidechaincompress=threshold=0.05:ratio=4:attack=30:release=400[amb_duck]" in fg
    assert "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[aout]" in fg
    assert out_map == "[aout]"


def test_render_job_exit_75_on_time_budget(tmp_path: Path):
    manifest_path = write_pilot_manifest(tmp_path / "pilot.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    # Pre-seed bible/plan so no Gemini call occurs.
    (tmp_path / "bible.json").write_text(json.dumps({"story_id": "s", "look": "l", "palette": "p", "characters": [], "locations": []}), encoding="utf-8")
    (tmp_path / "plan.json").write_text(json.dumps({"title": "t", "language": "zh", "shots": [{"id": "s1", "scene": 1, "order": 1}]}), encoding="utf-8")

    synced = []
    res = run_pipeline(
        manifest,
        tmp_path,
        stage="all",
        time_budget_min=-1.0,
        gf=MagicMock(),
        gemini=MagicMock(),
        sync_fn=lambda d: synced.append(d),
    )
    assert res["exit_code"] == TIME_BUDGET_EXIT_CODE
    assert len(synced) == 1


def test_gemini_backend_selection_and_pcm_wav_wrapping():
    import io
    import wave
    from anime_studio.gemini import GeminiClient, ensure_wav_bytes, is_vertex_express_key

    assert is_vertex_express_key("AQ.AbCdEf123") is True
    assert is_vertex_express_key("AIzaSyFakeKey") is False

    c_vertex = GeminiClient(api_key="AQ.testkey")
    assert c_vertex.use_vertex() is True
    c_studio = GeminiClient(api_key="AIzaSyFake")
    assert c_studio.use_vertex() is False

    # 100 samples of 16-bit mono PCM wrapped as WAV header
    pcm = b"\x00\x00" * 100
    wav_bytes = ensure_wav_bytes(pcm, "audio/L16;codec=pcm;rate=24000")
    assert wav_bytes[:4] == b"RIFF" and wav_bytes[8:12] == b"WAVE"
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 24000
        assert wf.getnframes() == 100


def test_lp_to_veo_lite_fallback_and_spend_counted(tmp_path: Path):
    from anime_studio.gflow import OverCap

    state = StateStore(tmp_path / "state.json")
    state.meta["flow_project_id"] = "proj-1"
    kf = tmp_path / "kf.png"
    kf.write_bytes(b"png")
    state.put("kf:s01_01", AssetRecord(status="done", media_id="kf-uuid", local_path=str(kf)))

    cfg = BudgetConfig(base_model="veo-lite-lp", fallback_model="veo-lite", max_credits=100, takes=2)
    ledger = BudgetLedger(cfg, state)
    credits = {"val": 500}
    calls = []

    class FakeGF:
        def get_credits(self):
            return {"credits": credits["val"]}

        def generate_video(self, prompt, **kwargs):
            calls.append((kwargs["model"], kwargs["max_credits"]))
            if kwargs["model"] == "veo-lite-lp":
                raise OverCap("LP unavailable / quoted 5 > 0")
            credits["val"] -= 5
            return {"flow_media_id": "vid-lp-fb", "files": ["/data/outputs/v.mp4"]}

        def upscale_video(self, media_id, **kwargs):
            raise RuntimeError("skip")

        def download(self, result, dest, index=0):
            Path(dest).write_bytes(b"mp4")
            return Path(dest)

    class FakeGemini:
        def score_video(self, **kwargs):
            return {"scores": {"identity_stability": 8, "no_morphing": 8, "anatomy": 8, "temporal_stability": 8, "style_match": 8, "intent_match": 8, "cleanliness": 9}, "overall": 8.1, "accept": True, "issues": [], "fix_hint": ""}

    plan = ShotPlan(title="T", language="zh", shots=[Shot(id="s01_01", scene=1, order=1, duration_s=5.0, hero=False, motion_prompt="rain")])
    animate_shots(plan=plan, clips_dir=tmp_path / "clips", gf=FakeGF(), gemini=FakeGemini(), state=state, budget=ledger, job_id="j2")
    assert calls[0] == ("veo-lite-lp", 0)
    assert calls[1] == ("veo-lite", 10)
    assert ledger.spent == 5
    rec = state.get("clip:s01_01")
    assert rec is not None and rec.model == "veo-lite" and rec.credits == 5


def test_budget_exhausted_when_remaining_below_5(tmp_path: Path):
    from anime_studio.gflow import BudgetExhausted

    state = StateStore(tmp_path / "state.json")
    state.add_credits(96)
    cfg = BudgetConfig(base_model="veo-lite-lp", fallback_model="veo-lite", max_credits=100)
    ledger = BudgetLedger(cfg, state)
    assert ledger.remaining == 4
    with pytest.raises(BudgetExhausted):
        ledger.choose_paid_fallback()


def test_reconcile_recovers_without_resubmitting():
    raw_client = MagicMock()
    raw_client.generate_video.side_effect = GFlowError(
        "unreadable bOKtO", charged="maybe", next_action="reconcile", task_id="task-99"
    )
    raw_client.reconcile_task.return_value = {"outcome": "completed", "flow_media_id": "mid-99"}
    raw_client.download_media.return_value = {"files": ["/data/outputs/videos/mid-99.mp4"]}

    gf = AnimeGFlow(client=raw_client, max_retries=2, sleep_fn=lambda _: None)
    out = gf.generate_video("gentle rain", model="veo-lite-lp", max_credits=0, initial_frame="kf-1")
    assert raw_client.generate_video.call_count == 1
    assert raw_client.reconcile_task.call_count == 1
    assert out["flow_media_id"] == "mid-99"
    assert out["files"] == ["/data/outputs/videos/mid-99.mp4"]


def test_modelhub_fallback_after_vertex_403(monkeypatch):
    from anime_studio.gemini import GeminiClient

    gm = GeminiClient(api_key="AQ.testkey", max_retries=0)
    monkeypatch.setattr("time.sleep", lambda _: None)
    monkeypatch.setattr(gm, "_http_post_json", MagicMock(side_effect=RuntimeError("Gemini API HTTP 403: Access requires an eligible paid billing account")))
    monkeypatch.setattr(gm, "_modelhub_generate_json", MagicMock(return_value={"ok": True, "via": "modelhub"}))
    out = gm.generate_json(
        system="json",
        user_parts=[{"type": "text", "text": "ping"}],
        schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
    )
    assert out == {"ok": True, "via": "modelhub"}


def test_music_raises_unavailable_for_vertex_key(tmp_path: Path, monkeypatch):
    import base64
    from anime_studio.gemini import GeminiClient, MusicUnavailable

    gm = GeminiClient(api_key="AQ.vertexkey")
    calls = []

    def fake_ok(model, body, *, method="generateContent"):
        calls.append((model, method, body))
        return {
            "predictions": [
                {
                    "audioContent": base64.b64encode(b"RIFF\x24\x00\x00\x00WAVEfmt ").decode("ascii"),
                    "mimeType": "audio/wav",
                }
            ]
        }

    monkeypatch.setattr(gm, "_post_vertex", fake_ok)
    out = gm.music("piano", seconds=30, out_path=tmp_path / "m.mp3")
    assert out.suffix == ".wav"
    assert out.is_file() and out.read_bytes().startswith(b"RIFF")
    assert gm.last_backend == "vertex:lyria-002"
    assert calls[0][0] == "lyria-002"
    assert calls[0][1] == "predict"

    def fake_404(model, body, *, method="generateContent"):
        raise RuntimeError("Gemini API HTTP 404 (vertex:lyria-002:predict): not found")

    monkeypatch.setattr(gm, "_post_vertex", fake_404)
    with pytest.raises(MusicUnavailable):
        gm.music("piano", seconds=30, out_path=tmp_path / "m2.mp3")


def test_modelhub_routes_text_vs_image_and_repairs_json(monkeypatch, tmp_path: Path):
    from anime_studio.gemini import GeminiClient

    monkeypatch.setenv("MODELHUB_BASE_URL", "https://mh.example/v1")
    monkeypatch.setenv("MODELHUB_API_KEY", "mh-secret")
    gm = GeminiClient(api_key="AQ.test")
    seen = []

    def fake_post(base, key, body, *, timeout_s=120.0):
        seen.append((body["model"], "response_format" in body, timeout_s))
        msgs = body["messages"]
        if len(seen) == 1 and "Fix the following" not in str(msgs[-1]["content"]):
            # Simulate malformed JSON from first text call
            return '{"ok": true, "bad": "unclosed'
        return '{"ok": true}'

    monkeypatch.setattr(gm, "_modelhub_post", fake_post)
    out = gm._modelhub_generate_json(
        system="sys",
        user_parts=[{"type": "text", "text": "hello"}],
        schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
    )
    assert out == {"ok": True}
    assert seen[0] == ("deepseek/deepseek-v4-pro", True, 120.0)
    assert seen[1] == ("deepseek/deepseek-v4-pro", True, 120.0)
    assert "repaired" in gm.last_backend

    seen.clear()
    out_img = gm._modelhub_generate_json(
        system="sys",
        user_parts=[{"type": "text", "text": "describe"}, {"type": "image", "data": "AAAA", "mime_type": "image/jpeg"}],
        schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
    )
    assert out_img == {"ok": True}
    assert seen[0] == ("auto/vision", False, 150.0)


def test_gflow_call_tool_replays_idempotent_after_remote_disconnected(monkeypatch):
    import http.client
    import urllib.request
    from renderer.gflow_client import GFlowClient

    calls = []
    disconnected_once = {"done": False}
    monkeypatch.setattr("renderer.gflow_client.time.sleep", lambda _: None)

    class FakeResp:
        def __init__(self, body_dict, sid="sid-1"):
            self._raw = json.dumps(body_dict).encode("utf-8")
            self.headers = {"Mcp-Session-Id": sid}

        def read(self):
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(req, timeout=None):
        payload = json.loads(req.data.decode("utf-8"))
        calls.append(payload)
        method = payload["method"]
        if method == "initialize":
            return FakeResp({"jsonrpc": "2.0", "id": payload["id"], "result": {"capabilities": {}}}, sid=f"sid-{len(calls)}")
        if method == "tools/call":
            if not disconnected_once["done"]:
                disconnected_once["done"] = True
                raise http.client.RemoteDisconnected("Remote end closed connection without response")
            return FakeResp({"jsonrpc": "2.0", "id": payload["id"], "result": {"structuredContent": {"ok": True}}})
        raise AssertionError(f"Unexpected method: {method}")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    client = GFlowClient(url="https://gflow.example/mcp", token="tok")
    out = client.call_tool("gflow_generate_image", {"prompt": "sky", "idempotency_key": "idem-123"})
    assert out == {"ok": True}
    methods = [c["method"] for c in calls]
    assert methods == ["initialize", "tools/call", "initialize", "tools/call"]
    assert calls[1]["params"]["arguments"]["idempotency_key"] == "idem-123"
    assert calls[3]["params"]["arguments"]["idempotency_key"] == "idem-123"

    # Without idempotency_key, RemoteDisconnected must NOT be retried.
    calls.clear()
    disconnected_once["done"] = False
    with pytest.raises(http.client.RemoteDisconnected):
        client.call_tool("gflow_generate_image", {"prompt": "sky"})
    assert [c["method"] for c in calls] == ["tools/call"]


def test_gflow_call_tool_survives_transient_urlerror_on_reinitialize(monkeypatch):
    import urllib.error
    import urllib.request
    from renderer.gflow_client import GFlowClient

    calls = []
    state = {"tool_drops": 0, "init_drops": 0}
    sleeps = []
    monkeypatch.setattr("renderer.gflow_client.time.sleep", lambda s: sleeps.append(s))

    class FakeResp:
        def __init__(self, body_dict, sid="sid-1"):
            self._raw = json.dumps(body_dict).encode("utf-8")
            self.headers = {"Mcp-Session-Id": sid}

        def read(self):
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(req, timeout=None):
        payload = json.loads(req.data.decode("utf-8"))
        method = payload["method"]
        calls.append((method, payload.get("params", {}).get("arguments", {}).get("idempotency_key")))
        if method == "initialize":
            if state["tool_drops"] == 1 and state["init_drops"] == 0:
                state["init_drops"] += 1
                raise urllib.error.URLError("getaddrinfo failed")
            return FakeResp({"jsonrpc": "2.0", "id": payload["id"], "result": {"capabilities": {}}})
        if method == "tools/call":
            if state["tool_drops"] == 0:
                state["tool_drops"] += 1
                raise urllib.error.URLError("getaddrinfo failed")
            return FakeResp({"jsonrpc": "2.0", "id": payload["id"], "result": {"structuredContent": {"ok": True}}})
        raise AssertionError(f"Unexpected method: {method}")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    client = GFlowClient(url="https://gflow.example/mcp", token="tok")
    out = client.call_tool("gflow_generate_video", {"prompt": "rain", "idempotency_key": "idem-dns"})
    assert out == {"ok": True}
    assert sleeps == [5.0, 15.0]
    assert calls == [
        ("initialize", None),
        ("tools/call", "idem-dns"),
        ("initialize", None),
        ("initialize", None),
        ("tools/call", "idem-dns"),
    ]


def test_gflow_call_tool_replays_once_on_session_expired(monkeypatch):
    import io
    import urllib.error
    import urllib.request
    from renderer.gflow_client import GFlowClient, SessionExpired

    calls = []
    expired_once = {"done": False}

    class FakeResp:
        def __init__(self, body_dict, sid="sid-new"):
            self._raw = json.dumps(body_dict).encode("utf-8")
            self.headers = {"Mcp-Session-Id": sid}

        def read(self):
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(req, timeout=None):
        payload = json.loads(req.data.decode("utf-8"))
        method = payload["method"]
        calls.append((method, payload.get("params")))
        if method == "initialize":
            return FakeResp({"jsonrpc": "2.0", "id": payload["id"], "result": {"capabilities": {}}})
        if method == "tools/call":
            if not expired_once["done"]:
                expired_once["done"] = True
                err_body = b'{"jsonrpc":"2.0","id":null,"error":{"code":-32600,"message":"Session not found"}}'
                raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(err_body))
            return FakeResp({"jsonrpc": "2.0", "id": payload["id"], "result": {"structuredContent": {"credits": 123}}})
        raise AssertionError(f"Unexpected method: {method}")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    client = GFlowClient(url="https://gflow.example/mcp", token="tok")
    # Even WITHOUT idempotency_key, HTTP 404 Session not found replays safely once.
    out = client.call_tool("gflow_get_credits", {"profile": "default"})
    assert out == {"credits": 123}
    assert [c[0] for c in calls] == ["initialize", "tools/call", "initialize", "tools/call"]
    assert calls[1][1] == calls[3][1]

    # A second SessionExpired in a row must raise rather than loop forever.
    def always_expire(req, timeout=None):
        payload = json.loads(req.data.decode("utf-8"))
        if payload["method"] == "initialize":
            return FakeResp({"jsonrpc": "2.0", "id": payload["id"], "result": {"capabilities": {}}})
        err_body = b'{"jsonrpc":"2.0","id":null,"error":{"code":-32600,"message":"Session not found"}}'
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(err_body))

    monkeypatch.setattr(urllib.request, "urlopen", always_expire)
    with pytest.raises(SessionExpired):
        client.call_tool("gflow_get_credits", {})


def test_upscale_clips_hero_first_and_keeps_720p_on_failure(monkeypatch, tmp_path: Path):
    from anime_studio.animate import upscale_clips

    clips_dir = tmp_path / "clips"
    clips_dir.mkdir()
    c1 = clips_dir / "s01_01.mp4"
    c2 = clips_dir / "s01_02.mp4"
    c1.write_bytes(b"720p-a")
    c2.write_bytes(b"720p-b")
    state = StateStore(tmp_path / "state.json")
    state.meta["flow_project_id"] = "proj-1"
    state.put("clip:s01_01", AssetRecord(status="done", media_id="m1", local_path=str(c1), flagged=True, flag_reason="res:720p"))
    state.put("clip:s01_02", AssetRecord(status="done", media_id="m2", local_path=str(c2), flagged=True, flag_reason="low_qc:6.1;res:720p"))

    order = []

    class FakeGF:
        def upscale_video(self, media_id, *, scale="1080p", project=None):
            order.append(media_id)
            if media_id == "m1":
                raise RuntimeError("transient timeout")
            return {"files": [f"/data/outputs/{media_id}_1080.mp4"]}

        def download_with_retry(self, result, dest, index=0):
            Path(dest).write_bytes(b"1080p-upgraded")
            return Path(dest)

        def download(self, result, dest, index=0):
            return self.download_with_retry(result, dest, index=index)

    monkeypatch.setattr("anime_studio.animate._probe_video_resolution", lambda p, ff: (1920, 1080))
    plan = ShotPlan(
        title="T",
        language="zh",
        shots=[
            Shot(id="s01_01", scene=1, order=1, hero=False),
            Shot(id="s01_02", scene=1, order=2, hero=True),
        ],
    )
    summary = upscale_clips(plan=plan, clips_dir=clips_dir, gf=FakeGF(), state=state, ffmpeg="ffmpeg")
    assert order == ["m2", "m1"]
    assert summary["upscaled"] == ["s01_02"]
    assert summary["failed_count"] == 1
    assert c2.read_bytes() == b"1080p-upgraded"
    assert state.get("clip:s01_02").flag_reason == "low_qc:6.1"
    assert c1.read_bytes() == b"720p-a"
    assert state.get("clip:s01_01").flag_reason == "res:720p"


def test_animate_exit11_duration_retries_once_at_6s(tmp_path: Path):
    from anime_studio.gflow import AnimeGFlowError

    state = StateStore(tmp_path / "state.json")
    state.meta["flow_project_id"] = "proj-1"
    kf = tmp_path / "kf.png"
    kf.write_bytes(b"png")
    state.put("kf:s03_01", AssetRecord(status="done", media_id="u1", server_path="/data/outputs/kf.jpg", local_path=str(kf)))
    cfg = BudgetConfig(base_model="veo-lite-lp", fallback_model="veo-lite", max_credits=100, takes=1)
    ledger = BudgetLedger(cfg, state)
    seen = []

    class FakeGF:
        def get_credits(self):
            return {"credits": 500}

        def generate_video(self, prompt, **kwargs):
            seen.append((kwargs["model"], kwargs["duration"], kwargs["idempotency_key"]))
            if len(seen) == 1:
                raise AnimeGFlowError(
                    "no 4s duration",
                    error=GFlowError(
                        "no 4s",
                        detail="the migrated Flow host renders no duration control offering '4s' for this account and model",
                        exit_code=11,
                        next_action="fix_input",
                        charged="no",
                    ),
                )
            return {"flow_media_id": "vid-6s", "files": ["/data/outputs/vid6.mp4"]}

        def download_with_retry(self, result, dest, index=0):
            Path(dest).write_bytes(b"mp4")
            return Path(dest)

        def download(self, result, dest, index=0):
            return self.download_with_retry(result, dest, index=index)

        def upscale_video(self, media_id, **kwargs):
            raise RuntimeError("skip")

    class FakeGemini:
        def score_video(self, **kwargs):
            return {
                "scores": {"identity_stability": 8, "no_morphing": 8, "anatomy": 8, "temporal_stability": 8, "style_match": 8, "intent_match": 8, "cleanliness": 9},
                "overall": 8.1,
                "accept": True,
                "issues": [],
                "fix_hint": "",
            }

    plan = ShotPlan(title="T", language="zh", shots=[Shot(id="s03_01", scene=1, order=1, duration_s=3.5, motion_prompt="rain")])
    animate_shots(
        plan=plan,
        clips_dir=tmp_path / "clips",
        gf=FakeGF(),
        gemini=FakeGemini(),
        state=state,
        budget=ledger,
        job_id="j5",
        capabilities={"recommendations": {"i2v_input_kind": "server_path", "upscale_1080p": False}},
    )
    assert len(seen) == 2
    assert seen[0][0] == "veo-lite-lp" and seen[0][1] == 4
    assert seen[1][0] == "veo-lite-lp" and seen[1][1] == 6
    assert seen[0][2] != seen[1][2]
    assert state.is_done("clip:s03_01", require_local=True)


def test_conform_still_fallback_produces_clip(tmp_path: Path):
    from PIL import Image
    import imageio_ffmpeg
    from anime_studio.conform import conform_film

    kf = tmp_path / "kf.png"
    Image.new("RGB", (640, 360), (40, 70, 120)).save(kf)
    state = StateStore(tmp_path / "state.json")
    state.put("kf:s01_01", AssetRecord(status="done", local_path=str(kf)))
    state.put("clip:s01_01", AssetRecord(status="failed", error="filter"))
    plan = ShotPlan(title="StillTest", language="zh", shots=[Shot(id="s01_01", scene=1, order=1, duration_s=2.0, emotion="calm")])
    out_mp4 = tmp_path / "out.mp4"
    rep = conform_film(
        plan=plan,
        state=state,
        music_tracks={},
        output_mp4=out_mp4,
        srt_path=tmp_path / "out.srt",
        contact_sheet_path=tmp_path / "sheet.jpg",
        report_path=tmp_path / "report.json",
        ffmpeg=imageio_ffmpeg.get_ffmpeg_exe(),
        width=640,
        height=360,
        fps=24,
        is_film=False,
    )
    assert out_mp4.is_file() and out_mp4.stat().st_size > 1000
    assert rep["shots"][0]["clip_status"] == "still_fallback"


def test_standalone_qc_stage_preserves_existing_report(monkeypatch, tmp_path: Path):
    from anime_studio.pipeline import run_pipeline

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    (out_dir / "bible.json").write_text(
        json.dumps({"title": "Demo", "style_summary": "", "color_script": [], "lighting_key": "", "characters": [], "locations": []}),
        encoding="utf-8",
    )
    (out_dir / "plan.json").write_text(
        json.dumps({"title": "Demo", "language": "zh", "shots": [{"id": "s01_01", "scene": 1, "order": 1, "duration_s": 4.0}]}),
        encoding="utf-8",
    )
    (out_dir / "contact_sheet.jpg").write_bytes(b"jpg")
    (out_dir / "report.json").write_text(
        json.dumps({"title": "Demo", "credits_spent": 81, "shots": [{"id": "s01_01", "clip_status": "done"}]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "anime_studio.pipeline.critique_final_film",
        lambda *args, **kwargs: {"overall_score": 8.0},
    )
    manifest = {
        "version": 1,
        "renderer": "gflow_anime",
        "title": "Demo",
        "scenes": [{"scene_number": 1, "title": "S1", "beat": "rain"}],
    }
    res = run_pipeline(manifest, out_dir, stage="qc", gemini=MagicMock())
    assert res["exit_code"] == 0
    saved = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    assert saved["credits_spent"] == 81
    assert saved["shots"] == [{"id": "s01_01", "clip_status": "done"}]
    assert saved["final_critique"] == {"overall_score": 8.0}


def test_clean_tts_text_strips_ellipses():
    from anime_studio.voice import clean_tts_text, display_text

    assert clean_tts_text("……为什么现在才说？") == ("为什么现在才说？", 0.35)
    assert clean_tts_text("我在等雨停……也在等你。") == ("我在等雨停 <short pause> 也在等你。", 0.0)
    assert clean_tts_text("... ... 再见...") == ("再见", 0.7)
    assert clean_tts_text("<laugh> 陆川，你又没带伞啊。") == ("<laugh> 陆川，你又没带伞啊。", 0.0)
    assert display_text("<laugh> 陆川，你又没带伞啊。") == "陆川，你又没带伞啊。"
    assert display_text("<breath> 我在等雨停……<short pause> 也在等你。") == "我在等雨停…… 也在等你。"


def test_reshoot_clips_restores_prev_when_worse_and_keeps_when_better(monkeypatch, tmp_path: Path):
    from anime_studio.animate import reshoot_clips

    clips_dir = tmp_path / "clips"
    clips_dir.mkdir()
    c1 = clips_dir / "s01.mp4"
    c2 = clips_dir / "s02.mp4"
    c1.write_bytes(b"old-s01")
    c2.write_bytes(b"old-s02")
    kf1 = tmp_path / "kf1.png"
    kf2 = tmp_path / "kf2.png"
    kf1.write_bytes(b"k1")
    kf2.write_bytes(b"k2")

    state = StateStore(tmp_path / "state.json")
    state.meta["flow_project_id"] = "proj-1"
    state.put("kf:s01", AssetRecord(status="done", server_path="/data/k1.jpg", local_path=str(kf1)))
    state.put("kf:s02", AssetRecord(status="done", server_path="/data/k2.jpg", local_path=str(kf2)))
    state.put("clip:s01", AssetRecord(status="done", media_id="m1", local_path=str(c1), qc={"overall": 5.5, "fix_hint": "hold steady"}))
    state.put("clip:s02", AssetRecord(status="done", media_id="m2", local_path=str(c2), qc={"overall": 5.0, "fix_hint": "no morph"}))

    monkeypatch.setattr("anime_studio.animate.rewrite_prompt", lambda gm, shot, hint, mode="video_qc": ("", f"rewritten:{hint}"))

    class FakeGF:
        def get_credits(self):
            return {"credits": 500}

        def generate_video(self, prompt, **kwargs):
            return {"flow_media_id": "new-mid", "files": ["/data/new.mp4"]}

        def download_with_retry(self, result, dest, index=0):
            Path(dest).write_bytes(b"new-" + Path(dest).stem.encode("utf-8"))
            return Path(dest)

        def download(self, result, dest, index=0):
            return self.download_with_retry(result, dest, index=index)

    def fake_score(gm, *, clip_path, keyframe_path, motion_prompt, ffmpeg=None):
        if Path(clip_path).name.startswith("s01"):
            return {"scores": {}, "overall": 4.0, "accept": False, "issues": [], "fix_hint": ""}
        return {"scores": {}, "overall": 8.2, "accept": True, "issues": [], "fix_hint": ""}

    monkeypatch.setattr("anime_studio.animate.score_clip", fake_score)

    class FakeGemini:
        pass

    cfg = BudgetConfig(base_model="veo-lite-lp", fallback_model="veo-lite", max_credits=100, takes=1)
    ledger = BudgetLedger(cfg, state)
    plan = ShotPlan(
        title="T",
        language="zh",
        shots=[
            Shot(id="s01", scene=1, order=1, duration_s=4.0, motion_prompt="orig1"),
            Shot(id="s02", scene=1, order=2, duration_s=4.0, motion_prompt="orig2"),
        ],
    )
    rep = reshoot_clips(
        shot_ids=["s01", "s02"],
        plan=plan,
        clips_dir=clips_dir,
        gf=FakeGF(),
        gemini=FakeGemini(),
        state=state,
        budget=ledger,
        job_id="j9",
        capabilities={"recommendations": {"i2v_input_kind": "server_path", "upscale_1080p": False}},
    )
    assert rep["kept_prev"] == 1 and rep["kept_new"] == 1
    assert c1.read_bytes() == b"old-s01"
    assert state.get("clip:s01").qc["overall"] == 5.5
    assert b"new-" in c2.read_bytes()
    assert state.get("clip:s02").qc["overall"] == 8.2


def test_download_failure_saves_pending_and_resumes_without_regenerating(tmp_path: Path):
    state = StateStore(tmp_path / "state.json")
    state.meta["flow_project_id"] = "proj-1"
    kf = tmp_path / "kf.png"
    kf.write_bytes(b"png")
    state.put("kf:s01_01", AssetRecord(status="done", media_id="kf-uuid", local_path=str(kf)))

    cfg = BudgetConfig(base_model="veo-lite-lp", fallback_model="veo-lite", max_credits=100, takes=1)
    ledger = BudgetLedger(cfg, state)
    gen_calls = []
    failed_once = {"val": False}

    class FakeGF:
        def get_credits(self):
            return {"credits": 500}

        def generate_video(self, prompt, **kwargs):
            gen_calls.append(kwargs["model"])
            return {"flow_media_id": "vid-saved", "files": ["/data/outputs/videos/saved.mp4"]}

        def download_with_retry(self, result, dest, index=0):
            if not failed_once["val"]:
                failed_once["val"] = True
                raise RuntimeError("transient download timeout")
            Path(dest).write_bytes(b"mp4")
            return Path(dest)

        def upscale_video(self, media_id, **kwargs):
            raise RuntimeError("skip")

        def download(self, result, dest, index=0):
            return self.download_with_retry(result, dest, index=index)

    class FakeGemini:
        def score_video(self, **kwargs):
            return {"scores": {"identity_stability": 8, "no_morphing": 8, "anatomy": 8, "temporal_stability": 8, "style_match": 8, "intent_match": 8, "cleanliness": 9}, "overall": 8.1, "accept": True, "issues": [], "fix_hint": ""}

    plan = ShotPlan(title="T", language="zh", shots=[Shot(id="s01_01", scene=1, order=1, duration_s=5.0, motion_prompt="rain")])
    # First run: generation succeeds, download fails -> saved as pending with server_path.
    with pytest.raises(RuntimeError, match="download timeout"):
        animate_shots(plan=plan, clips_dir=tmp_path / "clips", gf=FakeGF(), gemini=FakeGemini(), state=state, budget=ledger, job_id="j3")
    rec = state.get("clip:s01_01")
    assert rec is not None and rec.status == "pending" and rec.server_path == "/data/outputs/videos/saved.mp4"
    assert len(gen_calls) == 1

    # Second run: resumes download ONLY, never calls generate_video again!
    animate_shots(plan=plan, clips_dir=tmp_path / "clips", gf=FakeGF(), gemini=FakeGemini(), state=state, budget=ledger, job_id="j3")
    assert len(gen_calls) == 1
    assert state.is_done("clip:s01_01", require_local=True)


def test_animate_prefers_server_path_and_fix_input_skips_paid_fallback(tmp_path: Path):
    from anime_studio.gflow import AnimeGFlowError

    state = StateStore(tmp_path / "state.json")
    state.meta["flow_project_id"] = "proj-1"
    kf1 = tmp_path / "kf1.png"
    kf2 = tmp_path / "kf2.png"
    kf1.write_bytes(b"png1")
    kf2.write_bytes(b"png2")
    state.put(
        "kf:s01_01",
        AssetRecord(
            status="done",
            media_id="uuid-1",
            server_path="/data/outputs/images/kf1.jpg",
            local_path=str(kf1),
        ),
    )
    state.put(
        "kf:s01_02",
        AssetRecord(
            status="done",
            media_id="uuid-2",
            server_path="/data/outputs/images/kf2.jpg",
            local_path=str(kf2),
        ),
    )

    cfg = BudgetConfig(base_model="veo-lite-lp", fallback_model="veo-lite", max_credits=100, takes=1)
    ledger = BudgetLedger(cfg, state)
    calls = []

    class FakeGF:
        def get_credits(self):
            return {"credits": 500}

        def generate_video(self, prompt, **kwargs):
            calls.append((kwargs["model"], kwargs["initial_frame"], kwargs["max_credits"]))
            if len(calls) == 1:
                raise AnimeGFlowError(
                    "missing ref",
                    error=GFlowError("missing ref", next_action="fix_input", exit_code=32, charged="no"),
                )
            return {"flow_media_id": "vid-2", "files": ["/data/outputs/vid2.mp4"]}

        def download_with_retry(self, result, dest, index=0):
            Path(dest).write_bytes(b"mp4")
            return Path(dest)

        def download(self, result, dest, index=0):
            return self.download_with_retry(result, dest, index=index)

        def upscale_video(self, media_id, **kwargs):
            raise RuntimeError("skip")

    class FakeGemini:
        def score_video(self, **kwargs):
            return {
                "scores": {
                    "identity_stability": 8,
                    "no_morphing": 8,
                    "anatomy": 8,
                    "temporal_stability": 8,
                    "style_match": 8,
                    "intent_match": 8,
                    "cleanliness": 9,
                },
                "overall": 8.1,
                "accept": True,
                "issues": [],
                "fix_hint": "",
            }

    plan = ShotPlan(
        title="T",
        language="zh",
        shots=[
            Shot(id="s01_01", scene=1, order=1, duration_s=4.0, motion_prompt="pan"),
            Shot(id="s01_02", scene=1, order=2, duration_s=4.0, motion_prompt="hold"),
        ],
    )
    animate_shots(plan=plan, clips_dir=tmp_path / "clips", gf=FakeGF(), gemini=FakeGemini(), state=state, budget=ledger, job_id="j4")
    assert calls == [
        ("veo-lite-lp", "/data/outputs/images/kf1.jpg", 0),
        ("veo-lite-lp", "/data/outputs/images/kf2.jpg", 0),
    ]
    assert state.get("clip:s01_01").status == "failed"
    assert state.is_done("clip:s01_02", require_local=True)


def test_run_ffmpeg_retries_once_on_timeout_then_succeeds(monkeypatch):
    from anime_studio.conform import _run_ffmpeg

    calls = []

    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs.get("timeout")))
        if len(calls) == 1:
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=kwargs.get("timeout", 1.0))
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr("anime_studio.conform.subprocess.run", fake_run)
    _run_ffmpeg(["ffmpeg", "-y", "out.wav"], timeout_s=180)
    assert len(calls) == 2
    assert calls[0][1] == 180
    assert calls[1][1] == 180


def test_run_ffmpeg_raises_runtime_error_after_two_timeouts(monkeypatch):
    from anime_studio.conform import _run_ffmpeg

    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(kwargs.get("timeout"))
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=kwargs.get("timeout", 1.0))

    monkeypatch.setattr("anime_studio.conform.subprocess.run", fake_run)
    with pytest.raises(RuntimeError, match="ffmpeg timed out"):
        _run_ffmpeg(["ffmpeg", "-y", "out.wav"], timeout_s=180)
    assert calls == [180, 180]


def test_compute_shot_starts_handles_dissolve():
    from anime_studio.conform import compute_shot_starts

    shots = [
        Shot(id="s1", scene=1, order=1, duration_s=4.0, transition_in="cut"),
        Shot(id="s2", scene=1, order=2, duration_s=4.0, transition_in="dissolve"),
        Shot(id="s3", scene=1, order=3, duration_s=4.0, transition_in="cut"),
    ]
    starts, total = compute_shot_starts(shots)
    assert starts == [0.0, 3.4, 7.4]
    assert total == 11.4


def test_resolve_voice_overlaps_shifts_colliding_line():
    from anime_studio.conform import resolve_voice_overlaps

    entries = [
        {"start": 1.0, "duration_s": 3.0, "text": "first"},
        {"start": 2.5, "duration_s": 2.0, "text": "second"},
    ]
    resolved = resolve_voice_overlaps(entries, min_gap_s=0.12)
    assert resolved[0]["start"] == 1.0
    assert resolved[1]["start"] == pytest.approx(4.12, abs=0.001)


def test_vertex_tts_uses_speech_metadata_and_no_text_prefix(monkeypatch):
    from anime_studio.gemini import GeminiClient
    import base64

    gm = GeminiClient(api_key="AQ.testkey")
    captured = []
    fake_audio = base64.b64encode(b"RIFF" + b"\x00" * 40).decode("ascii")

    def fake_post_vertex(model, body):
        captured.append((model, body))
        return {"candidates": [{"content": {"parts": [{"inlineData": {"mimeType": "audio/wav", "data": fake_audio}}]}}]}

    monkeypatch.setattr(gm, "_post_vertex", fake_post_vertex)
    gm._vertex_tts(
        "<laugh> 陆川，你又没带伞啊。",
        voice="Leda",
        style="warm, amused teasing, smiling while speaking",
        model="gemini-3.8-flash-tts",
    )
    assert len(captured) == 1
    part = captured[0][1]["contents"][0]["parts"][0]
    assert part["speech_metadata"]["style"] == "warm, amused teasing, smiling while speaking"
    assert "Say" not in part["text"] and "地说" not in part["text"]
    assert part["text"] == "<laugh> 陆川，你又没带伞啊。"


def test_native_ambience_sources_excludes_character_shots(tmp_path: Path):
    from anime_studio.conform import native_ambience_sources

    p1 = tmp_path / "s1.mp4"
    p2 = tmp_path / "s2.mp4"
    p3 = tmp_path / "s3.mp4"
    shots = [
        Shot(id="s1", scene=1, order=1, keep_native_audio=True, characters=[]),
        Shot(id="s2", scene=1, order=2, keep_native_audio=True, characters=["lin_xia"]),
        Shot(id="s3", scene=1, order=3, keep_native_audio=False, characters=[]),
    ]
    sources = native_ambience_sources(shots, {"s1": p1, "s2": p2, "s3": p3})
    assert sources == [p1, None, None]


def test_resolve_sound_design_selects_by_must_include_and_duration(tmp_path: Path):
    from anime_studio.sound_design import resolve_sound_design

    def fake_fetch(query):
        if query == "light rain":
            return [
                {"title": "short rain", "tags": [{"name": "rain"}], "duration": 5000, "filetype": "mp3", "url": "https://x/s.mp3"},
                {"title": "city breeze", "tags": [{"name": "wind"}], "duration": 30000, "filetype": "mp3", "url": "https://x/w.mp3"},
                {"title": "gentle light rain", "tags": [{"name": "rain"}], "duration": 45000, "filetype": "mp3", "url": "https://x/ok.mp3", "creator": "Alice", "license": "cc0"},
            ]
        return [
            {"title": "long tram", "tags": [{"name": "tram"}], "duration": 12000, "filetype": "mp3", "url": "https://x/lt.mp3"},
            {"title": "tram bell ring", "tags": [{"name": "tram"}], "duration": 2400, "filetype": "wav", "url": "https://x/tb.wav", "creator": "Bob", "license": "cc0"},
        ]

    def fake_download(url, dest):
        dest.write_bytes(b"audio-bytes")
        return dest

    spec = {
        "version": 1,
        "bed_lufs": -27,
        "spot_lufs": -20,
        "native_sync_lufs": -32,
        "beds": [{"id": "b1", "query": "light rain", "must_include": ["rain"], "min_s": 20, "scenes": [1], "gain_db": 0}],
        "spots": [{"id": "sp1", "query": "tram bell", "must_include": ["tram"], "max_source_s": 8, "max_s": 2.5, "shot": "s01_003", "offset_s": 0.8, "gain_db": 0}],
    }
    res = resolve_sound_design(spec, tmp_path / "sfx", fetch_fn=fake_fetch, download_fn=fake_download)
    assert len(res["beds"]) == 1 and res["beds"][0]["local_path"].endswith("b1.mp3")
    assert len(res["spots"]) == 1 and res["spots"][0]["local_path"].endswith("sp1.wav")
    manifest = json.loads((tmp_path / "sfx" / "manifest.json").read_text(encoding="utf-8"))
    assert [it["title"] for it in manifest["items"]] == ["gentle light rain", "tram bell ring"]


def test_write_subtitles_italic_vo_and_strips_tags(tmp_path: Path):
    from anime_studio.conform import write_subtitles

    srt = tmp_path / "out.srt"
    ass = tmp_path / "out.ass"
    write_subtitles(
        [
            (0.5, 3.0, "lin_xia", "<breath> 那年夏天的雨，下了很久。", True),
            (4.0, 6.0, "lin_xia", "<laugh> 陆川，你又没带伞啊。", False),
        ],
        srt,
        ass,
        width=1920,
        height=1080,
    )
    srt_txt = srt.read_text(encoding="utf-8")
    ass_txt = ass.read_text(encoding="utf-8")
    assert "<breath>" not in srt_txt and "<laugh>" not in srt_txt and "{\\i1}" not in srt_txt
    assert "<breath>" not in ass_txt and "<laugh>" not in ass_txt
    assert "{\\i1}那年夏天的雨，下了很久。" in ass_txt
    assert ",,陆川，你又没带伞啊。" in ass_txt


def test_resolve_sound_design_uses_local_path_without_fetch(tmp_path: Path):
    from anime_studio.sound_design import resolve_sound_design

    local_wav = tmp_path / "proc_surf.wav"
    local_wav.write_bytes(b"RIFF" + b"\x00" * 64)

    def boom_fetch(query):
        raise AssertionError(f"fetch_fn should not be called for local_path cue: {query}")

    spec = {
        "version": 1,
        "bed_lufs": -27,
        "spot_lufs": -20,
        "native_sync_lufs": -32,
        "beds": [
            {
                "id": "bed_sea_surf",
                "local_path": str(local_wav),
                "scenes": [4, 5],
                "title": "Procedural Surf",
                "license": "procedural",
                "source": "ffmpeg",
            }
        ],
        "spots": [],
    }
    res = resolve_sound_design(spec, tmp_path / "sfx", fetch_fn=boom_fetch)
    assert len(res["beds"]) == 1
    assert res["beds"][0]["local_path"] == str(local_wav)
    manifest = json.loads((tmp_path / "sfx" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["items"][0]["license"] == "procedural"
    assert manifest["items"][0]["source"] == "ffmpeg"


def test_concat_with_transitions_keeps_late_dissolve_clip(tmp_path: Path):
    import imageio_ffmpeg
    from anime_studio.conform import _concat_with_transitions, _probe_media_duration

    ff = imageio_ffmpeg.get_ffmpeg_exe()
    specs = [
        ("c1.mp4", "testsrc=size=320x180:rate=24", 2.0833),
        ("c2.mp4", "color=c=blue:s=320x180:r=24", 2.0833),
        ("c3.mp4", "color=c=red:s=320x180:r=24", 1.5),
    ]
    paths = []
    for name, src, dur in specs:
        p = tmp_path / name
        subprocess.run(
            [ff, "-y", "-nostdin", "-f", "lavfi", "-i", src, "-t", f"{dur:.4f}", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(p)],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        paths.append(p)
    shots = [
        Shot(id="s1", scene=1, order=1, duration_s=2.1, transition_in="cut"),
        Shot(id="s2", scene=1, order=2, duration_s=2.1, transition_in="cut"),
        Shot(id="s3", scene=1, order=3, duration_s=1.5, transition_in="dissolve"),
    ]
    out_mp4 = tmp_path / "joined.mp4"
    ret_dur = _concat_with_transitions(ff, list(zip(paths, shots)), out_mp4, tmp_path)
    probed = _probe_media_duration(ff, out_mp4)
    min_expected = 2.0833 + 2.0833 + 1.5 - 0.6 - 0.15
    assert probed is not None
    assert ret_dur >= min_expected
    assert probed >= min_expected


def test_compose_motion_prompt_variants_and_shot_roundtrip():
    from anime_studio.animate import compose_motion_prompt

    s_dlg = Shot(
        id="s02_05",
        scene=2,
        order=5,
        characters=["lin_xia", "lu_chuan"],
        camera_move="static",
        motion_prompt="She smiles under the umbrella.",
        native_dialogue=True,
        dialogue=[DialogueLine(speaker="lin_xia", text="<laugh> 陆川，你又没带伞啊。", style="amused, lively")],
    )
    rt = Shot.from_dict(s_dlg.to_dict())
    assert rt.native_dialogue is True
    p_dlg = compose_motion_prompt(rt)
    assert "Mandarin Chinese (普通话)" in p_dlg
    assert "the young woman with the short dark bob and yellow hairpin" in p_dlg
    assert '"陆川，你又没带伞啊。"' in p_dlg
    assert "<laugh>" not in p_dlg
    assert "The other person stays silent with mouth closed." in p_dlg
    assert "no speech" not in p_dlg
    assert "only that spoken Mandarin line" in p_dlg

    s_silent = Shot(
        id="s02_03",
        scene=2,
        order=3,
        characters=["lu_chuan"],
        motion_prompt="He shakes raindrops off his shoulder.",
        native_dialogue=False,
    )
    p_sil = compose_motion_prompt(s_silent)
    assert "All characters keep their mouths closed and do not speak." in p_sil


def test_audio_tools_helpers():
    from anime_studio.audio_tools import decide_native, fit_tempo, text_ratio

    assert decide_native("<|zh|>", 0.9, 0.2) == "retry"
    assert decide_native("<|zh|>", 0.8, 1.5) == "keep"
    assert decide_native("<|ja|>", 0.95, 1.5) == "redub"
    assert decide_native("<|zh|>", 0.5, 1.5) == "redub"

    assert fit_tempo(4.0, 2.0) == 1.25
    assert fit_tempo(1.0, 2.0) == 0.8
    assert fit_tempo(2.2, 2.0) == pytest.approx(1.1, abs=0.001)

    assert text_ratio("你好，世界！", "你好世界") == 1.0
    assert text_ratio("陆川，你又没带伞啊。", "completely different") < 0.3


def test_fal_tts_ledger_cap_raises(tmp_path: Path):
    from anime_studio.fal_tts import FalTTS

    calls = []

    def fake_sub(endpoint, arguments=None):
        calls.append(endpoint)
        return {"audio": {"url": "https://example.com/a.mp3"}}

    fal = FalTTS(tmp_path / "spend.json", cap_usd=0.08, subscribe_fn=fake_sub, upload_fn=lambda p: "https://u/ref.wav")
    # Reserve directly via minimax call up to cap — patch download so no network runs.
    import anime_studio.fal_tts as ft

    orig_dl = ft._download_to_wav48k
    ft._download_to_wav48k = lambda url, dst, ffmpeg=None: (dst.write_bytes(b"wav"), dst)[1]
    try:
        fal.minimax("你好", voice_id="female-shaonv", emotion="happy", out_path=tmp_path / "1.wav")
        assert fal.spent_usd == pytest.approx(0.05, abs=0.001)
        with pytest.raises(RuntimeError, match="cap exceeded"):
            fal.minimax("再见", voice_id="female-shaonv", emotion="neutral", out_path=tmp_path / "2.wav")
    finally:
        ft._download_to_wav48k = orig_dl
    assert len(calls) == 1


def test_native_ambience_sources_uses_accomp_for_character_shot(tmp_path: Path):
    from anime_studio.conform import native_ambience_sources

    clip = tmp_path / "s02_05.mp4"
    accomp = tmp_path / "s02_05_accomp.wav"
    clip.write_bytes(b"v")
    accomp.write_bytes(b"a")
    shot = Shot(id="s02_05", scene=2, order=5, keep_native_audio=False, characters=["lin_xia", "lu_chuan"])
    assert native_ambience_sources([shot], {"s02_05": clip}) == [None]
    assert native_ambience_sources([shot], {"s02_05": clip}, native_accomp={"s02_05": accomp}) == [accomp]


def test_classify_error_reference_invalid_vs_needs_reconcile():
    from anime_studio.gflow import ReferenceInvalid, classify_error

    err_32 = GFlowError(
        "Reference not found",
        error_type="reference-not-found",
        detail="Unknown media UUID old-uuid",
        charged="no",
        next_action="fix_input",
        exit_code=32,
    )
    assert isinstance(classify_error(err_32), ReferenceInvalid)

    err_36 = GFlowError(
        "Cross-project reference rejected",
        error_type="flow-host-migrated",
        detail="cross-project UUID cannot be attached in picker",
        charged="no",
        next_action="none",
        exit_code=36,
    )
    assert isinstance(classify_error(err_36), ReferenceInvalid)

    err_maybe = GFlowError(
        "Reference lookup ambiguous",
        error_type="reference-not-found",
        detail="Unknown media UUID",
        charged="maybe",
        next_action="reconcile",
        exit_code=32,
    )
    assert isinstance(classify_error(err_maybe), NeedsReconcile)


def test_ensure_bible_references_live_refreshes_expired_uuid_only(tmp_path: Path):
    from anime_studio.bible import ensure_bible_references_live
    from anime_studio.schema import Bible, CharacterSpec, LocationSpec

    assets_dir = tmp_path / "bible"
    assets_dir.mkdir(parents=True)
    sheet_png = assets_dir / "char_shen_sheet.png"
    sheet_png.write_bytes(b"png-bytes-shen")
    loc_png = assets_dir / "loc_gate.png"
    loc_png.write_bytes(b"png-bytes-gate")
    bible_path = tmp_path / "bible.json"
    bible = Bible(
        story_id="s-1",
        look="1930s fortress",
        palette="slate and amber",
        flow_project_id="proj-1",
        characters=[
            CharacterSpec(
                id="shen",
                name="沈砚",
                appearance="Adult man age 23",
                canonical_prompt="Adult man age 23 in wool overcoat",
                sheet_media_id="old-sheet-uuid",
                sheet_local_path=str(sheet_png),
            )
        ],
        locations=[
            LocationSpec(
                id="gate",
                name="东门城楼",
                description="stone wall",
                media_id="live-loc-uuid",
                local_path=str(loc_png),
            )
        ],
    )
    state = StateStore(tmp_path / "state.json")
    plan = ShotPlan(
        title="Ep2",
        language="zh",
        shots=[Shot(id="s01_01", scene=1, order=1, characters=["shen"], location="gate")],
    )
    uploaded = []

    class FakeGF:
        def show_media(self, media_id: str):
            if media_id == "old-sheet-uuid":
                raise GFlowError("missing", exit_code=32, error_type="reference-not-found", detail="Reference not found")
            return {"media_id": media_id}

        def upload_image(self, path: str, *, project=None, collection=None):
            uploaded.append((path, project))
            return {"flow_media_id": "new-sheet-uuid", "flow_project_id": "proj-1"}

    res = ensure_bible_references_live(
        plan=plan,
        bible=bible,
        bible_path=bible_path,
        assets_dir=assets_dir,
        gf=FakeGF(),
        gemini=MagicMock(),
        state=state,
        job_id="job-ep2",
    )
    assert res == {"checked": 2, "live": 1, "refreshed": 1, "failed": 0}
    assert uploaded == [(str(sheet_png), "proj-1")]
    assert bible.characters[0].sheet_media_id == "new-sheet-uuid"
    assert bible.locations[0].media_id == "live-loc-uuid"
    saved = json.loads(bible_path.read_text(encoding="utf-8"))
    assert saved["characters"][0]["sheet_media_id"] == "new-sheet-uuid"
    assert state.get("bible:char_sheet:shen").media_id == "new-sheet-uuid"


def test_generate_keyframes_recovers_from_reference_invalid_upload_and_tier3_regen(tmp_path: Path):
    from anime_studio.gflow import ReferenceInvalid
    from anime_studio.keyframes import generate_keyframes
    from anime_studio.schema import Bible, CharacterSpec

    for mode in ("upload", "tier3"):
        sub = tmp_path / mode
        assets_dir = sub / "bible"
        keys_dir = sub / "keys"
        assets_dir.mkdir(parents=True)
        sheet_png = assets_dir / "char_shen_sheet.png"
        if mode == "upload":
            sheet_png.write_bytes(b"png-sheet")
        bible_path = sub / "bible.json"
        bible = Bible(
            story_id="s-1",
            look="fortress",
            palette="amber",
            flow_project_id="proj-1",
            characters=[
                CharacterSpec(
                    id="shen",
                    name="沈砚",
                    appearance="Adult man age 23",
                    canonical_prompt="Adult man age 23 in wool overcoat",
                    sheet_media_id="stale-uuid",
                    sheet_local_path=str(sheet_png),
                )
            ],
        )
        state = StateStore(sub / "state.json")
        plan = ShotPlan(
            title="Ep2",
            language="zh",
            shots=[Shot(id="s01_01", scene=1, order=1, characters=["shen"], keyframe_prompt="standing on wall")],
        )
        gen_calls = []

        class FakeGF:
            def upload_image(self, path: str, *, project=None, collection=None):
                if mode == "upload":
                    return {"flow_media_id": "reuploaded-uuid"}
                raise RuntimeError("upload unavailable")

            def generate_image(self, prompt, **kwargs):
                refs = kwargs.get("reference_images")
                gen_calls.append(refs)
                if refs == ["stale-uuid"]:
                    raise ReferenceInvalid("expired UUID")
                if not refs:
                    return {"flow_media_id": "regen-sheet-uuid", "files": ["/data/outputs/sheet.png"]}
                return {"flow_media_id": "kf-uuid", "files": ["/data/outputs/kf.png"]}

            def download(self, result, dest, index=0):
                Path(dest).write_bytes(b"img-bytes")
                return Path(dest)

        class FakeGemini:
            pass

        monkeypatch_target = "anime_studio.keyframes.score_keyframe"
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                monkeypatch_target,
                lambda *args, **kwargs: {"overall": 8.5, "accept": True, "issues": [], "fix_hint": ""},
            )
            generate_keyframes(
                plan=plan,
                bible=bible,
                keys_dir=keys_dir,
                gf=FakeGF(),
                gemini=FakeGemini(),
                state=state,
                job_id=f"job-{mode}",
                candidates_per_attempt=1,
                bible_path=bible_path,
                assets_dir=assets_dir,
            )
        expected_mid = "reuploaded-uuid" if mode == "upload" else "regen-sheet-uuid"
        assert bible.characters[0].sheet_media_id == expected_mid
        assert [expected_mid] in gen_calls
        assert state.get("kf:s01_01").status == "done"
        saved = json.loads(bible_path.read_text(encoding="utf-8"))
        assert saved["characters"][0]["sheet_media_id"] == expected_mid


def test_animate_shots_recovers_from_reference_invalid_by_reuploading_keyframe(tmp_path: Path):
    from anime_studio.gflow import ReferenceInvalid

    state = StateStore(tmp_path / "state.json")
    state.meta["flow_project_id"] = "proj-1"
    kf = tmp_path / "kf.png"
    kf.write_bytes(b"kf-png")
    state.put("kf:s01_01", AssetRecord(status="done", media_id="stale-kf-uuid", local_path=str(kf)))

    cfg = BudgetConfig(base_model="veo-lite-lp", fallback_model="veo-lite", max_credits=0, takes=1)
    ledger = BudgetLedger(cfg, state)
    video_calls = []
    uploads = []

    class FakeGF:
        def upload_image(self, path: str, *, project=None, collection=None):
            uploads.append((path, project))
            return {"flow_media_id": "fresh-kf-uuid"}

        def generate_video(self, prompt, **kwargs):
            video_calls.append(kwargs.get("initial_frame"))
            if kwargs.get("initial_frame") == "stale-kf-uuid":
                raise ReferenceInvalid("keyframe expired")
            return {"flow_media_id": "vid-ok", "files": ["/data/outputs/v.mp4"]}

        def upscale_video(self, media_id, **kwargs):
            raise RuntimeError("skip")

        def download(self, result, dest, index=0):
            Path(dest).write_bytes(b"mp4")
            return Path(dest)

    class FakeGemini:
        def score_video(self, **kwargs):
            return {"scores": {"identity_stability": 8, "no_morphing": 8, "anatomy": 8, "temporal_stability": 8, "style_match": 8, "intent_match": 8, "cleanliness": 9}, "overall": 8.2, "accept": True, "issues": [], "fix_hint": ""}

    plan = ShotPlan(title="Ep2", language="zh", shots=[Shot(id="s01_01", scene=1, order=1, duration_s=4.0, hero=False, motion_prompt="snow falls")])
    animate_shots(plan=plan, clips_dir=tmp_path / "clips", gf=FakeGF(), gemini=FakeGemini(), state=state, budget=ledger, job_id="j-anim")
    assert uploads == [(str(kf), "proj-1")]
    assert video_calls == ["stale-kf-uuid", "fresh-kf-uuid"]
    assert state.get("kf:s01_01").media_id == "fresh-kf-uuid"
    assert state.get("clip:s01_01").status == "done"


def test_merge_manifest_into_bible_distinct_non_ascii_slugs():
    from anime_studio.director import merge_manifest_into_bible
    from anime_studio.schema import Bible

    bible = Bible(story_id="s-zh", look="fortress", palette="amber")
    manifest = {
        "anime": {
            "characters": [
                {"name": "沈砚", "appearance": "Adult man age 23"},
                {"name": "赵铁山", "appearance": "Adult man age 45"},
            ]
        },
        "scenes": [
            {"location": "东门城楼", "time_of_day": "dawn", "beat": "defense"},
            {"location": "地下指挥部", "time_of_day": "night", "beat": "planning"},
        ],
    }
    bible, changed = merge_manifest_into_bible(manifest, bible)
    assert changed is True
    assert len(bible.characters) == 2
    assert len({c.id for c in bible.characters}) == 2
    assert all(c.id.startswith("char_") for c in bible.characters)
    assert len(bible.locations) == 2
    assert len({loc.id for loc in bible.locations}) == 2
    assert all(loc.id.startswith("loc_") for loc in bible.locations)

    # Second merge is idempotent.
    _, changed_again = merge_manifest_into_bible(manifest, bible)
    assert changed_again is False
    assert len(bible.characters) == 2
    assert len(bible.locations) == 2


def test_setup_props_propagation_and_keyframe_continuity_guards(tmp_path: Path):
    from anime_studio.director import break_down
    from anime_studio.keyframes import _select_ref_spec, _shot_location_setting_mismatch, compose_keyframe_prompt
    from anime_studio.schema import Bible, CharacterSpec, LocationSpec

    class FakeGemini:
        last_backend = "fake"

        def generate_json(self, **kwargs):
            return {
                "scene_music_cues": [{"scene": 1, "cue": "tense strings"}],
                "setup_props": [
                    {"setup_group": "s01_desk_int", "props": ["stack of worn books", "rolled paper map"]},
                ],
                "shots": [
                    {
                        "id": "s01_01", "scene": 1, "order": 1, "duration_s": 4.0, "size": "EWS",
                        "angle": "high", "lens_mm": 24, "camera_move": "slow push",
                        "characters": [], "location": "fortress_radio_tower", "time_of_day": "dusk",
                        "lighting": "slate overcast", "emotion": "ominous", "dialogue": [],
                        "keep_native_audio": True, "hero": False, "cadence": "ones",
                        "transition_in": "cut", "setup_group": "s01_tower_ext",
                        "keyframe_prompt": "exterior city wall under overcast sky",
                        "motion_prompt": "clouds drift", "music_cue": "low drone",
                    },
                    {
                        "id": "s01_02", "scene": 1, "order": 2, "duration_s": 4.0, "size": "INSERT",
                        "angle": "high", "lens_mm": 50, "camera_move": "static",
                        "characters": [], "location": "fortress_radio_tower", "time_of_day": "dusk",
                        "lighting": "warm lamp", "emotion": "focused", "dialogue": [],
                        "keep_native_audio": True, "hero": False, "cadence": "twos",
                        "transition_in": "cut", "setup_group": "s01_desk_int",
                        "props": ["brass telegraph"],
                        "keyframe_prompt": "hands over telegraph desk",
                        "motion_prompt": "key taps", "music_cue": "tick",
                    },
                    {
                        "id": "s01_03", "scene": 1, "order": 3, "duration_s": 4.0, "size": "MCU",
                        "angle": "eye_level", "lens_mm": 50, "camera_move": "static",
                        "characters": ["c1", "c2"], "location": "fortress_radio_tower", "time_of_day": "dusk",
                        "lighting": "warm lamp", "emotion": "urgent", "dialogue": [],
                        "keep_native_audio": True, "hero": False, "cadence": "twos",
                        "transition_in": "cut", "setup_group": "s01_desk_int",
                        "keyframe_prompt": "two officers beside desk",
                        "motion_prompt": "they look down", "music_cue": "pulse",
                    },
                ],
            }

    loc_png = tmp_path / "loc.png"
    prev_png = tmp_path / "s01_02.png"
    c1_png = tmp_path / "c1.png"
    c2_png = tmp_path / "c2.png"
    look_png = tmp_path / "look.png"
    for p in (loc_png, prev_png, c1_png, c2_png, look_png):
        p.write_bytes(b"png")

    bible = Bible(
        story_id="s-cont",
        look="fortress",
        palette="amber",
        look_master_media_id="look-uuid",
        look_master_local_path=str(look_png),
        characters=[
            CharacterSpec(id="c1", name="A", appearance="a", canonical_prompt="A coat", sheet_media_id="c1-uuid", sheet_local_path=str(c1_png)),
            CharacterSpec(id="c2", name="B", appearance="b", canonical_prompt="B coat", sheet_media_id="c2-uuid", sheet_local_path=str(c2_png)),
        ],
        locations=[
            LocationSpec(
                id="fortress_radio_tower",
                name="Radio Tower Room",
                description="Interior wooden radio room with desk and bookshelf",
                key_art_prompt="Interior of a radio room, desk, telegraph, warm lamp",
                media_id="loc-int-uuid",
                local_path=str(loc_png),
            )
        ],
    )
    manifest = {
        "title": "Test",
        "language": "zh",
        "anime": {"format": "episode", "orientation": "landscape", "budget": {"hero_ratio": 0.2}},
        "scenes": [{"scene_number": 1, "title": "Opening", "location": "fortress_radio_tower", "time_of_day": "dusk", "beat": "alert"}],
    }
    plan = break_down(FakeGemini(), manifest, bible)
    s1, s2, s3 = plan.shots
    assert "stack of worn books" in plan.setup_props["s01_desk_int"]
    assert "rolled paper map" in plan.setup_props["s01_desk_int"]
    assert "brass telegraph" in plan.setup_props["s01_desk_int"]
    assert set(plan.props_for_shot(s3)) == {"stack of worn books", "rolled paper map", "brass telegraph"}
    assert set(plan.props_for_shot(s2)) == set(plan.props_for_shot(s3))

    # Round-trip preserves setup_props and shot.props.
    restored = ShotPlan.from_dict(plan.to_dict())
    assert restored.setup_props == plan.setup_props
    assert restored.props_for_shot(restored.shots[2]) == plan.props_for_shot(s3)

    # Exterior shot must not inherit interior location room art; falls back to look master.
    assert _shot_location_setting_mismatch(s1, bible.locations[0]) is True
    assert _shot_location_setting_mismatch(s2, bible.locations[0]) is False
    ladder = ["nano3_i2i_2ref_uuid", "nano3_i2i_1ref_uuid", "nano2_i2i_1ref_uuid"]
    _, ref_uuids_s1, local_refs_s1, _, _, _ = _select_ref_spec(s1, bible, ladder, {})
    assert "loc-int-uuid" not in ref_uuids_s1
    assert ref_uuids_s1 == ["look-uuid"]
    assert all("Location" not in label for label, _ in local_refs_s1)

    # 2-character shot still passes Previous Setup Keyframe into local QC refs.
    _, ref_uuids_s3, local_refs_s3, _, _, _ = _select_ref_spec(
        s3, bible, ladder, {"s01_desk_int": ("prev-uuid", prev_png)}
    )
    assert ref_uuids_s3 == ["c1-uuid", "c2-uuid"]
    assert ("Previous Setup Keyframe", prev_png) in local_refs_s3

    prompt_txt = compose_keyframe_prompt(
        s3,
        bible,
        setup_props=plan.props_for_shot(s3),
        has_prev_setup_ref=True,
    )
    assert "Fixed set props (must remain present and consistently placed): stack of worn books, rolled paper map, brass telegraph." in prompt_txt
    assert "Previous Setup Keyframe reference" in prompt_txt


def test_keyframe_qc_rejects_vanishing_props_and_stays_backward_compatible(tmp_path: Path):
    from anime_studio.qc import compute_keyframe_overall, score_keyframe

    legacy_scores = {"identity": 9, "outfit": 9, "anatomy": 9, "composition": 9, "style": 9, "cleanliness": 9}
    assert compute_keyframe_overall(legacy_scores) == 9.0

    missing_prop_scores = dict(legacy_scores, set_continuity=4.0)
    assert compute_keyframe_overall(missing_prop_scores) == 5.8

    img = tmp_path / "cand.png"
    img.write_bytes(b"png")

    class FakeGemini:
        def __init__(self, scores):
            self._scores = scores

        def score_images(self, **kwargs):
            return {"scores": dict(self._scores), "overall": 9.0, "accept": True, "issues": [], "fix_hint": ""}

    res_legacy = score_keyframe(FakeGemini(legacy_scores), candidate_path=img, ref_images=[], shot_description="s01_01")
    assert res_legacy["overall"] == 9.0
    assert res_legacy["accept"] is True

    res_bad = score_keyframe(FakeGemini(missing_prop_scores), candidate_path=img, ref_images=[], shot_description="s01_03")
    assert res_bad["overall"] == 5.8
    assert res_bad["accept"] is False


def test_animate_chains_last_frame_only_on_same_setup_match_not_size_cut(tmp_path: Path):
    from anime_studio.animate import _should_chain_last_frame, compose_motion_prompt

    s_insert = Shot(id="s01_02", scene=1, order=2, size="INSERT", characters=[], setup_group="s01_desk", transition_in="cut")
    s_mcu_cut = Shot(id="s01_03", scene=1, order=3, size="MCU", characters=["c1"], setup_group="s01_desk", transition_in="cut")
    s_mcu_same = Shot(id="s01_04", scene=1, order=4, size="MCU", characters=["c1"], setup_group="s01_desk", transition_in="cut")
    s_match_diff_size = Shot(id="s01_05", scene=1, order=5, size="CU", characters=["c1"], setup_group="s01_desk", transition_in="match")
    s_other_group = Shot(id="s01_06", scene=1, order=6, size="CU", characters=["c1"], setup_group="s01_hall", transition_in="match")

    assert _should_chain_last_frame(s_insert, s_mcu_cut) is False
    assert _should_chain_last_frame(s_mcu_cut, s_mcu_same) is True
    assert _should_chain_last_frame(s_mcu_same, s_match_diff_size) is True
    assert _should_chain_last_frame(s_match_diff_size, s_other_group) is False

    mp_with_props = compose_motion_prompt(s_mcu_cut, props=["rolled paper map"])
    assert "Keep foreground set props solid and unchanged throughout the shot." in mp_with_props
    mp_no_props = compose_motion_prompt(s_mcu_cut, props=[])
    assert "Keep foreground set props solid and unchanged throughout the shot." not in mp_no_props

    # Integration check inside animate_shots: s01_03 (INSERT->MCU cut) keeps its keyframe;
    # s01_04 (same setup/size/chars) chains s01_03's last frame.
    state = StateStore(tmp_path / "state.json")
    state.meta["flow_project_id"] = "proj-1"
    for sid in ("s01_02", "s01_03", "s01_04"):
        kf = tmp_path / f"{sid}.png"
        kf.write_bytes(b"kf")
        state.put(f"kf:{sid}", AssetRecord(status="done", media_id=f"kf-uuid-{sid}", local_path=str(kf)))

    cfg = BudgetConfig(base_model="veo-lite-lp", fallback_model="veo-lite", max_credits=0, takes=1)
    ledger = BudgetLedger(cfg, state)
    initial_frames: list[tuple[str, str]] = []
    uploads: list[str] = []

    class FakeGF:
        def upload_image(self, path: str, *, project=None, collection=None):
            uploads.append(path)
            return {"flow_media_id": "chained-last-frame-uuid"}

        def generate_video(self, prompt, **kwargs):
            initial_frames.append((kwargs.get("idempotency_key"), kwargs.get("initial_frame")))
            return {"flow_media_id": f"vid-{len(initial_frames)}", "files": ["/data/outputs/v.mp4"]}

        def upscale_video(self, media_id, **kwargs):
            raise RuntimeError("skip")

        def download(self, result, dest, index=0):
            Path(dest).write_bytes(b"mp4")
            return Path(dest)

    class FakeGemini:
        def score_video(self, **kwargs):
            return {
                "scores": {
                    "identity_stability": 8, "no_morphing": 8, "anatomy": 8,
                    "temporal_stability": 8, "style_match": 8, "intent_match": 8, "cleanliness": 9,
                },
                "overall": 8.2, "accept": True, "issues": [], "fix_hint": "",
            }

    def fake_extract(clip_path: Path, dst_png: Path, ffmpeg: str) -> Path | None:
        dst_png.write_bytes(f"last-of-{clip_path.stem}".encode("utf-8"))
        return dst_png

    plan = ShotPlan(
        title="Chain Test",
        language="zh",
        setup_props={"s01_desk": ["rolled paper map"]},
        shots=[s_insert, s_mcu_cut, s_mcu_same],
    )
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("anime_studio.animate._extract_last_frame", fake_extract)
        animate_shots(
            plan=plan,
            clips_dir=tmp_path / "clips",
            gf=FakeGF(),
            gemini=FakeGemini(),
            state=state,
            budget=ledger,
            job_id="j-chain",
            ffmpeg="ffmpeg",
            capabilities={"recommendations": {"base_video_model": "veo-lite-lp", "i2v_input_kind": "uuid", "upscale_1080p": False}},
        )

    assert [f for _, f in initial_frames] == ["kf-uuid-s01_02", "kf-uuid-s01_03", "chained-last-frame-uuid"]
    assert len(uploads) == 1
    assert uploads[0].endswith("s01_04_chain_start.png")





