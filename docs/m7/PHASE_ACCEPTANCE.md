# M7 phase acceptance — foot lock and prop contact

Thresholds were not changed: 20 mm stance slide per planted frame, 15 mm hand-to-prop, 15 mm socket.

`godot_console.exe --path godot3d --headless --check-only` exited 0.

## Gates that pass

| Check | Result | Measured |
| --- | --- | --- |
| TEST_A cinematic stance slide | PASS | largest planted-foot step 1.0 mm (frame 35, right) |
| TEST_C cinematic hand contact | PASS | ownership transfer stays inside 15 mm |
| TEST_C cinematic stance slide | PASS | largest planted-foot step 1.0 mm (frame 65, left) |
| sample_30s_final full-timeline hand contact | PASS | handoff contact error 1.4 mm |
| sample_30s_final full-timeline socket insertion | PASS | socket insertion error 5.9 mm, orientation aligned |
| sample_30s_final mutual contact window | PASS | both hands held for 26/26 frames, largest gap 7.72 mm |

Actors in the sample stand 0.90 m apart, facing each other (yaw 90° and -90°). Lin Lan stands 0.55 m in front of the chest socket Godot seats the module into.

The mutual window is frames 354–379. `interaction_audit.json` records `max_gap_mm` 7.72, `frames_within_tol` 26, `required_frames` 26, and `ok` true. `invariant_violations` is empty. Ownership transfers on frame 379 with no teleport.

Shot slices no longer declare a handoff or an insert unless that shot contains the action. `cinematic_interaction_causality` does not report “declared interaction never reached contact or ownership transfer” on the full timeline or on the per-shot renders.

## Still failing

The sample orchestrator report is still **FAILED**. The remaining technical failures are subject framing, unmarked freeze frames, and a 1.808 m prop teleport at frame 216 when the module leaves the console. Artistic review still fails shots whose technical tier is clean. Those checks are outside the handoff contact window.
