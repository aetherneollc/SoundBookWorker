# M7 P1 Phase Report

P1 covers the Style Bible, the Blender Asset Factory, the rebuild of the four cinematic lead characters, a materialize + AO bake proof on a real Kenney asset, and the Set Designer / Set Assembler / Material Factory stack. Every result below came from real runs of Blender **4.5.10 LTS** (`C:\Program Files\Blender Foundation\Blender 4.5\blender.exe`, hash `6dc0b208d1b5`) on 2026-11-28, through `tools/m7/blender_run.py`.

## Outcome

- All four characters build, export and validate as `TIER_A` / `production_allowed: true`.
- Each has the 65-bone Quaternius skeleton with the rest pose matched joint by joint, 40 finger bones, and 10 facial BlendShapes.
- Each sits at 21–22k triangles, with zero NaN vertices or weights and no unweighted vertices.
- Each passes all six extreme-pose penetration and stretch checks with zero skin pokes.
- In the acceptance renders, no beauty frame has a clipped pixel (≥250) or a pure `#000000` pixel.
- `materialize` + `bake_ao` produce a production-allowed, AO-baked Kenney prop.

## Modified / created files

- `tools/m7/blender_run.py`: Blender 4.5 CLI fix. Host-side labels for the lineup and expression sheets. Labelling now runs before caching.
- `tools/blender/build_character.py`: runtime, topology, weight, budget and material fixes (listed below).
- `tools/blender/character_recipes.json`: garment budgets, Zhou collar and trim, Chen vest tone, Lin Lan ponytail.
- `tools/blender/render_previews.py`: exposure / look calibration, `--lineup` mode, prop framing.
- `tools/blender/materialize.py`: no longer classifies glTF-default roughness as fabric.
- `tools/blender/bake_ao.py`: unchanged; ran clean.
- `assets/approved/characters/{linlan,chen,director_zhou,dr_su}.glb` + `*_report.json`
- `outputs/golden_frames/characters/<id>/`: 21 files each (see Acceptance renders).
- `outputs/golden_frames/characters/silhouette_lineup.png`, `beauty_lineup.png`, `lineup_manifest.json`
- `assets/approved/props/sample_station_module.glb`: required by the P1 brief, although `assets/approved/props/` was not in the editable path list.
- `docs/m7/PHASE_P1_REPORT.md`

## Character metrics

These come from `assets/approved/characters/<id>_report.json` and `python tools/asset_registry.py validate --category character <glb>`.

| Character | Triangles | Bones / joints | Rest-pose match | Shape keys | Height (m) | Ground z | Weights | Pose check | Validator |
|---|---|---|---|---|---|---|---|---|---|
| `linlan` | 21,364 | 65 / 65 | true | 10 | 1.66 | 0.000 | ok | 6/6 pass | TIER_A |
| `chen` | 22,305 | 65 / 65 | true | 10 | 1.78 | 0.000 | ok | 6/6 pass | TIER_A |
| `director_zhou` | 22,099 | 65 / 65 | true | 10 | 1.83 | 0.000 | ok | 6/6 pass | TIER_A |
| `dr_su` | 22,156 | 65 / 65 | true | 10 | 1.63 | 0.000 | ok | 6/6 pass | TIER_A |

- **Shape keys:** `jawOpen`, `mouthFunnel`, `mouthSmile`, `mouthFrown`, `eyeBlink`, `browDown`, `browUp`, `browInnerUp`, `mouthSurprise`, `mouthTense`. They are present on both the body mesh and the eyebrow mesh.
- **Validator findings for all four:** 0 NaN vertices, 0 NaN weights, 0 zero-weight vertices, 0 out-of-range joints, and no issues.
- **Build cost:** each build takes about 3.4 s in Blender. Each GLB is about 12.5–13.2 MB, because 2048² skin, hair and normal textures are embedded.

Garment triangles (shell after Solidify):

- **Lin Lan:** jacket 3,592, trousers 2,316, boots 1,448 + sole 584, belt 896, harness 600.
- **Chen:** vest 3,412, shirt 2,476, cargo trousers 2,320, boots 1,476 + sole 612, tool belt 896, shoulder pad 546.
- **Zhou:** overcoat 3,576, trousers 2,316, boots 1,460 + sole 576, belt 896, trims 1,656 / 1,080 / 384 / 384.
- **Dr. Su:** lab coat 3,588, tunic 2,464, trousers 2,320, shoes 1,456 + sole 584.

