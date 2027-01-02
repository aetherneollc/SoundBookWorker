"""Unit tests for Colab IndexTTS-2.5 bundle export/import and notebook validity."""
from __future__ import annotations

import ast
import json
import subprocess
import zipfile
from pathlib import Path

import imageio_ffmpeg
import pytest

from anime_studio.colab_tts import export_tts_bundle, import_tts_bundle
from anime_studio.dialogue import _load_chosen_engine


def _make_wav(path: Path, *, duration_s: float = 0.6, sr: int = 22050) -> Path:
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


def test_export_import_bundle_roundtrip(tmp_path: Path) -> None:
    out_dir = tmp_path / "pilot"
    (out_dir / "voice").mkdir(parents=True)
    ref_lx = _make_wav(out_dir / "voice" / "ref_lx.wav")
    ref_lc = _make_wav(out_dir / "voice" / "ref_lc.wav")

    plan = {
        "title": "test",
        "shots": [
            {
                "id": "s01_01",
                "scene": 1,
                "size": "WS",
                "duration_s": 4.0,
                "native_dialogue": False,
                "dialogue": [
                    {"speaker": "lin_xia", "text": "<breath> 你好世界。", "style": "warm, soft", "vo": True}
                ],
            },
            {
                "id": "s02_01",
                "scene": 2,
                "size": "CU",
                "duration_s": 4.0,
                "native_dialogue": True,
                "dialogue": [
                    {"speaker": "lin_xia", "text": "原生保留句。", "style": "calm", "vo": False}
                ],
            },
            {
                "id": "s02_02",
                "scene": 2,
                "size": "CU",
                "duration_s": 4.0,
                "native_dialogue": True,
                "dialogue": [
                    {"speaker": "lu_chuan", "text": "<sigh> 需要重配。", "style": "sad", "vo": False}
                ],
            },
        ],
    }
    (out_dir / "plan.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")

    vr = {
        "engine": "indextts",
        "speaker_refs": {"lin_xia": str(ref_lx), "lu_chuan": str(ref_lc)},
        "lines": [
            {"shot_id": "s02_01", "kind": "native", "decision": "keep"},
            {"shot_id": "s02_02", "kind": "native", "decision": "redub"},
        ],
    }
    (out_dir / "voice_report.json").write_text(json.dumps(vr, ensure_ascii=False), encoding="utf-8")

    bundle_zip = tmp_path / "bundle.zip"
    exp = export_tts_bundle(out_dir, bundle_zip)
    assert exp["job_count"] == 2
    assert exp["missing_refs"] == []
    assert exp["target_filenames"] == [
        "s01_01_00.indextts.a1.raw.wav",
        "s02_02_00.indextts.raw.wav",
    ]

    with zipfile.ZipFile(bundle_zip, "r") as zf:
        names = set(zf.namelist())
        assert "jobs.json" in names
        assert "refs/lin_xia.wav" in names
        assert "refs/lu_chuan.wav" in names
        jobs = json.loads(zf.read("jobs.json").decode("utf-8"))
        assert jobs["jobs"][0]["clean_text"] == "你好世界。"
        assert jobs["jobs"][1]["clean_text"] == "需要重配。"

    # Build synthetic Colab output ZIP
    synth1 = _make_wav(tmp_path / "s01.wav", duration_s=0.5, sr=22050)
    synth2 = _make_wav(tmp_path / "s02.wav", duration_s=0.5, sr=22050)
    out_zip = tmp_path / "tts_outputs.zip"
    with zipfile.ZipFile(out_zip, "w") as zf:
        zf.write(synth1, arcname="outputs/s01_01_00.indextts.a1.raw.wav")
        zf.write(synth2, arcname="outputs/s02_02_00.indextts.raw.wav")
        zf.write(ref_lx, arcname="refs/should_ignore.wav")

    imp_dir = tmp_path / "import_out"
    imp = import_tts_bundle(out_zip, imp_dir)
    assert imp["imported_count"] == 2
    assert imp["skipped"] == ["refs/should_ignore.wav"]

    for fn in ("s01_01_00.indextts.a1.raw.wav", "s02_02_00.indextts.raw.wav"):
        wav_p = imp_dir / "voice" / fn
        assert wav_p.is_file() and wav_p.stat().st_size > 1000
        ff = imageio_ffmpeg.get_ffmpeg_exe()
        pr = subprocess.run([ff, "-i", str(wav_p)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        assert "48000 Hz" in pr.stderr and "stereo" in pr.stderr


def test_load_chosen_engine_accepts_local_indextts(tmp_path: Path) -> None:
    (tmp_path / "voice_engine.json").write_text(json.dumps({"engine": "local_indextts"}), encoding="utf-8")
    assert _load_chosen_engine(tmp_path, None) == "local_indextts"


def test_colab_notebook_valid_json_and_python_syntax() -> None:
    nb_path = Path(__file__).resolve().parents[2] / "colab" / "indextts_colab.ipynb"
    assert nb_path.is_file()
    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    assert nb["nbformat"] == 4
    assert nb["metadata"].get("accelerator") == "GPU"
    code_cells = [c for c in nb["cells"] if c.get("cell_type") == "code"]
    assert len(code_cells) >= 4
    for cell in code_cells:
        raw = "".join(cell.get("source") or [])
        cleaned = "\n".join(
            "" if line.lstrip().startswith(("!", "%")) else line
            for line in raw.splitlines()
        )
        tree = ast.parse(cleaned, filename=f"cell:{cell.get('id')}")
        # Also validate embedded batch_code string if present in synth cell.
        if cell.get("id") == "synth-cell":
            for node in ast.walk(tree):
                if isinstance(node, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id == "batch_code" for t in node.targets
                ):
                    code_str = ast.literal_eval(node.value)
                    ast.parse(code_str, filename="batch_infer.py")


def test_colab_env_audit_reports_booleans_without_leaking_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    from anime_studio.colab_api import colab_env_audit

    secret_val = "TOP_SECRET_TOKEN_XYZ_987654"
    monkeypatch.setenv("GFLOW_MCP_TOKEN", secret_val)
    monkeypatch.setenv("GEMINI_API_KEY", "AQ.fake_gemini_secret_12345")
    monkeypatch.setattr("anime_studio.colab_api.find_colab_cli", lambda: "C:/fake/colab.exe")
    monkeypatch.setattr(
        "anime_studio.colab_api._probe_colab_identity",
        lambda exe: {"version": "Version: 0.8.1"},
    )
    audit = colab_env_audit()
    raw = json.dumps(audit)
    assert secret_val not in raw
    assert "AQ.fake_gemini_secret_12345" not in raw
    assert audit["colab_cli_installed"] is True
    assert audit["local_env_present"]["GFLOW_MCP_TOKEN"] is True
    assert audit["local_env_present"]["GEMINI_API_KEY"] is True
    assert audit["missing_required_local_env"] == []
    assert audit["google_drive_required"] is False
    assert audit["colab_secrets_required"] is False


def test_build_colab_run_command_and_remote_script_syntax() -> None:
    from anime_studio.colab_api import build_colab_run_command, build_remote_indextts_script

    cmd = build_colab_run_command(
        Path("job.py"),
        gpu="l4",
        cli_path="colab",
        auth_mode="adc",
        session="s1",
        high_mem=True,
        keep=False,
        timeout_s=0,
        env_vars={"FOO": "BAR"},
    )
    assert cmd == [
        "colab", "--auth", "adc", "run", "--gpu", "L4", "--timeout", "0.0",
        "-s", "s1", "--high-mem", "--env", "FOO=BAR", "job.py",
    ]
    with pytest.raises(ValueError, match="Unsupported Colab GPU"):
        build_colab_run_command(Path("job.py"), gpu="RTX9999", cli_path="colab")

    src = build_remote_indextts_script()
    assert src.isascii()
    assert "snapshot_download" in src
    assert '["hf", "download"' not in src
    assert "use_qwen_emo" in src
    assert "is_bf16_supported" in src
    assert "HF_HUB_DISABLE_IMPLICIT_TOKEN" in src
    assert "google.colab" not in src
    assert "drive.mount" not in src
    assert "userdata" not in src
    tree = ast.parse(src, filename="remote_indextts.py")
    # Also validate inner batch_infer.py string written by batch_py.write_text(...).
    found_inner = False
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "write_text"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "batch_py"
        ):
            inner_src = ast.literal_eval(node.args[0])
            ast.parse(inner_src, filename="batch_infer.py")
            found_inner = True
    assert found_inner is True


def test_run_colab_tts_via_api_dry_run_exports_without_subprocess(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from anime_studio.colab_api import run_colab_tts_via_api

    out_dir = tmp_path / "pilot"
    (out_dir / "voice_refs").mkdir(parents=True)
    _make_wav(out_dir / "voice_refs" / "lin_xia.wav")
    plan = {
        "title": "dry",
        "language": "zh",
        "shots": [
            {
                "id": "s01_01",
                "scene": 1,
                "size": "WS",
                "duration_s": 4.0,
                "native_dialogue": False,
                "dialogue": [{"speaker": "lin_xia", "text": "测试干跑。", "style": "calm"}],
            }
        ],
    }
    (out_dir / "plan.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")

    def boom(*args, **kwargs):
        raise AssertionError("subprocess.run must not be called in dry_run")

    monkeypatch.setattr("anime_studio.colab_api.subprocess.run", boom)
    res = run_colab_tts_via_api(out_dir=out_dir, gpu="T4", dry_run=True, cli_path="colab")
    assert res["ok"] is True
    assert res["dry_run"] is True
    assert res["bundle"]["job_count"] == 1
    assert Path(res["script_path"]).is_file()
    assert Path(res["bundle"]["zip_path"]).is_file()
    assert [c[3] for c in res["commands"]] == ["new", "upload", "exec", "download", "stop"]
    exec_cmd = res["commands"][2]
    assert "--timeout" in exec_cmd and exec_cmd[exec_cmd.index("--timeout") + 1] == "0"


def test_switch_colab_account_dry_run_and_logout(monkeypatch: pytest.MonkeyPatch) -> None:
    from anime_studio.colab_api import switch_colab_account

    dry = switch_colab_account(target_email="hero@aetherneo.com", dry_run=True, cli_path="colab")
    assert dry["ok"] is True
    assert dry["would_run"] == ["colab", "logout"]

    calls = []

    class FakeProc:
        returncode = 0
        stdout = "Signed out."
        stderr = ""

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return FakeProc()

    monkeypatch.setattr("anime_studio.colab_api.subprocess.run", fake_run)
    live = switch_colab_account(target_email="hero@aetherneo.com", dry_run=False, cli_path="colab")
    assert live["ok"] is True
    assert calls == [["colab", "logout"]]
    with pytest.raises(ValueError, match="Invalid target_email"):
        switch_colab_account(target_email="not-an-email", dry_run=True, cli_path="colab")


def test_resolve_colab_auth_args_and_api_ready(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from anime_studio.colab_api import colab_api_ready, resolve_colab_auth_args

    cred = tmp_path / "adc.json"
    cred.write_text("{}", encoding="utf-8")
    monkeypatch.setattr("anime_studio.colab_api.find_colab_cli", lambda: "colab")
    monkeypatch.delenv("ANIME_COLAB_AUTH", raising=False)
    monkeypatch.delenv("ANIME_COLAB_TTS", raising=False)
    monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)
    assert resolve_colab_auth_args() == ["--auth", "oauth2"]
    assert colab_api_ready() is False

    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(cred))
    assert resolve_colab_auth_args() == ["--auth", "adc"]
    assert colab_api_ready() is True

    monkeypatch.setenv("ANIME_COLAB_TTS", "0")
    assert colab_api_ready() is False


def test_export_colab_adc_secret_scope_gate_and_no_leak(tmp_path: Path) -> None:
    from anime_studio.colab_api import REQUIRED_COLAB_SCOPE, export_colab_adc_secret

    out_file = tmp_path / "colab_adc.json"
    missing_scope_tok = json.dumps({
        "client_id": "cid-123",
        "client_secret": "csec-TOPSECRET",
        "refresh_token": "rtok-TOPSECRET",
        "scopes": ["openid", "https://www.googleapis.com/auth/cloud-platform"],
    })
    res_bad = export_colab_adc_secret(out_path=out_file, raw_token_json=missing_scope_tok)
    assert res_bad["ok"] is False
    assert res_bad["error"] == "missing_colaboratory_scope"
    assert REQUIRED_COLAB_SCOPE in res_bad["missing_scopes"]
    assert not out_file.exists()
    assert "TOPSECRET" not in json.dumps(res_bad)

    good_tok = json.dumps({
        "client_id": "cid-123",
        "client_secret": "csec-TOPSECRET",
        "refresh_token": "rtok-TOPSECRET",
        "scopes": ["openid", REQUIRED_COLAB_SCOPE],
    })
    res_ok = export_colab_adc_secret(out_path=out_file, raw_token_json=good_tok)
    assert res_ok["ok"] is True
    assert res_ok["has_colaboratory_scope"] is True
    assert "TOPSECRET" not in json.dumps(res_ok)
    saved = json.loads(out_file.read_text(encoding="utf-8"))
    assert saved["type"] == "authorized_user"
    assert saved["refresh_token"] == "rtok-TOPSECRET"


def test_run_colab_tts_batch_jobs_cleans_up_and_dialogue_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from anime_studio.colab_api import run_colab_tts_batch_jobs
    from anime_studio.dialogue import _run_local_indextts_batch

    ff = imageio_ffmpeg.get_ffmpeg_exe()
    ref = _make_wav(tmp_path / "ref.wav", duration_s=0.5)
    raw_out = tmp_path / "out.wav"
    synth_src = _make_wav(tmp_path / "synth.wav", duration_s=0.5, sr=22050)
    calls: list[list[str]] = []

    class FakeProc:
        def __init__(self, rc: int = 0, out: str = "", err: str = ""):
            self.returncode = rc
            self.stdout = out
            self.stderr = err

    orig_run = subprocess.run

    def fake_run(cmd, **kwargs):
        if cmd[0] == ff:
            return orig_run(cmd, **kwargs)
        calls.append(list(cmd))
        verb = cmd[3]
        if verb == "download":
            dst_zip = Path(cmd[-1])
            with zipfile.ZipFile(dst_zip, "w") as zf:
                zf.write(synth_src, arcname="outputs/nat_s01_01_0.wav")
        return FakeProc(0)

    monkeypatch.setattr("anime_studio.colab_api.subprocess.run", fake_run)
    jobs = [{"id": "nat:s01_01:0", "text": "你好。", "ref_wav": str(ref), "raw_out": str(raw_out), "lang": "zh"}]
    res = run_colab_tts_batch_jobs(jobs, lang="zh", ffmpeg=ff, gpu="T4", cli_path="colab", auth_mode="adc")
    assert res == {"nat:s01_01:0": (True, "indextts-2.5-colab-t4")}
    assert [c[3] for c in calls] == ["new", "upload", "exec", "download", "stop"]
    exec_cmd = calls[2]
    assert "--timeout" in exec_cmd and exec_cmd[exec_cmd.index("--timeout") + 1] == "0"
    assert raw_out.is_file() and raw_out.stat().st_size > 1000

    # Verify stop ALWAYS runs even if exec fails.
    calls.clear()

    def fake_fail_exec(cmd, **kwargs):
        calls.append(list(cmd))
        return FakeProc(1 if cmd[3] == "exec" else 0, err="boom")

    monkeypatch.setattr("anime_studio.colab_api.subprocess.run", fake_fail_exec)
    res_fail = run_colab_tts_batch_jobs(jobs, lang="zh", ffmpeg=ff, gpu="T4", cli_path="colab", auth_mode="adc")
    assert res_fail["nat:s01_01:0"][0] is False
    assert [c[3] for c in calls] == ["new", "upload", "exec", "stop"]

    # Verify dialogue._run_local_indextts_batch uses Colab offload when ready and returns cleanly.
    monkeypatch.setattr("anime_studio.colab_api.colab_api_ready", lambda: True)
    monkeypatch.setattr(
        "anime_studio.colab_api.run_colab_tts_batch_jobs",
        lambda *a, **kw: {"nat:s01_01:0": (True, "indextts-2.5-colab-t4")},
    )
    dlg_res = _run_local_indextts_batch(jobs, lang="zh", ffmpeg=ff)
    assert dlg_res == {"nat:s01_01:0": (True, "indextts-2.5-colab-t4")}


def test_remote_render_job_script_and_dry_run_redacts_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from anime_studio.colab_api import build_remote_render_job_script, run_colab_render_job_via_api

    src = build_remote_render_job_script(job_id="job-123", state_r2="anime_jobs/job-123", callback=True)
    assert src.isascii()
    assert "snapshot_download" in src
    assert '["hf", "download"' not in src
    assert "drive.mount" not in src
    assert "userdata" not in src
    ast.parse(src, filename="remote_render_job.py")

    manifest = tmp_path / "manifest.json"
    manifest.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("GFLOW_MCP_TOKEN", "SUPER_SECRET_GFLOW_TOKEN")
    monkeypatch.setenv("GEMINI_API_KEY", "SUPER_SECRET_GEMINI_KEY")
    res = run_colab_render_job_via_api(
        job_id="job-123",
        manifest_path=manifest,
        out_mp4=tmp_path / "out.mp4",
        gpu="L4",
        dry_run=True,
        cli_path="colab",
        auth_mode="adc",
    )
    assert res["ok"] is True
    assert res["dry_run"] is True
    dumped = json.dumps(res)
    assert "SUPER_SECRET_GFLOW_TOKEN" not in dumped
    assert "SUPER_SECRET_GEMINI_KEY" not in dumped
    assert "GFLOW_MCP_TOKEN=[REDACTED]" in dumped
    assert "GEMINI_API_KEY=[REDACTED]" in dumped
    exec_cmd = res["commands"][2]
    assert exec_cmd[3] == "exec"
    assert "--timeout" in exec_cmd and exec_cmd[exec_cmd.index("--timeout") + 1] == "0"
