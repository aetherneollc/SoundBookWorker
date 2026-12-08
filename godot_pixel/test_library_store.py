"""library_store: media goes to the store in packs, the lock in git names them, pull puts them back."""

import json
import zipfile

import pytest

import library_store


@pytest.fixture
def tree(tmp_path, monkeypatch):
    """A small repository with a library, and a folder standing in for the media store."""
    repo, store = tmp_path / "repo", tmp_path / "store"
    files = {
        "godot_pixel/library/props/crate/sheet.png": b"crate-pixels",
        "godot_pixel/library/props/crate/prop.json": b"{}",
        "godot_pixel/library/sfx/thud.wav": b"RIFF" + b"\0" * 400,
        "godot_pixel/library/props/.cache/old.png": b"not-part-of-the-library",
        "docs/img/shot.jpg": b"a-picture-in-a-document",
    }
    for path, data in files.items():
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    monkeypatch.setattr(library_store, "REPO", repo)
    monkeypatch.setattr(library_store, "LOCK", repo / "godot_pixel" / "library.lock.json")
    monkeypatch.setenv("PIXEL_LIBRARY_STORE", str(store))
    for name in ("R2_ENDPOINT", "SOUNDBOOK_PANEL", "CALLBACK_URL"):
        monkeypatch.delenv(name, raising=False)
    return repo, store


def test_push_packs_media_only_one_pack_per_library_folder(tree):
    repo, store = tree
    assert sorted(library_store.push()) == ["docs", "library-props", "library-sfx"]
    lock = json.loads((repo / "godot_pixel" / "library.lock.json").read_text(encoding="utf-8"))
    props = lock["packs"]["library-props"]
    assert list(props["files"]) == ["godot_pixel/library/props/crate/sheet.png"]      # no json, nothing from .cache
    assert props["key"] == f"pixel_library/base/library-props-{props['digest'][:16]}.zip"
    with zipfile.ZipFile(store / props["key"]) as pack:
        assert pack.namelist() == ["godot_pixel/library/props/crate/sheet.png"]
    assert library_store.push() == []                                                  # nothing changed: nothing packed


def test_a_changed_file_repacks_its_group_alone(tree):
    repo, _ = tree
    library_store.push()
    before = json.loads((repo / "godot_pixel" / "library.lock.json").read_text(encoding="utf-8"))["packs"]
    (repo / "godot_pixel/library/props/crate/sheet.png").write_bytes(b"crate-repainted")
    report = library_store.status()
    assert report["library-props"]["changed"] == ["godot_pixel/library/props/crate/sheet.png"]
    assert not report["library-sfx"]["changed"]
    assert library_store.push() == ["library-props"]
    after = json.loads((repo / "godot_pixel" / "library.lock.json").read_text(encoding="utf-8"))["packs"]
    assert after["library-props"]["key"] != before["library-props"]["key"]
    assert after["library-sfx"] == before["library-sfx"]


def test_pull_puts_back_what_is_missing_or_different(tree):
    repo, _ = tree
    library_store.push()
    sheet, sound = repo / "godot_pixel/library/props/crate/sheet.png", repo / "godot_pixel/library/sfx/thud.wav"
    sheet.unlink()
    sound.write_bytes(b"damaged")
    assert library_store.pull() == ["library-props", "library-sfx"]
    assert sheet.read_bytes() == b"crate-pixels"
    assert sound.read_bytes() == b"RIFF" + b"\0" * 400
    assert library_store.pull() == []


def test_a_clone_that_has_not_pulled_cannot_push_the_library_away(tree):
    repo, _ = tree
    library_store.push()
    (repo / "godot_pixel/library/sfx/thud.wav").unlink()
    with pytest.raises(library_store.StoreError, match="run pull first"):
        library_store.push()
    assert library_store.push(prune=True) == ["library-sfx"]           # said on purpose, the file is dropped
    lock = json.loads((repo / "godot_pixel" / "library.lock.json").read_text(encoding="utf-8"))
    assert "library-sfx" not in lock["packs"]


def test_pull_refuses_a_pack_that_is_not_what_the_lock_names(tree):
    repo, store = tree
    library_store.push()
    lock = json.loads((repo / "godot_pixel" / "library.lock.json").read_text(encoding="utf-8"))
    with zipfile.ZipFile(store / lock["packs"]["library-props"]["key"], "w") as pack:
        pack.writestr("godot_pixel/library/props/crate/sheet.png", b"someone-else's-pixels")
    sheet = repo / "godot_pixel/library/props/crate/sheet.png"
    sheet.unlink()
    with pytest.raises(library_store.StoreError, match="not the pack the lock names"):
        library_store.pull()
    assert not sheet.exists()


def test_without_a_store_pull_says_so_only_when_something_is_missing(tree, monkeypatch):
    repo, _ = tree
    library_store.push()
    monkeypatch.delenv("PIXEL_LIBRARY_STORE")
    assert library_store.pull() == []                                  # everything is here: no store needed
    (repo / "godot_pixel/library/sfx/thud.wav").unlink()
    with pytest.raises(library_store.StoreError, match="no media store is configured"):
        library_store.pull()
