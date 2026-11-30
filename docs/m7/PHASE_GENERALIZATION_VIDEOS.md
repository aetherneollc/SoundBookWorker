# M7 generalization videos

Five STANDARD films were rendered after every actor received the motion-test persona and a foot-locked `performance_plan`. Scene cuts keep a continuing body on the previous plant and slide the next set under those feet. Three joined files are **QC PASS**. Two are **QC FAIL**.

Command:

`python tools/m7/generalization_suite.py scifi_new_60s urban_60s historical_60s scifi_remake_3m full_episode_10m --render-videos`

The published clock is `QUALITY_TIERS["STANDARD"]`: 1280×720 at 24 fps. Each set is one Godot launch through `tools/render_episode3d.py` `godot_command`, then the scene movies are concatenated and muxed with a looping room-tone bed (`renderer/mux.py`, one content track). This take did not edit `performance_rig.gd`, `qc_pipeline.py`, or `motion_tests.py`.

## Delivered files

Probe numbers are from the finished MP4s. QC status is the worst of the per-scene `tools/qc_pipeline.py` reports and the report on the joined file (`qc_delivered.json`). The directory `qc_report.json` stores that worst status. The stance number is the largest planted-foot step in that film's joined telemetry.

| Film | Style | Duration | Size | FPS | Bytes | QC | Worst stance slide |
| --- | --- | ---: | --- | ---: | ---: | --- | --- |
| `outputs/generalization/scifi_new_60s/scifi_new_60s.mp4` | `cinematic_scifi` | 60.0 s | 1280×720 | 24 | 19,063,383 | **PASS** | 0.0020 m/frame, 梅航 left, frame 1230 |
| `outputs/generalization/urban_60s/urban_60s.mp4` | `stylized_urban` | 60.0 s | 1280×720 | 24 | 17,825,710 | **PASS** | 0.0010 m/frame, 郝川 left, frame 742 |
| `outputs/generalization/historical_60s/historical_60s.mp4` | `stylized_historical` | 60.0 s | 1280×720 | 24 | 15,127,920 | **PASS** | 0.0141 m/frame, 沈无忌 left, frame 720 |
| `outputs/generalization/scifi_remake_3m/scifi_remake_3m.mp4` | `cinematic_scifi` | 180.0 s | 1280×720 | 24 | 53,781,437 | **FAIL** | 0.1834 m/frame, 陈工 right, frame 3240 |
| `outputs/generalization/full_episode_10m/full_episode_10m.mp4` | `cinematic_scifi` | 600.0 s | 1280×720 | 24 | 173,508,136 | **FAIL** | 0.5123 m/frame, 陈工 left, frame 9600 |

Each file has an audio stream. The mux log for each take says 1 content track. That track is the suite room-tone loop. There is no spoken dialogue. Chinese captions from the suite beats are burned into the picture.

`scifi_new_60s` uses corridor, command deck, and med lab. It does not use `anomaly_bay`.

## What changed in this take

The previous STANDARD files failed `cinematic_stance_slide` inside scenes, up to 0.1486 m/frame on the 10-minute corridor run, and the joined 10-minute report recorded 7.4654 m/frame at the cut into the anomaly bay.

- Every preview actor now carries `persona` and a `performance_plan` whose locomotion block is `translation_source: trajectory` and `foot_lock: true`, the same contract the motion tests use. That is what makes Character3D build the performance rig, so the existing stance pin runs.
- At a scene cut, a continuing actor's root stays on the previous plant. The next set, its lights, and any new actors slide so the old mark is not a body jump.
- Facing is a fixed yaw. Tracking a moving partner was turning the body and stepping the soles to a new plant.
- After a walk, if the idle plant is the same width as the walk plant, the next scene yaws and slides that one actor so both soles land on the previous feet. 沈无忌's cut in `historical_60s` is that case: 0.0141 m/frame, inside the 20 mm gate.
- The med-lab handoff scenes still stand the giver and receiver 0.90 m apart before the prop moves. `full_episode_10m` scene 2 (`med_lab`, `diagnostic_wafer_s02`) is **QC PASS**, so the 15 mm cinematic hand check passed. `scifi_remake_3m` scene 2 (`spare_module`) is **QC PASS** as well.
- `scifi_remake_3m` scene 4 (`anomaly_bay`) is **QC PASS**, including `subject_framing`. Both actors stay in frame in that film.

