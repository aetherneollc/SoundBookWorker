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
