#!/usr/bin/env python3
"""Download generated files from the authenticated read-only gflow ``/outputs/`` reverse proxy.

Reads configuration from environment variables when omitted:
  - ``GFLOW_OUTPUTS_BASE_URL`` (default: ``https://gflow.aetherneo.com/outputs``)
  - ``GFLOW_MCP_TOKEN``        (required Bearer token; never hardcoded or logged)
"""

from __future__ import annotations

import argparse
import os
import posixpath
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Sequence

DEFAULT_OUTPUTS_BASE_URL = "https://gflow.aetherneo.com/outputs"
DEFAULT_OUTPUT_ROOT = "/data/outputs"
DEFAULT_USER_AGENT = "SoundBookWorker/1.0"


def server_path_to_relpath(server_path: str, output_root: str = DEFAULT_OUTPUT_ROOT) -> str:
    """Convert a gflow server path (e.g. ``/data/outputs/images/a.png``) to a safe URL-encoded relative path."""
    raw = str(server_path or "").strip().replace("\\", "/")
    if not raw:
        raise ValueError("server_path must not be empty")
    if "\x00" in raw:
        raise ValueError("server_path contains null byte")

    root = str(output_root or DEFAULT_OUTPUT_ROOT).strip().replace("\\", "/").rstrip("/")
    if raw.startswith(root + "/"):
        rel = raw[len(root) + 1 :]
    elif raw == root:
        raise ValueError(f"server_path points to output root directory: {raw}")
    elif raw.startswith("/"):
        # If another absolute path was passed, only allow exact root prefix match.
        raise ValueError(f"server_path is outside output root {root!r}: {raw}")
    else:
        rel = raw.lstrip("/")

    parts = [p for p in rel.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        raise ValueError(f"Invalid or unsafe relative path derived from {raw!r}")
    norm = posixpath.normpath("/".join(parts))
    if norm.startswith("/") or norm.startswith("..") or "/../" in f"/{norm}/":
        raise ValueError(f"Path traversal rejected: {raw!r}")
    return urllib.parse.quote(norm, safe="/")


def fetch_gflow_output(
    server_path: str,
    dest: Path | str,
    *,
    base_url: str | None = None,
    token: str | None = None,
    output_root: str = DEFAULT_OUTPUT_ROOT,
    timeout_s: float = 120.0,
) -> Path:
    """Fetch one file from ``<base_url>/<relpath>`` atomically to ``dest``."""
    base = (base_url or os.environ.get("GFLOW_OUTPUTS_BASE_URL") or DEFAULT_OUTPUTS_BASE_URL).strip().rstrip("/")
    bearer = (token if token is not None else os.environ.get("GFLOW_MCP_TOKEN", "")).strip()
    if not bearer:
        raise RuntimeError("GFLOW_MCP_TOKEN is not set; cannot authenticate to gflow /outputs/")

    rel_quoted = server_path_to_relpath(server_path, output_root=output_root)
    url = f"{base}/{rel_quoted}"
    headers = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Authorization": f"Bearer {bearer}",
    }
    dest_path = Path(dest)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    part_path = dest_path.with_suffix(dest_path.suffix + ".part")

    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            status = getattr(resp, "status", 200)
            if status and int(status) >= 400:
                raise RuntimeError(f"gflow output download HTTP {status} for {rel_quoted}")
            data = resp.read()
    except urllib.error.HTTPError as exc:
        body_preview = ""
        try:
            body_preview = exc.read().decode("utf-8", errors="replace")[:200]
            if bearer:
                body_preview = body_preview.replace(bearer, "[REDACTED]")
        except Exception:
            pass
        raise RuntimeError(
            f"gflow output download HTTP {exc.code} for {rel_quoted}"
            + (f": {body_preview}" if body_preview else "")
        ) from exc
    except urllib.error.URLError as exc:
        msg = str(exc.reason)
        if bearer:
            msg = msg.replace(bearer, "[REDACTED]")
        raise RuntimeError(f"gflow output download failed for {rel_quoted}: {msg}") from exc

    if not data:
        raise RuntimeError(f"gflow output download returned 0 bytes for {rel_quoted}")

    try:
        part_path.write_bytes(data)
        if part_path.stat().st_size <= 0:
            raise RuntimeError(f"Downloaded temp file is empty for {rel_quoted}")
        part_path.replace(dest_path)
    finally:
        if part_path.exists():
            try:
                part_path.unlink()
            except OSError:
                pass
    return dest_path