### Pose check

There are six poses: rest T-pose, arms raised 135°, elbows bent 120°, torso twist 40°, deep knee bend 95°, and walk stride. Every pose on every character had **0 skin poke vertices** with a maximum poke depth of 0.0 m. The pass rule is pokes ≤ 0.5% at rest and ≤ 3% in other poses, plus over-stretched edges (>1.6× length) ≤ 1%.

| Character | Sampled skin vertices | Worst over-stretched edge ratio | Max single-edge stretch |
|---|---|---|---|
| `linlan` | 589 | 0.362% (knee bend) | 4.15× |
| `chen` | 225 | 0.292% (knee bend) | 3.26× |
| `director_zhou` | 364 | 0.446% (elbows) | 2.94× |
| `dr_su` | 672 | 0.263% (stride) | 3.74× |

Before the fixes, Lin Lan's knee bend failed at 1.38% over-stretched edges with a 110× maximum, and Zhou's stride failed at 4.09% with a 22.6× maximum.

## Blender 4.5.10 defects found and fixed

1. **CLI flag.** `blender_run.py` passed `--noaudio`. Blender 4.5 treated it as a file to open ("Cannot read file …\--noaudio") and nothing ran. Changed to `-noaudio`.
2. **BMesh slicing.** `bm.faces[::step]` raised `TypeError: slice indices must be integers`, because BMesh sequences do not support stepped slices. The code now slices `list(bm.faces)`.
3. **Empty belt / strap regions.** The Quaternius body has roughly 1.4 cm median and 3.5 cm 90th-percentile edges at the pelvis, so a 4 cm band never contained complete body faces (`garment utility_belt: empty region`). Belts are now 56-segment bands wrapped around the outermost surface, found by ray casts against the skin and every layer already built. Straps are ray-cast 3×29 grids. Both get clearance and Solidify.
4. **Helper mesh broke grounding.** An unskinned `Icosphere` in the source glTF sat 1 m below the feet. It produced ground −1.0 m, a 2.66 m character, armature scale 0.60, and a failed weight check. Unskinned helper meshes are now removed at import.
5. **Triangle budget.** The first build was 57,720 triangles: boots 16k, jacket 14k, and every Solidify rim beveled with 2 segments. Fixes:
   - Collapse-decimate each garment shell with X symmetry to a per-type budget before Solidify (upper 1,700, lower 1,100, boots 700; hidden inner layers 1,150).
   - Remove bevels from cloth shells and mark sharp edges at 55° instead.
   - Use 1-segment bevels on hard parts only.
6. **Weight-transfer artifacts.** Weights were transferred after Solidify, so inner and outer faces 4–7 mm apart got different weights, and the thin rim edges tore in deep poses. Fixes:
   - Weights now go onto the single-sided shell before Solidify, so both faces share them.
   - Laplacian weight smoothing (numpy) runs on every garment.
   - Belts, shoulder plates and small attachments are made rigid using their mean weights.
   - Trims inherit weights from their parent garment.
   - Skirt pelvis blending also happens on the shell.
7. **Torn seams.** The body is imported with `merge_vertices=False`, so every UV seam is an open crack, and extracted garment shells inherited those cracks. That produced:
   - Spurious boundary loops: Zhou's "collar trim" ran from the neck down the arm seam to the wrist.
   - Near-zero-length edges in the hem trims (65–78× stretch ratios).
   - A skipped hip pocket on Dr. Su (the ray found a seam gap).

   Shells are now welded with `remove_doubles(1e-4)` right after extraction, and trim loops are resampled every 1.8 cm and smoothed.
