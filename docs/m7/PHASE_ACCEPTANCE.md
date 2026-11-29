# M7 phase acceptance — foot lock and prop contact

Thresholds were not changed: 20 mm stance slide per planted frame, 15 mm hand-to-prop, 15 mm socket, NDC 0.95, prop teleport 0.35 m, unmarked freeze 2.0 s.

`godot_console.exe --path godot3d --headless --check-only` exited 0.

## Gates that pass

| Check | Result | Measured |
| --- | --- | --- |
| TEST_A cinematic stance slide | PASS | largest planted-foot step 1.0 mm (frame 35, right) |
| TEST_C cinematic hand contact | PASS | ownership transfer stays inside 15 mm |
| TEST_C cinematic stance slide | PASS | largest planted-foot step 1.0 mm (frame 65, left) |
| sample_30s_final full-timeline hand contact | PASS | handoff contact error 1.0 mm |
| sample_30s_final full-timeline socket insertion | PASS | socket insertion error 2.8 mm, orientation aligned |
| sample_30s_final mutual contact window | PASS | both hands held for 26/26 frames, largest gap 4.56 mm |
| sample_30s_final subject framing | PASS | no subject outside NDC 0.95, no occluded subject, head crops 0 |
| sample_30s_final frozen frames | PASS | freezedetect found no freeze spans |
| sample_30s_final prop teleport | PASS | largest module step 170 mm (frame 307, during transfer), under 350 mm |

Actors in the sample stand 0.90 m apart, facing each other (yaw 90° and -90°). Lin Lan stands 0.55 m in front of the chest socket Godot seats the module into.

The mutual window is frames 354–379. `interaction_audit.json` records `max_gap_mm` 4.56, `frames_within_tol` 26, `required_frames` 26, and `ok` true. `invariant_violations` is empty. Ownership transfers on frame 379 with no teleport.

The pickup at frame 216 parents the module only after Chen's hand is on the console grip. That frame moves the module 3.7 mm. He then carries it back to the workstation. Shot slices no longer declare a handoff or an insert unless that shot contains the action. `cinematic_interaction_causality` does not report “declared interaction never reached contact or ownership transfer” on the full timeline or on the per-shot renders.

Every shot's technical tier is PASS. Subject framing, unmarked freezes, and the frame-216 prop teleport are cleared.

## Still failing

The sample orchestrator report is still **FAILED**. Technical QC is clean. Artistic review fails all nine shots. The vision scores fail character design and set design on every shot, cinematography and performance on every shot, lighting on seven shots, and materials or visual storytelling on four. Those tags include `character_ugly`, `set_empty`, `framing_fail`, `motion_fail`, and `interaction_fail` even though the technical framing, freeze, and prop-contact checks pass.

`interaction_audit.json` still records `prop_occlusion_frames` 11. That count is not a technical FAIL.