def fetch_many_outputs(
    server_paths: Sequence[str],
    dest_dir: Path | str,
    *,
    base_url: str | None = None,
    token: str | None = None,
    output_root: str = DEFAULT_OUTPUT_ROOT,
    timeout_s: float = 120.0,
) -> list[Path]:
    """Download multiple server paths into ``dest_dir`` preserving each file's basename."""
    out_dir = Path(dest_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    for sp in server_paths:
        rel_unquoted = urllib.parse.unquote(server_path_to_relpath(sp, output_root=output_root))
        fname = posixpath.basename(rel_unquoted)
        if not fname:
            raise ValueError(f"Cannot determine filename from {sp!r}")
        saved.append(
            fetch_gflow_output(
                sp,
                out_dir / fname,
                base_url=base_url,
                token=token,
                output_root=output_root,
                timeout_s=timeout_s,
            )
        )
    return saved


def fetch_gflow_download(
    download_entry: dict,
    dest: Path | str,
    *,
    token: str | None = None,
    timeout_s: float = 120.0,
) -> Path:
    """Download an artifact from a ``gflow`` MCP ``downloads[]`` entry.

    Prefers the pre-signed ``url`` / ``download_url`` (no bearer token needed).
    Falls back to ``bearer_url`` with ``GFLOW_MCP_TOKEN`` when no signed URL is present.
    """
    signed_url = str(download_entry.get("url") or download_entry.get("download_url") or "").strip()
    bearer_url = str(download_entry.get("bearer_url") or "").strip()
    target_url = signed_url or bearer_url
    if not target_url:
        raise ValueError(f"gflow download entry missing url/bearer_url: {list(download_entry.keys())}")

    headers = {"User-Agent": DEFAULT_USER_AGENT}
    bearer = ""
    if not signed_url:
        bearer = (token if token is not None else os.environ.get("GFLOW_MCP_TOKEN", "")).strip()
        if not bearer:
            raise RuntimeError("GFLOW_MCP_TOKEN is not set; required for bearer_url download")
        headers["Authorization"] = f"Bearer {bearer}"

    dest_path = Path(dest)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    part_path = dest_path.with_suffix(dest_path.suffix + ".part")
    req = urllib.request.Request(target_url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            status = getattr(resp, "status", 200)
            if status and int(status) >= 400:
                raise RuntimeError(f"gflow download HTTP {status} for {dest_path.name}")
            data = resp.read()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"gflow download HTTP {exc.code} for {dest_path.name}") from exc
    except urllib.error.URLError as exc:
        msg = str(exc.reason)
        if bearer:
            msg = msg.replace(bearer, "[REDACTED]")
        raise RuntimeError(f"gflow download failed for {dest_path.name}: {msg}") from exc
    if not data:
        raise RuntimeError(f"gflow download returned 0 bytes for {dest_path.name}")
    try:
        part_path.write_bytes(data)
        part_path.replace(dest_path)
    finally:
        if part_path.exists():
            try:
                part_path.unlink()
            except OSError:
                pass
    return dest_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("server_path", help="Server file path under /data/outputs/...")
    parser.add_argument("dest_path", type=Path, help="Local destination file path")
    parser.add_argument("--base-url", default=None, help="Override GFLOW_OUTPUTS_BASE_URL")
    parser.add_argument("--timeout", type=float, default=120.0)
    args = parser.parse_args(argv)

    out = fetch_gflow_output(
        args.server_path,
        args.dest_path,
        base_url=args.base_url,
        timeout_s=args.timeout,
    )
    print(f"{out.as_posix()} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