8. **Neckline over the shoulders.** The upper-garment top cut was a flat z threshold, and male shoulder tops sit at that height, so the neck boundary wandered out to |x| = 0.34 m. That produced a 68 cm-wide "collar" wall over Zhou's shoulders. The cut is now radial around the neck column (default 8.5 cm; 6.8 cm for Zhou's coat).
9. **Bare outer thighs.** The trouser mask clipped at |x| < 0.15 m, narrower than the female hips, so skin showed down the side of each thigh in every view. The limit is now the elbow x.
10. **Spikes.** Solidify `use_even_offset` shot long shards out of sliver triangles left by decimation (visible at hips and boots). Even offset is now off.
11. **Specular clipping.** Zhou's bare-metal trim clipped (44 px ≥250 in the face close-up). Trim and buckle get +0.16 roughness bias (0.32 → 0.48), matching the Style Bible's "broad and soft, not a mirror".
12. **Black crush in hair crevices.** Hair-to-skull crevices quantized to `#000000`. The hair texture remap floor was raised to 0.085 sRGB, and previews use AgX "Medium Low Contrast".
13. **Mesh names.** Exported mesh names were Blender data names (`NurbsCurve.065`, `belt_buckle.002`). They are now renamed to the object names.

## Acceptance renders

These are Cycles CPU renders: 24 samples, OpenImageDenoise, AgX "Medium Low Contrast" at −0.4 EV. Key / fill / rim area lights were cut about 50% after the first pass rendered the navy jacket as pale blue and the skin as near-white.

Each `outputs/golden_frames/characters/<id>/` directory contains:

- `front.png`, `three_quarter.png` (45°), `side.png`, `back.png`
- `silhouette.png` and `silhouette_40px.png`
- `face.png` and `hand.png`
- `expr_<shape>.png` × 10 and a labelled `expressions_sheet.png`
- a labelled `contact_sheet.png`
- `preview_manifest.json`

Contact sheets:

- `outputs/golden_frames/characters/linlan/contact_sheet.png`
- `outputs/golden_frames/characters/chen/contact_sheet.png`
- `outputs/golden_frames/characters/director_zhou/contact_sheet.png`
- `outputs/golden_frames/characters/dr_su/contact_sheet.png`

Four-character comparisons:

- `outputs/golden_frames/characters/silhouette_lineup.png`: the front row and a 90° side row, in A-pose (arms lowered 62°) so T-pose arms don't merge neighbouring silhouettes. Labels are on the bottom strip.
- `outputs/golden_frames/characters/beauty_lineup.png`

Exposure scan over every beauty PNG (silhouettes excluded): **0 clipped pixels, 0 pure-black pixels** in front, side, back, three-quarter, face, hand and all 40 expression renders. Face close-ups land at p1 = 45–55 and p99 = 209–213 (8-bit max channel). The composite contact sheets contain the intentionally black silhouette tiles.

### Visual review

I opened and reviewed the PNGs (with the Read tool) after each iteration.

**Silhouettes.** In the side row, all four are distinct:

- **Lin Lan:** upright and narrow, with a fitted jacket, a diagonal harness, and a high ponytail that clearly breaks the back of the head.
- **Chen:** broad chest, darker vest over the shirt, left shoulder pad, and tool-belt pouches front and back.
- **Zhou:** the tallest, with heavy shoulders, a standing collar with metal trim, and a coat skirt with a trimmed hem.
- **Dr. Su:** the most compact, with a chin-length bob and a short pale clinical coat over the tunic.

At 40 px tall, Chen and Zhou measure 23 px wide and the two women 21 px.

**Garments.** After fixes 3–10 there are no torn cuffs, waists or ankles, and no body poke-through in any view. The pose check agrees, with zero poke vertices in all 24 pose runs. Cuffs and boot tops end cleanly in the hand and boot views.

**Faces.** Geometry is clean: the facial sculpt deltas are small, and there are no holes or spikes. The expression sheets show readable jaw, blink, brow and smile deltas.

## Kenney + Blender materialize / AO bake proof

Source: `assets/normalized/kenney_space_station_kit/Models/GLB format/computer-system.glb`.

1. `python tools/m7/blender_run.py materialize -- --in <src> --style configs/styles/cinematic_scifi.json --out .tmp/p1/station_materialized.glb`
   - The first run classified Kenney's shared `colormap` atlas as `fabric` ("very rough"), because roughness 1.0 is just the glTF default when no factor is authored.
   - After the fix it is `painted_metal`: metallic 0.62, roughness 0.45.
   - 58.33% of atlas pixels in forbidden hues (green / yellow / near-black) were recoloured into the blue-gray family.
2. `python tools/m7/blender_run.py bake_ao -- --in .tmp/p1/station_materialized.glb --out assets/approved/props/sample_station_module.glb`
   - Method `cycles_cpu`: 16 samples, 1.5 m distance, 306 vertices.
   - AO mean 0.689, min 0.35 (the floor, so creases never crush).
