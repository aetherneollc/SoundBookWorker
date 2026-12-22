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


def planner_key(provider):
    var = {"siliconflow":"SILICONFLOW_API_KEY", "gemini":"GEMINI_API_KEY"}[provider]
    if provider == 'gemini' and os.getenv(var):
        return os.environ[var]
    try:
        keys = read_keys()
    except Exception:
        raise RuntimeError("无法读取本机凭据") from None
    if provider == "gemini":
        return keys["gemini"]
    # Keep Cursor and the previously used sf2 out of the free planner pool.
    pool = [keys.get(f"sf{i}", "") for i in range(3, 8)]
    usable = [k for k in pool if k.startswith("sk-") and k not in (keys.get("cursor"), keys.get("sf2"))]
    return secrets.choice(usable) if usable else None


if __name__ == "__main__":
    import getpass
    raw = getpass.getpass("Credentials JSON (hidden): ")
    install(json.loads(raw))
    print("Verified entries:",len(read_keys()))
