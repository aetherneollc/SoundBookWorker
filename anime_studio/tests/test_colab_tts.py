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
        session="s1",
        high_mem=True,
        keep=False,
        timeout_s=0,
        env_vars={"FOO": "BAR"},
    )
    assert cmd == [
        "colab", "run", "--gpu", "L4", "--timeout", "0.0",
        "-s", "s1", "--high-mem", "--env", "FOO=BAR", "job.py",
    ]
    with pytest.raises(ValueError, match="Unsupported Colab GPU"):
        build_colab_run_command(Path("job.py"), gpu="RTX9999", cli_path="colab")

    src = build_remote_indextts_script()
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
    assert [c[1] for c in res["commands"]] == ["new", "upload", "exec", "download", "stop"]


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