Personas without an approved GLB still use an approved body. 诺拉 and 伊沃 use linlan. 郝川 uses chen. 沈无忌 uses director_zhou. 阿雅 uses linlan.

## QC

A scene PASS is not a film PASS. The film status below is `qc_delivered.json`.

### `scifi_new_60s` — PASS

| Scene | Set | Seconds | Scene QC |
| --- | --- | ---: | --- |
| `new_c_*` | corridor | 20.0 | **PASS** |
| `new_k_*` | command_deck | 20.0 | **PASS** |
| `new_m_*` | med_lab | 20.0 | **PASS** |

Joined `cinematic_stance_slide` passed. The largest planted step in the joined telemetry is **0.0020 m/frame**.

### `urban_60s` — PASS

| Scene | Set | Seconds | Scene QC |
| --- | --- | ---: | --- |
| `urban_soft_*` | urban_office | 30.0 | **PASS** |
| `urban_warm_*` | urban_office | 30.0 | **PASS** |

Joined `cinematic_stance_slide` passed. The largest planted step is **0.0010 m/frame**. The contract folder is in scene 2, and that scene report is PASS.

### `historical_60s` — PASS

| Scene | Set | Seconds | Scene QC |
| --- | --- | ---: | --- |
| `hist_day_*` | ancient_ruins | 30.0 | **PASS** |
| `hist_back_*` | ancient_ruins | 30.0 | **PASS** |

Joined `cinematic_stance_slide` passed. The largest planted step is **0.0141 m/frame** (14.1 mm), 沈无忌's left foot at frame 720, the cut into the second ruins scene. That is inside the 20 mm gate. The bronze seal is in scene 2, and that scene report is PASS.

### `scifi_remake_3m` — FAIL

180.0 s, four scenes. Every scene report is **PASS**. The joined file is **FAIL**.

The only failing check is `cinematic_stance_slide` at frame 3240, the cut from the command deck into the anomaly bay. 陈工's right foot moves **0.1834 m/frame** and his left foot moves 0.1068 m/frame. He walked on the deck, the idle that follows closes his stance, and the bay opens on the wider idle plant. A single yaw and root slide cannot put both soles inside 20 mm.

`subject_framing` passed on the anomaly-bay scene. Both actors stay in frame there. The spare-module handoff scene passed.

### `full_episode_10m` — FAIL

600.0 s, six scene checkpoints, one joined MP4.

| Scene | Set | Seconds | Scene QC |
| --- | --- | ---: | --- |
| `ep_c_*` | corridor | 100.0 | **PASS** |
| `ep_m_*` | med_lab | 100.0 | **PASS** |
| `ep_k_*` | command_deck | 100.0 | **PASS** |
| `ep_r_*` | corridor | 100.0 | **PASS** |
| `ep_b_*` | anomaly_bay | 100.0 | **FAIL** |
| `ep_a_*` | anomaly_bay | 100.0 | **PASS** |

- `diagnostic_wafer_s02` is in the med-lab scene. That scene report is **PASS**, so the 15 mm hand check passed.
- The joined stance check's largest sample is **0.5123 m/frame**, 陈工's left foot at frame 9600. That frame is the cut from the corridor run into the anomaly bay. The same check also fails at frame 12000, the cut between the two anomaly-bay scenes. After the run, the stance closes; the next scene opens on the idle stride.
- Scene 5 `subject_framing` fails. 陈工 is occluded in the opening of that bay (dynamic occlusion from frame 9630, and the subject-occluded samples that follow). The remake bay did not have this failure.
- The joined file has a 1.25 s freeze warning. That warning is not what sets the status to FAIL.

## What this does not claim

`scifi_new_60s`, `urban_60s`, and `historical_60s` passed `qc_delivered.json`. Their worst planted steps are 0.0020, 0.0010, and 0.0141 m/frame.

`scifi_remake_3m` and `full_episode_10m` did not pass. Their worst planted steps are 0.1834 m/frame and 0.5123 m/frame. Both are cuts after a walk, where the closed post-walk stance and the next scene's idle stride are different shapes.
