# Godot pixel asset intake

Run the CLI from the repository root with Python 3.11+, Pillow, and Godot 4 available. The default project is `godot_pixel`. Pass `--project` before the command to work against a different Godot project when building a locked episode bundle.

```powershell
$tool = "godot_pixel/asset_pipeline/pipeline.py"
python $tool search_assets industrial --kind tileset --license-filter CC0-1.0 --view side
python $tool search_assets "pixel sprites" --github
$entry = python $tool fetch_and_normalize original-investigator-fixture --offline | ConvertFrom-Json
python $tool build_sprite_frames $entry.asset_id investigator-v1 --require idle --require walk --require reach
python $tool lock_assets $entry.asset_id
python $tool verify_godot_project
```

Search returns stable candidate IDs. The Kenney IDs `kenney-pixel-platformer` and `kenney-pixel-platformer-industrial` name reviewed 18×18 packs. Intake obtains the ZIP from the publisher, validates its licence files and rejects conflicting or missing evidence. An operator who directly downloaded the official ZIP can supply it with `--archive <path>`. GitHub lookup searches public CC0 repositories and pins each matching PNG and governing licence blob to a commit. Registry search works offline. GitHub candidates default to a still PNG until an operator supplies a reviewed grid or explicit rectangle profile.

Each project keeps a manifest at `assets/pixel/manifest.json`, raw sources and normalized PNGs by SHA-256, licence evidence, and generated `SpriteFrames` under `assets/pixel/sprite_frames`. Each frame rectangle has the order `[x,y,width,height]`. Character profiles require transparent frames on one grid, a foot anchor for every frame, and a named action map. Actions contain ordered zero-based `frames`, `fps` and an explicit `loop` value. Add a `hand` anchor for actions with a prop or target. Project code can load `res://assets/pixel/sprite_frames/investigator-v1.tres` on an `AnimatedSprite2D` with nearest texture filtering.

`lock_assets` records the exact selected source revisions, normalized atlas and resource hashes, and licence evidence. It creates `THIRD_PARTY_ASSETS.md` for that selection. Carry the lock, the referenced atlas/resource files and their licence evidence with each offline render bundle. Verification checks those hashes and loads the locked resources in a temporary headless Godot project.

Official source pages · [Pixel Platformer](https://kenney.nl/assets/pixel-platformer) · [Industrial Expansion](https://kenney.nl/assets/pixel-platformer-industrial-expansion) · [GitHub licence filters](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository) · [Godot SpriteFrames](https://docs.godotengine.org/en/stable/classes/class_spriteframes.html)
