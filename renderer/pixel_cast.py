#!/usr/bin/env python3
"""Make sure every character a pixel screenplay casts is in the library before the stage is prepared.

    python renderer/pixel_cast.py manifest.json [report.json]

A cast entry names a character (`char`). When this checkout's library has no such character:

  in the store  The character was made for an earlier film. Its package is in the media store (the
                R2 bucket, which the panel keeps long-term in Google Drive and puts back before a
                render) under pixel_library/characters/<char_id>/, or at the entry's `library_key`.
                It is downloaded and unpacked into the library.
  `casting`     A description of someone new. The character is made now with
                godot_pixel/asset_pipeline/make_character.py, filming only the actions this
                screenplay uses, then packed and uploaded to the store, so the next film that
                casts it only downloads it.

The report lists what was fetched and what was made, with the store keys and the cost. The workflow
hands it to the panel, which offers the new characters to later stories.

Making a character needs FAL_KEY. When it is not in the environment it is asked of the panel:
CALLBACK_URL with its last path segment replaced by "worker-keys", authorised by CALLBACK_TOKEN.
PIXEL_LIBRARY_STORE names a folder to use as the store instead of R2 (local runs, tests).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import time
import urllib.request
import uuid
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PIXEL = ROOT / "godot_pixel"
LIBRARY = PIXEL / "library"
PIPELINE = PIXEL / "asset_pipeline"
STORE_PREFIX = "pixel_library/characters"
# A film is rendered once per picture format, side by side. Whichever render claims a new
# character first makes it; the other waits for the package instead of paying for it again.
CLAIM_SECONDS = 50 * 60     # a making that has run this long has died: the claim no longer holds
CLAIM_SETTLE = 4.0          # two claims written in the same moment: the later write stands
CLAIM_POLL = 30.0

# How a casting describes each weapon prop to the picture and video models.
WEAPONS = {
    "assault_rifle": {"kind": "rifle", "weapon": "a worn black assault rifle", "arm": "rifle"},
    "matchlock_gun": {"kind": "rifle", "weapon": "a long matchlock musket with a wooden stock", "arm": "musket",
                      "fires": "fires one shot with a bright muzzle flash and strong recoil"},
    "ming_saber": {"kind": "blade", "weapon": "a heavy curved steel sabre", "arm": "sabre"},
}


def library_key(char_id: str) -> str:
    return f"{STORE_PREFIX}/{char_id}/library.zip"


def source_key(char_id: str) -> str:
    return f"{STORE_PREFIX}/{char_id}/source.zip"


class Store:
    """The media store: R2 through its S3 interface, or a plain folder."""

    def __init__(self) -> None:
        folder = os.environ.get("PIXEL_LIBRARY_STORE", "").strip()
        self.folder = Path(folder) if folder else None
        self.bucket = os.environ.get("R2_BUCKET", "").strip()
        self.client = None
        if not self.folder and self.bucket and os.environ.get("R2_ENDPOINT"):
            import boto3
            self.client = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"],
                                       aws_access_key_id=os.environ["AWS_ACCESS_KEY_ID"],
                                       aws_secret_access_key=os.environ["AWS_SECRET_ACCESS_KEY"], region_name="auto")

    @property
    def usable(self) -> bool:
        return bool(self.folder or self.client)

    def get(self, key: str, dest: Path) -> bool:
        """Copy the object to dest. False when the store has no such object."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        if self.folder:
            source = self.folder / key
            if not source.is_file():
                return False
            shutil.copyfile(source, dest)
            return True
        if not self.client:
            return False
        try:
            self.client.download_file(self.bucket, key, str(dest))
        except Exception as exc:  # botocore's ClientError; a missing object is the usual case
            code = str(getattr(exc, "response", {}).get("Error", {}).get("Code", ""))
            if code in {"404", "NoSuchKey", "NotFound"}:
                return False
            raise
        return True

    def put(self, source: Path, key: str) -> None:
        if self.folder:
            target = self.folder / key
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        elif self.client:
            self.client.upload_file(str(source), self.bucket, key, ExtraArgs={"ContentType": "application/zip"})

    def read(self, key: str) -> bytes | None:
        """A small object's bytes, or None when the store has no such object."""
        if self.folder:
            source = self.folder / key
            return source.read_bytes() if source.is_file() else None
        if not self.client:
            return None
        try:
            return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except Exception as exc:
            code = str(getattr(exc, "response", {}).get("Error", {}).get("Code", ""))
            if code in {"404", "NoSuchKey", "NotFound"}:
                return None
            raise

    def write(self, key: str, data: bytes) -> None:
        if self.folder:
            target = self.folder / key
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        elif self.client:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType="application/json")

    def delete(self, key: str) -> None:
        if self.folder:
            (self.folder / key).unlink(missing_ok=True)
        elif self.client:
            self.client.delete_object(Bucket=self.bucket, Key=key)


