# M7 P5 and P6 Phase Report

P5 is the per-shot orchestrator and scheduler, measured here with a real 72-frame Godot benchmark and three genre stills. P6 is the 10-minute episode split plus the SoundBookCF `cinematic3d` manifest envelope. Godot is **4.7.2.stable.official.ed1daf0bf** (`godot_console.exe`). Both profiles and all three stills used that same binary. No Godot player scripts were changed.

`python -m unittest tools/m7/test_p5_scheduler.py tools/m7/test_generalization.py -v` — **25 tests, OK**.

## Benchmark

Command: `python tools/m7/benchmark_render.py`.

Both windows are **72 frames at 1280×720**, 24 fps, `--rendering-method gl_compatibility --rendering-driver opengl3`. The player log for both runs is:

`OpenGL API 3.3.0 NVIDIA 572.97 - Compatibility - Using Device: NVIDIA - NVIDIA GeForce RTX 5060 Laptop GPU`

Mesa Lavapipe was **not** found (`vulkaninfo --summary` has no Lavapipe device; `VK_ICD_FILENAMES` and `VK_DRIVER_FILES` are unset). Vulkan Mobile was **not** started. The software Vulkan path was skipped.

| | M6 baseline | M7 cinematic |
| --- | ---: | ---: |
| Source | `media/m6_3d/episode_demo/act4_bay/stage3d.json` | `outputs/golden_frames/gf_12_layered_climax/stage3d.json` |
| Window | frames 221–292, shot `chen_enter_over_the_shoulder` (source is 1012 frames; the leading slate is skipped) | authored 24 frames held to 72, shot `gf_12_layered_climax` |
| Presented frames | 72 | 72 |
| Elapsed sec (player clock) | 1.431153 | 1.483799 |
| Wall sec (process, including load) | 8.066045 | 5.850151 |
| FPS | 50.309086 | 48.524093 |
| ms/frame | 19.877125 | 20.608319 |
| Godot CPU ms/frame | 1.71 | 1.58 |
| Godot GPU ms/frame | 1.27 | 1.65 |
| Peak memory MB | 358.175781 | 413.164063 |
| Render minutes per video minute | 0.477051 | 0.494600 |
| Profile cache hit rate | n/a | n/a |
| Failure rate | 0 | 0 |
| Movie bytes | 6,557,082 | 7,009,452 |

Cinematic / baseline elapsed ratio: **1.036786**. FPS ratio: **0.964519**. On this GPU the cinematic frame loop is about 3.7% slower and uses about 55 MB more peak working set. The baseline wall clock is longer because the act-4 bay load (retro art, rover, 11 props) is heavier than the held golden-frame stage. Movie Maker wrote 73 frames (72 timeline frames plus its one-frame pad) for each AVI.

Peak memory is the highest peak working set in the process tree. `godot_console.exe` is a 198 KB stub; the number above is the real engine process.

The player does not emit cache hit/miss counters, so the profile cache hit rate is n/a. The asset ledger (`media/assets3d/ledger.json`) has 14 completed entries, 0 cache hits, ledger cache hit rate **0.0**. Historical completed spend is **$6.80** (November 2026, largest entry $0.80, month cap $30, task cap $5). `fal_enabled` and `paid_api_enabled` are false. This benchmark made no fal call: **new M7 spend $0**.

Full write-up: `outputs/quality_reports/BENCHMARK_REPORT.md` and `outputs/quality_reports/benchmark_report.json`.

## Multi-genre stills

`python tools/m7/generalization_suite.py` compiled all five suites twice (the second compile matched the first) into `outputs/generalization/` and rendered three 1280×720 PNGs. Each still uses that suite’s style bible, set, and lighting, with the set’s establishing camera. Personas that have no approved GLB use a labeled approved body; the rooms are not the same set.

| Still | Style | Set | Lighting | Mean luma | What the frame shows |
| --- | --- | --- | --- | ---: | --- |
| `proof_urban_office.png` | `stylized_urban` | `urban_office` | `warm_interior` | 75.868 | Warm wood office, window wall, desk, two people. Stand-ins: Nora→`dr_su`, Hao→`chen`. |
| `proof_ancient_ruins.png` | `stylized_historical` | `ancient_ruins` | `daylight_natural` | 95.997 | Daylight stone court, broken columns, pale altar. Stand-ins: Aya→`linlan`, Shen→`director_zhou`. |
| `proof_scifi_new.png` | `cinematic_scifi` | `command_deck` | `cold_industrial` | 42.766 | New command-deck beat (`new_k_order`), cyan consoles, cold deck, two people. Stand-ins: Ortho→`director_zhou`, Mei→`linlan`. |