3. Exported attributes: `COLOR_0`, `NORMAL`, `POSITION`, `TEXCOORD_0`.
4. `asset_registry validate --category prop`: `TIER_C`, `production_allowed: true`, 176 triangles, height 0.60 m, `y_min` 0.0, no issues.
5. A preview render showed clean painted-metal panels with AO in the screen and keyboard recesses. Prop previews now frame by footprint.

## P1 stack summary

- **Style Bible** (`configs/styles/cinematic_scifi.json`):
  - Palette: primary `#141D29`, secondary `#344554`, neutral `#79858F` / `#C6D6DC`, sole normal emissive `#44C8E2`, alert `#EF4237` reserved for danger.
  - Forbidden: pure black, green wall, yellow hazard, overexposed skin, saturated blue screen.
  - Ten material categories with roughness / metallic / normal / emissive rules.
  - `build_character.py` refuses recipes that violate it. All four recipes pass.
- **Blender Asset Factory** (`tools/m7/blender_run.py` + `tools/blender/*`):
  - Only scripts directly under `tools/blender/` can run; `--python-expr` and auto-exec are refused.
  - Content-addressed cache keyed on Blender version, script source, args and input file bytes.
  - Scripts: `build_character`, `render_previews` (single asset or `--lineup`), `materialize`, `bake_ao`.
- **Set Designer** (`renderer/m7/set_designer.py`): layered set specifications that mirror the Godot assembler's module kinds, with Kenney GLBs as optional dressing over procedural fallbacks.
- **Set Assembler** (`godot3d/player/cinematic/set_assembler.gd`):
  - Replaces `bay.gd` only under the `cinematic` profile.
  - Builds beveled primitives with vertex-colour AO, external GLB modules normalized through the Material Factory, and MultiMesh repeats.
  - No Forward+ features.
- **Material Factory** (`godot3d/player/cinematic/material_factory.gd`):
  - `stylized_pbr`, `faceted_surface`, `cel_shading` and `emissive_accent` modes for `gl_compatibility`.
  - `normalize_node_materials()` rewrites raw third-party materials against the Style Bible.
- **Tests:** `python -m pytest tools/m7/test_set_and_lighting.py tools/m7/test_vision_and_art.py -q` reports 16 passed, 25 subtests passed. All edited scripts byte-compile, and lints are clean.

## Remaining issues

1. **Validator static bounds.** `asset_registry.py` applies the armature node's scale and translation to skinned mesh nodes, which glTF says to ignore. It therefore reports `y_min` 0.026–0.043 m and heights about 6% short (Lin Lan 1.558 m). The exported data is correct:
   - Bind-space POSITION spans y −0.000 (soles) to 1.682 (top of ponytail), with the body crown at 1.660.
   - The inverse bind matrices carry the 1/scale.

   The validator still marks all four `grounded: true` within its 5 cm tolerance. Fixing the measurement belongs in `tools/asset_registry.py`, which was outside the P1 edit list.
2. **Dr. Su's coat.** It is a closed shell, with no open front, lapels or split hem, so in beauty renders it reads as a pale tunic-dress more than an open lab coat.
3. **Sleeves.** Outer-layer sleeves (Zhou's coat, Su's coat) look somewhat inflated in T-pose, because offset and clearance stack over the inner layer.
4. **Skin tone.** Skin reads paler and cooler than the recipe hex under AgX; for example, Lin Lan's cheek renders at about (210, 201, 197) from a `#C4A394` texture. Higher-contrast looks restore warmth but crush hair crevices to black, so contrast won.
5. **Front views of the women.** Lin Lan's front hair (trimmed `Hair_Long`) reads close to Dr. Su's bob. The ponytail separates them only in side and back views, which is why the lineup includes a side row.
6. **Zhou's coat length.** The skirt ends at knee + 0.16 m (mid-thigh), so it reads as a mid-length coat, not a floor-length one.
7. **GLB size.** About 13 MB each, from the embedded 2K textures. Downscaling to 1K would roughly quarter it.
8. **Pose-check coverage.** The check samples only skin vertices that remain after masking hidden body faces under clothing. Chen is the lowest at 225 vertices.
