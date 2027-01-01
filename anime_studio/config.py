"""Configuration and secret loading for anime_studio.

All secrets are loaded from environment variables first, then gitignored
``SoundBookWorker/.env`` / ``.dev.vars`` (and ``../SoundBookCF/.dev.vars`` for
``GEMINI_API_KEY``). Values are never printed or logged.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
PILOT_DIR = Path(__file__).resolve().parent / "pilot"

ENV_FILES = (
    REPO_ROOT / ".env",
    REPO_ROOT / ".dev.vars",
    REPO_ROOT.parent / "SoundBookCF" / ".env",
    REPO_ROOT.parent / "SoundBookCF" / ".dev.vars",
)

DEFAULT_GFLOW_MCP_URL = "https://gflow.aetherneo.com/mcp"
DEFAULT_GFLOW_OUTPUTS_URL = "https://gflow.aetherneo.com/files"

DEFAULT_DIRECTOR_MODEL = "gemini-4-hydrogen"
DEFAULT_DIRECTOR_FALLBACK = "gemini-3.5-flash-lite"
DEFAULT_QC_MODEL = "gemini-4-hydrogen"
DEFAULT_QC_FALLBACK = "gemini-3.5-flash-lite"
DEFAULT_TTS_MODEL = "gemini-3.8-flash-tts"
DEFAULT_MUSIC_MODEL = "lyria-3.5"
MUSIC_FALLBACK_MODELS = ("lyria-3-pro-preview", "lyria-3-clip-preview")
DEFAULT_MODELHUB_TEXT_MODELS = ("deepseek/deepseek-v4-pro",)

_ENV_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")


def read_env_value(path: Path, target_name: str) -> str:
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return ""
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = _ENV_LINE_RE.match(line)
        if match and match.group(1) == target_name:
            raw = match.group(2).strip().strip("\"'")
            if raw:
                return raw
    return ""


def get_setting(name: str, default: str = "") -> str:
    val = os.environ.get(name, "").strip().strip("\"'")
    if val:
        return val
    for path in ENV_FILES:
        found = read_env_value(path, name)
        if found:
            return found
    return default


def load_gflow_credentials() -> tuple[str, str]:
    url = get_setting("GFLOW_MCP_URL", DEFAULT_GFLOW_MCP_URL).strip()
    token = get_setting("GFLOW_MCP_TOKEN", "").strip()
    if not token:
        raise RuntimeError(
            "GFLOW_MCP_TOKEN is not set. Add it to the environment or gitignored SoundBookWorker/.env."
        )
    return url, token


def load_gflow_outputs_url() -> str:
    return get_setting("GFLOW_OUTPUTS_BASE_URL", DEFAULT_GFLOW_OUTPUTS_URL).strip().rstrip("/")


def load_gemini_key() -> str:
    key = get_setting("GEMINI_API_KEY", "").strip()
    if key:
        return key
    try:
        import sys

        providers_dir = str(REPO_ROOT / "godot_pixel" / "asset_pipeline" / "providers")
        if providers_dir not in sys.path:
            sys.path.insert(0, providers_dir)
        from gemini_client import load_gemini_key as _repo_load_gemini_key

        return _repo_load_gemini_key()
    except Exception as exc:
        raise RuntimeError(
            "GEMINI_API_KEY is not set. Add it to the environment or a gitignored .env / .dev.vars file."
        ) from exc


def director_model() -> str:
    return get_setting("ANIME_DIRECTOR_MODEL", DEFAULT_DIRECTOR_MODEL)


def qc_model() -> str:
    return get_setting("ANIME_QC_MODEL", DEFAULT_QC_MODEL)


def tts_model() -> str:
    return get_setting("ANIME_TTS_MODEL", DEFAULT_TTS_MODEL)


def music_model() -> str:
    return get_setting("ANIME_MUSIC_MODEL", DEFAULT_MUSIC_MODEL)


def modelhub_text_models() -> tuple[str, ...]:
    raw = get_setting("ANIME_MODELHUB_TEXT_MODELS", "").strip()
    if raw:
        items = tuple(m.strip() for m in raw.split(",") if m.strip())
        if items:
            return items
    return DEFAULT_MODELHUB_TEXT_MODELS


def redact(text: str, secrets: tuple[str, ...] = ()) -> str:
    out = str(text)
    for name in ("GFLOW_MCP_TOKEN", "GEMINI_API_KEY", "AWS_SECRET_ACCESS_KEY", "CALLBACK_TOKEN"):
        val = os.environ.get(name, "").strip()
        if val and len(val) >= 8:
            out = out.replace(val, "[REDACTED]")
    for s in secrets:
        if s and len(s) >= 8:
            out = out.replace(s, "[REDACTED]")
    out = re.sub(r"(Bearer\s+)[A-Za-z0-9._\-]+", r"\1[REDACTED]", out, flags=re.IGNORECASE)
    out = re.sub(r"([?&](?:key|api_key|token)=)[^&\s]+", r"\1[REDACTED]", out, flags=re.IGNORECASE)
    return out
