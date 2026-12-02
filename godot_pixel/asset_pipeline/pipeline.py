#!/usr/bin/env python3
"""Register licensed pixel assets and build deterministic Godot SpriteFrames."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import zipfile
from pathlib import Path

from PIL import Image

from fixture import LICENSE as FIXTURE_LICENSE
from fixture import PROFILE as FIXTURE_PROFILE
from fixture import fixture_archive
from sources import (
    ACCEPTED_LICENSES, CC0, CC_BY, FIXTURE, LICENSE_URLS, MAX_ARCHIVE, MAX_PNG,
    PNG_SIGNATURE, archive_path, digest, directory_license, github_candidates,
    kenney_archive, kenney_candidates, read_github, read_pack,
)


SCHEMA_VERSION = 1
PIPELINE = Path(__file__).resolve().parent
GODOT_PROJECT = PIPELINE.parent
ASSETS = Path("assets/pixel")
MANIFEST = ASSETS / "manifest.json"
CANDIDATES = ASSETS / "candidates.json"
ID = re.compile(r"[a-z][a-z0-9_.-]{0,99}\Z")
SOURCES = {entry["candidate_id"]: entry for entry in (FIXTURE, *kenney_candidates())}
KENNEY_ATLAS = re.compile(r"(?:[^/]+/)*(?:tilemap|tilesheet)\.png")
ORIGINAL_ATLAS = re.compile(r"sprites/investigator\.png")
MAX_PIXELS = 4_194_304
MAX_FRAMES = 2048


def json_bytes(data: object) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def read_json(path: Path, default=None):
    if not path.exists() and default is not None:
        return default
    return json.loads(path.read_bytes())


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        handle.write(data)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


@contextlib.contextmanager
def registry_write(root: Path):
    lock = root / ASSETS / ".write.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a+b") as handle:
        if handle.seek(0, os.SEEK_END) == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def check_id(name: str) -> str:
    if not isinstance(name, str) or not ID.fullmatch(name):
        raise ValueError(f"invalid asset or resource ID: {name!r}")
    archive_path(name)
    return name


def read_manifest(root: Path) -> dict:
    manifest = read_json(root / MANIFEST, {"schema_version": SCHEMA_VERSION, "assets": [], "resources": []})
    if manifest.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("unsupported pixel asset manifest schema")
    return manifest


def store_digest_file(root: Path, path: Path, data: bytes) -> None:
    destination = root / path
    if destination.exists():
        if destination.read_bytes() != data:
            raise ValueError(f"immutable asset cache mismatch: {path.as_posix()}")
        return
    atomic_write(destination, data)


def token_score(query: str, candidate: dict) -> int:
    tokens = re.findall(r"[\w-]+", query.casefold(), re.UNICODE)
    haystack = " ".join([
        candidate["name"], candidate.get("kind", ""), *candidate.get("tags", []),
        candidate["candidate_id"],
    ]).casefold()
    return sum(1 for token in tokens if token in haystack) if tokens else 1


def search_assets(
    root: Path, query: str, *, kind: str | None = None, license_filter: str | None = None,
    view: str | None = None, limit: int = 12, github: bool = False,
) -> list[dict]:
    if not 1 <= limit <= 30 or len(query) > 240:
        raise ValueError("search accepts a maximum of 30 results and 240 query characters")
    registered = {entry["candidate_id"]: entry for entry in read_manifest(root)["assets"]}
    catalog = {
        **SOURCES,
        **read_json(root / CANDIDATES, {}),
    }
    if github and license_filter in (CC0, None) and kind in ("image", None) and view in ("unknown", None):
        newly_discovered = github_candidates(query, limit)
        with registry_write(root):
            cached = read_json(root / CANDIDATES, {})
            cached.update({row["candidate_id"]: row for row in newly_discovered})
            atomic_write(root / CANDIDATES, json_bytes(cached))
        catalog.update(cached)
    score = {name: token_score(query, candidate) for name, candidate in catalog.items()}
    names = sorted(catalog, key=lambda name: (name not in registered, -score[name], name))
    results = []
    for name in names:
        candidate = catalog[name]
        if not score[name] or any(
            wanted is not None and candidate.get(field) != wanted
            for field, wanted in (("kind", kind), ("license_id", license_filter), ("view", view))
        ):
            continue
        local = registered.get(name)
        results.append({
            "candidate_id": name, "provider": candidate["provider"], "name": candidate["name"],
            "source_url": candidate["source_url"], "native_grid": candidate.get("native_grid"),
            "kind": candidate["kind"], "view": candidate["view"], "author": candidate["author"],
            "license_id": candidate["license_id"],
            "license_evidence": local["license_evidence"] if local else candidate.get("license_blobs", [
                {"path": "LICENSE.txt", "source_url": candidate["source_url"]}
            ]),
            "preview": local["atlas"]["path"] if local else candidate.get("preview_url", candidate["source_url"]),
            "asset_id": local["asset_id"] if local else None, "match_reason": candidate["match_reason"],
        })
    return results[:limit]


def integer_tuple(value, size: int, name: str, minimum: int = 0) -> tuple:
    if not isinstance(value, (list, tuple)) or len(value) != size or any(
        type(number) is not int or number < minimum for number in value
    ):
        raise ValueError(f"{name} must contain {size} integers ≥ {minimum}")
    return tuple(value)


def atlas_rectangles(profile: dict, width: int, height: int) -> tuple[list, list | None, list, list]:
    grid = integer_tuple(profile["grid"], 2, "grid", 1) if "grid" in profile else None
    margin = integer_tuple(profile.get("margin", [0, 0]), 2, "margin")
    spacing = integer_tuple(profile.get("spacing", [0, 0]), 2, "spacing")
    if "rects" in profile:
        rects = [integer_tuple(rect, 4, "frame rectangle") for rect in profile["rects"]]
    elif grid:
        gw, gh = grid
        mx, my = margin
        sx, sy = spacing
        columns, extra_x = divmod(width - 2 * mx + sx, gw + sx)
        rows, extra_y = divmod(height - 2 * my + sy, gh + sy)
        if not (columns > 0 and rows > 0 and columns * rows <= MAX_FRAMES) or extra_x or extra_y:
            raise ValueError("atlas dimensions do not fit the declared grid, symmetric margin, and spacing")
        rects = [(mx + col * (gw + sx), my + row * (gh + sy), gw, gh)
                 for row in range(rows) for col in range(columns)]
    else:
        rects = [(0, 0, width, height)]
    if not 1 <= len(rects) <= MAX_FRAMES or len(set(rects)) != len(rects):
        raise ValueError("missing, repeated or excessive atlas frames")
    if any(not w or not h or x + w > width or y + h > height for x, y, w, h in rects):
        raise ValueError("atlas frame is outside the image")
    if grid and any((w, h) != grid for _, _, w, h in rects):
        raise ValueError("atlas frame dimensions differ from the declared native grid")
    return [list(rect) for rect in rects], list(grid) if grid else None, list(margin), list(spacing)


def validate_actions(data: dict, length: int) -> dict:
    if not isinstance(data, dict):
        raise ValueError("actions must be a mapping")
    for name, action in data.items():
        check_id(name)
        frames = action.get("frames")
        fps = action.get("fps")
        loop = action.get("loop")
        if not isinstance(frames, list) or not frames or len(frames) > MAX_FRAMES or any(
            type(index) is not int or not 0 <= index < length for index in frames
        ):
            raise ValueError(f"action {name!r} has invalid frame indices")
        if type(fps) not in (int, float) or not 0 < fps <= 60 or type(loop) is not bool:
            raise ValueError(f"action {name!r} requires fps in (0,60] and an explicit loop boolean")
    return data


def validate_anchors(data: dict, frames: list[list]) -> dict:
    if not isinstance(data, dict):
        raise ValueError("anchors must be a mapping")
    for name, coordinates in data.items():
        check_id(name)
        if len(coordinates) != len(frames):
            raise ValueError(f"anchor {name!r} requires one value per frame")
        for point, (_, _, width, height) in zip(coordinates, frames):
            x, y = integer_tuple(point, 2, f"anchor {name!r}")
            if x >= width or y >= height:
                raise ValueError(f"anchor {name!r} falls outside the frame")
    return data


def normalize_png(raw: bytes, profile: dict, kind: str) -> tuple[bytes, dict]:
    if len(raw) > MAX_PNG or not raw.startswith(PNG_SIGNATURE):
        raise ValueError("expected a bounded PNG image")
    with Image.open(io.BytesIO(raw), formats=("PNG",)) as source:
        width, height = source.size
        if width * height > MAX_PIXELS or source.n_frames != 1:
            raise ValueError("atlas exceeds pixel limit or has multiple image frames")
        image = source.convert("RGBA")
    frame_rects, grid, margin, spacing = atlas_rectangles(profile, width, height)
    actions = validate_actions(profile.get("actions", {}), len(frame_rects))
    anchors = validate_anchors(profile.get("anchors", {}), frame_rects)
    alpha = image.getchannel("A")
    if kind == "character":
        if grid is None or not actions or "feet" not in anchors:
            raise ValueError("character requires a uniform grid, actions, and per-frame foot anchors")
        visible = [alpha.crop((x, y, x + w, y + h)).getextrema() for x, y, w, h in frame_rects]
        if any(low != 0 or high == 0 for low, high in visible):
            raise ValueError("each character frame needs transparency and visible pixels")
    if grid and any(spacing):
        m_x, m_y = margin
        s_x, s_y = spacing
        frame_w, frame_h = grid
        # Spacing and margins are part of the declared layout. A nonempty separator
        # signals the wrong profile, not a reason to erase source pixels.
        if s_x and any(alpha.crop((x, 0, x + s_x, height)).getbbox()
                       for x in range(m_x + frame_w, width - m_x - s_x, frame_w + s_x)):
            raise ValueError("atlas has opaque pixels in a declared column gutter")
        if s_y and any(alpha.crop((0, y, width, y + s_y)).getbbox()
                       for y in range(m_y + frame_h, height - m_y - s_y, frame_h + s_y)):
            raise ValueError("atlas has opaque pixels in a declared row gutter")
    out = io.BytesIO()
    image.save(out, format="PNG", compress_level=9)
    return out.getvalue(), {
        "width": width, "height": height, "frames": frame_rects, "native_grid": grid,
        "margin": margin, "spacing": spacing, "actions": actions, "anchors": anchors,
    }


def acquire_archive(root: Path, candidate: dict, local_archive: Path | None, offline: bool) -> bytes:
    name = check_id(candidate["candidate_id"])
    cache = root / ASSETS / "archives" / f"{name}.zip"
    if local_archive is not None or cache.is_file():
        archive = local_archive or cache
        with archive.open("rb") as handle:
            return handle.read(MAX_ARCHIVE + 1)
    if candidate["provider"] == "original":
        return fixture_archive()
    if offline or candidate["provider"] == "reviewed":
        raise ValueError(f"offline source archive is missing: {name}")
    return kenney_archive(candidate)


def fetch_and_normalize(
    root: Path, candidate_id: str, *, profile: dict | None = None, archive: Path | None = None,
    offline: bool = False, cc_by_approval: dict | None = None,
) -> dict:
    name = check_id(candidate_id)
    candidate = SOURCES.get(name) or read_json(root / CANDIDATES, {}).get(name)
    if not candidate or candidate["candidate_id"] != name:
        raise ValueError("unknown candidate ID. Run search_assets first.")
    if candidate["license_id"] not in ACCEPTED_LICENSES:
        raise ValueError("asset has no accepted license")
    packed = None
    if candidate["provider"] == "github":
        if archive is not None or offline:
            raise ValueError("GitHub intake needs the pinned public blobs. Use lock_assets for offline reuse.")
        raw, evidence = read_github(candidate)
        revision = candidate["revision"]
        member = candidate["path"]
        profile = profile or {}
    else:
        is_original = candidate["provider"] == "original"
        packed = acquire_archive(root, candidate, archive, offline)
        if candidate["provider"] == "reviewed":
            pattern = re.compile(re.escape(candidate["archive_member"].casefold()))
        else:
            pattern = ORIGINAL_ATLAS if is_original else KENNEY_ATLAS
        member, raw, evidence = read_pack(packed, pattern)
        revision = digest(packed)
        if profile is None:
            profile = candidate.get("profile", FIXTURE_PROFILE if is_original else {"grid": [18, 18], "spacing": [1, 1]})
    if not evidence:
        raise ValueError("license evidence is missing")
    for path, data in evidence.items():
        actual = "project-original" if candidate["provider"] == "original" and data == FIXTURE_LICENSE else directory_license(data)
        if actual != candidate["license_id"]:
            raise ValueError(f"missing or conflicting asset license in {path}")
    approval = None
    if candidate["license_id"] == CC_BY:
        approval = (cc_by_approval or {}).get(name) or candidate.get("attribution")
        if not isinstance(approval, dict) or not all(approval.get(key) for key in ("author", "source_url", "modifications")):
            raise ValueError("CC BY requires an explicit author, source, and modification record")
    normalized, geometry = normalize_png(raw, profile, candidate["kind"])
    source_hash, norm_hash = digest(raw), digest(normalized)
    asset_id = f"asset-{digest(json_bytes([name, revision, source_hash, profile]))[:20]}"
    image_path = ASSETS / "store" / f"{norm_hash}.png"
    origin_path = ASSETS / "sources" / f"{source_hash}.png"
    evidence_files = [
        (source_member, ASSETS / "evidence" / f"{digest(data)}.txt", data)
        for source_member, data in sorted(evidence.items())
    ]
    manifest_entry = {
        "schema_version": SCHEMA_VERSION, "asset_id": asset_id, "candidate_id": name,
        "name": candidate["name"], "kind": candidate["kind"], "view": candidate["view"],
        "source_url": candidate["source_url"], "source_member": member,
        "revision": revision, "sha256": norm_hash, "source_sha256": source_hash,
        "source_path": origin_path.as_posix(), "author": candidate["author"],
        "license_id": candidate["license_id"], "license_url": LICENSE_URLS.get(candidate["license_id"]),
        "license_evidence": [
            {"member": label, "path": path.as_posix(), "sha256": digest(data)}
            for label, path, data in evidence_files
        ],
        "attribution": approval,
        "native_grid": geometry["native_grid"], "tags": candidate["tags"],
        "atlas": {
            "path": image_path.as_posix(), **{key: geometry[key] for key in ("width", "height", "frames", "margin", "spacing")},
        },
        "actions": geometry["actions"], "anchors": geometry["anchors"],
    }
    with registry_write(root):
        manifest = read_manifest(root)
        store_digest_file(root, origin_path, raw)
        store_digest_file(root, image_path, normalized)
        for label, path, data in evidence_files:
            store_digest_file(root, path, data)
        if packed is not None:
            pack_path = ASSETS / "store" / f"{revision}.zip"
            store_digest_file(root, pack_path, packed)
            manifest_entry["archive"] = pack_path.as_posix()
            cache = root / ASSETS / "archives" / f"{name}.zip"
            if not cache.exists() or cache.read_bytes() != packed:
                atomic_write(cache, packed)
        previous = next((row for row in manifest["assets"] if row["asset_id"] == asset_id), None)
        if previous is not None and previous != manifest_entry:
            raise ValueError("registered asset provenance changed. Approve a new revision explicitly.")
        if previous is None:
            manifest["assets"].append(manifest_entry)
            atomic_write(root / MANIFEST, json_bytes(manifest))
    return manifest_entry


def register_reviewed_archive(root: Path, row: dict) -> dict:
    """Register a local operator-approved source; online fetch never uses its URL."""
    name = check_id(row["candidate_id"])
    if not name.startswith("reviewed-") or row["license_id"] not in {CC0, CC_BY}:
        raise ValueError("reviewed archives require a reviewed-* ID and a CC0 or CC BY 4.0 licence")
    for key in ("name", "author", "source_url"):
        if not isinstance(row.get(key), str) or not row[key].strip() or "\n" in row[key]:
            raise ValueError(f"review record requires {key}")
    parsed = urllib.parse.urlsplit(row["source_url"])
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("source_url must name the original public HTTPS source")
    member = archive_path(row["archive_member"])
    if member.suffix.casefold() != ".png":
        raise ValueError("reviewed archive must specify an exact PNG member")
    kind, view = row["kind"], row["view"]
    if kind not in ("character", "prop", "tileset", "background", "image") or view not in ("side", "front", "top", "unknown"):
        raise ValueError("unknown reviewed asset kind or view")
    if not isinstance(row["profile"], dict) or not all(isinstance(tag, str) for tag in row["tags"]):
        raise ValueError("reviewed archives require a normalization profile and string tags")
    candidate = {
        "candidate_id": name, "provider": "reviewed", "name": row["name"], "kind": kind, "view": view,
        "license_id": row["license_id"], "author": row["author"], "source_url": row["source_url"],
        "archive_member": member.as_posix(), "profile": row["profile"], "tags": row["tags"],
        "native_grid": row["profile"].get("grid"), "match_reason": "Operator-reviewed local archive.",
    }
    if candidate["license_id"] == CC_BY:
        modifications = row.get("modifications")
        if not isinstance(modifications, str) or not modifications.strip():
            raise ValueError("CC BY requires an explicit modification statement")
        candidate["attribution"] = {
            "author": candidate["author"], "source_url": candidate["source_url"], "modifications": modifications,
        }
    with registry_write(root):
        catalog = read_json(root / CANDIDATES, {})
        old = catalog.get(name)
        if old is not None and old != candidate:
            raise ValueError("reviewed candidate already exists. Use a new ID for a changed review record.")
        catalog[name] = candidate
        atomic_write(root / CANDIDATES, json_bytes(catalog))
    return candidate


def find_asset(manifest: dict, asset_id: str) -> dict:
    name = check_id(asset_id)
    asset = next((row for row in manifest["assets"] if row["asset_id"] == name), None)
    if asset is None:
        raise ValueError(f"unknown asset ID: {name}")
    return asset


def checked_file(root: Path, relative: str, expected_hash: str) -> Path:
    path = (root / archive_path(relative)).resolve()
    if not path.is_relative_to(root / ASSETS) or not path.is_file():
        raise ValueError(f"missing or unsafe project asset: {relative}")
    if digest(path.read_bytes()) != expected_hash:
        raise ValueError(f"asset checksum mismatch: {relative}")
    return path


def sprite_frames_text(asset: dict, actions: dict) -> bytes:
    rects = asset["atlas"]["frames"]
    used = sorted({index for animation in actions.values() for index in animation["frames"]})
    text = [
        f'[gd_resource type="SpriteFrames" load_steps={len(used)+2} format=3]',
        f'[ext_resource type="Texture2D" path="res://{asset["atlas"]["path"]}" id="1_atlas"]',
    ]
    for index in used:
        region = ", ".join(str(value) for value in rects[index])
        text.extend([
            f'[sub_resource type="AtlasTexture" id="Frame_{index}"]',
            'atlas = ExtResource("1_atlas")',
            f"region = Rect2({region})", "filter_clip = true",
        ])
    animations = []
    for name, action in sorted(actions.items()):
        frames = ", ".join(
            f'{{"duration": 1.0, "texture": SubResource("Frame_{index}")}}' for index in action["frames"]
        )
        loop = str(action["loop"]).lower()
        animations.append(f'{{"frames": [{frames}], "loop": {loop}, "name": &"{name}", "speed": {float(action["fps"])}}}')
    text.extend(["[resource]", "animations = [" + ",\n".join(animations) + "]"])
    return ("\n\n".join(text[:2]) + "\n\n" + "\n".join(text[2:]) + "\n").encode("utf-8")


def build_sprite_frames(
    root: Path, asset_id: str, target: str, *, actions: dict | None = None, required: tuple = (),
) -> dict:
    name = check_id(target)
    with registry_write(root):
        manifest = read_manifest(root)
        asset = find_asset(manifest, asset_id)
        checked_file(root, asset["atlas"]["path"], asset["sha256"])
        animations = validate_actions(actions if actions is not None else asset["actions"], len(asset["atlas"]["frames"]))
        if not animations:
            raise ValueError("missing action mapping")
        if missing := set(required) - animations.keys():
            raise ValueError(f"missing required actions: {', '.join(sorted(missing))}")
        filename = ASSETS / "sprite_frames" / f"{name}.tres"
        output = sprite_frames_text(asset, animations)
        row = {
            "resource_id": name, "asset_id": asset["asset_id"], "path": filename.as_posix(),
            "sha256": digest(output), "animations": {key: len(item["frames"]) for key, item in animations.items()},
        }
        existing = next((item for item in manifest["resources"] if item["resource_id"] == name), None)
        if existing is not None and existing != row:
            raise ValueError(f"sprite resource {name!r} already exists. Choose a new target ID for a changed asset or action mapping.")
        store_digest_file(root, filename, output)
        if existing is None:
            manifest["resources"].append(row)
            atomic_write(root / MANIFEST, json_bytes(manifest))
        return row


def notices(assets: list[dict]) -> bytes:
    lines = ["# Third-party pixel assets", ""]
    for row in assets:
        if row["license_id"] == "project-original":
            continue
        credit = row.get("attribution") or {}
        lines += [
            f"- {row['name']} by {credit.get('author', row['author'])}. {credit.get('source_url', row['source_url'])}",
            f"  {row['license_id']} {row['license_url']}",
            f"  Changes: {credit.get('modifications', 'Converted to RGBA PNG. Source pixel dimensions preserved.')}",
        ]
    return ("\n".join(lines) + "\n").encode("utf-8")


def lock_assets(root: Path, asset_ids: list[str]) -> dict:
    with registry_write(root):
        manifest = read_manifest(root)
        ids = sorted(set(asset_ids))
        if not ids:
            raise ValueError("at least one asset ID is required")
        assets = [find_asset(manifest, name) for name in ids]
        resources = [row for row in manifest["resources"] if row["asset_id"] in ids]
        entries = []
        for row in assets:
            checked_file(root, row["atlas"]["path"], row["sha256"])
            for evidence in row["license_evidence"]:
                checked_file(root, evidence["path"], evidence["sha256"])
            entries.append({
                "asset_id": row["asset_id"], "path": row["atlas"]["path"], "sha256": row["sha256"],
                "revision": row["revision"], "license_evidence": row["license_evidence"],
            })
        for resource in resources:
            checked_file(root, resource["path"], resource["sha256"])
        lock = {"schema_version": SCHEMA_VERSION, "assets": entries,
                "resources": sorted(resources, key=lambda item: item["resource_id"])}
        lock_data = json_bytes(lock)
        atomic_write(root / ASSETS / "assets.lock.json", lock_data)
        atomic_write(root / ASSETS / "THIRD_PARTY_ASSETS.md", notices(assets))
    return {**lock, "lock_sha256": digest(lock_data)}


def verify_godot_project(root: Path, godot: str | None = None) -> dict:
    lock = read_json(root / ASSETS / "assets.lock.json")
    if lock.get("schema_version") != SCHEMA_VERSION or not lock.get("resources"):
        raise ValueError("verification requires a versioned asset lock with built SpriteFrames")
    command = godot or next((path for name in ("godot_console", "godot4", "godot")
                             if (path := shutil.which(name))), None)
    if command is None:
        raise ValueError("Godot 4 is missing. Set --godot to its executable.")
    with tempfile.TemporaryDirectory(prefix="pixel-asset-check-") as directory:
        staging = Path(directory)
        (staging / "project.godot").write_text('config_version=5\n[rendering]\nrenderer/rendering_method="gl_compatibility"\n', encoding="utf-8")
        shutil.copyfile(PIPELINE / "verify_frames.gd", staging / "verify_frames.gd")
        for row in lock["assets"] + lock["resources"]:
            relative = archive_path(row["path"])
            path = checked_file(root, row["path"], row["sha256"])
            target = staging / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
        for asset in lock["assets"]:
            for evidence in asset["license_evidence"]:
                checked_file(root, evidence["path"], evidence["sha256"])
        (staging / "verify.json").write_bytes(json_bytes(lock["resources"]))
        # The isolated project makes the check exercise actual PNG import and
        # SpriteFrames loading without starting user scenes or editor plugins.
        base = [command, "--headless", "--path", str(staging)]
        for args in (["--editor", "--import", "--quit"], ["--script", "res://verify_frames.gd"]):
            result = subprocess.run(base + args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
            log = (result.stdout + "\n" + result.stderr).strip()
            if result.returncode or (args[0] == "--script" and "PIXEL_ASSET_VERIFY_OK" not in log):
                raise ValueError(f"Godot resource verification failed ({result.returncode}): {log[-2000:]}")
    return {
        "schema_version": SCHEMA_VERSION, "ok": True, "assets": len(lock["assets"]),
        "resources": [{"resource_id": row["resource_id"], "actions": row["animations"]} for row in lock["resources"]],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=GODOT_PROJECT)
    commands = parser.add_subparsers(dest="command", required=True)
    search = commands.add_parser("search_assets")
    search.add_argument("query", nargs="?", default="")
    search.add_argument("--kind")
    search.add_argument("--license-filter", choices=sorted(ACCEPTED_LICENSES))
    search.add_argument("--view")
    search.add_argument("--limit", type=int, default=12)
    search.add_argument("--github", action="store_true")
    fetch = commands.add_parser("fetch_and_normalize")
    fetch.add_argument("candidate_id")
    fetch.add_argument("--normalize-profile", type=Path)
    fetch.add_argument("--archive", type=Path)
    fetch.add_argument("--offline", action="store_true")
    fetch.add_argument("--cc-by-approval", type=Path)
    register = commands.add_parser("register_reviewed_archive")
    register.add_argument("record", type=Path)
    build = commands.add_parser("build_sprite_frames")
    build.add_argument("asset_id")
    build.add_argument("target")
    build.add_argument("--actions", type=Path)
    build.add_argument("--require", action="append", default=[])
    lock = commands.add_parser("lock_assets")
    lock.add_argument("asset_ids", nargs="+")
    verify = commands.add_parser("verify_godot_project")
    verify.add_argument("--godot")
    args = parser.parse_args()
    root = args.project.resolve()
    try:
        if not (root / "project.godot").is_file():
            raise ValueError("pixel asset destination must be an existing Godot project")
        if args.command == "search_assets":
            result = search_assets(root, args.query, kind=args.kind, license_filter=args.license_filter,
                                   view=args.view, limit=args.limit, github=args.github)
        elif args.command == "fetch_and_normalize":
            result = fetch_and_normalize(root, args.candidate_id, profile=read_json(args.normalize_profile) if args.normalize_profile else None,
                                         archive=args.archive, offline=args.offline,
                                         cc_by_approval=read_json(args.cc_by_approval) if args.cc_by_approval else None)
        elif args.command == "register_reviewed_archive":
            result = register_reviewed_archive(root, read_json(args.record))
        elif args.command == "build_sprite_frames":
            result = build_sprite_frames(root, args.asset_id, args.target,
                                         actions=read_json(args.actions) if args.actions else None, required=args.require)
        elif args.command == "lock_assets":
            result = lock_assets(root, args.asset_ids)
        else:
            result = verify_godot_project(root, args.godot)
        sys.stdout.buffer.write(json_bytes(result))
        return 0
    except (ValueError, TypeError, KeyError, OSError, zipfile.BadZipFile, subprocess.SubprocessError) as error:
        sys.stderr.write(f"pixel assets: {error}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