def _claim_key(char_id: str) -> str:
    return f"{STORE_PREFIX}/{char_id}/making.json"


def _claim_of(store: Store, char_id: str) -> dict | None:
    data = store.read(_claim_key(char_id))
    try:
        return json.loads(data.decode("utf-8")) if data else None
    except ValueError:
        return None


def claim(store: Store, char_id: str) -> bool:
    """Say "this render is making the character". True when the claim is ours, False when
    another render holds one that is still fresh."""
    held = _claim_of(store, char_id)
    if held and time.time() - float(held.get("at", 0)) < CLAIM_SECONDS:
        return False
    token = uuid.uuid4().hex
    store.write(_claim_key(char_id), json.dumps({"token": token, "at": time.time(),
                                                 "job": os.environ.get("JOB_ID", "")}).encode("utf-8"))
    time.sleep(CLAIM_SETTLE)
    return (_claim_of(store, char_id) or {}).get("token") == token


def wait_for(store: Store, key: str, dest: Path, char_id: str) -> bool:
    """Wait for the render that claimed the character to store it. False when that render
    withdrew its claim (it failed) or the claim grew stale."""
    while True:
        if store.get(key, dest):
            return True
        held = _claim_of(store, char_id)
        if not held or time.time() - float(held.get("at", 0)) >= CLAIM_SECONDS:
            return False
        time.sleep(CLAIM_POLL)


def _zip(out: Path, files: list[tuple[Path, str]]) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, name in files:
            archive.write(path, name)
    return out


def pack_library(char_id: str, out: Path) -> Path:
    """What the player needs of a character: its folder, and any car built with it at the wheel."""
    files = [(path, f"characters/{char_id}/{path.relative_to(LIBRARY / 'characters' / char_id).as_posix()}")
             for path in sorted((LIBRARY / "characters" / char_id).rglob("*")) if path.is_file()]
    for prop in sorted((LIBRARY / "props").glob(f"*__{char_id}")):
        files += [(path, f"props/{prop.name}/{path.relative_to(prop).as_posix()}")
                  for path in sorted(prop.rglob("*")) if path.is_file()]
    return _zip(out, files)


def pack_source(char_id: str, out: Path) -> Path:
    """What it takes to give the character more actions later: its description, the pictures it
    was filmed from, the clips that were kept and the notes on them. Rejected takes are left out."""
    cache = PIPELINE / ".cache" / "traced" / char_id
    files = [(path, f"clips/{path.name}") for path in sorted(cache.glob("*")) if path.is_file()]
    # A pose drawn as one picture is traced against the picture it was drawn from.
    files += [(path, f"clips/start/{path.name}") for path in sorted((cache / "start").glob("*.pose.png"))]
    for path, name in ((PIPELINE / "casting" / f"{char_id}.json", "casting.json"),
                       (PIPELINE / "traced" / f"{char_id}.json", "traced.json")):
        if path.is_file():
            files.append((path, name))
    return _zip(out, files)


def unpack_library(archive: Path) -> list[str]:
    """Extract a library package into the library. Returns the folders it brought."""
    brought = set()
    with zipfile.ZipFile(archive) as bundle:
        for name in bundle.namelist():
            parts = Path(name).parts
            if len(parts) < 3 or parts[0] not in {"characters", "props"} or ".." in parts or Path(name).is_absolute():
                raise SystemExit(f"{archive.name}: unexpected entry {name!r}")
            target = LIBRARY.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(bundle.read(name))
            brought.add("/".join(parts[:2]))
    return sorted(brought)


