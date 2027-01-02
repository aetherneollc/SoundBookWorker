"""Account-agnostic Google Colab API dispatcher (`google-colab-cli`) and migration helpers.

All durable assets live in Cloudflare R2 (`ssw-assets`) rather than Google Drive or
single-account Colab Secrets, so switching Colab accounts (e.g. ``hero141to@gmail.com``
-> ``hero@aetherneo.com`` on 2027-12-21) only requires re-authenticating one OAuth token.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import uuid
import zipfile
from pathlib import Path
from typing import Any

from .colab_tts import export_tts_bundle, import_tts_bundle
from .config import get_setting

SUPPORTED_GPUS = ("T4", "L4", "G4", "A100", "H100")
REQUIRED_COLAB_SCOPE = "https://www.googleapis.com/auth/colaboratory"
KEYRING_SERVICE_NAME = "google-colab-cli"
KEYRING_USERNAME = "oauth_token"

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

REMOTE_RENDER_ENV_KEYS = (
    "GFLOW_MCP_TOKEN",
    "GFLOW_MCP_URL",
    "GEMINI_API_KEY",
    "FAL_KEY",
    "MODELHUB_BASE_URL",
    "MODELHUB_API_KEY",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "R2_ENDPOINT",
    "R2_BUCKET",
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


def resolve_colab_auth_args(*, auth_mode: str | None = None) -> list[str]:
    """Resolve global ``--auth`` flag for ``google-colab-cli`` (prefers ADC when configured)."""
    explicit = str(auth_mode or "").strip().lower()
    if explicit in ("adc", "oauth2"):
        return ["--auth", explicit]
    env_mode = str(os.environ.get("ANIME_COLAB_AUTH") or "").strip().lower()
    if env_mode in ("adc", "oauth2"):
        return ["--auth", env_mode]
    gac = str(os.environ.get("GOOGLE_APPLICATION_CREDENTIALS") or "").strip()
    if gac and Path(gac).is_file():
        return ["--auth", "adc"]
    return ["--auth", "oauth2"]


def colab_api_ready() -> bool:
    """Return True when automatic Colab GPU offloading is enabled and CLI is present."""
    flag = str(os.environ.get("ANIME_COLAB_TTS") or "").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return False
    if not find_colab_cli():
        return False
    if flag in ("1", "true", "yes", "on"):
        return True
    gac = str(os.environ.get("GOOGLE_APPLICATION_CREDENTIALS") or "").strip()
    return bool(gac and Path(gac).is_file())


def build_colab_run_command(
    script_path: Path,
    *,
    gpu: str = "T4",
    cli_path: str | None = None,
    auth_mode: str | None = None,
    session: str | None = None,
    high_mem: bool = False,
    keep: bool = False,
    timeout_s: float = 0.0,
    env_vars: dict[str, str] | None = None,
    extra_args: list[str] | None = None,
) -> list[str]:
    """Build a ``colab run`` invocation using exact flags from ``google-colab-cli`` 0.8.x."""
    exe = cli_path or find_colab_cli() or "colab"
    auth_args = resolve_colab_auth_args(auth_mode=auth_mode)
    cmd: list[str] = [exe, *auth_args, "run", "--gpu", _normalize_gpu(gpu), "--timeout", str(float(timeout_s))]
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
        "colab_auth_args": resolve_colab_auth_args(),
        "colab_api_ready_for_offload": colab_api_ready(),
        "credential_store": "OS keyring (Windows Credential Manager: google-colab-cli / oauth_token)",
        "auth_verify_command": f'"{exe or "colab"}" whoami',
        "auth_api_test_command": f'"{exe or "colab"}" test-public-api',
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
            f'2. "{exe}" --auth=oauth2 sessions  # check ALL checkboxes incl. Google Colaboratory as {target_email}',
            f'3. "{exe}" test-public-api  # verify at least one API returns OK',
            "4. python -m anime_studio colab-export-secret --out .tmp/colab_adc.json",
            "5. Replace GitHub Actions secret COLAB_OAUTH_TOKEN_JSON with the contents of .tmp/colab_adc.json, then delete .tmp/colab_adc.json",
            "6. (If Flow Ultra also moves) re-run `gflow auth login --browser chrome` as the new account; "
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
        "next_steps": plan["switch_steps"][1:],
    }


def _read_keyring_token_json() -> str | None:
    """Read cached OAuth token JSON purely in memory from OS keyring or legacy file."""
    try:
        import keyring  # type: ignore

        val = keyring.get_password(KEYRING_SERVICE_NAME, KEYRING_USERNAME)
        if val and val.strip():
            return val.strip()
    except Exception:
        pass

    # Fallback: read via google-colab-cli's uv tool venv python (captured in memory, never logged).
    uv_py_candidates = [
        Path(os.environ.get("APPDATA", "")) / "uv" / "tools" / "google-colab-cli" / "Scripts" / "python.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "uv" / "tools" / "google-colab-cli" / "Scripts" / "python.exe",
        Path.home() / ".local" / "share" / "uv" / "tools" / "google-colab-cli" / "bin" / "python",
    ]
    for py in uv_py_candidates:
        if not py.is_file():
            continue
        try:
            proc = subprocess.run(
                [
                    str(py),
                    "-c",
                    (
                        "import keyring, sys; "
                        f"v = keyring.get_password({KEYRING_SERVICE_NAME!r}, {KEYRING_USERNAME!r}); "
                        "sys.stdout.write(v or '')"
                    ),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                check=False,
                timeout=15,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.strip()
        except Exception:
            continue

    legacy = Path.home() / ".config" / "colab-cli" / "token.json"
    if legacy.is_file():
        return legacy.read_text(encoding="utf-8").strip()
    return None


def export_colab_adc_secret(
    *,
    out_path: Path,
    allow_missing_scope: bool = False,
    raw_token_json: str | None = None,
) -> dict[str, Any]:
    """Export cached Colab OAuth2 credentials into an ADC ``authorized_user`` JSON file.

    Returns ONLY non-secret metadata (never echoes ``refresh_token`` or ``client_secret``).
    """
    raw = raw_token_json if raw_token_json is not None else _read_keyring_token_json()
    if not raw:
        return {
            "ok": False,
            "error": "no_cached_colab_token",
            "remediation": "Run `colab --auth=oauth2 sessions` first and approve OAuth consent in browser.",
        }
    try:
        parsed = json.loads(raw)
    except Exception:
        return {"ok": False, "error": "invalid_token_json"}

    client_id = str(parsed.get("client_id") or "").strip()
    client_secret = str(parsed.get("client_secret") or "").strip()
    refresh_token = str(parsed.get("refresh_token") or "").strip()
    token_uri = str(parsed.get("token_uri") or "https://oauth2.googleapis.com/token").strip()
    raw_scopes = parsed.get("scopes") or parsed.get("scope") or []
    if isinstance(raw_scopes, str):
        scopes = [s for s in raw_scopes.split() if s]
    elif isinstance(raw_scopes, list):
        scopes = [str(s).strip() for s in raw_scopes if str(s).strip()]
    else:
        scopes = []

    missing_fields = [
        name
        for name, val in (
            ("client_id", client_id),
            ("client_secret", client_secret),
            ("refresh_token", refresh_token),
        )
        if not val
    ]
    if missing_fields:
        return {"ok": False, "error": "missing_token_fields", "missing_fields": missing_fields}

    if REQUIRED_COLAB_SCOPE not in scopes and not allow_missing_scope:
        return {
            "ok": False,
            "error": "missing_colaboratory_scope",
            "granted_scopes": scopes,
            "missing_scopes": [REQUIRED_COLAB_SCOPE],
            "remediation": (
                "Run `colab logout` then `colab sessions`, and check ALL permission checkboxes "
                "(including Google Colaboratory) on the Google consent page, then verify with "
                "`colab test-public-api`."
            ),
        }

    adc_doc = {
        "type": "authorized_user",
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token,
        "token_uri": token_uri,
        "scopes": scopes,
    }
    dst = Path(out_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps(adc_doc, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(dst, 0o600)
    except OSError:
        pass

    return {
        "ok": True,
        "out_path": str(dst),
        "secret_name": "COLAB_OAUTH_TOKEN_JSON",
        "scopes": scopes,
        "has_refresh_token": True,
        "has_colaboratory_scope": REQUIRED_COLAB_SCOPE in scopes,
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
        ensure_ascii=True,
    )
    return (
        '"""Self-contained Colab GPU batch synthesis for IndexTTS-2.5 (zero Drive / zero Secrets)."""\n'
        "import json\n"
        "import os\n"
        "import shutil\n"
        "import subprocess\n"
        "import sys\n"
        "import zipfile\n"
        "from pathlib import Path\n"
        "\n"
        f"CFG = json.loads({cfg!r})\n"
        "\n"
        "def _run_stream(cmd, *, check=True, **kw):\n"
        "    proc = subprocess.Popen(\n"
        "        cmd,\n"
        "        stdout=subprocess.PIPE,\n"
        "        stderr=subprocess.STDOUT,\n"
        "        text=True,\n"
        '        encoding="utf-8",\n'
        '        errors="replace",\n'
        "        **kw,\n"
        "    )\n"
        "    assert proc.stdout is not None\n"
        "    for line in proc.stdout:\n"
        "        sys.stdout.write(line)\n"
        "        sys.stdout.flush()\n"
        "    rc = proc.wait()\n"
        "    if check and rc != 0:\n"
        "        raise subprocess.CalledProcessError(rc, cmd)\n"
        "    return rc\n"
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
        '    repo_dir = Path("/content/index-tts")\n'
        "    if not repo_dir.exists():\n"
        '        env = dict(os.environ, GIT_LFS_SKIP_SMUDGE="1")\n'
        "        subprocess.run(\n"
        '            ["git", "clone", "--depth", "1", "https://github.com/index-tts/index-tts.git", str(repo_dir)],\n'
        "            env=env,\n"
        "            check=True,\n"
        "        )\n"
        "\n"
        '    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-U", "uv", "huggingface-hub"], check=True)\n'
        '    uv_exe = shutil.which("uv")\n'
        '    uv_cmd = [uv_exe] if uv_exe else [sys.executable, "-m", "uv"]\n'
        '    rc = _run_stream(uv_cmd + ["sync", "--all-extras"], cwd=str(repo_dir), check=False)\n'
        "    if rc != 0:\n"
        '        _run_stream([sys.executable, "-m", "pip", "install", "-q", "-e", str(repo_dir)], check=False)\n'
        "\n"
        '    ckpt_dir = repo_dir / "checkpoints"\n'
        "    ckpt_dir.mkdir(parents=True, exist_ok=True)\n"
        '    if not (ckpt_dir / "config.yaml").is_file():\n'
        '        os.environ.setdefault("HF_HUB_DISABLE_IMPLICIT_TOKEN", "1")\n'
        "        from huggingface_hub import snapshot_download\n"
        '        print(f"[colab-tts] downloading {CFG[\'model_repo\']} ...", flush=True)\n'
        '        snapshot_download(repo_id=CFG["model_repo"], local_dir=str(ckpt_dir))\n'
        '        print("[colab-tts] checkpoints ready", flush=True)\n'
        "\n"
        '    batch_py = work / "batch_infer.py"\n'
        "    batch_py.write_text(\n"
        '        "import inspect, json, sys\\n"\n'
        '        "from pathlib import Path\\n"\n'
        '        "import torch\\n"\n'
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
        '        "has_bf16 = bool(torch.cuda.is_available() and getattr(torch.cuda, \'is_bf16_supported\', lambda: False)())\\n"\n'
        '        "if cfg[\'fp16\'] and \'use_fp16\' in init_p: kw_init[\'use_fp16\'] = True\\n"\n'
        '        "elif cfg[\'fp16\'] and \'use_bf16\' in init_p: kw_init[\'use_bf16\'] = has_bf16\\n"\n'
        '        "if \'use_cuda_kernel\' in init_p: kw_init[\'use_cuda_kernel\'] = False\\n"\n'
        '        "needs_qwen_emo = bool(cfg[\'use_emo_text\'] and any((j.get(\'emotion_prompt\') or \'\').strip() for j in spec.get(\'jobs\') or []))\\n"\n'
        '        "if \'use_qwen_emo\' in init_p: kw_init[\'use_qwen_emo\'] = needs_qwen_emo\\n"\n'
        '        "tts = IndexTTS2(**kw_init)\\n"\n'
        '        "inf_p = inspect.signature(tts.infer).parameters\\n"\n'
        '        "for j in spec.get(\'jobs\') or []:\\n"\n'
        '        "    ref = in_dir / j[\'ref_path\']\\n"\n'
        '        "    dst = out_dir / j[\'target_filename\']\\n"\n'
        '        "    if not ref.is_file(): continue\\n"\n'
        '        "    kw = {\'spk_audio_prompt\': str(ref), \'text\': j.get(\'clean_text\') or j[\'text\'], \'output_path\': str(dst)}\\n"\n'
        '        "    if \'emo_alpha\' in inf_p: kw[\'emo_alpha\'] = cfg[\'emo_alpha\']\\n"\n'
        '        "    emo = (j.get(\'emotion_prompt\') or \'\').strip()\\n"\n'
        '        "    if needs_qwen_emo and emo and \'use_emo_text\' in inf_p: kw[\'use_emo_text\'] = True\\n"\n'
        '        "    if needs_qwen_emo and emo and \'emo_text\' in inf_p: kw[\'emo_text\'] = emo\\n"\n'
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
        '        else [sys.executable, "-u", str(batch_py), str(cfg_json), str(in_dir), str(out_dir)]\n'
        "    )\n"
        "    _run_stream(cmd, cwd=str(repo_dir), check=True)\n"
        "\n"
        '    with zipfile.ZipFile(output_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:\n'
        '        for wav in sorted(out_dir.glob("*.wav")):\n'
        '            zf.write(wav, arcname=f"outputs/{wav.name}")\n'
        '    print(f"[colab-tts] wrote {output_zip} ({output_zip.stat().st_size} bytes)", flush=True)\n'
        "\n"
        'if __name__ == "__main__":\n'
        "    main()\n"
    )


def _safe_filename(raw: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", raw).strip("_") or "item"


def run_colab_tts_batch_jobs(
    jobs: list[dict[str, Any]],
    *,
    lang: str,
    ffmpeg: str,
    gpu: str = "T4",
    model_repo: str = "IndexTeam/IndexTTS-2.5",
    cli_path: str | None = None,
    auth_mode: str | None = None,
) -> dict[str, tuple[bool, str]]:
    """Run ``dialogue.py`` batch jobs on a remote Colab GPU runtime and clean up unconditionally."""
    outcomes: dict[str, tuple[bool, str]] = {}
    if not jobs:
        return outcomes

    gpu_norm = _normalize_gpu(gpu)
    exe = cli_path or find_colab_cli()
    if not exe:
        for j in jobs:
            outcomes[str(j["id"])] = (False, "google-colab-cli not installed")
        return outcomes
    auth_args = resolve_colab_auth_args(auth_mode=auth_mode)
    session_name = f"anime-tts-{uuid.uuid4().hex[:6]}"
    engine_tag = f"indextts-2.5-colab-{gpu_norm.lower()}"

    with tempfile.TemporaryDirectory(prefix="anime_colab_batch_") as td:
        tdp = Path(td)
        bundle_zip = tdp / "tts_bundle.zip"
        outputs_zip = tdp / "tts_outputs.zip"
        script_path = tdp / "remote_indextts.py"

        ref_map: dict[str, str] = {}
        ref_files: dict[str, Path] = {}
        packed_jobs: list[dict[str, Any]] = []
        id_to_target: dict[str, str] = {}

        for j in jobs:
            jid = str(j["id"])
            ref_p = Path(str(j["ref_wav"]))
            if not ref_p.is_file():
                outcomes[jid] = (False, f"missing_ref_wav:{ref_p}")
                continue
            ref_key = str(ref_p.resolve())
            if ref_key not in ref_map:
                arc = f"refs/ref_{len(ref_map):03d}.wav"
                ref_map[ref_key] = arc
                ref_files[arc] = ref_p
            target_fn = f"{_safe_filename(jid)}.wav"
            id_to_target[jid] = target_fn
            packed_jobs.append({
                "id": jid,
                "clean_text": str(j["text"]),
                "text": str(j["text"]),
                "lang": str(j.get("lang") or lang or "zh"),
                "emotion_prompt": str(j.get("emotion_prompt") or "").strip(),
                "ref_path": ref_map[ref_key],
                "target_filename": target_fn,
            })

        if not packed_jobs:
            return outcomes

        with zipfile.ZipFile(bundle_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("jobs.json", json.dumps({"language": lang, "jobs": packed_jobs}, ensure_ascii=False, indent=2))
            for arc, rp in ref_files.items():
                zf.write(rp, arcname=arc)

        script_path.write_text(build_remote_indextts_script(model_repo=model_repo), encoding="utf-8")

        steps = [
            [exe, *auth_args, "new", "-s", session_name, "--gpu", gpu_norm],
            [exe, *auth_args, "upload", "-s", session_name, str(bundle_zip), "/content/tts_bundle.zip"],
            [exe, *auth_args, "exec", "-s", session_name, "--timeout", "0", "-f", str(script_path)],
            [exe, *auth_args, "download", "-s", session_name, "/content/tts_outputs.zip", str(outputs_zip)],
        ]
        stop_cmd = [exe, *auth_args, "stop", "-s", session_name]

        created = False
        try:
            for cmd in steps:
                if cmd[1 + len(auth_args)] == "new":
                    created = True
                proc = subprocess.run(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                    timeout=1800,
                )
                if proc.returncode != 0:
                    err = f"colab_step_failed({cmd[len(auth_args)+1]} rc={proc.returncode}): {(proc.stderr or proc.stdout or '')[-400:]}"
                    for pj in packed_jobs:
                        outcomes[pj["id"]] = (False, err)
                    return outcomes
        except Exception as exc:
            err = f"colab_exec_error:{str(exc)[:300]}"
            for pj in packed_jobs:
                outcomes[pj["id"]] = (False, err)
            return outcomes
        finally:
            if created:
                try:
                    subprocess.run(
                        stop_cmd,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        check=False,
                        timeout=60,
                    )
                except Exception:
                    pass

        if not outputs_zip.is_file():
            for pj in packed_jobs:
                outcomes[pj["id"]] = (False, "missing_colab_outputs_zip")
            return outcomes

        extract_dir = tdp / "extracted"
        extract_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(outputs_zip, "r") as zf:
            zf.extractall(extract_dir)

        for j in jobs:
            jid = str(j["id"])
            if jid in outcomes:
                continue
            target_fn = id_to_target.get(jid)
            if not target_fn:
                outcomes[jid] = (False, "missing_target_mapping")
                continue
            cand = extract_dir / "outputs" / target_fn
            if not cand.is_file():
                cand = extract_dir / target_fn
            if not cand.is_file() or cand.stat().st_size <= 1000:
                outcomes[jid] = (False, "missing_colab_output_wav")
                continue
            dst = Path(str(j["raw_out"]))
            dst.parent.mkdir(parents=True, exist_ok=True)
            conv = subprocess.run(
                [
                    ffmpeg, "-y", "-nostdin",
                    "-i", str(cand),
                    "-af", "volume=-1.0dB",
                    "-ar", "48000", "-ac", "2",
                    "-sample_fmt", "s16",
                    str(dst),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
                timeout=120,
            )
            if conv.returncode != 0 or not dst.is_file() or dst.stat().st_size <= 1000:
                outcomes[jid] = (False, f"ffmpeg_convert_failed:{conv.stderr.decode('utf-8', 'replace')[-200:]}")
            else:
                outcomes[jid] = (True, engine_tag)

    return outcomes


def build_remote_render_job_script(
    *,
    job_id: str,
    manifest_remote: str = "/content/manifest.json",
    state_r2: str | None = None,
    time_budget_min: float = 270.0,
    callback: bool = False,
    repo_url: str = "https://github.com/aetherneollc/SoundBookWorker.git",
) -> str:
    """Return a self-contained remote Colab runner script for full ``render-job`` (zero Drive / zero Secrets)."""
    cfg = json.dumps(
        {
            "job_id": job_id,
            "manifest_remote": manifest_remote,
            "state_r2": state_r2 or f"anime_jobs/{job_id}",
            "time_budget_min": float(time_budget_min),
            "callback": bool(callback),
            "repo_url": repo_url,
        },
        ensure_ascii=True,
    )
    return (
        '"""Self-contained Colab GPU runner for anime_studio render-job (zero Drive / zero Secrets)."""\n'
        "import json\n"
        "import os\n"
        "import shutil\n"
        "import subprocess\n"
        "import sys\n"
        "from pathlib import Path\n"
        "\n"
        f"CFG = json.loads({cfg!r})\n"
        "\n"
        "def _run_stream(cmd, *, check=False, **kw):\n"
        "    proc = subprocess.Popen(\n"
        "        cmd,\n"
        "        stdout=subprocess.PIPE,\n"
        "        stderr=subprocess.STDOUT,\n"
        "        text=True,\n"
        '        encoding="utf-8",\n'
        '        errors="replace",\n'
        "        **kw,\n"
        "    )\n"
        "    assert proc.stdout is not None\n"
        "    for line in proc.stdout:\n"
        "        sys.stdout.write(line)\n"
        "        sys.stdout.flush()\n"
        "    rc = proc.wait()\n"
        "    if check and rc != 0:\n"
        "        raise subprocess.CalledProcessError(rc, cmd)\n"
        "    return rc\n"
        "\n"
        "def main() -> None:\n"
        '    repo = Path("/content/SoundBookWorker")\n'
        "    if not repo.exists():\n"
        '        _run_stream(["git", "clone", "--depth", "1", CFG["repo_url"], str(repo)], check=True)\n'
        '    _run_stream([sys.executable, "-m", "pip", "install", "-q", "-r", str(repo / "anime_studio" / "requirements.txt"), "uv", "soundfile", "numpy", "fal-client", "huggingface-hub"], check=True)\n'
        '    _run_stream([sys.executable, "-m", "pip", "install", "-q", "sherpa-onnx", "demucs"], check=False)\n'
        '    _run_stream(["apt-get", "-qq", "update"], check=False)\n'
        '    _run_stream(["apt-get", "-qq", "install", "-y", "fonts-noto-cjk"], check=False)\n'
        "\n"
        '    gpu_proc = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"], capture_output=True, text=True, check=False)\n'
        "    has_gpu = gpu_proc.returncode == 0\n"
        "    if has_gpu:\n"
        '        print("[colab-render] GPU:", gpu_proc.stdout.strip(), flush=True)\n'
        '        idx_repo = Path("/content/index-tts")\n'
        "        if not idx_repo.exists():\n"
        '            _run_stream(["git", "clone", "--depth", "1", "https://github.com/index-tts/index-tts.git", str(idx_repo)], env=dict(os.environ, GIT_LFS_SKIP_SMUDGE="1"), check=False)\n'
        '        if idx_repo.exists() and not (idx_repo / "checkpoints" / "config.yaml").is_file():\n'
        '            uv_exe = shutil.which("uv")\n'
        '            uv_cmd = [uv_exe] if uv_exe else [sys.executable, "-m", "uv"]\n'
        '            rc_sync = _run_stream(uv_cmd + ["sync", "--all-extras"], cwd=str(idx_repo), check=False)\n'
        "            if rc_sync != 0:\n"
        '                _run_stream([sys.executable, "-m", "pip", "install", "-q", "-e", str(idx_repo)], check=False)\n'
        "            try:\n"
        '                os.environ.setdefault("HF_HUB_DISABLE_IMPLICIT_TOKEN", "1")\n'
        "                from huggingface_hub import snapshot_download\n"
        '                print("[colab-render] downloading IndexTeam/IndexTTS-2.5 ...", flush=True)\n'
        '                snapshot_download(repo_id="IndexTeam/IndexTTS-2.5", local_dir=str(idx_repo / "checkpoints"))\n'
        '                print("[colab-render] IndexTTS-2.5 checkpoints ready", flush=True)\n'
        "            except Exception as exc:\n"
        '                print(f"[colab-render] WARNING: IndexTTS-2.5 download failed: {exc}", flush=True)\n'
        "    else:\n"
        '        print("[colab-render] WARNING: no GPU detected via nvidia-smi", flush=True)\n'
        "\n"
        "    cmd = [\n"
        '        sys.executable, "-m", "anime_studio", "render-job",\n'
        '        "--job-id", CFG["job_id"],\n'
        '        "--manifest", CFG["manifest_remote"],\n'
        '        "--out", "/content/output.mp4",\n'
        '        "--state-r2", CFG["state_r2"],\n'
        '        "--time-budget-min", str(CFG["time_budget_min"]),\n'
        "    ]\n"
        '    if CFG["callback"]:\n'
        '        cmd.append("--callback")\n'
        '    rc = _run_stream(cmd, cwd=str(repo), check=False)\n'
        '    print(f"[colab-render] render-job exited {rc}", flush=True)\n'
        "    sys.exit(rc)\n"
        "\n"
        'if __name__ == "__main__":\n'
        "    main()\n"
    )


def _collect_remote_render_env() -> dict[str, str]:
    env_map: dict[str, str] = {}
    for k in REMOTE_RENDER_ENV_KEYS:
        val = get_setting(k, "")
        if val:
            env_map[k] = val
    if "AWS_ACCESS_KEY_ID" not in env_map:
        alt = get_setting("R2_ACCESS_KEY_ID", "")
        if alt:
            env_map["AWS_ACCESS_KEY_ID"] = alt
    if "AWS_SECRET_ACCESS_KEY" not in env_map:
        alt = get_setting("R2_SECRET_ACCESS_KEY", "")
        if alt:
            env_map["AWS_SECRET_ACCESS_KEY"] = alt
    return env_map


def run_colab_render_job_via_api(
    *,
    job_id: str,
    manifest_path: Path,
    out_mp4: Path,
    state_r2: str | None = None,
    gpu: str = "T4",
    time_budget_min: float = 270.0,
    callback: bool = False,
    dry_run: bool = False,
    cli_path: str | None = None,
    auth_mode: str | None = None,
) -> dict[str, Any]:
    """Dispatch a full ``anime_studio render-job`` onto a Colab GPU runtime via ``google-colab-cli``."""
    gpu_norm = _normalize_gpu(gpu)
    exe = cli_path or find_colab_cli() or "colab"
    auth_args = resolve_colab_auth_args(auth_mode=auth_mode)
    session_name = f"anime-job-{_safe_filename(job_id)[:8]}-{uuid.uuid4().hex[:4]}"
    out_mp4 = Path(out_mp4)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    work_dir = out_mp4.parent / "colab_render"
    work_dir.mkdir(parents=True, exist_ok=True)
    script_path = work_dir / "remote_render_job.py"
    script_path.write_text(
        build_remote_render_job_script(
            job_id=job_id,
            state_r2=state_r2,
            time_budget_min=time_budget_min,
            callback=callback,
        ),
        encoding="utf-8",
    )

    env_map = _collect_remote_render_env()
    env_flags: list[str] = []
    redacted_env_flags: list[str] = []
    for k, v in env_map.items():
        env_flags.extend(["--env", f"{k}={v}"])
        redacted_env_flags.extend(["--env", f"{k}=[REDACTED]"])

    redacted_steps = [
        [exe, *auth_args, "new", "-s", session_name, "--gpu", gpu_norm],
        [exe, *auth_args, "upload", "-s", session_name, str(manifest_path), "/content/manifest.json"],
        [exe, *auth_args, "exec", "-s", session_name, "--timeout", "0", *redacted_env_flags, "-f", str(script_path)],
        [exe, *auth_args, "download", "-s", session_name, "/content/output.mp4", str(out_mp4)],
        [exe, *auth_args, "stop", "-s", session_name],
    ]
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "exit_code": 0,
            "job_id": job_id,
            "gpu": gpu_norm,
            "session": session_name,
            "script_path": str(script_path),
            "forwarded_env_keys": sorted(env_map.keys()),
            "commands": redacted_steps,
        }

    if not find_colab_cli() and not cli_path:
        raise RuntimeError("google-colab-cli not installed. Run: uv tool install google-colab-cli")

    new_cmd = [exe, *auth_args, "new", "-s", session_name, "--gpu", gpu_norm]
    up_cmd = [exe, *auth_args, "upload", "-s", session_name, str(manifest_path), "/content/manifest.json"]
    exec_cmd = [exe, *auth_args, "exec", "-s", session_name, "--timeout", "0", *env_flags, "-f", str(script_path)]
    stop_cmd = [exe, *auth_args, "stop", "-s", session_name]

    created = False
    exec_rc = 1
    downloaded: list[str] = []
    try:
        p_new = subprocess.run(new_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False, timeout=300)
        if p_new.returncode != 0:
            return {"ok": False, "exit_code": p_new.returncode, "step": "new", "error": (p_new.stderr or p_new.stdout)[:500]}
        created = True
        p_up = subprocess.run(up_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False, timeout=300)
        if p_up.returncode != 0:
            return {"ok": False, "exit_code": p_up.returncode, "step": "upload", "error": (p_up.stderr or p_up.stdout)[:500]}
        p_ex = subprocess.run(exec_cmd, check=False, timeout=int(max(600, (time_budget_min + 30) * 60)))
        exec_rc = int(p_ex.returncode)
        if exec_rc == 0:
            for remote_name, local_path in (
                ("/content/output.mp4", out_mp4),
                ("/content/output.srt", out_mp4.with_suffix(".srt")),
                ("/content/report.json", out_mp4.with_name("report.json")),
                ("/content/contact_sheet.jpg", out_mp4.with_name("contact_sheet.jpg")),
            ):
                dl = subprocess.run(
                    [exe, *auth_args, "download", "-s", session_name, remote_name, str(local_path)],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    check=False,
                    timeout=300,
                )
                if dl.returncode == 0 and local_path.is_file():
                    downloaded.append(str(local_path))
    finally:
        if created:
            subprocess.run(stop_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, timeout=60)

    return {
        "ok": exec_rc in (0, 75),
        "dry_run": False,
        "exit_code": exec_rc,
        "job_id": job_id,
        "gpu": gpu_norm,
        "session": session_name,
        "downloaded": downloaded,
    }


def run_colab_tts_via_api(
    *,
    out_dir: Path,
    gpu: str = "T4",
    model_repo: str = "IndexTeam/IndexTTS-2.5",
    dry_run: bool = False,
    include_all_native: bool = False,
    cli_path: str | None = None,
    auth_mode: str | None = None,
) -> dict[str, Any]:
    """Export pending lines, synthesize on a remote Colab GPU via ``google-colab-cli``, and import WAVs."""
    out_dir = Path(out_dir)
    gpu_norm = _normalize_gpu(gpu)
    exe = cli_path or find_colab_cli() or "colab"
    auth_args = resolve_colab_auth_args(auth_mode=auth_mode)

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
        [exe, *auth_args, "new", "-s", session_name, "--gpu", gpu_norm],
        [exe, *auth_args, "upload", "-s", session_name, str(bundle_zip), "/content/tts_bundle.zip"],
        [exe, *auth_args, "exec", "-s", session_name, "--timeout", "0", "-f", str(script_path)],
        [exe, *auth_args, "download", "-s", session_name, "/content/tts_outputs.zip", str(outputs_zip)],
        [exe, *auth_args, "stop", "-s", session_name],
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
            if step_cmd[1 + len(auth_args)] == "new":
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
                    f"Colab CLI step failed (rc={proc.returncode}): "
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
