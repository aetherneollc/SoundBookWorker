"""Windows current-user credential store, outside the worker checkout."""
import json
import os
import secrets
from pathlib import Path

VAULT = Path(__file__).resolve().parents[2] / ".soundbook-local" / "providers.dpapi"


def read_keys():
    import win32crypt
    return json.loads(win32crypt.CryptUnprotectData(VAULT.read_bytes(), None, None, None, 1)[1])


def install(keys):
    import win32crypt
    if not isinstance(keys, dict) or not all(isinstance(v,str) and v for v in keys.values()):
        raise ValueError("Expected non-empty provider credentials")
    VAULT.parent.mkdir(exist_ok=True)
    existing = read_keys() if VAULT.exists() else {}
    existing.update(keys)
    blob = win32crypt.CryptProtectData(json.dumps(existing).encode(), None, None, None, None, 1)
    if json.loads(win32crypt.CryptUnprotectData(blob, None, None, None, 1)[1]) != existing:
        raise RuntimeError("Credential verification failed")
    temp = VAULT.with_suffix(".new")
    temp.write_bytes(blob)
    temp.replace(VAULT)


def _env_file_value(name: str):
    repo = Path(__file__).resolve().parent.parent
    for path in (
        repo / ".env",
        repo / ".dev.vars",
        repo.parent / "SoundBookCF" / ".dev.vars",
        repo.parent / "SoundBookCF" / ".env",
        repo.parent / "SoundBookCF" / "studio_app" / ".env",
    ):
        try:
            for line in path.read_text(encoding="utf-8-sig").splitlines():
                stripped = line.strip()
                if stripped.startswith(name + "="):
                    value = stripped.split("=", 1)[1].strip().strip("\"'")
                    if value:
                        return value
        except OSError:
            continue
    return None


def planner_key(provider):
    if provider in ("modelhub", "siliconflow"):
        env_key = (os.getenv("MODELHUB_API_KEY") or "").strip()
        if env_key:
            return env_key
        file_key = _env_file_value("MODELHUB_API_KEY")
        if file_key:
            return file_key
        try:
            keys = read_keys()
        except Exception:
            return None
        key = keys.get("modelhub")
        return key if isinstance(key, str) and key.startswith("sk-") else None
    if provider == "gemini":
        if os.getenv("GEMINI_API_KEY"):
            return os.environ["GEMINI_API_KEY"]
        try:
            keys = read_keys()
        except Exception:
            raise RuntimeError("无法读取本机凭据") from None
        return keys["gemini"]
    raise ValueError(f"Unknown provider: {provider}")


if __name__ == "__main__":
    import getpass
    raw = getpass.getpass("Credentials JSON (hidden): ")
    install(json.loads(raw))
    print("Verified entries:",len(read_keys()))
