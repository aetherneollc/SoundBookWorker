#!/usr/bin/env python3
"""Run trusted Blender 4.x scripts headlessly with a content-addressed cache.

Only scripts that live under ``tools/blender/`` in this repository can run.
External or user-supplied script paths, ``--python-expr`` and auto-run of
embedded .blend scripts are refused.

    python tools/m7/blender_run.py build_character -- \
        --recipe tools/blender/character_recipes.json --character linlan \
        --style configs/styles/cinematic_scifi.json --out out/linlan.glb --report out/linlan.json

    python tools/m7/blender_run.py --version        # print the located Blender version

Library use::

    from tools.m7.blender_run import run_blender_script
    result = run_blender_script("bake_ao", ["--in", "a.glb", "--out", "b.glb"])

The cache key is SHA256 over the Blender version, the script source, the
normalized arguments, and the contents of every existing input file named in
the arguments (directories are skipped; recipe/style JSON is hashed like any
input). Declared outputs (``--out``, ``--report``, ``--out-dir``) are stored
under ``assets/cache/blender/<key>/`` and restored on a hit.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

ROOT = Path(__file__).resolve().parents[2]
TRUSTED_DIR = (ROOT / "tools" / "blender").resolve()
CACHE_DIR = ROOT / "assets" / "cache" / "blender"
RESULT_PREFIX = "BLENDER_RESULT "
OUTPUT_FLAGS = ("--out", "--report")
OUTPUT_DIR_FLAGS = ("--out-dir",)
CACHE_SCHEMA = 1
MIN_MAJOR = 4

WINDOWS_CANDIDATES = [
    r"C:\Program Files\Blender Foundation\Blender 4.5\blender.exe",
    r"C:\Program Files\Blender Foundation\Blender 4.4\blender.exe",
    r"C:\Program Files\Blender Foundation\Blender 4.3\blender.exe",
    r"C:\Program Files\Blender Foundation\Blender 4.2\blender.exe",
]
POSIX_CANDIDATES = [
    str(ROOT / ".cache" / "blender-4.5" / "blender"),
    "/opt/blender/blender",
    "/usr/local/blender/blender",
    "/snap/bin/blender",
    "/Applications/Blender.app/Contents/MacOS/Blender",
]


class BlenderRunError(RuntimeError):
    def __init__(self, message: str, *, log_tail: str = "", result: dict | None = None,
                 returncode: int | None = None):
        super().__init__(message)
        self.log_tail = log_tail
        self.result = result
        self.returncode = returncode


@dataclass
class BlenderInfo:
    path: str
    version: str
    major: int
    minor: int


# --------------------------------------------------------------------------- discovery

def _candidates() -> list[str]:
    out: list[str] = []
    env = os.environ.get("BLENDER_BIN")
    if env:
        out.append(env)
    which = shutil.which("blender")
    if which:
        out.append(which)
    if os.name == "nt":
        out.extend(WINDOWS_CANDIDATES)
        pf = os.environ.get("ProgramFiles")
        if pf:
            base = Path(pf) / "Blender Foundation"
            if base.is_dir():
                out.extend(str(p / "blender.exe") for p in sorted(base.glob("Blender 4.*"), reverse=True))
    else:
        out.extend(POSIX_CANDIDATES)
        cache = ROOT / ".cache" / "blender-4.5"
        if cache.is_dir():
            out.extend(str(p / "blender") for p in sorted(cache.glob("blender-4.*"), reverse=True))
    seen: set[str] = set()
    uniq = []
    for c in out:
        if c and c not in seen:
            seen.add(c)
            uniq.append(c)
    return uniq


_VERSION_RE = re.compile(r"Blender\s+(\d+)\.(\d+)(?:\.(\d+))?")


def blender_version(path: str, timeout: float = 60.0) -> BlenderInfo:
    proc = subprocess.run([path, "--background", "--factory-startup", "--version"],
                          capture_output=True, timeout=timeout, check=False)
    text = proc.stdout.decode("utf-8", "replace") + proc.stderr.decode("utf-8", "replace")
    m = _VERSION_RE.search(text)
    if not m:
        raise BlenderRunError(f"could not parse Blender version from {path}", log_tail=text[-2000:])
    line = next((ln.strip() for ln in text.splitlines() if _VERSION_RE.search(ln)), m.group(0))
    return BlenderInfo(path=path, version=line, major=int(m.group(1)), minor=int(m.group(2)))


_FOUND: BlenderInfo | None = None


def find_blender(min_major: int = MIN_MAJOR) -> BlenderInfo:
    global _FOUND
    if _FOUND is not None:
        return _FOUND
    tried = []
    for cand in _candidates():
        if not Path(cand).is_file():
            tried.append(f"{cand} (missing)")
            continue
        try:
            info = blender_version(cand)
        except (OSError, subprocess.SubprocessError, BlenderRunError) as exc:
            tried.append(f"{cand} ({exc})")
            continue
        if info.major < min_major:
            tried.append(f"{cand} (version {info.major}.{info.minor} < {min_major})")
            continue
        _FOUND = info
        return info
    raise BlenderRunError("Blender 4.x not found. Set BLENDER_BIN or install Blender 4.5 LTS. Tried: "
                          + "; ".join(tried))


# --------------------------------------------------------------------------- trust

def resolve_script(script: str | Path) -> Path:
    """Map a script name to a file inside tools/blender/, refusing anything else."""
    raw = str(script)
    if not raw or "\x00" in raw:
        raise BlenderRunError("empty script name")
    p = Path(raw)
    if p.suffix == "":
        p = p.with_suffix(".py")
    candidate = p if p.is_absolute() else (TRUSTED_DIR / p.name if len(p.parts) == 1 else ROOT / p)
    try:
        real = candidate.resolve(strict=True)
    except FileNotFoundError:
        raise BlenderRunError(f"trusted script not found: {candidate}") from None
    if real.parent != TRUSTED_DIR:
        raise BlenderRunError(f"refusing to run {real}: only scripts directly under {TRUSTED_DIR} are allowed")
    if real.suffix != ".py" or real.name.startswith("_"):
        raise BlenderRunError(f"refusing to run {real.name}: not a public tools/blender script")
    return real


def _check_args(args: Sequence[str]) -> list[str]:
    out = [str(a) for a in args]
    for a in out:
        if "\x00" in a:
            raise BlenderRunError("NUL byte in Blender argument")
    return out


# --------------------------------------------------------------------------- cache

def _sha_file(path: Path, h: "hashlib._Hash") -> None:
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)


def _output_paths(args: Sequence[str]) -> tuple[list[tuple[str, Path]], list[tuple[str, Path]]]:
    files, dirs = [], []
    for i, a in enumerate(args[:-1]):
        if a in OUTPUT_FLAGS:
            files.append((a, Path(args[i + 1])))
        elif a in OUTPUT_DIR_FLAGS:
            dirs.append((a, Path(args[i + 1])))
    return files, dirs


def _abs(p: Path, cwd: Path) -> Path:
    return p if p.is_absolute() else (cwd / p)


def _related_inputs(args: Sequence[str], cwd: Path) -> list[Path]:
    """Existing input files referenced by arguments, plus recipe-relative assets."""
    outs = {str(p) for _f, p in _output_paths(args)[0]}
    found: list[Path] = []
    skip_next = False
    for i, a in enumerate(args):
        if skip_next:
            skip_next = False
            continue
        if a in OUTPUT_FLAGS or a in OUTPUT_DIR_FLAGS:
            skip_next = True
            continue
        if a.startswith("--") or a in outs:
            continue
        p = _abs(Path(a), cwd)
        try:
            if p.is_file():
                found.append(p.resolve())
        except OSError:
            continue
    # build_character also reads Quaternius base meshes / hair named by the recipe
    for p in list(found):
        if p.suffix.lower() == ".json":
            try:
                doc = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            base_dir = doc.get("base_dir") if isinstance(doc, dict) else None
            if isinstance(base_dir, str):
                bd = (ROOT / base_dir).resolve()
                if bd.is_dir():
                    found.extend(sorted(q for q in bd.iterdir() if q.suffix.lower() in {".gltf", ".bin", ".png"}))
    seen: set[Path] = set()
    uniq = []
    for p in found:
        if p not in seen:
            seen.add(p)
            uniq.append(p)
    return uniq


def cache_key(info: BlenderInfo, script: Path, args: Sequence[str], cwd: Path,
              extra_inputs: Sequence[Path] = ()) -> str:
    h = hashlib.sha256()
    h.update(f"schema={CACHE_SCHEMA}\nblender={info.version}\nscript={script.name}\n".encode())
    _sha_file(script, h)
    outs_f, outs_d = _output_paths(args)
    out_values = {str(p) for _f, p in outs_f + outs_d}
    for a in args:
        h.update(b"\0arg:")
        h.update(b"<out>" if a in out_values else a.encode("utf-8"))
    for p in sorted(set(_related_inputs(args, cwd)) | {Path(x).resolve() for x in extra_inputs}):
        h.update(b"\0file:")
        try:
            rel = p.relative_to(ROOT).as_posix()
        except ValueError:
            rel = p.name
        h.update(rel.encode("utf-8"))
        _sha_file(p, h)
    return h.hexdigest()


def _store_cache(key: str, args: Sequence[str], cwd: Path, result: dict, log_text: str) -> None:
    entry = CACHE_DIR / key
    tmp = CACHE_DIR / f".{key}.tmp{os.getpid()}"
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    files, dirs = _output_paths(args)
    stored = []
    for flag, p in files:
        src = _abs(p, cwd)
        if src.is_file():
            name = f"{flag.strip('-')}__{src.name}"
            shutil.copy2(src, tmp / name)
            stored.append({"flag": flag, "kind": "file", "name": name})
    for flag, p in dirs:
        src = _abs(p, cwd)
        if src.is_dir():
            name = f"{flag.strip('-')}__dir"
            shutil.copytree(src, tmp / name)
            stored.append({"flag": flag, "kind": "dir", "name": name})
    (tmp / "meta.json").write_text(json.dumps({"schema": CACHE_SCHEMA, "created": time.time(),
                                               "result": result, "outputs": stored}, indent=2),
                                   encoding="utf-8")
    (tmp / "blender.log").write_text(log_text[-200_000:], encoding="utf-8")
    if entry.exists():
        shutil.rmtree(entry, ignore_errors=True)
    os.replace(tmp, entry)


def _restore_cache(key: str, args: Sequence[str], cwd: Path) -> dict | None:
    entry = CACHE_DIR / key
    meta_p = entry / "meta.json"
    if not meta_p.is_file():
        return None
    try:
        meta = json.loads(meta_p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    files, dirs = _output_paths(args)
    targets = {flag: p for flag, p in files + dirs}
    for item in meta.get("outputs", []):
        src = entry / item["name"]
        dst = targets.get(item["flag"])
        if dst is None or not src.exists():
            return None
        dst = _abs(dst, cwd)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if item["kind"] == "file":
            shutil.copy2(src, dst)
        else:
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(src, dst)
    for flag in targets:
        if not any(i["flag"] == flag for i in meta.get("outputs", [])):
            return None
    result = dict(meta.get("result") or {})
    result["cached"] = True
    result["cache_key"] = key
    return result


# --------------------------------------------------------------------------- run

def parse_result(text: str) -> dict | None:
    result = None
    for line in text.splitlines():
        idx = line.find(RESULT_PREFIX)
        if idx < 0:
            continue
        try:
            result = json.loads(line[idx + len(RESULT_PREFIX):].strip())
        except ValueError:
            continue
    return result


def run_blender_script(script: str | Path, args: Sequence[str] = (), *, timeout: float = 1800.0,
                       use_cache: bool = True, cwd: str | Path | None = None,
                       extra_inputs: Sequence[str | Path] = (), log_path: str | Path | None = None,
                       threads: int = 0) -> dict[str, Any]:
    """Run ``tools/blender/<script>.py`` in background Blender and return its result dict."""
    real = resolve_script(script)
    argv = _check_args(args)
    work = Path(cwd).resolve() if cwd else Path.cwd()
    info = find_blender()
    key = cache_key(info, real, argv, work, [Path(x) for x in extra_inputs]) if use_cache else None
    if key:
        hit = _restore_cache(key, argv, work)
        if hit is not None:
            return hit

    cmd = [info.path, "--background", "--factory-startup", "--disable-autoexec", "-noaudio",
           "--python-exit-code", "1"]
    if threads > 0:
        cmd += ["--threads", str(int(threads))]
    cmd += ["--python", str(real), "--", *argv]
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    t0 = time.time()
    try:
        proc = subprocess.run(cmd, cwd=str(work), env=env, capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        tail = ((exc.stdout or b"") + (exc.stderr or b"")).decode("utf-8", "replace")[-4000:]
        raise BlenderRunError(f"{real.name} timed out after {timeout:.0f}s", log_tail=tail) from None
    text = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace")
    full = text + ("\n--- stderr ---\n" + err if err.strip() else "")
    if log_path:
        lp = Path(log_path)
        lp.parent.mkdir(parents=True, exist_ok=True)
        lp.write_text(full, encoding="utf-8")
    result = parse_result(text)
    if proc.returncode != 0 or result is None or not result.get("ok", False):
        reason = (result or {}).get("error") or (
            "no BLENDER_RESULT line" if result is None else f"exit code {proc.returncode}")
        raise BlenderRunError(f"{real.name} failed: {reason}", log_tail=full[-4000:], result=result,
                              returncode=proc.returncode)
    result = dict(result)
    result.update({"cached": False, "blender": info.version, "elapsed_s": round(time.time() - t0, 2)})
    if real.name == "render_previews.py":
        _label_contact_sheet(argv, work)
    if key:
        result["cache_key"] = key
        _store_cache(key, argv, work, result, full)
    return result


def _label_lineup(out_dir: Path) -> None:
    mp = out_dir / "lineup_manifest.json"
    try:
        manifest = json.loads(mp.read_text(encoding="utf-8"))
        from PIL import Image, ImageDraw, ImageFont
    except (OSError, ValueError, ImportError):
        return
    if manifest.get("labeled"):
        return
    profiles = manifest.get("silhouette_profiles") or []
    labels = manifest.get("labels") or []
    font = ImageFont.load_default()
    for key in ("silhouette_lineup", "beauty_lineup"):
        p = Path(manifest.get(key, ""))
        try:
            img = Image.open(p).convert("RGB")
        except OSError:
            continue
        strip = 30
        out = Image.new("RGB", (img.width, img.height + strip), (33, 41, 51))
        out.paste(img, (0, 0))
        draw = ImageDraw.Draw(out)
        if len(profiles) == len(labels):
            centers = [(pr["px_range"][0] + pr["px_range"][1]) // 2 for pr in profiles]
        else:
            centers = [int(img.width * (i + 0.5) / max(1, len(labels))) for i in range(len(labels))]
        for cx, text in zip(centers, labels):
            draw.text((cx - 3 * len(text), img.height + 9), text, fill=(220, 230, 236), font=font)
        out.save(p)
    manifest["labeled"] = True
    mp.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")


def _label_expressions(out_dir: Path, manifest: dict) -> None:
    sheet = manifest.get("expressions_sheet") or {}
    exprs = manifest.get("expressions") or {}
    if not exprs or sheet.get("labeled"):
        return
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return
    cw = ch = 384
    cols, label_h = 5, 24
    rows = (len(exprs) + cols - 1) // cols
    img = Image.new("RGB", (cols * cw, 36 + rows * (ch + label_h)), (33, 41, 51))
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default()
    draw.text((10, 10), f"{Path(manifest.get('input', '')).stem} expressions", fill=(220, 230, 236), font=font)
    for i, (name, path) in enumerate(exprs.items()):
        try:
            tile = Image.open(path).convert("RGB")
        except OSError:
            continue
        tile.thumbnail((cw, ch))
        x, y = (i % cols) * cw, 36 + (i // cols) * (ch + label_h)
        img.paste(tile, (x + (cw - tile.width) // 2, y))
        draw.text((x + 8, y + ch + 5), name, fill=(220, 230, 236), font=font)
    out = out_dir / "expressions_sheet.png"
    img.save(out)
    manifest["expressions_sheet"] = {"path": str(out), "labeled": True, "composed_by": "host"}


def _label_contact_sheet(args: Sequence[str], cwd: Path) -> None:
    """Re-compose labeled acceptance sheets on the host if Blender lacked PIL."""
    _f, dirs = _output_paths(args)
    if not dirs:
        return
    out_dir = _abs(dirs[0][1], cwd)
    if "--lineup" in args:
        _label_lineup(out_dir)
        return
    mp = out_dir / "preview_manifest.json"
    try:
        manifest = json.loads(mp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    _label_expressions(out_dir, manifest)
    mp.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    sheet = manifest.get("contact_sheet") or {}
    if sheet.get("labeled"):
        return
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return
    order = ["front", "three_quarter", "side", "back", "silhouette", "silhouette_40px", "face", "hand"]
    tiles = [(k, Path(manifest["renders"][k])) for k in order if k in manifest.get("renders", {})]
    if not tiles:
        return
    cw, ch, label_h, cols = 448, 576, 28, 4
    rows = (len(tiles) + cols - 1) // cols
    bg = (33, 41, 51)
    img = Image.new("RGB", (cols * cw, 36 + rows * (ch + label_h)), bg)
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default()
    draw.text((10, 10), f"{Path(manifest.get('input', '')).stem} acceptance ({manifest.get('engine')})",
              fill=(220, 230, 236), font=font)
    for i, (label, path) in enumerate(tiles):
        try:
            tile = Image.open(path).convert("RGB")
        except OSError:
            continue
        if label == "silhouette_40px":
            scale = max(1, min(cw // max(1, tile.width), ch // max(1, tile.height)))
            tile = tile.resize((tile.width * scale, tile.height * scale), Image.NEAREST)
        tile.thumbnail((cw, ch))
        x, y = (i % cols) * cw, 36 + (i // cols) * (ch + label_h)
        img.paste(tile, (x + (cw - tile.width) // 2, y + (ch - tile.height) // 2))
        draw.text((x + 8, y + ch + 6), label, fill=(220, 230, 236), font=font)
    out = out_dir / "contact_sheet.png"
    img.save(out)
    manifest["contact_sheet"] = {"path": str(out), "labeled": True, "composed_by": "host"}
    mp.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")


# --------------------------------------------------------------------------- CLI

def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    script_args: list[str] = []
    if "--" in argv:
        i = argv.index("--")
        argv, script_args = argv[:i], argv[i + 1:]
    ap = argparse.ArgumentParser(prog="blender_run.py", description=__doc__.split("\n\n")[0])
    ap.add_argument("script", nargs="?", help="script name under tools/blender/ (e.g. build_character)")
    ap.add_argument("--timeout", type=float, default=1800.0)
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--log", help="write the full Blender log here")
    ap.add_argument("--threads", type=int, default=0)
    ap.add_argument("--extra-input", action="append", default=[], help="extra file to include in the cache key")
    ap.add_argument("--version", action="store_true", help="locate Blender and print its version")
    ap.add_argument("--list", action="store_true", help="list trusted scripts")
    ns = ap.parse_args(argv)
    try:
        if ns.list:
            names = sorted(p.stem for p in TRUSTED_DIR.glob("*.py") if not p.name.startswith("_"))
            print(json.dumps({"ok": True, "trusted_dir": str(TRUSTED_DIR), "scripts": names}))
            return 0
        if ns.version:
            info = find_blender()
            print(json.dumps({"ok": True, "path": info.path, "version": info.version,
                              "major": info.major, "minor": info.minor}))
            return 0
        if not ns.script:
            ap.error("script is required (or use --version / --list)")
        result = run_blender_script(ns.script, script_args, timeout=ns.timeout, use_cache=not ns.no_cache,
                                    extra_inputs=ns.extra_input, log_path=ns.log, threads=ns.threads)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    except BlenderRunError as exc:
        payload = {"ok": False, "error": str(exc)}
        if exc.result:
            payload["result"] = exc.result
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        if exc.log_tail:
            print("--- blender log tail ---", file=sys.stderr)
            print(exc.log_tail, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
