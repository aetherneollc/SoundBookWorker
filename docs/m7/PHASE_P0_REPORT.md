# M7 P0 Phase Report

P0 is baseline audit and asset-license management (M7 section 21). This record covers the frozen M6 baseline, the FAIL-join gate, the M7.1 license system, and the three Kenney packs fetched on 2026-11-28. No phase gate was skipped: the frozen film still fails art and QC acceptance, and that result is recorded rather than treated as done.

## Modified / created files

Fetcher change in this step:

- `tools/m7/fetch_assets.py` — Kenney `assets/<slug>` hex `/download-link/<hex>` resolver and itch.io free `download_url` + `file/<upload>` resolver. Archives go to `assets/raw/`. Safe extracts go to `assets/normalized/<pack_id>/`. Zip Slip, Zip Bomb, `.py` blocking, SHA256 cache, and automatic `license_audit` are unchanged. Paid, login, and captcha responses still stop with manual-download instructions.

P0 modules and artifacts already in the working tree:

- `tools/m7/baseline_audit.py`, `tools/m7/test_baseline_audit.py`
- `tools/m7/license_audit.py`, `tools/m7/test_asset_license.py`
- `tools/m7/vision_qc.py`, `tools/m7/test_vision_and_art.py`
- `renderer/m7/art_director.py`, `renderer/m7/__init__.py`
- `renderer/prepare_stage3d.py` — `baseline` and `cinematic` profiles
- `tools/gen_episode_demo.py`, `tools/render_episode3d.py` — FAIL blocks episode join
- `tools/asset_registry.py` — license pre-gate and selection weights
- `tools/qc_pipeline.py`, `tools/test_qc_pipeline.py`
- `godot3d/player/cinematic/material_factory.gd`
- `godot3d/player/lighting_profiles.gd`, `godot3d/player/main.gd`, `godot3d/player/bay.gd`, `godot3d/player/prop_system.gd`
- `renderer/mux.py`, `renderer/scene_layout.py`
- `tools/gen_generality_manifests.py`
- `configs/asset_sources.json`, `configs/budget.json`, `configs/golden_frames.json`
- `outputs/baseline/BASELINE_AUDIT.md`
- `outputs/baseline/BASELINE_METRICS.json`
- `outputs/baseline/BASELINE_CONTACT_SHEET.jpg`
- `outputs/baseline/MIGRATION_PLAN.md`
- `ASSET_LICENSES.json`, `THIRD_PARTY_NOTICES.md`
- `assets/raw/`, `assets/normalized/`, `assets/licenses/evidence/`, `assets/quarantine/manifest.json`, `assets/purchased/README.md`
- `docs/m7/PHASE_P0_REPORT.md`

## Implemented functionality

**Baseline freeze and profiles.** `outputs/baseline/BASELINE_METRICS.json` (`generated_at_utc` `2026-11-28T12:13:02.612699+00:00`) measures the frozen four-act tree at `media/m6_3d/episode_demo` without changing that render. `prepare_stage3d` keeps two profiles: `baseline` retains `art_profile` and 1280×720; `cinematic` drops the retro art profile, keeps the style bible, and uses a physical-lens FOV (HIGH tier 1920×1080).

Headline numbers from that metrics file:

- 63 shots, 173.7083 s total, mean 2.7573 s, median 2.7083 s, min 1.0 s, max 5.625 s.
- Frame classes on 189 start/middle/end samples: 61 character close-up, 21 scene wide, 107 medium/other.
- Near-duplicate frame pairs 290 (233 cross-shot); near-duplicate shot pairs 73. Equipment/console candidates 20, of which 13 are repeated (18 pairs).
- Exposure on 189 samples: mean luma 36.1742, crushed black 40.5167%, blown highlights 0.2872%.
- Subject occupancy on 2859 telemetry samples: 240 head-clipped frames, 491 feet-clipped frames.
- Existing QC: 1 PASS (`act1_corridor`), 1 WARN (`act3_command`), 2 FAIL (`act2_medlab`, `act4_bay`).
- Render timing: 4169 frames in 69.774 s, 59.7501 FPS, 16.7364 ms/frame. `peak_metrics_available` is false.
- `episode_demo.mp4` is 173.875 s and `failed_acts_joined` is true for `act2_medlab` and `act4_bay`.
- Migration inventory: 448 modules (Worker 205, CF 243); decisions REUSE 298, DEPRECATE_IN_CINEMATIC 114, EXTEND 30, REPLACE_UNDER_CINEMATIC 6.

**FAIL gate.** `render_episode3d.qc_exit_code` maps QC FAIL to exit 1 even when the renderer process returns 0. `gen_episode_demo.render_and_join` refuses `join_acts` when any act report is FAIL. WARN joins only with `--allow-warn`. This does not rewrite the already joined frozen `episode_demo.mp4`.