def register(char_id: str) -> None:
    """List the character in its world's theme, as make_character does for one it has just made."""
    document = json.loads((LIBRARY / "characters" / char_id / "character.json").read_text(encoding="utf-8"))
    theme = PIXEL / "themes" / str(document.get("world")) / "theme.json"
    if not theme.is_file():
        return
    listing = json.loads(theme.read_text(encoding="utf-8"))
    cast = listing.setdefault("characters", [])
    if char_id not in cast:
        cast.append(char_id)
        theme.write_text(json.dumps(listing, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def fal_key() -> str:
    """FAL_KEY from the environment, or from the panel. Masked in the Actions log before use."""
    key = os.environ.get("FAL_KEY", "").strip()
    callback, token = os.environ.get("CALLBACK_URL", "").strip(), os.environ.get("CALLBACK_TOKEN", "").strip()
    if not key and callback and token:
        request = urllib.request.Request(callback.rsplit("/", 1)[0] + "/worker-keys",
                                         headers={"Authorization": f"Bearer {token}", "User-Agent": "soundbook-worker"})
        with urllib.request.urlopen(request, timeout=30) as reply:
            key = str(json.loads(reply.read().decode("utf-8")).get("fal_key") or "").strip()
    if not key:
        raise SystemExit("a character has to be made and there is no FAL_KEY: set it on the panel (secret FAL_KEY) "
                         "or in the environment")
    if os.environ.get("GITHUB_ACTIONS"):
        print(f"::add-mask::{key}", flush=True)
    os.environ["FAL_KEY"] = key
    return key


def casting_for(role_id: str, entry: dict, play: dict) -> dict:
    """The casting file for a new character, from the cast entry's description and what the
    screenplay has the role do."""
    sys.path.insert(0, str(PIXEL))
    import screenplay

    char_id, described = str(entry["char"]), dict(entry["casting"])
    if not str(described.get("appearance") or "").strip():
        raise SystemExit(f"cast {role_id!r}: the casting has no appearance to draw {char_id} from")
    weapons = [str(name) for name in (entry.get("weapons") or ([entry["weapon"]] if entry.get("weapon") else []))]
    unknown = [name for name in weapons if name not in WEAPONS]
    if unknown:
        raise SystemExit(f"cast {role_id!r}: no wording to draw {unknown} with; known weapons: {sorted(WEAPONS)}")
    theme_file = PIXEL / "themes" / str(play.get("theme")) / "theme.json"
    theme = json.loads(theme_file.read_text(encoding="utf-8")) if theme_file.is_file() else {}
    gender = "f" if str(described.get("gender") or "m").lower().startswith("f") else "m"
    grade = "lead" if described.get("grade") == "lead" else "support"
    name = str(entry.get("name") or described.get("name") or char_id)
    return {
        "char_id": char_id,
        "meta": {"name": name, "title": name, "era": str(described.get("era") or theme.get("era") or "modern"),
                 "world": str(play.get("theme") or described.get("world") or "modern"),
                 "tags": [str(tag) for tag in described.get("tags") or []],
                 "persona": {"age": str(described.get("age") or "adult"), "gender": gender,
                             "build": str(described.get("build") or "average")}},
        "appearance": str(described["appearance"]).strip(),
        "gender": gender,
        "noun": str(described.get("noun") or ("woman" if gender == "f" else "man")),
        # The same description always draws the same person.
        "seed": 7000 + int(hashlib.sha256(char_id.encode("utf-8")).hexdigest()[:6], 16) % 2000,
        "grade": grade,
        # Someone who is only ever seen armed needs no sheet of them empty-handed.
        "unarmed": bool(described.get("unarmed", grade == "lead" or not weapons)),
        "loadouts": [{"prop": prop, **WEAPONS[prop]} for prop in weapons],
        "video": os.environ.get("PIXEL_VIDEO_TIER", "economy"),
        "needs": sorted(screenplay.needs(play, role_id)),
    }


def make(role_id: str, entry: dict, play: dict) -> dict:
    """Make the character a cast entry describes. Returns what the panel should know about it."""
    sys.path.insert(0, str(PIPELINE))
    import make_character

    fal_key()
    casting = casting_for(role_id, entry, play)
    path = PIPELINE / "casting" / f"{casting['char_id']}.json"
    path.write_text(json.dumps(casting, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    result = make_character.make(path)
    document = json.loads((LIBRARY / "characters" / casting["char_id"] / "character.json").read_text(encoding="utf-8"))
    return {"char_id": casting["char_id"], "name": casting["meta"]["name"], "world": casting["meta"]["world"],
            "era": casting["meta"]["era"], "tags": casting["meta"]["tags"], "gender": casting["gender"],
            "grade": casting["grade"], "unarmed": casting["unarmed"],
            "weapons": [loadout["prop"] for loadout in casting["loadouts"]],
            "actions": sorted(document.get("actions") or {}), "appearance": casting["appearance"],
            "clips_rejected": sorted(result.get("clips_rejected") or {}),
            "library_key": library_key(casting["char_id"]), "source_key": source_key(casting["char_id"])}


def car_for(entry: dict) -> None:
    """A role that drives needs the car built with that character at the wheel."""
    vehicle, char_id = entry.get("vehicle"), str(entry.get("char"))
    if vehicle != "wasteland_suv_side" or (LIBRARY / "props" / f"{vehicle}__{char_id}" / "prop.json").is_file():
        return
    sys.path.insert(0, str(PIPELINE))
    import gen_wasteland_suv_side

    gen_wasteland_suv_side.build(driver_id=char_id)


def spent() -> float:
    ledger = Path(os.environ.get("PIXEL_FAL_LEDGER", "") or PIPELINE / "ledger.json")
    if not ledger.is_file():
        return 0.0
    entries = json.loads(ledger.read_text(encoding="utf-8")).get("entries", [])
    return round(sum(float(entry.get("estimated_cost_usd") or 0) for entry in entries), 2)


def ensure(doc: dict, work: Path) -> dict:
    """Fetch or make every cast character the library lacks. Returns the report."""
    play = doc.get("screenplay") if isinstance(doc.get("screenplay"), dict) else {}
    report: dict = {"fetched": [], "made": [], "cost_usd": 0.0}
    store = Store()
    before = spent()
    for role_id, entry in (play.get("cast") or {}).items():
        char_id = str(entry.get("char") or "")
        if not char_id:
            raise SystemExit(f"cast {role_id!r} names no character")
        if not (LIBRARY / "characters" / char_id / "character.json").is_file():
            package = work / f"{char_id}.library.zip"
            if store.usable and store.get(str(entry.get("library_key") or library_key(char_id)), package):
                unpack_library(package)
                register(char_id)
                report["fetched"].append(char_id)
                print(f"pixel cast: {char_id} fetched from the store", flush=True)
            elif isinstance(entry.get("casting"), dict):
                if store.usable and not claim(store, char_id):
                    print(f"pixel cast: another render is making {char_id}; waiting for it", flush=True)
                    if wait_for(store, library_key(char_id), package, char_id):
                        unpack_library(package)
                        register(char_id)
                        report["fetched"].append(char_id)
                        car_for(entry)
                        continue
                    if not claim(store, char_id):
                        raise SystemExit(f"cast {role_id!r}: {char_id} is being made by another render and did not arrive")
                print(f"pixel cast: making {char_id}", flush=True)
                try:
                    made = make(role_id, entry, play)
                    car_for(entry)
                    if store.usable:
                        store.put(pack_library(char_id, package), made["library_key"])
                        store.put(pack_source(char_id, work / f"{char_id}.source.zip"), made["source_key"])
                finally:
                    # Made or failed, the claim is done with: a failure leaves the way open to try again.
                    if store.usable:
                        store.delete(_claim_key(char_id))
                report["made"].append(made)
            else:
                raise SystemExit(f"cast {role_id!r}: no character {char_id!r} in the library or the store, "
                                 f"and no casting to make one from")
        car_for(entry)
    report["cost_usd"] = round(spent() - before, 2)
    return report


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    doc = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    report = ensure(doc, Path("pixel_cast_work"))
    out = Path(sys.argv[2] if len(sys.argv) > 2 else "pixel_cast_report.json")
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"fetched": report["fetched"], "made": [made["char_id"] for made in report["made"]],
                      "cost_usd": report["cost_usd"]}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
