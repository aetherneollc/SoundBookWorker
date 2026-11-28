# M7 P3 Phase Report

P3 renders the ten M7.16 specialized motion tests (`TEST_A` through `TEST_J`) at 1280×720, 24 fps, `production_profile: "cinematic"`, from the rebuilt characters in `assets/approved/characters/` (`linlan.glb`, `chen.glb`, `director_zhou.glb`, `dr_su.glb`). Godot is **4.7.2** (`godot_console.exe`, `gl_compatibility` / `opengl3`). Each test wrote a real MP4, a contact strip, `qc_report.json`, `interaction_audit.json`, and `cpu_render_fps.json`.

Every overall QC status below is the status Godot telemetry and `run_qc` actually returned. None were edited to PASS.

## Outcome

- All **10** MP4s are non-empty H.264 1280×720, 24 fps files whose duration matches the spec (6 s, 8 s, or 10 s).
- Render FPS is `presented_frames / elapsed_sec` from each `cpu_render_fps.json` (Godot timeline throughput).
- **0/10 overall PASS.** Every test fails `asset_license_gate`. The approved GLBs are also listed on the `assets_approved` pack in `ASSET_LICENSES.json` with `production_allowed: false`. The gate fails when any record blocks a path, including where a `registry_*` record for the same file is allowed. That manifest was not changed.
- Contact strips checked by eye: `TEST_A` (walk down the corridor and stop), `TEST_C` (frame 120, both actors’ hands meet on the sensor), `TEST_H` (cyan bay through frame 48, red core and red practicals from frame 96).

## Metrics

Paths are `outputs/motion_tests/<TEST>/`. Foot slide is the maximum cinematic stance-foot slide. Hand contact is the maximum cinematic hand-to-prop error. A 0 means that check recorded no error.

| Test | Duration | Frames | MP4 bytes | Render FPS | QC | Max foot slide mm | Max hand contact mm | Open issues |
|---|---:|---:|---:|---:|---|---:|---:|---|
| `TEST_A` | 8 s | 192 | 5271967 | 75.086 | FAIL | 428.7 | 0.0 | Stance slide during the walk and `Mocap_Turn_Around` (WARN `foot_slide`). License gate. |
| `TEST_B` | 10 s | 240 | 4651312 | 65.904 | FAIL | 377.7 | 0.0 | Stance slide while Chen and Dr. Su hold the dialogue marks. License gate. |
| `TEST_C` | 10 s | 240 | 4604798 | 65.309 | FAIL | 429.2 | 763.0 | Hand gap stays 0.763 m (`prop_contact` and `cinematic_prop_contact`). Stance slide. License gate. |
| `TEST_D` | 8 s | 192 | 1190336 | 69.813 | FAIL | 0.0 | 0.0 | Frozen 4.21 s with no intentional hold. License gate. |
| `TEST_E` | 6 s | 144 | 2424370 | 75.741 | FAIL | 395.0 | 0.0 | Stance slide on the recoil step (WARN `foot_slide`). License gate. |
| `TEST_F` | 10 s | 240 | 5409587 | 77.491 | FAIL | 79.2 | 0.0 | Frame 239 mean luma 7.63. Stance slide 79.2 mm (WARN `foot_slide`). License gate. |
| `TEST_G` | 10 s | 240 | 6367645 | 62.697 | FAIL | 375.9 | 0.0 | Stance slide on the strike and recoil (WARN `foot_slide`). License gate. |
| `TEST_H` | 8 s | 192 | 2004693 | 70.074 | FAIL | 0.0 | 0.0 | Frozen 3.00 s with no intentional hold. The cyan-to-red cut is visible. License gate. |
| `TEST_I` | 8 s | 192 | 5680802 | 67.487 | FAIL | 386.9 | 0.0 | Stance slide from the seat into the walk. License gate. |
| `TEST_J` | 10 s | 240 | 3335009 | 72.411 | FAIL | 250.0 | 0.0 | Stance slide 250 mm on the continuity cut. License gate. |

## What the contact strips show

- **TEST_A.** Linlan starts full-length in the corridor and walks toward the camera, ending beside the wall terminal. Exposure on the sampled frames passes after the low-key fill, ambient, and background lift.
- **TEST_C.** The master is a two-shot in the med lab. At frame 120 Chen and Dr. Su bring their hands together around the spare sensor. The measured gap remains 763 mm, so the contact checks fail even though the gesture reads.
- **TEST_H.** Frames 0 and 48 are the cyan bay. Frames 96, 144, and 191 are the same wide with the core and practicals in red. Zhou stays on the hero mark, which is why freeze detection reports 3.00 s.

## Commands

Final files for `TEST_B`, `TEST_C`, `TEST_D`, `TEST_E`, `TEST_G`, and `TEST_H` come from the full batch. `TEST_A`, `TEST_F`, `TEST_I`, and `TEST_J` were rendered again after the camera and exposure fixes.

```text
python tools/m7/motion_tests.py --all
python tools/m7/motion_tests.py --test TEST_A
python tools/m7/motion_tests.py --test TEST_F
python tools/m7/motion_tests.py --test TEST_I
python tools/m7/motion_tests.py --test TEST_J
```

## Fixes in `tools/m7/motion_tests.py`

- `TEST_D` stands on the anomaly-bay workstation anchor and the 36 mm camera includes the operator, console, and core.
- `TEST_H` uses one static wide so the alert is a lighting change. Zhou and the core both sit inside the 36 mm frame.
- `TEST_I` follows Director Zhou. The previous dolly looked along the chord of a bent path and left him outside the frame.
- `TEST_F` follow offset stays inside the corridor. The earlier offset put the camera in the end wall.
- `TEST_J` places Linlan on the bay hero mark for the second segment and aims a camera that is inside the bay.
- Turn, operate, strike, and sit clips use names the approved rigs actually loaded (`Mocap_Turn_Around`, `Mocap_Operate_Console`, `Accuse_Point_Hard`, `Interrupt_Hand_Stop`, `sit_idle`).
- Low-key rigs raise dark ambient and background enough for the corridor samples to clear mean luma 12, except `TEST_F` frame 239.

## Files

- `tools/m7/motion_tests.py`
- `outputs/motion_tests/TEST_A/` through `outputs/motion_tests/TEST_J/`
- `outputs/motion_tests/motion_tests_summary.json`
- `docs/m7/PHASE_P3_REPORT.md`
