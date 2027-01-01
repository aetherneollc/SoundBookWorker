"""Resolve CC0 ambience beds and spot SFX from Openverse with local caching and provenance manifest."""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

OPENVERSE_AUDIO_API = "https://api.openverse.org/v1/audio/"
USER_AGENT = "SoundBookWorker-anime_studio/1.0"
ALLOWED_EXTS = ("mp3", "wav", "ogg", "flac")


def _fetch_openverse(query: str) -> list[dict[str, Any]]:
    params = urllib.parse.urlencode({"q": query, "license": "cc0", "page_size": 20})
    url = f"{OPENVERSE_AUDIO_API}?{params}"
    last_err: Exception | None = None
    for attempt in range(3):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                payload = json.loads(resp.read().decode("utf-8", errors="replace"))
            return list(payload.get("results") or [])
        except Exception as exc:
            last_err = exc
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
    assert last_err is not None
    raise last_err


def _download_url(url: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    last_err: Exception | None = None
    for attempt in range(3):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = resp.read()
            if not data:
                raise RuntimeError(f"empty download from {url}")
            tmp.write_bytes(data)
            tmp.replace(dest)
            return dest
        except Exception as exc:
            last_err = exc
            tmp.unlink(missing_ok=True)
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
    assert last_err is not None
    raise last_err


def _ext_for_result(item: dict[str, Any]) -> str | None:
    ft = str(item.get("filetype") or "").lower().lstrip(".")
    if ft in ALLOWED_EXTS:
        return ft
    url = str(item.get("url") or "")
    suf = Path(urllib.parse.urlparse(url).path).suffix.lower().lstrip(".")
    if suf in ALLOWED_EXTS:
        return suf
    return None


def _matches_cue(item: dict[str, Any], cue: dict[str, Any]) -> bool:
    ext = _ext_for_result(item)
    if ext is None or not item.get("url"):
        return False
    dur_ms = item.get("duration")
    if dur_ms is None:
        return False
    try:
        dur_f = float(dur_ms)
    except (TypeError, ValueError):
        return False
    min_ms = float(cue.get("min_s") or 0.0) * 1000.0
    max_s = cue.get("max_source_s")
    max_ms = float(max_s) * 1000.0 if max_s is not None else float("inf")
    if not (min_ms <= dur_f <= max_ms):
        return False

    must_inc = [str(w).lower().strip() for w in (cue.get("must_include") or []) if str(w).strip()]
    if must_inc:
        title = str(item.get("title") or "")
        tags_raw = item.get("tags") or []
        tag_parts: list[str] = []
        for t in tags_raw:
            if isinstance(t, dict):
                tag_parts.append(str(t.get("name") or ""))
            else:
                tag_parts.append(str(t))
        haystack = f"{title} {' '.join(tag_parts)}".lower()
        if not any(w in haystack for w in must_inc):
            return False
    return True


def _find_cached(sfx_dir: Path, cue_id: str) -> Path | None:
    for ext in ALLOWED_EXTS:
        cand = sfx_dir / f"{cue_id}.{ext}"
        if cand.is_file() and cand.stat().st_size > 0:
            return cand
    return None


def resolve_sound_design(
    spec: dict[str, Any],
    sfx_dir: Path,
    *,
    fetch_fn: Callable[[str], list[dict[str, Any]]] | None = None,
    download_fn: Callable[[str, Path], Path] | None = None,
    ffmpeg: str | None = None,
) -> dict[str, Any]:
    """Resolve local or CC0 Openverse beds & spots and write sfx/manifest.json."""
    sfx_dir = Path(sfx_dir)
    sfx_dir.mkdir(parents=True, exist_ok=True)
    fetcher = fetch_fn or _fetch_openverse
    downloader = download_fn or _download_url

    manifest_path = sfx_dir / "manifest.json"
    existing_by_id: dict[str, dict[str, Any]] = {}
    if manifest_path.is_file():
        try:
            old = json.loads(manifest_path.read_text(encoding="utf-8"))
            for row in (old.get("items") or []):
                if isinstance(row, dict) and row.get("id"):
                    existing_by_id[str(row["id"])] = row
        except Exception:
            pass

    manifest_items: list[dict[str, Any]] = []

    def _probe_dur(p: Path) -> float:
        if not ffmpeg:
            return 0.0
        try:
            from .voice import probe_audio_duration

            return float(probe_audio_duration(p, ffmpeg))
        except Exception:
            return 0.0

    def _resolve_list(cues: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
        resolved: list[dict[str, Any]] = []
        for cue in cues:
            cue_id = str(cue.get("id") or "").strip()
            if not cue_id:
                continue
            raw_lp = cue.get("local_path")
            if raw_lp:
                lp = Path(str(raw_lp))
                if lp.is_file() and lp.stat().st_size > 0:
                    dur_s = _probe_dur(lp)
                    entry = {
                        "id": cue_id,
                        "kind": kind,
                        "title": str(cue.get("title") or cue_id),
                        "creator": str(cue.get("creator") or ""),
                        "license": str(cue.get("license") or "unknown"),
                        "foreign_landing_url": str(cue.get("foreign_landing_url") or ""),
                        "source": str(cue.get("source") or "local"),
                        "duration": int(round(dur_s * 1000)) if dur_s else None,
                        "local_path": str(lp),
                    }
                    manifest_items.append(entry)
                    item_out = dict(cue)
                    item_out["local_path"] = str(lp)
                    item_out["source_duration_s"] = dur_s
                    resolved.append(item_out)
                    continue
                print(f"[sound_design] WARNING: local_path missing for {cue_id}: {lp}", flush=True)
            cached = _find_cached(sfx_dir, cue_id)
            if cached is not None:
                prev = existing_by_id.get(cue_id, {})
                dur_ms = prev.get("duration")
                entry = {
                    "id": cue_id,
                    "kind": kind,
                    "title": prev.get("title") or cue_id,
                    "creator": prev.get("creator") or "",
                    "license": prev.get("license") or "cc0",
                    "foreign_landing_url": prev.get("foreign_landing_url") or "",
                    "source": prev.get("source") or "openverse-cache",
                    "duration": dur_ms,
                    "local_path": str(cached),
                }
                manifest_items.append(entry)
                item_out = dict(cue)
                item_out["local_path"] = str(cached)
                item_out["source_duration_s"] = (float(dur_ms) / 1000.0) if dur_ms else 0.0
                resolved.append(item_out)
                continue

            query = str(cue.get("query") or "").strip()
            try:
                results = fetcher(query)
            except Exception as exc:
                print(f"[sound_design] WARNING: Openverse query failed for {cue_id} ({query!r}): {exc}", flush=True)
                continue

            picked: dict[str, Any] | None = None
            picked_path: Path | None = None
            for cand in results:
                if not _matches_cue(cand, cue):
                    continue
                ext = _ext_for_result(cand)
                assert ext is not None
                dst = sfx_dir / f"{cue_id}.{ext}"
                try:
                    picked_path = downloader(str(cand["url"]), dst)
                    picked = cand
                    break
                except Exception as exc:
                    print(f"[sound_design] WARNING: download failed for {cue_id} candidate {cand.get('title')!r}: {exc}", flush=True)
                    continue

            if picked is None or picked_path is None:
                print(f"[sound_design] WARNING: no matching CC0 clip resolved for {cue_id} ({query!r}); skipping", flush=True)
                continue

            entry = {
                "id": cue_id,
                "kind": kind,
                "title": str(picked.get("title") or ""),
                "creator": str(picked.get("creator") or ""),
                "license": str(picked.get("license") or "cc0"),
                "foreign_landing_url": str(picked.get("foreign_landing_url") or ""),
                "source": str(picked.get("source") or "openverse"),
                "duration": picked.get("duration"),
                "local_path": str(picked_path),
            }
            manifest_items.append(entry)
            item_out = dict(cue)
            item_out["local_path"] = str(picked_path)
            item_out["source_duration_s"] = float(picked.get("duration") or 0.0) / 1000.0
            resolved.append(item_out)
        return resolved

    beds = _resolve_list(list(spec.get("beds") or []), "bed")
    spots = _resolve_list(list(spec.get("spots") or []), "spot")

    manifest_path.write_text(
        json.dumps(
            {
                "version": int(spec.get("version") or 1),
                "bed_lufs": float(spec.get("bed_lufs", -27.0)),
                "spot_lufs": float(spec.get("spot_lufs", -20.0)),
                "native_sync_lufs": float(spec.get("native_sync_lufs", -32.0)),
                "items": manifest_items,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    return {
        "bed_lufs": float(spec.get("bed_lufs", -27.0)),
        "spot_lufs": float(spec.get("spot_lufs", -20.0)),
        "native_sync_lufs": float(spec.get("native_sync_lufs", -32.0)),
        "beds": beds,
        "spots": spots,
        "manifest_path": str(manifest_path),
    }