The contact sheet is `outputs/generalization/MULTI_GENRE_PROOF.jpg`. It was inspected: the three panels are the office, the ruins, and the command deck, from this Godot 4.7 binary, with no engine code change.

Compiled durations: `scifi_new_60s` 60.0 s, `scifi_remake_3m` 180.0 s, `urban_60s` 60.0 s, `historical_60s` 60.0 s, `full_episode_10m` 600.0 s.

## P5

- **Orchestrator** (`tools/m7/orchestrator.py`). Three QC tiers on one shot: technical QC, the eight-dimension artistic rubric, and silent-narrative comparison against the story beat. A critical or license failure stops that shot. Defect tags repair only the failed shot. Paid calls stay blocked while `configs/budget.json` has `paid_api_enabled: false` and `fal_enabled: false`.
- **Per-shot scheduler** (`renderer/m7/render_scheduler.py`). A document splits into `shot_001`…`shot_N` at one quality tier (STANDARD is 1280×720 at 24 fps). Mixed tiers are rejected before any shot runs. Each shot has a deterministic seed. Resume skips a shot only when `render_state.json` says completed and the video bytes still match `sha256`. Inter-shot continuity checks actor position, prop owner, and device state.
- **Benchmark and proofs.** The numbers and stills above.

## P6

### Ten-minute episode

`full_episode_10m` (“静默中继”) compiles to **600.0 seconds**, **6 scenes × 100.0 s**, **14,400 frames** at 24 fps. Checkpoint grain is the scene. The chain is `scene:01` through `scene:06` (corridor, med lab, command deck, corridor, anomaly bay, anomaly bay). Suite seed **164462702**. Each scene and each shot has its own sha256-derived seed, and a second compile produced the same document.

Budget estimate: **$0.00**, **0** paid API calls, inside the $5 task cap. `fal_enabled` is false. The planner’s `gpu_seconds` figure is 750 (frames / 24 × 1.25). That is an estimate, not a measured 10-minute render. This pass did not encode the 10-minute movie.

Resume after scenes 1 and 2 starts at `full_episode_10m:scene:03` and leaves scenes 3–6 pending: **9,600 frames**, estimated **$0.00**, 4 manifests. Record: `outputs/generalization/full_episode_10m_checkpoint.json`.

### SoundBookCF `cinematic3d`

SoundBookCF accepts `render_style: "cinematic3d"` on `PATCH /api/stories/:id` and stores it as `outline._render_style`. For a story (not an explainer), `applyStoryRenderManifest` writes the worker envelope:

- `renderer: "godot3d"`
- `production_profile: "cinematic"`
- `render_tier: "STANDARD"` (1280×720, 24 fps, the same tier these suites and the benchmark used)
- `style_id`: `stylized_historical` for historical/ancient genres, `stylized_urban` for urban/city genres, otherwise `cinematic_scifi`

The five worker suites use that same envelope. The three proof stills are those three `style_id` values rendered by the worker’s Godot cinematic player.

## Files

- `tools/m7/benchmark_render.py`
- `tools/m7/generalization_suite.py`
- `outputs/quality_reports/benchmark_report.json`
- `outputs/quality_reports/BENCHMARK_REPORT.md`
- `outputs/quality_reports/baseline_run/silent.avi`
- `outputs/quality_reports/cinematic_run/silent.avi`
- `outputs/generalization/scifi_new_60s.json`
- `outputs/generalization/scifi_remake_3m.json`
- `outputs/generalization/urban_60s.json`
- `outputs/generalization/historical_60s.json`
- `outputs/generalization/full_episode_10m.json`
- `outputs/generalization/full_episode_10m_checkpoint.json`
- `outputs/generalization/proof_urban_office.png`
- `outputs/generalization/proof_ancient_ruins.png`
- `outputs/generalization/proof_scifi_new.png`
- `outputs/generalization/MULTI_GENRE_PROOF.jpg`
- `outputs/generalization/proof_manifest.json`
- `docs/m7/PHASE_P5_P6_REPORT.md`
