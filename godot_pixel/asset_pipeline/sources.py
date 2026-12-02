"""Reviewed pixel asset sources and bounded lookups."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import stat
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import PurePosixPath


CC0 = "CC0-1.0"
CC_BY = "CC-BY-4.0"
LICENSE_URLS = {
    CC0: "https://creativecommons.org/publicdomain/zero/1.0/",
    CC_BY: "https://creativecommons.org/licenses/by/4.0/",
}
ACCEPTED_LICENSES = {CC0, CC_BY, "project-original"}
MAX_ARCHIVE = 20 * 1024 * 1024
MAX_PNG = 8 * 1024 * 1024
MAX_EVIDENCE = 256 * 1024
MAX_JSON = 8 * 1024 * 1024
MAX_TREE_DIRS = 16
MAX_ZIP_ENTRIES = 2500
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
SAFE_NAME = re.compile(r"[a-zA-Z0-9_.-]{1,100}\Z")
SHA1 = re.compile(r"[0-9a-f]{40}\Z")
LICENSE_NAME = re.compile(r"(?:licen[cs]e|copying)(?:[-_.][a-z0-9_.-]+)?\Z", re.I)
GITHUB = "https://api.github.com"
KENNEY = "https://kenney.nl"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def git_blob_digest(data: bytes) -> str:
    return hashlib.sha1(f"blob {len(data)}\0".encode("ascii") + data).hexdigest()


def archive_path(value: str) -> PurePosixPath:
    parts = value.split("/")
    reserved = {"con", "prn", "aux", "nul"} | {
        f"{kind}{index}" for kind in ("com", "lpt") for index in range(1, 10)
    }
    if (
        not value
        or any(part in ("", ".", "..") or part.endswith((" ", ".")) for part in parts)
        or any(part.split(".", 1)[0].lower() in reserved for part in parts)
        or any(character in '<>:"\\|?*' or ord(character) < 32 for character in value)
    ):
        raise ValueError(f"unsafe asset path: {value!r}")
    return PurePosixPath(value)


class DenyRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_bytes(url: str, hosts: set[str], limit: int, headers: dict | None = None) -> bytes:
    """Accept only HTTPS requests to source-specific hosts, including redirects."""
    opener = urllib.request.build_opener(DenyRedirect())
    for _ in range(4):
        parsed = urllib.parse.urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.hostname not in hosts
            or parsed.port not in (None, 443)
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError(f"unexpected asset host: {parsed.hostname}")
        request = urllib.request.Request(
            url, headers={"User-Agent": "SoundBookWorker-PixelAssets/1.0", **(headers or {})}
        )
        try:
            with opener.open(request, timeout=12) as response:
                if int(response.headers.get("Content-Length") or 0) > limit:
                    raise ValueError("asset exceeds size limit")
                result = response.read(limit + 1)
                if len(result) > limit:
                    raise ValueError("asset exceeds size limit")
                return result
        except urllib.error.HTTPError as error:
            if error.code not in {301, 302, 303, 307, 308} or not error.headers.get("Location"):
                raise
            url = urllib.parse.urljoin(url, error.headers["Location"])
            error.close()
    raise ValueError("too many source redirects")


def directory_license(data: bytes) -> str | None:
    """Classify a licence grant using an explicit SPDX label or canonical text."""
    if len(data) > MAX_EVIDENCE:
        raise ValueError("license evidence exceeds size limit")
    text = data.decode("utf-8-sig").casefold()
    declared = {
        token.strip().upper()
        for token in re.findall(r"(?m)^\s*spdx-license-identifier:\s*([^\r\n]+)", text)
    }
    if len(declared) == 1:
        (license_id,) = declared
        return license_id if license_id in LICENSE_URLS else None
    if declared:
        return None
    cc0 = (
        "creativecommons.org/publicdomain/zero/1.0" in text
        or "cc0 1.0 universal" in text
        or "creative commons zero, cc0" in text
    )
    by = (
        "creativecommons.org/licenses/by/4.0" in text
        or "creative commons attribution 4.0 international" in text
    )
    competing = any(
        marker in text for marker in ("all rights reserved", "creativecommons.org/licenses/by-n", "creativecommons.org/licenses/by-sa", "permission is hereby granted", "gnu general public license", "apache license")
    )
    if competing or cc0 == by:
        return None
    return CC0 if cc0 else CC_BY


def read_pack(archive: bytes, member_pattern: re.Pattern) -> tuple[str, bytes, dict[str, bytes]]:
    if len(archive) > MAX_ARCHIVE or not archive.startswith(b"PK\x03\x04"):
        raise ValueError("expected a bounded ZIP archive")
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        entries = bundle.infolist()
        if len(entries) > MAX_ZIP_ENTRIES or sum(item.file_size for item in entries) > 96 * 1024 * 1024:
            raise ValueError("ZIP expanded size or member count exceeds limit")
        paths = {}
        for item in entries:
            path = archive_path(item.filename.rstrip("/") if item.is_dir() else item.filename)
            kind = stat.S_IFMT(item.external_attr >> 16)
            if kind not in (0, stat.S_IFREG, stat.S_IFDIR) or item.flag_bits & 1:
                raise ValueError(f"unsupported ZIP entry: {item.filename}")
            key = path.as_posix().casefold()
            if key in paths:
                raise ValueError(f"duplicate ZIP entry: {item.filename}")
            paths[key] = item
        matches = [
            item for name, item in paths.items()
            if not item.is_dir() and member_pattern.fullmatch(name)
        ]
        if len(matches) != 1:
            raise ValueError(f"expected one registered atlas in ZIP, found {len(matches)}")
        (atlas,) = matches
        if atlas.file_size > MAX_PNG:
            raise ValueError("atlas PNG exceeds size limit")
        atlas_dir = PurePosixPath(atlas.filename).parent
        evidence = {}
        for item in entries:
            path = PurePosixPath(item.filename)
            if item.is_dir():
                continue
            same_asset = path.parent == atlas_dir and path.name.lower().startswith(PurePosixPath(atlas.filename).stem.lower() + ".license")
            covers_parent = path.parent in (atlas_dir, *atlas_dir.parents) and LICENSE_NAME.fullmatch(path.name)
            if same_asset or covers_parent:
                if item.file_size > MAX_EVIDENCE:
                    raise ValueError("license evidence exceeds size limit")
                evidence[path.as_posix()] = bundle.read(item)
        return atlas.filename, bundle.read(atlas), evidence


def kenney_candidates() -> list[dict]:
    return [
        {
            "candidate_id": "kenney-pixel-platformer",
            "provider": "kenney", "slug": "pixel-platformer", "name": "Pixel Platformer",
            "kind": "tileset", "view": "side", "author": "Kenney", "license_id": CC0,
            "source_url": f"{KENNEY}/assets/pixel-platformer", "native_grid": [18, 18],
            "tags": ["pixel", "platformer", "room", "tiles", "平台", "走廊"],
            "match_reason": "Reviewed official 18×18 pack. Embedded evidence is verified at intake.",
        },
        {
            "candidate_id": "kenney-pixel-platformer-industrial",
            "provider": "kenney", "slug": "pixel-platformer-industrial-expansion",
            "name": "Pixel Platformer Industrial Expansion",
            "kind": "tileset", "view": "side", "author": "Kenney", "license_id": CC0,
            "source_url": f"{KENNEY}/assets/pixel-platformer-industrial-expansion", "native_grid": [18, 18],
            "tags": ["pixel", "platformer", "industrial", "factory", "corridor", "metal", "tiles", "工厂", "工业", "走廊"],
            "match_reason": "Reviewed official expansion with the same 18×18 grid as Pixel Platformer.",
        },
    ]


FIXTURE = {
    "candidate_id": "original-investigator-fixture",
    "provider": "original", "name": "Investigator sprite integration fixture",
    "kind": "character", "view": "side", "author": "SoundStoryWriter",
    "license_id": "project-original", "source_url": "project://godot_pixel/asset_pipeline/fixture.py",
    "native_grid": [18, 18], "tags": ["investigator", "character", "pixel", "调查员", "全身帧"],
    "match_reason": "Project-owned fixture with approved action names and transparent 1px atlas gutter.",
}


def kenney_archive(candidate: dict) -> bytes:
    source_path = "assets/" + candidate["slug"]
    source_url = f"{KENNEY}/{source_path}"
    response = fetch_bytes(
        f"{KENNEY}/download-link/{source_path.encode('ascii').hex()}",
        {"kenney.nl", "www.kenney.nl"}, MAX_EVIDENCE,
        {"Referer": source_url, "Accept": "application/json"},
    )
    link = json.loads(response).get("url")
    if not isinstance(link, str):
        raise ValueError("Kenney returned no official archive link")
    return fetch_bytes(link, {"kenney.nl", "www.kenney.nl", "cdn.kenney.nl"}, MAX_ARCHIVE)


def github_json(path: str, parameters: dict | None = None) -> dict:
    url = GITHUB + path
    if parameters:
        url += "?" + urllib.parse.urlencode(parameters)
    return json.loads(fetch_bytes(
        url, {"api.github.com"}, MAX_JSON,
        {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"},
    ))


def github_blob(repo: str, sha: str, max_bytes: int) -> bytes:
    if not SHA1.fullmatch(sha):
        raise ValueError("expected a GitHub blob SHA")
    value = github_json(f"/repos/{repo}/git/blobs/{sha}")
    if value.get("encoding") != "base64" or not 0 <= value.get("size", -1) <= max_bytes:
        raise ValueError("GitHub returned an unsupported blob")
    data = base64.b64decode("".join(value["content"].split()), validate=True)
    if len(data) != value["size"] or git_blob_digest(data) != sha:
        raise ValueError("GitHub blob hash does not match the pinned tree")
    return data


def github_tree(repo: str, tree_sha: str) -> list[dict]:
    path = f"/repos/{repo}/git/trees/"
    result = github_json(path + tree_sha, {"recursive": "1"})
    if not result.get("truncated"):
        return result["tree"]
    pending = [("", tree_sha)]
    entries = []
    for _ in range(MAX_TREE_DIRS):
        if not pending:
            return entries
        prefix, sha = pending.pop(0)
        directory = github_json(path + sha)
        if directory.get("truncated"):
            raise ValueError("GitHub directory tree is truncated")
        for item in directory["tree"]:
            name = prefix + item["path"]
            entries.append({**item, "path": name})
            if item["type"] == "tree":
                pending.append((name + "/", item["sha"]))
        pending.sort(key=lambda item: (not re.search(r"asset|sprite|tile|art", item[0], re.I), item[0].count("/"), item[0]))
    if pending:
        raise ValueError(f"GitHub repository exceeds the {MAX_TREE_DIRS}-directory scan limit")
    return entries


def github_candidates(query: str, limit: int) -> list[dict]:
    keywords = re.findall(r"[\w-]+", query, re.UNICODE)[:6]
    matches = github_json("/search/repositories", {
        "q": " ".join(keywords or ["pixel", "sprites"]) + " license:cc0-1.0",
        "per_page": 3,
    })
    candidates = []
    for repo_item in matches.get("items", []):
        repo = str(repo_item.get("full_name", ""))
        if not repo_item.get("license") or repo_item["license"].get("spdx_id") != CC0:
            continue
        if len(repo.split("/")) != 2 or not all(SAFE_NAME.fullmatch(part) and part not in {".", ".."} for part in repo.split("/")):
            continue
        branch = urllib.parse.quote(repo_item["default_branch"], safe="")
        commit = github_json(f"/repos/{repo}/commits/{branch}")
        revision, tree = commit["sha"], commit["commit"]["tree"]["sha"]
        if not SHA1.fullmatch(revision) or not SHA1.fullmatch(tree):
            raise ValueError("GitHub returned an invalid pinned commit")
        try:
            entries = github_tree(repo, tree)
        except ValueError:
            continue
        license_entries = {}
        assets = []
        for item in entries:
            if item["type"] != "blob" or item["mode"] not in {"100644", "100755"}:
                continue
            path = archive_path(item["path"])
            if LICENSE_NAME.fullmatch(path.name) or ".license" in path.name.casefold():
                license_entries.setdefault(path.parent, []).append(item)
            if path.suffix.lower() == ".png" and 0 < item.get("size", 0) <= MAX_PNG:
                assets.append((path, item))
        assets.sort(key=lambda pair: (
            not bool(re.search(r"sprite|tile|pixel|asset|art", pair[0].as_posix(), re.I)),
            pair[0].as_posix(),
        ))
        for path, item in assets[:20]:
            related = [
                evidence for ancestor in (path.parent, *path.parent.parents)
                for evidence in license_entries.get(ancestor, [])
                if LICENSE_NAME.fullmatch(PurePosixPath(evidence["path"]).name)
                or PurePosixPath(evidence["path"]).name.casefold().startswith(path.stem.casefold() + ".license")
            ]
            if not related:
                continue
            identity = f"{repo}@{revision}:{path.as_posix()}".encode()
            encoded_path = urllib.parse.quote(path.as_posix())
            candidates.append({
                "candidate_id": "github-" + digest(identity)[:20],
                "provider": "github", "name": path.name, "repo": repo, "revision": revision,
                "path": path.as_posix(), "blob_sha": item["sha"],
                "license_blobs": [
                    {"path": evidence["path"], "sha": evidence["sha"]}
                    for evidence in related
                ],
                "kind": "image", "view": "unknown", "author": repo.split("/")[0], "license_id": CC0,
                "source_url": f"https://github.com/{repo}/blob/{revision}/{encoded_path}",
                "preview_url": f"https://raw.githubusercontent.com/{repo}/{revision}/{encoded_path}",
                "native_grid": None, "tags": keywords,
                "match_reason": "Public CC0 search result pinned to an exact commit. Asset and governing licenses are checked before intake.",
            })
            if len(candidates) >= limit:
                return candidates
    return candidates


def read_github(candidate: dict) -> tuple[bytes, dict[str, bytes]]:
    image = github_blob(candidate["repo"], candidate["blob_sha"], MAX_PNG)
    evidence = {
        record["path"]: github_blob(candidate["repo"], record["sha"], MAX_EVIDENCE)
        for record in candidate["license_blobs"]
    }
    return image, evidence