**M7.1 open asset and license system.** Catalog, SHA256 cache, HTTP Range resume, Zip Slip / Zip Bomb limits, blocked `.py`/executable members, evidence copies under `assets/licenses/evidence/`, and quarantine for unknown or conflicting licenses. `publish_film` and `publish_asset_zip` are separate checks. License status is a hard pre-gate in asset selection (weights 30/25/20/15/10 for style, semantics, geometry, animation, render cost).

**QAL v1.0 versus CC0.** If metadata says CC0 and the archived license text is QAL, the result stays QAL-1.0 (`redistribute_raw` false). If metadata says QAL and the file text says CC0, the result still stays QAL-1.0. A CC0 claim plus a non-commercial or contradictory file becomes CONFLICT and is quarantined. The Quaternius archives already on disk have License.txt text that classifies as CC0-1.0 (`matched`). They were not re-downloaded. New catalog rows for those packs are marked QAL-1.0 so a later download cannot be upgraded to CC0 by the old label.

**Kenney download path.** The public button id is the hex of `assets/<slug>` from `source_url`. Checked id for `https://kenney.nl/assets/space-kit` is `6173736574732f73706163652d6b6974`. The same rule fetched the three packs below. itch.io free packs use the public CSRF `download_url` then `file/<upload>` form; that path was not called in this run. Manual and paid catalog rows never enter it.

**Fetched packs** (command exit 0, about 30 s, no blocked scripts):

| Pack | License.txt title | Zip bytes | SHA256 | Extracted files | Extracted bytes | Per-pack audit |
| --- | --- | ---: | --- | ---: | ---: | --- |
| `kenney_space_station_kit` | Space Station Kit (1.0) | 1,835,875 | `215e79bd5415cff93665183390f0343ed9acf87780306331013b78520170c6d8` | 497 | 5,254,043 | CC0-1.0, `matched`, production allowed |
| `kenney_factory_kit` | Factory Kit (3.0), from catalog URL `https://kenney.nl/assets/conveyor-kit` | 4,511,890 | `7e31fb2308e90304672bd15cd18fa9d9f02c03731a8cbc57a8e3e1c181dfb0a7` | 727 | 12,180,437 | CC0-1.0, `matched`, production allowed |
| `kenney_scifi_sounds` | Sci-Fi Sounds (1.0) | 5,875,104 | `119340f351a5098ad814f78719438c0da355a9ce8a4c8a3af6a8d48aa3d49e04` | 77 | 6,009,542 | CC0-1.0, `matched`, production allowed |

Kenney’s license text allows commercial use. Credit to Kenney is requested and not required. Each pack’s own proof file remains:

- `assets/licenses/evidence/kenney_space_station_kit_License.txt`
- `assets/licenses/evidence/kenney_factory_kit_License.txt`
- `assets/licenses/evidence/kenney_scifi_sounds_License.txt`

**Workspace re-audit** at `2026-11-28T12:38:53Z` wrote the root reports. `license_audit.py` treats each top-level folder under `assets/` as one pack, so the three directories are one row, `assets_normalized`: CC0-1.0, `verified_from_evidence`, `redistribute_raw` true, 1301 files. Summary: 39 packs, 25 production-allowed, 14 quarantined, `publish_film` 25 allowed / 14 blocked, `publish_asset_zip` 10 allowed / 29 blocked. License counts: CC0-1.0 10, CMU-Mocap 1, UNKNOWN 14, fal-ToS 14. The three `License.txt` files were copied onto the single name `assets_normalized_License.txt`, so that shared path is not a per-pack proof. Use the three `kenney_*_License.txt` files above.

**Standalone vision QC and Style Bible art director.** `vision_qc` scores an artistic rubric and maps low dimensions to defect tags. A missing API key returns `UNAVAILABLE` and `passed` false; it does not count as a pass. `art_director` loads `cinematic_scifi`, `cinematic_faceted`, `stylized_urban`, `cel_shaded`, and `stylized_historical`, requires 10 material rules, and generates a deterministic style bible from genre text. These modules do not yet gate a full episode render.

## Exact test commands and results

All commands were run from `D:\wordk\动态漫\SoundBookWorker`.

```text
python tools/m7/fetch_assets.py --pack kenney_space_station_kit --pack kenney_factory_kit --pack kenney_scifi_sounds
```

Exit 0. Three downloads, safe extracts, and per-pack CC0 audits as in the table above. Stderr was empty.

```text
python tools/m7/license_audit.py audit
```

Exit 0. Summary JSON:

```json
{
  "total_packs": 39,
  "production_allowed_count": 25,
  "quarantined_count": 14,
  "publish_film_allowed": 25,
  "publish_film_blocked": 14,
  "publish_asset_zip_allowed": 10,
  "publish_asset_zip_blocked": 29,
  "license_breakdown": {
    "CC0-1.0": 10,
    "CMU-Mocap": 1,
    "UNKNOWN": 14,
    "fal-ToS": 14
  }
}
```

```text
python -m unittest tools/m7/test_asset_license.py -v
```

