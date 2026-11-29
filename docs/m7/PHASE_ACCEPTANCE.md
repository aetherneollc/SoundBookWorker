# M7 phase acceptance — foot lock and prop contact

Thresholds were not changed: 20 mm stance slide per planted frame, 15 mm hand-to-prop, 15 mm socket.

`godot_console.exe --path godot3d --headless --check-only` exited 0.

## Gates that pass

| Check | Result | Measured |
| --- | --- | --- |
| TEST_A cinematic stance slide | PASS | largest planted-foot step 1.0 mm (frame 35, right) |
| TEST_C cinematic hand contact | PASS | ownership transfer stays inside 15 mm |
| TEST_C cinematic stance slide | PASS | largest planted-foot step 1.0 mm (frame 65, left) |
| sample_30s_final full-timeline hand contact | PASS | handoff contact error 2.2 mm |
| sample_30s_final full-timeline socket insertion | PASS | socket insertion error 5.9 mm, orientation aligned |

Actors in the sample stand 0.90 m apart, facing each other (yaw 90° and -90°). Lin Lan stands 0.55 m in front of the chest socket Godot seats the module into.

## Still failing

The handoff mutual window never held both hands inside 15 mm for the required 26 frames. The largest gap in that window is **652.68 mm**. The transfer frame itself is inside 15 mm, which is why the cinematic contact gate passes. The audit keeps `mutual_contact_unmet`.

The sample orchestrator report is still **FAILED**. Every shot slice fails `cinematic_interaction_causality` with “declared interaction never reached contact or ownership transfer” (shot_05 frame 119, shot_06 frame 95). Those slices do not contain the episode’s transfer frame. The full 720-frame timeline passes that check.
