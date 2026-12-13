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
                casts it only downloads it. It also gets a close-up of its face,
                closeups/<char_id>_eyes, which travels in the same package.
  more actions  A stored character was filmed doing only what the films so far had it do
                (needs.json in its folder says what). When this screenplay has it do something
                else, its source package comes back from the store, the clips it lacks are
                filmed, and both packages are stored again.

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
import threading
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
CLAIM_SECONDS = 10 * 60     # a claim not renewed for this long was left by a render that died
CLAIM_RENEW = 120.0         # the render that holds a claim renews it this often while it works
CLAIM_SETTLE = 4.0          # two claims written in the same moment: the later write stands
CLAIM_POLL = 30.0
# In a character's library folder: the story actions it has been filmed for so far.
NEEDS_FILE = "needs.json"

# How a casting describes each weapon prop to the picture and video models.
WEAPONS = {
    "assault_rifle": {"kind": "rifle", "weapon": "a worn black assault rifle", "arm": "rifle"},
    "matchlock_gun": {"kind": "rifle", "weapon": "a long matchlock musket with a wooden stock", "arm": "musket",
                      "fires": "fires one shot with a bright muzzle flash and strong recoil"},
    "ming_saber": {"kind": "blade", "weapon": "a heavy curved steel sabre", "arm": "sabre"},
    "peachwood_sword": {"kind": "blade",
                        "weapon": "a reddish-mahogany carved Daoist peachwood ritual sword with cinnabar dipper runes and a red silk tassel",
                        "arm": "sword"},
    "yao_claw": {"kind": "blade",
                 "weapon": "three long widely-separated curved razor-sharp bone-white monster talons with glowing crimson-purple tips growing from the fingers, never a club, stick, or baton",
                 "arm": "claw"},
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


def _write_claim(store: Store, char_id: str, token: str) -> None:
    store.write(_claim_key(char_id), json.dumps({"token": token, "at": time.time(),
                                                 "job": os.environ.get("JOB_ID", "")}).encode("utf-8"))


def claim(store: Store, char_id: str) -> str:
    """Say "this render is making the character". The claim's token when it is ours, "" when
    another render holds one that is still fresh."""
    held = _claim_of(store, char_id)
    if held and time.time() - float(held.get("at", 0)) < CLAIM_SECONDS:
        return ""
    token = uuid.uuid4().hex
    _write_claim(store, char_id, token)
    time.sleep(CLAIM_SETTLE)
    return token if (_claim_of(store, char_id) or {}).get("token") == token else ""


def keep_claim(store: Store, char_id: str, token: str):
    """Renew a claim for as long as the work takes, so the render waiting for it does not take
    a long making for a dead one. Returns what to call when the work is over, done or failed:
    it stops the renewing and withdraws the claim."""
    over = threading.Event()

    def renew() -> None:
        while not over.wait(CLAIM_RENEW):
            try:
                _write_claim(store, char_id, token)
            except Exception as exc:      # the store hiccuped; the next round writes it again
                print(f"pixel cast: could not renew the claim on {char_id}: {exc}", flush=True)

    thread = threading.Thread(target=renew, daemon=True)
    thread.start()

    def release() -> None:
        over.set()
        thread.join(timeout=30)
        store.delete(_claim_key(char_id))

    return release


def wait_out(store: Store, char_id: str, arrived=None) -> None:
    """Wait while another render holds a fresh claim on the character, or until `arrived` says
    that what was waited for is in the store."""
    while True:
        if arrived and arrived():
            return
        held = _claim_of(store, char_id)
        if not held or time.time() - float(held.get("at", 0)) >= CLAIM_SECONDS:
            return
        time.sleep(CLAIM_POLL)


def _zip(out: Path, files: list[tuple[Path, str]]) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, name in files:
            archive.write(path, name)
    return out


def face_closeup(casting: dict) -> str | None:
    """The close-up of a made character's face, <char_id>_eyes, drawn from its reference picture
    (one image edit). A film can do without it, so a failure is told and passed over."""
    char_id = casting["char_id"]
    plate = f"{char_id}_eyes"
    if (LIBRARY / "closeups" / plate / "closeup.json").is_file():
        return plate
    sys.path.insert(0, str(PIPELINE))
    meta = casting.get("meta") or {}
    try:
        import gen_character_closeups

        fal_key()
        gen_character_closeups.build_plate(gen_character_closeups.face_spec(
            char_id, title=f"{meta.get('name') or char_id}特写", era=str(meta.get("era") or ""),
            world=str(meta.get("world") or ""), appearance=str(casting.get("appearance") or ""),
            gender=str(casting.get("gender") or "m")), LIBRARY / "closeups")
    except (Exception, SystemExit) as exc:
        print(f"pixel cast: no face close-up for {char_id}: {exc}", flush=True)
        return None
    return plate


def pack_library(char_id: str, out: Path) -> Path:
    """What the player needs of a character: its folder, the close-up of its face, and any car
    built with it at the wheel."""
    files = [(path, f"characters/{char_id}/{path.relative_to(LIBRARY / 'characters' / char_id).as_posix()}")
             for path in sorted((LIBRARY / "characters" / char_id).rglob("*")) if path.is_file()]
    for prop in sorted((LIBRARY / "props").glob(f"*__{char_id}")):
        files += [(path, f"props/{prop.name}/{path.relative_to(prop).as_posix()}")
                  for path in sorted(prop.rglob("*")) if path.is_file()]
    face = LIBRARY / "closeups" / f"{char_id}_eyes"
    files += [(path, f"closeups/{face.name}/{path.relative_to(face).as_posix()}")
              for path in sorted(face.rglob("*")) if path.is_file()]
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
            if (len(parts) < 3 or parts[0] not in {"characters", "props", "closeups"} or ".." in parts
                    or Path(name).is_absolute()):
                raise SystemExit(f"{archive.name}: unexpected entry {name!r}")
            target = LIBRARY.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(bundle.read(name))
            brought.add("/".join(parts[:2]))
    return sorted(brought)


def unpack_source(archive: Path, char_id: str) -> None:
    """Put a source package back where make_character works: the clips and pictures in the
    tracer's cache, the casting and the tracing notes beside the others."""
    cache = PIPELINE / ".cache" / "traced" / char_id
    with zipfile.ZipFile(archive) as bundle:
        for name in bundle.namelist():
            parts = Path(name).parts
            if name == "casting.json":
                target = PIPELINE / "casting" / f"{char_id}.json"
            elif name == "traced.json":
                target = PIPELINE / "traced" / f"{char_id}.json"
            elif parts[:1] == ("clips",) and ".." not in parts and (
                    len(parts) == 2 or (len(parts) == 3 and parts[1] == "start")):
                target = cache.joinpath(*parts[1:])
            else:
                raise SystemExit(f"{archive.name}: unexpected entry {name!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(bundle.read(name))


def _checks() -> int:
    """The number of the checks a clip is looked over with today (make_character.CHECKS)."""
    sys.path.insert(0, str(PIPELINE))
    import make_character

    return int(make_character.CHECKS)


def note_needs(char_id: str, needs: list[str] | None) -> None:
    """Write down what the character has been filmed for (None: for everything) and under which
    checks its clips were looked over."""
    body = {"all": True} if needs is None else {"needs": sorted(needs)}
    body["checks"] = _checks()
    (LIBRARY / "characters" / char_id / NEEDS_FILE).write_text(json.dumps(body, indent=1) + "\n", encoding="utf-8")


def lacks(char_id: str, wanted: set[str]) -> bool:
    """Whether a stored character may still have to be filmed doing something this film uses.
    One stored before this was written down has to be looked at."""
    note = LIBRARY / "characters" / char_id / NEEDS_FILE
    if not note.is_file():
        return True
    filmed = json.loads(note.read_text(encoding="utf-8"))
    if int(filmed.get("checks", 1)) < _checks():
        return True         # its clips are due to be looked over again
    return not filmed.get("all") and not wanted <= set(filmed.get("needs") or [])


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


def sprite_provider_of(entry: dict, play: dict) -> str:
    """Which sprite backend builds a new character.

    Omitted on the cast entry, the screenplay, and ``PIXEL_SPRITE_PROVIDER`` means ``fal``,
    so existing tests that mock ``make_character`` keep working. ``gemini_banana`` (or ``auto``
    when a Gemini key is configured and the environment is not forcing ``fal``) uses Nano Banana.
    """
    chosen = ""
    for source in (
        entry.get("sprite_provider"),
        play.get("sprite_provider"),
        os.environ.get("PIXEL_SPRITE_PROVIDER"),
    ):
        if source is not None and str(source).strip():
            chosen = str(source).strip().lower()
            break
    if not chosen:
        return "fal"
    if chosen == "auto":
        if os.environ.get("PIXEL_SPRITE_PROVIDER", "").strip().lower() == "fal":
            return "fal"
        return "gemini_banana" if _gemini_configured() else "fal"
    return chosen


def banana_model_of(entry: dict, play: dict) -> str:
    """Nano Banana model for a cast entry. Defaults to the flash image model this project calls."""
    chosen = (
        entry.get("banana_model")
        or play.get("banana_model")
        or os.environ.get("PIXEL_BANANA_MODEL")
        or "gemini-2.5-flash-image"
    )
    return str(chosen).strip() or "gemini-2.5-flash-image"


def _gemini_configured() -> bool:
    """True when a Gemini key can be loaded. The key itself is never printed."""
    if os.environ.get("GEMINI_API_KEY", "").strip().strip("\"'"):
        return True
    sys.path.insert(0, str(PIPELINE))
    try:
        from providers.gemini_client import GeminiKeyMissingError, load_gemini_key
        load_gemini_key()
        return True
    except GeminiKeyMissingError:
        return False
    except Exception:
        return False


def gemini_key() -> str:
    """``GEMINI_API_KEY`` from the environment, the panel ``/worker-keys``, or gitignored env files.

    The secret is not written to stdout.
    """
    key = os.environ.get("GEMINI_API_KEY", "").strip().strip("\"'")
    callback, token = os.environ.get("CALLBACK_URL", "").strip(), os.environ.get("CALLBACK_TOKEN", "").strip()
    if not key and callback and token:
        request = urllib.request.Request(
            callback.rsplit("/", 1)[0] + "/worker-keys",
            headers={"Authorization": f"Bearer {token}", "User-Agent": "soundbook-worker"},
        )
        with urllib.request.urlopen(request, timeout=30) as reply:
            payload = json.loads(reply.read().decode("utf-8"))
        key = str(payload.get("gemini_key") or payload.get("GEMINI_API_KEY") or "").strip()
    if not key:
        sys.path.insert(0, str(PIPELINE))
        from providers.gemini_client import GeminiKeyMissingError, load_gemini_key
        try:
            key = load_gemini_key()
        except GeminiKeyMissingError:
            key = ""
    if not key:
        raise SystemExit(
            "a character has to be made and there is no GEMINI_API_KEY: set it on the panel "
            "(secret GEMINI_API_KEY) or in the environment"
        )
    os.environ["GEMINI_API_KEY"] = key
    return key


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


def _loadout_is_natural(loadout: dict) -> bool:
    """A claw, or a weapon weapons.json marks natural, is drawn as part of the body."""
    if loadout.get("natural") is True:
        return True
    if str(loadout.get("kind") or "") == "claw" or str(loadout.get("arm") or "") == "claw":
        return True
    sys.path.insert(0, str(PIXEL))
    import screenplay
    return screenplay.weapon_is_natural(str(loadout.get("prop") or ""))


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
    loadouts = []
    natural_weapons: list[str] = []
    for prop in weapons:
        loadout = {"prop": prop, **WEAPONS[prop]}
        if _loadout_is_natural(loadout):
            loadout["natural"] = True
            natural_weapons.append(prop)
        loadouts.append(loadout)
    for prop in screenplay.natural_weapon_needs(play, role_id):
        if prop not in natural_weapons:
            natural_weapons.append(prop)
    grip_variants = {
        name: sorted(actions)
        for name, actions in screenplay.grip_needs(play, role_id).items()
        if actions
    }
    theme_file = PIXEL / "themes" / str(play.get("theme")) / "theme.json"
    theme = json.loads(theme_file.read_text(encoding="utf-8")) if theme_file.is_file() else {}
    gender = "f" if str(described.get("gender") or "m").lower().startswith("f") else "m"
    grade = "lead" if described.get("grade") == "lead" else "support"
    name = str(entry.get("name") or described.get("name") or char_id)
    casting = {
        "char_id": char_id,
        "meta": {"art_family": str(described.get("art_family") or "pixel_v3"),
                 "name": name, "title": name, "era": str(described.get("era") or theme.get("era") or "modern"),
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
        "loadouts": loadouts,
        "video": os.environ.get("PIXEL_VIDEO_TIER", "economy"),
        "needs": sorted(screenplay.needs(play, role_id)),
    }
    if grip_variants:
        casting["grip_variants"] = grip_variants
    if natural_weapons:
        casting["natural_weapons"] = natural_weapons
    return casting


def _told(casting: dict, result: dict) -> dict:
    """What the panel should know about a character that has just been made or added to."""
    char_id = casting["char_id"]
    document = json.loads((LIBRARY / "characters" / char_id / "character.json").read_text(encoding="utf-8"))
    meta = casting.get("meta") or {}
    return {"char_id": char_id, "name": meta.get("name") or char_id, "world": meta.get("world") or "",
            "era": meta.get("era") or "", "tags": meta.get("tags") or [], "gender": casting.get("gender", "m"),
            "grade": casting.get("grade", "support"), "unarmed": bool(casting.get("unarmed", True)),
            "weapons": [loadout["prop"] for loadout in casting.get("loadouts", [])],
            "actions": sorted(document.get("actions") or {}), "appearance": casting.get("appearance", ""),
            "clips_rejected": sorted(result.get("clips_rejected") or {}),
            "closeups": [plate.name for plate in sorted((LIBRARY / "closeups").glob(f"{char_id}_eyes"))],
            "library_key": library_key(char_id), "source_key": source_key(char_id)}


def make(role_id: str, entry: dict, play: dict) -> dict:
    """Make the character a cast entry describes. Returns what the panel should know about it."""
    sys.path.insert(0, str(PIPELINE))
    casting = casting_for(role_id, entry, play)
    path = PIPELINE / "casting" / f"{casting['char_id']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(casting, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    if sprite_provider_of(entry, play) == "gemini_banana":
        gemini_key()
        import banana_sprites
        result = banana_sprites.make_banana_character(
            casting, model=banana_model_of(entry, play), library=LIBRARY / "characters",
        )
        note_needs(casting["char_id"], None)
        told = _told(casting, result if isinstance(result, dict) else {})
        told["sprite_provider"] = "gemini_banana"
        told["api_calls"] = int((result or {}).get("api_calls") or 0)
        told["estimated_cost_usd"] = (result or {}).get("estimated_cost_usd")
        return told
    import make_character
    fal_key()
    result = make_character.make(path)
    note_needs(casting["char_id"], casting["needs"])
    face_closeup(casting)
    return _told(casting, result)


def add_actions(role_id: str, entry: dict, play: dict, store: Store, work: Path) -> dict | None:
    """Film what this screenplay has a stored character do that no film before it did. The clips
    and pictures it was made from come back from the store, so only the new clips are paid for
    and the new actions are the same person. Returns what the panel should know, or None when
    there was nothing to film."""
    sys.path.insert(0, str(PIXEL))
    sys.path.insert(0, str(PIPELINE))
    import make_character
    import screenplay

    if sprite_provider_of(entry, play) == "gemini_banana":
        # Banana sheets already contain the full action set; do not film FAL clips for them.
        note_needs(str(entry["char"]), None)
        return None
    char_id = str(entry["char"])
    path = PIPELINE / "casting" / f"{char_id}.json"
    source = work / f"{char_id}.source.zip"
    if store.usable and store.get(str(entry.get("source_key") or source_key(char_id)), source):
        unpack_source(source, char_id)
    if not path.is_file():
        print(f"pixel cast: {char_id} has no source package; it keeps the actions it has", flush=True)
        return None
    casting = json.loads(path.read_text(encoding="utf-8"))
    face_closeup(casting)       # one made before faces were drawn gets its face now
    note = LIBRARY / "characters" / char_id / NEEDS_FILE
    looked = int(json.loads(note.read_text(encoding="utf-8")).get("checks", 1)) if note.is_file() else 1
    whole = casting.get("needs") is None        # filmed doing everything its kit has
    if not whole:
        casting["needs"] = sorted(set(casting["needs"]) | screenplay.needs(play, role_id))
    # The new clips start from the pictures the old ones started from.
    casting["keep_pictures"] = True
    casting["video"] = os.environ.get("PIXEL_VIDEO_TIER") or casting.get("video") or "economy"
    cache = PIPELINE / ".cache" / "traced" / char_id
    todo = [job["file"] for job in make_character.wanted_clips(casting)
            if not (cache / job["file"]).is_file() and not (job.get("picture") and (cache / job["picture"]).is_file())]
    if not todo and looked >= _checks():
        note_needs(char_id, casting["needs"])
        return None
    # Something new to film, or clips that were looked over under older checks: make_character
    # looks those over again and films again what no longer passes.
    print(f"pixel cast: {char_id} is gone over again" + (f", and filmed doing {len(todo)} more: {', '.join(todo)}" if todo else ""),
          flush=True)
    fal_key()
    path.write_text(json.dumps(casting, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    result = make_character.make(path)
    note_needs(char_id, casting["needs"])
    return {**_told(casting, result), "added": sorted(todo)}


def _ensure_crisp_character_package(char_id: str) -> None:
    """Guarantee fetched or newly made character packages have binary alpha and art_family metadata."""
    import numpy as np
    from PIL import Image

    folder = LIBRARY / "characters" / char_id
    cjson = folder / "character.json"
    if not cjson.is_file():
        return
    doc = json.loads(cjson.read_text(encoding="utf-8"))
    if not str(doc.get("art_family") or "").strip():
        doc["art_family"] = "pixel_v3"
        cjson.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    pngs = [folder / "sheet.png"]
    vdir = folder / "variants"
    if vdir.is_dir():
        pngs.extend(sorted(vdir.glob("*.png")))
    for png in pngs:
        if not png.is_file():
            continue
        arr = np.asarray(Image.open(png).convert("RGBA"), dtype=np.uint8)
        alpha = arr[:, :, 3]
        if not ((alpha > 0) & (alpha < 255)).any():
            continue
        fixed = arr.copy()
        solid = alpha >= 128
        fixed[:, :, 3] = np.where(solid, 255, 0)
        fixed[~solid, :3] = 0
        padded = np.pad(solid, 1, constant_values=False)
        rim = (padded[:-2, 1:-1] | padded[2:, 1:-1] | padded[1:-1, :-2] | padded[1:-1, 2:]) & ~solid
        fixed[rim] = (24, 18, 30, 255)
        Image.fromarray(fixed, "RGBA").save(png)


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
    """Fetch or make every cast character the library lacks, and have a character that was made
    for an earlier film filmed doing what this one adds. Returns the report."""
    sys.path.insert(0, str(PIXEL))
    import screenplay
    from production_screenplay import production_play

    screenplay_doc = dict(doc.get("screenplay") or {})
    if doc.get("sprite_provider") and not screenplay_doc.get("sprite_provider"):
        screenplay_doc["sprite_provider"] = doc["sprite_provider"]
    if doc.get("banana_model") and not screenplay_doc.get("banana_model"):
        screenplay_doc["banana_model"] = doc["banana_model"]
    play = production_play(screenplay_doc, LIBRARY)
    report: dict = {"fetched": [], "made": [], "cost_usd": 0.0}
    store = Store()
    before = spent()
    for role_id, entry in (play.get("cast") or {}).items():
        char_id = str(entry.get("char") or "")
        if not char_id:
            raise SystemExit(f"cast {role_id!r} names no character")
        described = isinstance(entry.get("casting"), dict)
        # A character a render made lives in the store and can be given more actions; one of the
        # checkout's own library is complete as it is.
        stored = described or bool(entry.get("library_key"))
        wanted = screenplay.needs(play, role_id) if stored else set()
        key = str(entry.get("library_key") or library_key(char_id))
        package = work / f"{char_id}.library.zip"
        sheet = LIBRARY / "characters" / char_id / "character.json"
        again = False       # another render was working on it: what it stored replaces what is here
        while True:
            if (again or not sheet.is_file()) and store.usable and store.get(key, package):
                unpack_library(package)
                _ensure_crisp_character_package(char_id)
                register(char_id)
                if char_id not in report["fetched"]:
                    report["fetched"].append(char_id)
                    print(f"pixel cast: {char_id} fetched from the store", flush=True)
            have = sheet.is_file()
            if not have and not described:
                raise SystemExit(f"cast {role_id!r}: no character {char_id!r} in the library or the store, "
                                 f"and no casting to make one from")
            if have and not (stored and lacks(char_id, wanted)):
                _ensure_crisp_character_package(char_id)
                break
            token = claim(store, char_id) if store.usable else ""
            if store.usable and not token:
                print(f"pixel cast: another render is working on {char_id}; waiting for it", flush=True)
                wait_out(store, char_id, None if have else (lambda: store.get(key, package)))
                again = True
                continue
            release = keep_claim(store, char_id, token) if token else None
            try:
                if have:
                    made = add_actions(role_id, entry, play, store, work)
                else:
                    print(f"pixel cast: making {char_id}", flush=True)
                    made = make(role_id, entry, play)
                _ensure_crisp_character_package(char_id)
                car_for(entry)
                if store.usable:
                    store.put(pack_library(char_id, package), library_key(char_id))
                    if made:
                        store.put(pack_source(char_id, work / f"{char_id}.source.zip"), source_key(char_id))
            finally:
                # Done or failed, the claim is over: a failure leaves the way open to try again.
                if release:
                    release()
            if made:
                report["made"].append(made)
            break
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
