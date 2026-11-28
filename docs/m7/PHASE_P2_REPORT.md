# M7 P2 Phase Report

P2 wires the cinematic player to the VFX library and the 11-stage prop reactions, then renders the twelve M7.15 golden stills at 1920×1080 from the rebuilt characters in `assets/approved/characters/`. Godot is **4.7.2** (`godot_console.exe`). The numbers below are measured from the current PNGs with `deterministic_frame_checks`. The artistic VLM was not re-run on this correction pass.

## Outcome

- `godot_console.exe --path godot3d --headless --check-only` exits **0**.
- All **12** stills are lossless 1920×1080 PNGs. Every frame passes the deterministic exposure, contrast, and framing checks.
- Side-by-side JPEGs are `outputs/golden_frames/ab_gf_*.jpg`. The contact sheet is `outputs/golden_frames/GOLDEN_12_SHEET.jpg`.
- `outputs/golden_frames/characters/` was not rewritten.
- `python -m unittest tools/m7/test_p3_motion.py -v` — **10 tests, OK**.

## Correction pass

Six stills were re-rendered after the exposure and framing fixes:

- **gf_02, gf_03, gf_11.** Fill, background, and ambient sit in `[0.16, 0.25]`. Drama close-ups no longer clamp fill to 0.12 or exposure to 0.80. Corridor walls hold blue-slate instead of `#000000`. On gf_02 a measured wall sample is `(28, 38, 47)`, inside `#141D29`–`#243240`. gf_11 uses a warm key and fill, and the bay cyan practical is scaled down so the face is not green.
- **gf_11 expression.** `surprised` is one of the eight emotions in `facial_controller.gd`. It drives `browUp` 0.74 and `jawOpen` 0.16, then the idle path clamps the jaw at 0.16. A held `aa` gasp on Linlan’s speech line opens the mouth past that cap. Frame 20 telemetry: emotion `surprised`, intensity 1.0, `jawOpen` 0.539, `browUp` 0.74. The still shows the open mouth and raised brows under warm light.
- **gf_05.** Frame-20 telemetry puts `spare_sensor` and Chen’s right hand at world `[0.871, 1.217, 1.012]`. The camera looks at that point from 0.76 m, front-right, on an 85 mm cut. A cyan accent sits on the module. The shot field stays at the authored 100 mm so the manifest contract still matches.
- **gf_09.** The camera sits 3.5 m from the core at azimuth 22.5° (between the north cooling fin and the northeast strut), y = 1.35 m, looking at core y = 1.85 m, on a 50 mm cut. The cyan core and rings sit in the open gap. The shot field stays at the authored 85 mm.
- **gf_07.** Chen’s mark moved from `(-0.55, -0.10)` to `(-0.20, -0.10)`, 0.35 m away from the glass column at x = -0.75. The raised hand clears the column.

## Rendered frames

Paths are under `outputs/golden_frames/`. Luma is 8-bit. Clipped black is the share of pixels with luma 0–3. Clipped white is luma 252–255. Deterministic pass requires mean luma 12–235, clipped black ≤ 45%, clipped white ≤ 25%, and enough center contrast.

| Frame | Deterministic | Mean luma | Std luma | Black % | White % |
|---|---|---:|---:|---:|---:|
| `gf_01_corridor_wide.png` | PASS | 49.058 | 51.744 | 11.478 | 0.233 |
| `gf_02_shadow_full_body.png` | PASS | 59.410 | 57.783 | 4.335 | 0.186 |
| `gf_03_hero_face_closeup.png` | PASS | 64.698 | 30.860 | 0.161 | 0.000 |
| `gf_04_second_face_closeup.png` | PASS | 14.586 | 31.198 | 18.261 | 0.000 |
| `gf_05_key_item_hand.png` | PASS | 42.028 | 47.960 | 22.113 | 0.000 |
| `gf_06_medlab_wide.png` | PASS | 95.656 | 67.628 | 1.939 | 0.017 |
| `gf_07_ots_dialogue.png` | PASS | 122.504 | 61.346 | 0.824 | 0.000 |
| `gf_08_command_wide.png` | PASS | 92.436 | 72.675 | 4.677 | 0.027 |
| `gf_09_anomaly_device.png` | PASS | 70.714 | 51.162 | 0.691 | 0.232 |
| `gf_10_red_alert.png` | PASS | 62.098 | 65.012 | 24.595 | 0.060 |
| `gf_11_startled_expression.png` | PASS | 51.624 | 29.513 | 6.127 | 0.000 |
| `gf_12_layered_climax.png` | PASS | 42.296 | 49.065 | 41.874 | 0.041 |

**12/12 deterministic PASS.** No frame fails crushed black, and no frame fails white blowout.

## What the corrected stills show

- **gf_02.** Full-body Linlan in the corridor. The left wall is slate, the floor grate stays the bright plane, and the face and hands read. Black clip is 4.3%.
- **gf_03.** Linlan’s face fills the frame with a warm key and a shadow side. The corridor behind her is blue-slate, not a black field. Black clip is 0.2%, white clip is 0%.
- **gf_05.** Chen’s hand and the glowing cyan module are the center of the frame, seen from the front-right. The collar is no longer the subject.
- **gf_07.** Over-the-shoulder on Chen. His raised right hand has clear space beside the glass column.
- **gf_09.** The anomaly core and its rings sit in the gap between the containment struts. No dark pillar cuts the center of the glow. Surrounding panels are slate, black clip 0.7%.
- **gf_11.** Linlan’s face is warm, not green. The mouth is open and the brows are up.

## Files

- `tools/m7/golden_frames.py`
- `godot3d/player/lighting_profiles.gd`
- `outputs/golden_frames/gf_01_corridor_wide.png` through `gf_12_layered_climax.png`
- `outputs/golden_frames/ab_gf_*.jpg`
- `outputs/golden_frames/GOLDEN_12_SHEET.jpg`
- `outputs/golden_frames/GOLDEN_FRAMES_REPORT.md`
- `outputs/golden_frames/golden_frames_report.json`
- `docs/m7/PHASE_P2_REPORT.md`