Ran 12 tests in 0.365s. OK. Covers Zip Slip, Zip Bomb, `.py` blocking, SHA256 cache, manual paywall gate, QAL-versus-CC0 conflict, evidence quarantine, clean-zip exclusion, and the license pre-gate.

```text
python -m unittest tools/m7/test_baseline_audit.py tools/m7/test_vision_and_art.py -v
```

Ran 13 tests in 1.450s. OK. Covers baseline metrics and real artifact checks, profile separation, FAIL join blocking, vision rubric floors, missing-key non-pass, and style-bible validation.

## Output artifact paths

- `outputs/baseline/BASELINE_METRICS.json`
- `outputs/baseline/BASELINE_AUDIT.md`
- `outputs/baseline/BASELINE_CONTACT_SHEET.jpg` (1840×11336, 189 shot cells)
- `outputs/baseline/MIGRATION_PLAN.md`
- `ASSET_LICENSES.json`
- `THIRD_PARTY_NOTICES.md`
- `assets/raw/kenney_space_station_kit.zip`
- `assets/raw/kenney_factory_kit.zip`
- `assets/raw/kenney_scifi_sounds.zip`
- `assets/normalized/kenney_space_station_kit/`
- `assets/normalized/kenney_factory_kit/`
- `assets/normalized/kenney_scifi_sounds/`
- `assets/licenses/evidence/kenney_space_station_kit_License.txt`
- `assets/licenses/evidence/kenney_factory_kit_License.txt`
- `assets/licenses/evidence/kenney_scifi_sounds_License.txt`
- `assets/quarantine/manifest.json`

## Open issues / manual actions

- 14 assets stay quarantined with `production_allowed` false. They must not enter P1 production until each has a verified license:
  - `registry_atuo_rigged` (`media/assets3d/atuo/atuo_rigged.glb`, unspecified / fal-ai trellis note)
  - `untracked_characters_chen_ps2`
  - `untracked_characters_chen_ps2_v2`
  - `untracked_characters_linlan_ps2`
  - `untracked_characters_linlan_ps2_v2`
  - `untracked_chen_rig_rigged_face`
  - `untracked_linlan_rig_rigged_face`
  - `untracked_mocap_accad_Male1_A1_Stand`
  - `untracked_mocap_accad_Male1_A5_PickUpBox`
  - `untracked_mocap_accad_Male1_A6_LiftBox`
  - `untracked_mocap_accad_Male1_B15_WalkTurnAround`
  - `untracked_mocap_accad_Male1_B21_PutDownBoxToWalk`
  - `untracked_mocap_cmu_141_20_waiting`
  - `untracked_mocap_cmu_141_22_high_five`
- Optional paid Quaternius packs stay manual. Nothing was purchased. If they are bought later, drop the archive in `assets/purchased/<pack_id>/` and run `python tools/m7/fetch_assets.py --import-purchased <pack_id>`:
  - `quaternius_modular_scifi_megakit`
  - `quaternius_scifi_essentials`
  - `quaternius_ultimate_modular_ruins`
- `blender_human_base_meshes` is also manual and was not fetched.
- The workspace license row `assets_normalized` collapses three packs and three license filenames. Per-pack evidence files listed above are the ones to cite.
- The frozen `episode_demo.mp4` still contains the two FAIL acts. The new gate applies to later joins.
- Peak memory and VRAM were not in `stage-result.json`.
- The itch.io free resolver is in `fetch_assets.py` and was not used against the network in this run.
- Vision QC is standalone. Without an API key its status is `UNAVAILABLE`, not pass. It is not an episode gate yet.

## Added dependencies and licenses

No new Python package was added. The fetcher uses the existing `requests` library for the public Kenney and itch.io button flows.

The three new packs are CC0-1.0 as archived from each `License.txt` (`https://creativecommons.org/publicdomain/zero/1.0/`). Commercial use, modification, and raw redistribution are allowed. Kenney attribution is optional.

`configs/budget.json` keeps `fal_enabled` false and `paid_api_enabled` false. No fal.ai call was made.

## Performance and cost impact

- Fetch command wall time about 30 seconds. Downloaded 12,222,869 bytes. Extracted 23,444,022 bytes across 1,301 files.
- License re-audit and the unit tests finished in a few seconds.
- Cost of this step: $0. fal.ai stayed disabled.
- The frozen baseline render measurement remains 59.7501 FPS on CPU for the existing 1280×720 episode. This step did not re-render it.

## P1 entry criteria status

P0’s required outputs exist: frozen baseline metrics, a FAIL join gate, a license audit with quarantine, and three newly fetched CC0 packs with license proof. P1 (art direction, character rebuild, scene rebuild, and material normalization) can start on that basis.

P1 does not inherit a passing film. The frozen episode still has two FAIL acts, crushed exposure, repeated equipment shots, and head/feet crops. P1 must leave the 14 quarantined assets out of production, leave paid Quaternius packs unfetched unless they are actually purchased, and leave fal.ai off unless `configs/budget.json` is changed on purpose. The 12 golden-frame artistic gate in later sections is still ahead; it was not claimed here.
