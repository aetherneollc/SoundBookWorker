"""Account-agnostic Google Colab API dispatcher (`google-colab-cli`) and migration helpers.

All durable assets live in Cloudflare R2 (`ssw-assets`) rather than Google Drive or
single-account Colab Secrets, so switching Colab accounts (e.g. ``hero141to@gmail.com``
-> ``hero@aetherneo.com`` on 2027-12-21) only requires re-authenticating the local CLI.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Any

from .colab_tts import export_tts_bundle, import_tts_bundle
from .config import get_setting

SUPPORTED_GPUS = ("T4", "L4", "G4", "A100", "H100")

REQUIRED_LOCAL_ENV_KEYS = (
    "GFLOW_MCP_TOKEN",
    "GEMINI_API_KEY",
)

OPTIONAL_LOCAL_ENV_KEYS = (
    "GFLOW_MCP_URL",
    "FAL_KEY",
    "MODELHUB_BASE_URL",
    "MODELHUB_API_KEY",
    "R2_ENDPOINT",
    "R2_BUCKET",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "R2_ACCESS_KEY_ID",
    "R2_SECRET_ACCESS_KEY",
    "CALLBACK_URL",
    "CALLBACK_TOKEN",
)


def find_colab_cli() -> str | None:
    """Locate the installed ``google-colab-cli`` executable on Windows/POSIX."""
    found = shutil.which("colab")
    if found:
        return found
    home = Path.home()
    for cand in (
        home / ".local" / "bin" / "colab.exe",
        home / ".local" / "bin" / "colab",
    ):
        if cand.is_file():
            return str(cand)
    return None


def _normalize_gpu(gpu: str) -> str:
    val = str(gpu or "T4").strip().upper()
    if val not in SUPPORTED_GPUS:
        raise ValueError(f"Unsupported Colab GPU {gpu!r}; expected one of {SUPPORTED_GPUS}")
    return val


def build_colab_run_command(
    script_path: Path,
    *,
    gpu: str = "T4",
    cli_path: str | None = None,
    session: str | None = None,
    high_mem: bool = False,
    keep: bool = False,
    timeout_s: float = 0.0,
    env_vars: dict[str, str] | None = None,
    extra_args: list[str] | None = None,
) -> list[str]:
    """Build a ``colab run`` invocation using exact flags from ``google-colab-cli`` 0.8.x."""
    exe = cli_path or find_colab_cli() or "colab"
    cmd: list[str] = [exe, "run", "--gpu", _normalize_gpu(gpu), "--timeout", str(float(timeout_s))]
    if session:
        cmd.extend(["-s", session])
    if high_mem:
        cmd.append("--high-mem")
    if keep:
        cmd.append("--keep")
    for k, v in (env_vars or {}).items():
        cmd.extend(["--env", f"{k}={v}"])
    cmd.append(str(script_path))
    if extra_args:
        cmd.extend(extra_args)
    return cmd


def _probe_colab_identity(exe: str) -> dict[str, Any]:
    """Best-effort read-only check of cached Colab CLI version (never triggers browser OAuth)."""
    info: dict[str, Any] = {"version": None, "keyring_hint": "Windows Credential Manager: google-colab-cli / oauth_token"}
    try:
        proc = subprocess.run(
            [exe, "version"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=15,
        )
        if proc.returncode == 0:
            info["version"] = (proc.stdout or proc.stderr).strip().splitlines()[0]
    except Exception as exc:
        info["version_error"] = str(exc)[:200]
    return info


def colab_env_audit() -> dict[str, Any]:
    """Audit local Colab API & R2/Flow readiness. Never returns or logs secret values."""
    exe = find_colab_cli()
    env_present: dict[str, bool] = {}
    for k in REQUIRED_LOCAL_ENV_KEYS + OPTIONAL_LOCAL_ENV_KEYS:
        env_present[k] = bool(get_setting(k, ""))

    r2_ak = env_present["AWS_ACCESS_KEY_ID"] or env_present["R2_ACCESS_KEY_ID"]
    r2_sk = env_present["AWS_SECRET_ACCESS_KEY"] or env_present["R2_SECRET_ACCESS_KEY"]
    r2_ready = bool(env_present["R2_ENDPOINT"] and env_present["R2_BUCKET"] and r2_ak and r2_sk)
    missing_required = [k for k in REQUIRED_LOCAL_ENV_KEYS if not env_present[k]]

    cli_info = _probe_colab_identity(exe) if exe else {"version": None}
    return {
        "colab_cli_path": exe,
        "colab_cli_installed": bool(exe),
        "colab_cli_version": cli_info.get("version"),
        "credential_store": "OS keyring (Windows Credential Manager: google-colab-cli / oauth_token)",
        "auth_verify_command": f'"{exe or "colab"}" whoami',
        "auth_login_command": f'"{exe or "colab"}" --auth=oauth2 sessions',
        "usage_command": f'"{exe or "colab"}" usage',
        "local_env_present": env_present,
        "missing_required_local_env": missing_required,
        "r2_ready_for_remote_jobs": r2_ready,
        "google_drive_required": False,
        "colab_secrets_required": False,
        "migration_plan": account_migration_plan(),
    }


def account_migration_plan(
    *,
    current_email: str = "hero141to@gmail.com",
    target_email: str = "hero@aetherneo.com",
    cutoff_date: str = "2027-12-21",
) -> dict[str, Any]:
    """Return the exact zero-data-loss migration checklist between Google accounts."""
    exe = find_colab_cli() or "colab"
    return {
        "current_email": current_email,
        "target_email": target_email,
        "cutoff_date": cutoff_date,
        "zero_migration_assets": [
            "Cloudflare R2 ssw-assets/anime/<story_id>/bible.json",
            "Cloudflare R2 ssw-assets/anime/<story_id>/bible/*.png",
            "Cloudflare R2 ssw-assets/anime/<story_id>/voice_refs/*.wav",
            "Cloudflare R2 ssw-assets/anime_jobs/<job_id>/state.json",
            "Cloudflare R2 ssw-assets/renders/<job_id>/output.mp4",
        ],
        "keep_disabled": [
            "CACHE_WEIGHTS_TO_DRIVE=False",
            "INPUT_MODE!='drive'",
            "Avoid storing production keys exclusively inside single-account Colab Secrets",
        ],
        "switch_steps": [
            f"1. python -m anime_studio colab-switch --to {target_email}",
            f'2. "{exe}" --auth=oauth2 sessions  # approve OAuth in browser as {target_email}',
            f'3. "{exe}" whoami  # verify active email == {target_email}',
            "4. (If Flow Ultra also moves) re-run `gflow auth login --browser chrome` as the new account; "
            "stale Flow media_ids auto-refresh from R2 PNGs via ReferenceInvalid recovery.",
        ],
    }


def switch_colab_account(
    *,
    target_email: str,
    dry_run: bool = False,
    cli_path: str | None = None,
) -> dict[str, Any]:
    """Clear the cached local Colab OAuth2 token and print next login steps for ``target_email``."""
    email = str(target_email or "").strip()
    if not email or "@" not in email:
        raise ValueError(f"Invalid target_email: {target_email!r}")
    exe = cli_path or find_colab_cli()
    plan = account_migration_plan(target_email=email)
    if not exe:
        return {
            "ok": False,
            "dry_run": dry_run,
            "target_email": email,
            "error": "google-colab-cli not installed. Run: uv tool install google-colab-cli",
            "next_steps": plan["switch_steps"],
        }

    cmd = [exe, "logout"]
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "target_email": email,
            "would_run": cmd,
            "next_steps": plan["switch_steps"],
        }

    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=30,
    )
    return {
        "ok": proc.returncode == 0,
        "dry_run": False,
        "target_email": email,
        "returncode": proc.returncode,
        "stdout": (proc.stdout or "").strip()[:500],
        "stderr": (proc.stderr or "").strip()[:500],
        "next_steps": [
            f'"{exe}" --auth=oauth2 sessions',
            f'"{exe}" whoami',
            "If Flow Ultra also migrated: gflow auth login --browser chrome",
        ],
    }


def build_remote_indextts_script(
    *,
    model_repo: str = "IndexTeam/IndexTTS-2.5",
    bundle_remote: str = "/content/tts_bundle.zip",
    output_remote: str = "/content/tts_outputs.zip",
    use_emo_text: bool = True,
    emo_alpha: float = 0.8,
    fp16: bool = True,
) -> str:
    """Return a self-contained remote Colab GPU script (zero Google Drive, zero Colab Secrets)."""
    cfg = json.dumps(
        {
            "model_repo": model_repo,
            "bundle_remote": bundle_remote,
            "output_remote": output_remote,
            "use_emo_text": bool(use_emo_text),
            "emo_alpha": float(emo_alpha),
            "fp16": bool(fp16),
        },
        ensure_ascii=False,
    )
    return (
        '"""Self-contained Colab GPU batch synthesis for IndexTTS-2.5 (zero Drive / zero Secrets)."""\n'
        "import inspect\n"
        "import json\n"
        "import os\n"
        "import shutil\n"
        "import subprocess\n"
        "import zipfile\n"
        "from pathlib import Path\n"
        "\n"
        f"CFG = json.loads({cfg!r})\n"
        "\n"
        "def main() -> None:\n"
        "    gpu = subprocess.run(\n"
        '        ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],\n'
        "        capture_output=True,\n"
        "        text=True,\n"
        "        check=False,\n"
        "    )\n"
        "    if gpu.returncode != 0:\n"
        '        raise RuntimeError("No GPU detected on Colab runtime.")\n'
        '    print("[colab-tts] GPU:", gpu.stdout.strip(), flush=True)\n'
        "\n"
        '    bundle_zip = Path(CFG["bundle_remote"])\n'
        '    output_zip = Path(CFG["output_remote"])\n'
        "    if not bundle_zip.is_file():\n"
        '        raise FileNotFoundError(f"Missing uploaded bundle: {bundle_zip}")\n'
        "\n"
        '    work = Path("/content/anime_tts_work")\n'
        '    in_dir = work / "in"\n'
        '    out_dir = work / "out"\n'
        "    shutil.rmtree(work, ignore_errors=True)\n"
        "    in_dir.mkdir(parents=True, exist_ok=True)\n"
        "    out_dir.mkdir(parents=True, exist_ok=True)\n"
        '    with zipfile.ZipFile(bundle_zip, "r") as zf:\n'
        "        zf.extractall(in_dir)\n"
        "\n"
        '    spec = json.loads((in_dir / "jobs.json").read_text(encoding="utf-8"))\n'
        '    repo_dir = Path("/content/index-tts")\n'
        "    if not repo_dir.exists():\n"
        '        env = dict(os.environ, GIT_LFS_SKIP_SMUDGE="1")\n'
        "        subprocess.run(\n"
        '            ["git", "clone", "--depth", "1", "https://github.com/index-tts/index-tts.git", str(repo_dir)],\n'
        "            env=env,\n"
        "            check=True,\n"
        "        )\n"
        "\n"
        '    subprocess.run(["pip", "install", "-q", "-U", "uv", "huggingface-hub"], check=True)\n'
        '    rc = subprocess.run(["uv", "sync", "--all-extras"], cwd=str(repo_dir), check=False)\n'
        "    if rc.returncode != 0:\n"
        '        subprocess.run(["pip", "install", "-q", "-e", str(repo_dir)], check=False)\n'
        "\n"
        '    ckpt_dir = repo_dir / "checkpoints"\n'
        "    ckpt_dir.mkdir(parents=True, exist_ok=True)\n"
        '    if not (ckpt_dir / "config.yaml").is_file():\n'
        '        subprocess.run(["hf", "download", CFG["model_repo"], f"--local-dir={ckpt_dir}"], check=True)\n'
        "\n"
        '    batch_py = work / "batch_infer.py"\n'
        "    batch_py.write_text(\n"
        '        "import inspect, json, sys\\n"\n'
        '        "from pathlib import Path\\n"\n'
        '        "cfg = json.loads(Path(sys.argv[1]).read_text(encoding=\'utf-8\'))\\n"\n'
        '        "in_dir = Path(sys.argv[2])\\n"\n'
        '        "out_dir = Path(sys.argv[3])\\n"\n'
        '        "spec = json.loads((in_dir / \'jobs.json\').read_text(encoding=\'utf-8\'))\\n"\n'
        '        "try:\\n"\n'
        '        "    from indextts.infer_v2_5 import IndexTTS2\\n"\n'
        '        "except Exception:\\n"\n'
        '        "    from indextts.infer_v2 import IndexTTS2\\n"\n'
        '        "init_p = inspect.signature(IndexTTS2.__init__).parameters\\n"\n'
        '        "kw_init = {\'cfg_path\': \'checkpoints/config.yaml\', \'model_dir\': \'checkpoints\'}\\n"\n'
        '        "if cfg[\'fp16\'] and \'use_fp16\' in init_p: kw_init[\'use_fp16\'] = True\\n"\n'
        '        "elif cfg[\'fp16\'] and \'use_bf16\' in init_p: kw_init[\'use_bf16\'] = True\\n"\n'
        '        "if \'use_cuda_kernel\' in init_p: kw_init[\'use_cuda_kernel\'] = False\\n"\n'
        '        "tts = IndexTTS2(**kw_init)\\n"\n'
        '        "inf_p = inspect.signature(tts.infer).parameters\\n"\n'
        '        "for j in spec.get(\'jobs\') or []:\\n"\n'
        '        "    ref = in_dir / j[\'ref_path\']\\n"\n'
        '        "    dst = out_dir / j[\'target_filename\']\\n"\n'
        '        "    if not ref.is_file(): continue\\n"\n'
        '        "    kw = {\'spk_audio_prompt\': str(ref), \'text\': j.get(\'clean_text\') or j[\'text\'], \'output_path\': str(dst)}\\n"\n'
        '        "    if \'emo_alpha\' in inf_p: kw[\'emo_alpha\'] = cfg[\'emo_alpha\']\\n"\n'
        '        "    emo = (j.get(\'emotion_prompt\') or \'\').strip()\\n"\n'
        '        "    if cfg[\'use_emo_text\'] and emo and \'use_emo_text\' in inf_p: kw[\'use_emo_text\'] = True\\n"\n'
        '        "    if cfg[\'use_emo_text\'] and emo and \'emo_text\' in inf_p: kw[\'emo_text\'] = emo\\n"\n'
        '        "    if \'lang\' in inf_p: kw[\'lang\'] = j.get(\'lang\') or spec.get(\'language\') or \'zh\'\\n"\n'
        '        "    if \'use_random\' in inf_p: kw[\'use_random\'] = False\\n"\n'
        '        "    tts.infer(**kw)\\n",\n'
        '        encoding="utf-8",\n'
        "    )\n"
        '    cfg_json = work / "cfg.json"\n'
        '    cfg_json.write_text(json.dumps(CFG, ensure_ascii=False), encoding="utf-8")\n'
        '    uv_exe = shutil.which("uv")\n'
        "    cmd = (\n"
        '        [uv_exe, "run", "python", "-u", str(batch_py), str(cfg_json), str(in_dir), str(out_dir)]\n'
        '        if (uv_exe and (repo_dir / ".venv").exists())\n'
        '        else ["python", "-u", str(batch_py), str(cfg_json), str(in_dir), str(out_dir)]\n'
        "    )\n"
        "    subprocess.run(cmd, cwd=str(repo_dir), check=True)\n"
        "\n"
        '    with zipfile.ZipFile(output_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:\n'
        '        for wav in sorted(out_dir.glob("*.wav")):\n'
        '            zf.write(wav, arcname=f"outputs/{wav.name}")\n'
        '    print(f"[colab-tts] wrote {output_zip} ({output_zip.stat().st_size} bytes)", flush=True)\n'
        "\n"
        'if __name__ == "__main__":\n'
        "    main()\n"
    )


def run_colab_tts_via_api(
    *,
    out_dir: Path,
    gpu: str = "T4",
    model_repo: str = "IndexTeam/IndexTTS-2.5",
    dry_run: bool = False,
    include_all_native: bool = False,
    cli_path: str | None = None,
) -> dict[str, Any]:
    """Export pending lines, synthesize on a remote Colab GPU via ``google-colab-cli``, and import WAVs."""
    out_dir = Path(out_dir)
    gpu_norm = _normalize_gpu(gpu)
    exe = cli_path or find_colab_cli() or "colab"

    work_dir = out_dir / "colab_api"
    work_dir.mkdir(parents=True, exist_ok=True)
    bundle_zip = work_dir / "tts_bundle.zip"
    outputs_zip = work_dir / "tts_outputs.zip"
    script_path = work_dir / "remote_indextts.py"
    session_name = f"anime-tts-{uuid.uuid4().hex[:6]}"

    exported = export_tts_bundle(
        out_dir,
        bundle_zip,
        include_all_native=include_all_native,
    )
    script_src = build_remote_indextts_script(model_repo=model_repo)
    script_path.write_text(script_src, encoding="utf-8")

    steps = [
        [exe, "new", "-s", session_name, "--gpu", gpu_norm],
        [exe, "upload", "-s", session_name, str(bundle_zip), "/content/tts_bundle.zip"],
        [exe, "exec", "-s", session_name, "-f", str(script_path)],
        [exe, "download", "-s", session_name, "/content/tts_outputs.zip", str(outputs_zip)],
        [exe, "stop", "-s", session_name],
    ]

    if dry_run or exported["job_count"] == 0:
        return {
            "ok": True,
            "dry_run": dry_run,
            "gpu": gpu_norm,
            "model_repo": model_repo,
            "session": session_name,
            "bundle": exported,
            "script_path": str(script_path),
            "commands": steps,
            "note": "No jobs to synthesize" if exported["job_count"] == 0 else "Dry run only; zero CU spent.",
        }

    if not find_colab_cli() and not cli_path:
        raise RuntimeError("google-colab-cli not installed. Run: uv tool install google-colab-cli")

    created = False
    try:
        for step_cmd in steps[:4]:
            if step_cmd[1] == "new":
                created = True
            proc = subprocess.run(
                step_cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=1800,
            )
            if proc.returncode != 0:
                raise RuntimeError(
                    f"Colab CLI step `{step_cmd[1]}` failed (rc={proc.returncode}): "
                    f"{(proc.stderr or proc.stdout or '')[-600:]}"
                )
    finally:
        if created:
            subprocess.run(
                steps[4],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
                timeout=60,
            )

    imported = import_tts_bundle(outputs_zip, out_dir)
    return {
        "ok": True,
        "dry_run": False,
        "gpu": gpu_norm,
        "model_repo": model_repo,
        "session": session_name,
        "bundle": exported,
        "imported": imported,
    }
