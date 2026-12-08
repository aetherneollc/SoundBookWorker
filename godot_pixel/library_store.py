#!/usr/bin/env python3
"""The films' media (pictures, sound, music, fonts) lives in the media store, not in git.

git keeps the code and every description of the library (character.json, scene.json, prop.json,
music.json ...). The files they describe are packed, one zip per group, into the media store:
Cloudflare R2 with Google Drive behind it, the store the panel keeps everything else in.
`library.lock.json`, which is in git, names the packs this revision of the code needs and lists
what is in them.

    python godot_pixel/library_store.py status     what differs between the files here and the lock
    python godot_pixel/library_store.py pull       fetch the packs of the lock that are not in place
    python godot_pixel/library_store.py push       pack the groups that changed, upload, rewrite the lock

After `push`, commit library.lock.json: that commit is what makes the new files part of the code.
A new clone runs `pull` once; so does the render workflow before it renders.

Where the store is, by what the environment has. Reading tries each in this order, writing uses the first:
    PIXEL_LIBRARY_STORE=<folder>                                       a plain folder (tests, offline)
    R2_ENDPOINT, R2_BUCKET, AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY   R2 itself (the render workflow)
    SOUNDBOOK_PANEL=<url> (or CALLBACK_URL=<url>/api/callback) with    through the panel, which also
      SBMCP_TOKEN or CALLBACK_TOKEN                                    reads back from Drive a pack
                                                                       that R2 has let go
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
LOCK = HERE / "library.lock.json"
STORE_PREFIX = "pixel_library/base"
MEDIA = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".wav", ".ogg", ".mp3", ".mp4", ".ttf", ".otf"}
PACKED_SMALLER = {".wav", ".ttf", ".otf"}       # the rest is compressed already
SKIP_DIRS = {".cache", ".git", ".tmp", "__pycache__", "node_modules", "output", "outputs", "_experiments"}
LIBRARY = "godot_pixel/library"
# Media outside the library, by pack: pictures the documents show, source pictures of the pipeline.
OTHER = {
    "docs": ["godot_pixel/docs", "docs/img"],
    "proof": ["proof/fromart-state"],
    "manju-demo": ["manju/demo/source"],
    "pipeline": ["godot_pixel/asset_pipeline/char_bases", "godot_pixel/asset_pipeline/sources", "godot_pixel/palettes"],
}


class StoreError(RuntimeError):
    pass


# ---------------------------------------------------------------- what is here

def groups() -> dict[str, list[str]]:
    """Pack name -> the folders (from the repository root) whose media it holds. Every folder of
    the library is a pack of its own, so adding a prop does not upload the music again."""
    found = {}
    library = REPO / LIBRARY
    if library.is_dir():
        for folder in sorted(path for path in library.iterdir() if path.is_dir() and path.name not in SKIP_DIRS):
            found[f"library-{folder.name.lower().replace('_', '-')}"] = [f"{LIBRARY}/{folder.name}"]
    found.update(OTHER)
    return found


def media_under(roots: list[str]) -> list[str]:
    files = []
    for root in roots:
        base = REPO / root
        if not base.is_dir():
            continue
        for folder, names, entries in os.walk(base):
            names[:] = sorted(name for name in names if name not in SKIP_DIRS)
            for entry in sorted(entries):
                if Path(entry).suffix.lower() in MEDIA:
                    files.append((Path(folder) / entry).relative_to(REPO).as_posix())
    return sorted(files)


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def listing(roots: list[str]) -> dict[str, str]:
    """path -> sha256 of every media file under the roots."""
    return {path: sha256_of(REPO / path) for path in media_under(roots)}


def digest_of(files: dict[str, str]) -> str:
    """One hash for a set of files: it names the pack, so the same files are the same pack on any machine."""
    text = "".join(f"{path}\0{files[path]}\n" for path in sorted(files))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_lock() -> dict:
    if not LOCK.is_file():
        return {"version": 1, "store_prefix": STORE_PREFIX, "packs": {}}
    return json.loads(LOCK.read_text(encoding="utf-8"))


def write_lock(lock: dict) -> None:
    LOCK.write_text(json.dumps(lock, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def build_pack(files: dict[str, str], target: Path) -> None:
    """A zip of the files under their repository paths, in a fixed order with a fixed date."""
    with zipfile.ZipFile(target, "w") as archive:
        for path in sorted(files):
            info = zipfile.ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
            info.external_attr = 0o644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED if Path(path).suffix.lower() in PACKED_SMALLER else zipfile.ZIP_STORED
            archive.writestr(info, (REPO / path).read_bytes())


# ---------------------------------------------------------------- the store

class FolderStore:
    name = "folder"

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def has(self, key: str) -> bool:
        return (self.folder / key).is_file()

    def get(self, key: str, target: Path) -> bool:
        source = self.folder / key
        if not source.is_file():
            return False
        shutil.copyfile(source, target)
        return True

    def put(self, source: Path, key: str, sha256: str) -> None:
        target = self.folder / key
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)


class R2Store:
    name = "R2"

    def __init__(self) -> None:
        import boto3
        self.bucket = os.environ["R2_BUCKET"]
        self.client = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"],
                                   aws_access_key_id=os.environ["AWS_ACCESS_KEY_ID"],
                                   aws_secret_access_key=os.environ["AWS_SECRET_ACCESS_KEY"], region_name="auto")

    @staticmethod
    def _missing(exc: Exception) -> bool:
        return str(getattr(exc, "response", {}).get("Error", {}).get("Code", "")) in {"404", "NoSuchKey", "NotFound"}

    def has(self, key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
            return True
        except Exception as exc:
            if self._missing(exc):
                return False
            raise

    def get(self, key: str, target: Path) -> bool:
        try:
            self.client.download_file(self.bucket, key, str(target))
            return True
        except Exception as exc:
            if self._missing(exc):
                return False
            raise

    def put(self, source: Path, key: str, sha256: str) -> None:
        self.client.upload_file(str(source), self.bucket, key, ExtraArgs={"ContentType": "application/zip"})


class PanelStore:
    """Through the panel: PUT and GET /api/pixel-library/pack/<name>, with a bearer token.
    The way to the panel is not always a good line: a call that stalls or breaks off is made
    again, a few times, before it is given up."""

    name = "panel"
    TRIES = 4
    STALL_S = 60          # seconds without a byte before a call counts as stalled

    def __init__(self, base: str, token: str) -> None:
        self.base, self.token = base.rstrip("/"), token

    def _call(self, method: str, key: str, data: bytes | None = None, headers: dict | None = None, query: str = ""):
        name = key.rsplit("/", 1)[-1]
        request = urllib.request.Request(f"{self.base}/api/pixel-library/pack/{name}{query}", data=data, method=method,
                                         headers={"Authorization": f"Bearer {self.token}", "User-Agent": "library-store/1",
                                                  **(headers or {})})
        return urllib.request.urlopen(request, timeout=self.STALL_S)

    def _again(self, what: str, key: str, work):
        """Run `work`; a refusal by the panel is final, a broken or stalled line is tried again."""
        for attempt in range(1, self.TRIES + 1):
            try:
                return work()
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    return None
                if exc.code < 500 or attempt == self.TRIES:
                    raise StoreError(f"the panel answered {exc.code} to {what} {key}: "
                                     f"{exc.read().decode('utf-8', 'replace')[:200]}") from exc
            except (OSError, http.client.HTTPException) as exc:       # timeouts, resets, short reads
                if attempt == self.TRIES:
                    raise StoreError(f"could not {what} {key} through the panel: {exc}") from exc
            time.sleep(3 * attempt)

    def has(self, key: str) -> bool:
        def work() -> bool:
            with self._call("GET", key, query="?head=1") as response:
                return bool(json.loads(response.read().decode("utf-8")).get("exists"))
        return bool(self._again("look for", key, work))

    def get(self, key: str, target: Path) -> bool:
        def work() -> bool:
            with self._call("GET", key) as response, target.open("wb") as handle:
                shutil.copyfileobj(response, handle)
                length = response.headers.get("Content-Length")
            if length and target.stat().st_size != int(length):
                raise http.client.IncompleteRead(b"", int(length) - target.stat().st_size)
            return True
        return bool(self._again("fetch", key, work))

    def put(self, source: Path, key: str, sha256: str) -> None:
        data = source.read_bytes()

        def work() -> bool:
            with self._call("PUT", key, data=data,
                            headers={"Content-Type": "application/zip", "X-Content-SHA256": sha256}) as response:
                response.read()
            return True
        if not self._again("store", key, work):
            raise StoreError(f"the panel has no place for {key}")


def stores() -> list:
    """Every store the environment gives access to, in the order they are tried."""
    found = []
    folder = os.environ.get("PIXEL_LIBRARY_STORE", "").strip()
    if folder:
        found.append(FolderStore(Path(folder)))
    if os.environ.get("R2_ENDPOINT") and os.environ.get("R2_BUCKET") and os.environ.get("AWS_ACCESS_KEY_ID"):
        found.append(R2Store())
    panel = os.environ.get("SOUNDBOOK_PANEL", "").strip()
    callback = os.environ.get("CALLBACK_URL", "").strip()
    if not panel and callback.endswith("/api/callback"):
        panel = callback[:-len("/api/callback")]
    token = os.environ.get("SBMCP_TOKEN", "").strip() or os.environ.get("CALLBACK_TOKEN", "").strip()
    if panel and token:
        found.append(PanelStore(panel, token))
    return found


# ---------------------------------------------------------------- the three verbs

def status() -> dict[str, dict]:
    """For every group: the files that are new here, changed here, or named by the lock and not here."""
    lock = read_lock()["packs"]
    report = {}
    for name, roots in groups().items():
        here = listing(roots)
        want = (lock.get(name) or {}).get("files") or {}
        report[name] = {
            "new": sorted(path for path in here if path not in want),
            "changed": sorted(path for path in here if path in want and here[path] != want[path]),
            "missing": sorted(path for path in want if path not in here),
            "files": len(here),
        }
    for name in lock:
        if name not in report:
            report[name] = {"new": [], "changed": [], "missing": sorted(lock[name].get("files") or {}), "files": 0}
    return report


def push(only: list[str] | None = None, dry: bool = False, prune: bool = False) -> list[str]:
    """Pack every group whose files differ from the lock, upload the packs, rewrite the lock.
    Returns the names of the groups that were packed. A file the lock names that is not here is
    not taken for deleted unless `prune` says so: on a clone that has not pulled, nothing is here."""
    lock = read_lock()
    packs = lock.setdefault("packs", {})
    target = None
    done = []
    for name, roots in groups().items():
        if only and name not in only:
            continue
        here = listing(roots)
        gone = sorted(path for path in (packs.get(name) or {}).get("files") or {} if path not in here)
        if gone and not prune:
            raise StoreError(f"{name}: {len(gone)} file(s) the lock names are not here ({gone[0]} ...); "
                             "run pull first, or push --prune if they were deleted on purpose")
        if not here:
            if name in packs and not dry:
                del packs[name]          # the group has no media any more
                done.append(name)
            continue
        digest = digest_of(here)
        if (packs.get(name) or {}).get("digest") == digest:
            continue
        key = f"{STORE_PREFIX}/{name}-{digest[:16]}.zip"
        done.append(name)
        if dry:
            print(f"would pack {name}: {len(here)} files -> {key}")
            continue
        if target is None:
            available = stores()
            if not available:
                raise StoreError("no media store is configured (see the top of this file)")
            target = available[0]
        with tempfile.TemporaryDirectory(prefix="library-pack-") as scratch:
            archive = Path(scratch) / "pack.zip"
            build_pack(here, archive)
            sha256 = sha256_of(archive)
            size = archive.stat().st_size
            target.put(archive, key, sha256)
            print(f"{name}: stored {len(here)} files, {size / 1e6:.1f} MB, as {key} ({target.name})")
        packs[name] = {"key": key, "digest": digest, "sha256": sha256, "bytes": size, "files": here}
        write_lock(lock)                 # after every pack: an interrupted push loses nothing
    if done and not dry:
        write_lock(lock)
    return done


def pull(only: list[str] | None = None, force: bool = False, quiet: bool = False) -> list[str]:
    """Fetch and unpack every pack of the lock whose files are not all here as the lock has them.
    Returns the names of the packs that were fetched."""
    lock = read_lock()["packs"]
    fetched = []
    available = None
    for name, pack in sorted(lock.items()):
        if only and name not in only:
            continue
        files = pack.get("files") or {}
        if not force and all((REPO / path).is_file() and sha256_of(REPO / path) == digest for path, digest in files.items()):
            continue
        if available is None:
            available = stores()
            if not available:
                raise StoreError(f"{name} is not here and no media store is configured (see the top of this file)")
        with tempfile.TemporaryDirectory(prefix="library-pack-") as scratch:
            archive = Path(scratch) / "pack.zip"
            source = next((store for store in available if store.get(pack["key"], archive)), None)
            if source is None:
                raise StoreError(f"{pack['key']} is in none of the stores tried: {[store.name for store in available]}")
            # Every file is checked against the lock before anything is put in place: the pack is
            # trusted for what it holds, not for where it came from.
            with zipfile.ZipFile(archive) as bundle:
                held = {entry: bundle.read(entry) for entry in bundle.namelist()}
            wrong = [path for path, digest in files.items()
                     if path not in held or hashlib.sha256(held[path]).hexdigest() != digest]
            if wrong or set(held) - set(files):
                raise StoreError(f"{pack['key']} from {source.name} is not the pack the lock names "
                                 f"({len(wrong)} file(s) differ, {len(set(held) - set(files))} unlisted)")
            for path, data in held.items():
                destination = REPO / path
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(data)
        fetched.append(name)
        if not quiet:
            print(f"{name}: {len(files)} files from {source.name}")
    return fetched


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("verb", choices=("status", "pull", "push"))
    parser.add_argument("groups", nargs="*", help="only these packs (default: all)")
    parser.add_argument("--dry-run", action="store_true", help="push: say what would be packed, upload nothing")
    parser.add_argument("--force", action="store_true", help="pull: fetch even what is already in place")
    parser.add_argument("--prune", action="store_true", help="push: files the lock names that are gone here were deleted")
    args = parser.parse_args()
    try:
        if args.verb == "status":
            clean = True
            for name, entry in status().items():
                differs = entry["new"] or entry["changed"] or entry["missing"]
                clean = clean and not differs
                print(f"{name}: {entry['files']} files" + ("" if differs else ", as locked"))
                for kind in ("new", "changed", "missing"):
                    for path in entry[kind]:
                        print(f"  {kind:8}{path}")
            return 0 if clean else 1
        if args.verb == "pull":
            fetched = pull(args.groups or None, force=args.force)
            print(f"{len(fetched)} pack(s) fetched" if fetched else "everything the lock names is in place")
            return 0
        packed = push(args.groups or None, dry=args.dry_run, prune=args.prune)
        if not packed:
            print("nothing differs from the lock")
        elif args.dry_run:
            print(f"{len(packed)} group(s) differ from the lock: {', '.join(packed)}")
        else:
            print(f"{len(packed)} group(s) packed: {', '.join(packed)}; commit godot_pixel/library.lock.json")
        return 0
    except StoreError as exc:
        print(f"library_store: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
