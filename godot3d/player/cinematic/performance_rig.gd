class_name CinematicPerformanceRig
extends RefCounted

## M7 cinematic performance rig.
##
## Created by Character3D ONLY when an actor spec carries `persona` and/or
## `performance_plan`. Baseline stages never instantiate it, so the legacy
## RetargetPlayer + procedural overlay path stays byte-for-byte identical.
##
## The rig is a deterministic, frame-stepped layer stack. Every layer is a pure
## function of (fixed dt, frame index, plan, persona), never wall-clock time,
## so Movie Maker's fixed-timestep `_process` renders the same pixels every run:
##
##   0 locomotion   lower body. Translation comes from exactly ONE source, the
##                  stage trajectory (default) or clip root motion. Never both.
##                  Stance foot pinning, pelvis height/weight shift, turn-in-place
##                  stepping, ease-in/out acceleration, foot strike events.
##   1 posture      spine lean, shoulder set, breathing, persona idle offset
##   2 arm gesture  anticipation -> arcing stroke -> follow-through (arms only)
##   3 head gaze    eye saccade -> head/neck (facial controller) -> chest -> spine
##   4 fingers      open / relaxed / point / grip_prop / fist
##   5 face         irregular blink cadence, brow/gesture/mouth coordination
##
## An optional AnimationTree (`build_layer_tree`) expresses layers 1/2/4 as
## bone-filtered AnimationNodeBlend2 / AnimationNodeAdd2 nodes for tools that
## prefer an authored blend tree. The manual path is the default because it is
## trivially deterministic.
##
## performance_plan schema (all keys optional, frames are stage frames):
##   persona:     String preset | Dictionary of overrides (+ "archetype")
##   layer_mode:  "manual" (default) | "tree"
##   locomotion:  {translation_source: "trajectory"|"root_motion", foot_lock: bool,
##                 turn_step_deg: 25, ease_cadence: bool}
##   gestures:    [{from, to, side: right|left|both, kind, intensity,
##                  anticipation_s, follow_through_s}]
##   fingers:     [{from, to, side, pose: open|relaxed|point|grip_prop|fist}]
##   look:        [{from, to, target: [x,y,z] | "actor_id", weight}]
##   blink:       {period_s}

const LAYER_LOCOMOTION := 0
const LAYER_UPPER_POSTURE := 1
const LAYER_ARM_GESTURE := 2
const LAYER_HEAD_GAZE := 3
const LAYER_FINGERS := 4
const LAYER_FACE := 5
const LAYER_NAMES: Array[String] = ["locomotion", "upper_posture", "arm_gesture", "head_gaze", "fingers", "face"]

const TRANSLATION_TRAJECTORY := "trajectory"
const TRANSLATION_ROOT_MOTION := "root_motion"

const FINGER_POSES: Array[String] = ["open", "relaxed", "point", "grip_prop", "fist"]
const FINGER_NAMES: Array[String] = ["thumb", "index", "middle", "ring", "pinky"]

const PLANT_ENTER_LIFT_M := 0.028
const PLANT_EXIT_LIFT_M := 0.052
const CONTACT_ENTER_LIFT_M := 0.022
const CONTACT_EXIT_LIFT_M := 0.040
const CONTACT_MIN_INTERVAL_S := 0.16
const SLIDE_BUDGET_MM := 20.0
## QC treats a sole at or below 30 mm as planted. A swing foot must clear that
## band, and a stance pin may not step more than this in one frame.
const QC_SWING_CLEAR_M := 0.058
const STANCE_FRAME_LIMIT_M := 0.012
## QC scores a sole at or below this height. Idle weight shift may move the
## pelvis; a sole already in this band keeps the same world pin.
const QC_PLANTED_Y_M := 0.030
## A teleport is a new plant. An idle weight shift is not.
const IDLE_PIN_REACQUIRE_M := 0.35
const TURN_STEP_DEG := 25.0
const TURN_STEP_DURATION_S := 0.30
const MAX_FOOT_EVENTS := 256
const GAZE_CHEST_SHARE := 0.2
const GAZE_SPINE_SHARE := 0.09

const CANONICAL_PARTS: Array[String] = [
	"shoulder", "upper_arm", "lower_arm", "hand", "upper_leg", "lower_leg", "foot", "toes",
]

const PERSONA_DEFAULT := {
	"archetype": "neutral",
	"spine_lean_deg": 0.0,
	"chest_open_deg": 0.0,
	"shoulder_set_deg": 0.0,
	"head_tilt_deg": 0.0,
	"breath_amp": 1.0,
	"breath_hz": 0.27,
	"sway_deg": 0.6,
	"sway_hz": 0.09,
	"gesture_scale": 1.0,
	"blink_period_s": 3.8,
	"weight_shift_m": 0.010,
	"weight_shift_hz": 0.12,
}

const PERSONA_PRESETS := {
	"neutral": {},
	"confident": {
		"spine_lean_deg": -1.6, "chest_open_deg": 1.8, "shoulder_set_deg": -1.2, "breath_amp": 1.0,
		"sway_deg": 0.7, "gesture_scale": 1.15, "blink_period_s": 4.2, "weight_shift_m": 0.012,
	},
	"relaxed": {
		"spine_lean_deg": 0.8, "shoulder_set_deg": -1.8, "head_tilt_deg": 1.2, "breath_amp": 1.05,
		"breath_hz": 0.24, "sway_deg": 1.0, "sway_hz": 0.08, "gesture_scale": 0.95, "blink_period_s": 4.0,
		"weight_shift_m": 0.016,
	},
	"nervous": {
		"spine_lean_deg": 1.4, "shoulder_set_deg": 2.4, "breath_amp": 1.35, "breath_hz": 0.37,
		"sway_deg": 1.1, "sway_hz": 0.17, "gesture_scale": 0.9, "blink_period_s": 2.6, "weight_shift_m": 0.014,
	},
	"tired": {
		"spine_lean_deg": 4.0, "shoulder_set_deg": -3.0, "head_tilt_deg": 3.0, "breath_amp": 1.2,
		"breath_hz": 0.20, "sway_deg": 0.5, "gesture_scale": 0.6, "blink_period_s": 3.1, "weight_shift_m": 0.008,
	},
	"authoritative": {
		"spine_lean_deg": -2.2, "chest_open_deg": 2.4, "shoulder_set_deg": -0.6, "breath_amp": 0.85,
		"breath_hz": 0.23, "sway_deg": 0.35, "gesture_scale": 1.05, "blink_period_s": 4.6, "weight_shift_m": 0.006,
	},
	"gentle": {
		"spine_lean_deg": 1.0, "shoulder_set_deg": -1.0, "head_tilt_deg": 2.0, "breath_amp": 0.95,
		"sway_deg": 0.8, "gesture_scale": 0.85, "blink_period_s": 3.6, "weight_shift_m": 0.011,
	},
}

const PERSONA_ALIASES := {
	"calm": "relaxed", "casual": "relaxed", "professional": "neutral", "precise": "neutral",
	"anxious": "nervous", "worried": "nervous", "timid": "nervous", "exhausted": "tired",
	"heavy": "tired", "leader": "authoritative", "commander": "authoritative", "kind": "gentle",
	"warm": "gentle", "brave": "confident", "bold": "confident",
}

## raise / abd / elbow are degrees at full intensity; arc adds mid-stroke abduction
## so the hand follows an arc instead of a straight line. beat is an oscillation.
const GESTURE_KINDS := {
	"open_explain": {"raise": 34.0, "abd": 20.0, "elbow": 66.0, "arc": 9.0, "wrist": -6.0, "beat": 2.0, "fingers": "open"},
	"open_both": {"raise": 30.0, "abd": 26.0, "elbow": 60.0, "arc": 8.0, "wrist": -6.0, "beat": 2.0, "fingers": "open"},
	"point": {"raise": 58.0, "abd": 8.0, "elbow": 28.0, "arc": 6.0, "wrist": 0.0, "beat": 0.0, "fingers": "point"},
	"point_device": {"raise": 58.0, "abd": 8.0, "elbow": 28.0, "arc": 6.0, "wrist": 0.0, "beat": 0.0, "fingers": "point"},
	"beat": {"raise": 26.0, "abd": 10.0, "elbow": 74.0, "arc": 5.0, "wrist": 0.0, "beat": 7.0, "fingers": "relaxed"},
	"emphasis": {"raise": 40.0, "abd": 12.0, "elbow": 58.0, "arc": 10.0, "wrist": 0.0, "beat": 5.0, "fingers": "relaxed"},
	"chest_hold": {"raise": 20.0, "abd": -14.0, "elbow": 110.0, "arc": 4.0, "wrist": 0.0, "beat": 0.0, "fingers": "relaxed"},
	"reassure_palm": {"raise": 32.0, "abd": 16.0, "elbow": 72.0, "arc": 7.0, "wrist": -8.0, "beat": 1.5, "fingers": "open"},
	"worry_check": {"raise": 22.0, "abd": -10.0, "elbow": 96.0, "arc": 4.0, "wrist": 0.0, "beat": 1.0, "fingers": "relaxed"},
	"confront_lean": {"raise": 44.0, "abd": 6.0, "elbow": 48.0, "arc": 8.0, "wrist": 0.0, "beat": 3.0, "fingers": "point"},
	"operate_console": {"raise": 38.0, "abd": 6.0, "elbow": 54.0, "arc": 3.0, "wrist": 4.0, "beat": 4.0, "fingers": "point"},
	"wave": {"raise": 80.0, "abd": 40.0, "elbow": 80.0, "arc": 6.0, "wrist": 0.0, "beat": 14.0, "fingers": "open"},
}

const GESTURE_ALIASES := {
	"beat_right": "beat", "open_left": "open_explain", "point_right": "point", "explain": "open_explain",
	"reassure": "reassure_palm", "worry": "worry_check", "confront": "confront_lean",
}

## curl degrees per digit (1, 2, 3). Thumb has its own row.
const FINGER_CURL_DEG := {
	"open": {"thumb": [2.0, 2.0, 2.0], "finger": [2.0, 2.0, 2.0]},
	"relaxed": {"thumb": [6.0, 6.0, 4.0], "finger": [10.0, 14.0, 10.0]},
	"point": {"thumb": [14.0, 14.0, 10.0], "index": [4.0, 2.0, 2.0], "finger": [26.0, 34.0, 26.0]},
	"grip_prop": {"thumb": [28.0, 26.0, 20.0], "finger": [32.0, 42.0, 34.0]},
	"fist": {"thumb": [36.0, 40.0, 30.0], "finger": [70.0, 85.0, 60.0]},
}

static var _character_script: Script = null


## One stance/swing tracker per foot.
class FootTrack:
	var side := "left"
	var prefix := "l"
	var upper := -1
	var lower := -1
	var foot := -1
	var toes := -1
	var len_upper := 0.0
	var len_lower := 0.0
	var rest_local := Vector3.ZERO     # ankle position in actor space at the rest stance
	var ankle := Vector3.ZERO          # clip ankle, world, sampled before any correction
	var ref := Vector3.ZERO            # clip sole reference (midpoint of ankle + ball), world
	var ankle_basis := Basis.IDENTITY  # clip ankle orientation, world
	var lift := 0.0                    # ankle lift above its rest height (m)
	var prev_lift := 0.0
	var vy := 0.0
	var planted := false
	var plant_time := 0.0
	var pin := Vector3.ZERO            # world XZ pin (y ignored)
	var pin_valid := false
	var plant_yaw := 0.0
	var ik_w := 0.0
	var step_t := -1.0
	var step_dur := TURN_STEP_DURATION_S
	var step_from := Vector3.ZERO
	var step_to := Vector3.ZERO
	var step_yaw_from := 0.0
	var contact := false
	var contact_init := false
	var strike := false
	var strike_count := 0
	var last_strike_t := -10.0
	var slide_mm := 0.0
	var max_slide_mm := 0.0
	var sole_lift := 0.0
	var clip_lift := 0.0
	var prev_ref := Vector3.ZERO
	var has_prev_ref := false


var _owner: Node3D = null
var _skeleton: Skeleton3D = null
var _target: Dictionary = {}
var _human: Dictionary = {}
var _bone_map: BoneMap = null
var _actor_id := ""
var _height_m := 1.7
var _scale_h := 1.0
var _model_scale := 1.0
var _skel_xform := Transform3D.IDENTITY
var _foot_rest: Dictionary = {}
var _finger_axes: Dictionary = {}
var _grip_pose_r: Dictionary = {}
var _grip_pose_l: Dictionary = {}
var _facial: Node = null
var _seed_phase := 0.0

var _persona: Dictionary = PERSONA_DEFAULT.duplicate()
var _plan: Dictionary = {}
var _gestures: Array[Dictionary] = []
var _finger_plan: Array[Dictionary] = []
var _look_plan: Array[Dictionary] = []
var _translation_source := TRANSLATION_TRAJECTORY
var _foot_lock_enabled := true
var _turn_step_deg := TURN_STEP_DEG
var _ease_cadence := false
var _layer_mode := "manual"

# bones
var _hips := -1
var _spine: Array[int] = []
var _chest := -1
var _neck := -1
var _head := -1
var _eye_l := -1
var _eye_r := -1
var _legs_valid := false
var _feet: Array[FootTrack] = []

# per-frame time base
var _dt := 1.0 / 24.0
var _time := 0.0
var _frame := 0
var _fps := 24
var _has_frame := false
var _frame_serial := 0
var _touched: Dictionary = {}
var _hips_offset_world := Vector3.ZERO
var _neck_yaw_deg := 0.0
var _base_rot: Dictionary = {}
var _written_rot: Dictionary = {}
var _base_pos: Dictionary = {}
var _written_pos: Dictionary = {}
var _vel: Dictionary = {}
var _spring: Dictionary = {}

# motion context
var _speed_in := 0.0
var _speed_eased := 0.0
var _accel := 0.0
var _moving := false
var _stationary_frames := 99
var _loco_state := "idle"
var _gait: Dictionary = {}
var _loco_phase := 0.0
var _move_blend := 0.0
var _lean_accel_deg := 0.0

# locomotion layer state
var _ground_offset := 0.0
var _pelvis_shift := Vector3.ZERO
var _pelvis_drop := 0.0
var _turn_state := ""
var _turn_steps := 0
var _repin_count := 0
var _root_guard_mm := 0.0
var _double_translation_hits := 0
var _lock_active := false
var _stance_slide_mm := 0.0
var _max_stance_slide_mm := 0.0
var _slide_samples := 0
var _slide_over_budget := 0
var _foot_events: Array[Dictionary] = []
var _events_this_frame: Array[Dictionary] = []

# speech / gaze / gesture state
var _speaking := false
var _was_speaking := false
var _speech_energy := 0.0
var _look_world := Vector3.ZERO
var _look_weight := 0.0
var _look_has := false
var _look_plan_active := false
var _gaze_yaw_deg := 0.0
var _gaze_pitch_deg := 0.0
var _chest_yaw_deg := 0.0
var _spine_yaw_deg := 0.0
var _eye_yaw_deg := 0.0
var _eye_pitch_deg := 0.0
var _gesture_env := {"left": 0.0, "right": 0.0}
var _gesture_kind := {"left": "", "right": ""}
var _gesture_peak := 0.0
var _finger_w: Dictionary = {"l": {}, "r": {}}
var _finger_pose_now := {"l": "relaxed", "r": "relaxed"}
var _blink_cycle_seen := -1
var _blink_count := 0
var _brow_extra := 0.0
var _tree: AnimationTree = null
var _tree_nodes: Dictionary = {}


# ---------------------------------------------------------------- mapping

static func _char_script() -> Script:
	if _character_script == null:
		_character_script = load("res://player/character3d.gd") as Script
	return _character_script


## Maps `Character3D.canonical_bone()` keys onto SkeletonProfileHumanoid names.
static func profile_bone_for(key: String, spine_count: int = 3) -> String:
	if key == "hips":
		return "Hips"
	if key == "neck":
		return "Neck"
	if key == "head":
		return "Head"
	if key.begins_with("spine") and key != "spine_count":
		var idx: int = int(key.substr(5))
		if spine_count <= 1:
			return "Spine"
		if idx == 0:
			return "Spine"
		if idx == spine_count - 1:
			return "UpperChest" if spine_count >= 3 else "Chest"
		if idx == spine_count - 2:
			return "Chest"
		return ""
	if key.length() < 4 or key[1] != "_":
		return ""
	var side := "Left" if key[0] == "l" else ("Right" if key[0] == "r" else "")
	if side == "":
		return ""
	var part: String = key.substr(2)
	match part:
		"shoulder":
			return side + "Shoulder"
		"upper_arm":
			return side + "UpperArm"
		"lower_arm":
			return side + "LowerArm"
		"hand":
			return side + "Hand"
		"upper_leg":
			return side + "UpperLeg"
		"lower_leg":
			return side + "LowerLeg"
		"foot":
			return side + "Foot"
		"toes":
			return side + "Toes"
	for finger: String in FINGER_NAMES:
		if part.begins_with(finger):
			var digit: int = int(part.substr(finger.length()))
			if digit < 1 or digit > 3:
				return ""
			var stem: String = "Little" if finger == "pinky" else finger.capitalize()
			var suffixes: Array[String] = ["Proximal", "Intermediate", "Distal"]
			if finger == "thumb":
				suffixes = ["Metacarpal", "Proximal", "Distal"]
			return "%s%s%s" % [side, stem, suffixes[digit - 1]]
	return ""


## canonical key -> bone index, using Character3D.canonical_bone/humanoid_map.
static func canonical_map_for_skeleton(skeleton: Skeleton3D) -> Dictionary:
	if skeleton == null:
		return {}
	var script: Script = _char_script()
	if script == null:
		return {}
	var names := PackedStringArray()
	var parents := PackedInt32Array()
	for i in skeleton.get_bone_count():
		names.append(skeleton.get_bone_name(i))
		parents.append(skeleton.get_bone_parent(i))
	var result: Variant = script.call("humanoid_map", names, parents)
	return result as Dictionary if result is Dictionary else {}


static func _candidate_keys() -> Array[String]:
	var keys: Array[String] = ["hips", "neck", "head", "spine0", "spine1", "spine2", "spine3"]
	for prefix: String in ["l", "r"]:
		for part: String in CANONICAL_PARTS:
			keys.append("%s_%s" % [prefix, part])
		for finger: String in FINGER_NAMES:
			for digit in [1, 2, 3]:
				keys.append("%s_%s%d" % [prefix, finger, digit])
	return keys


## Godot-native humanoid mapping. Exact SkeletonProfileHumanoid names win; every
## other rig (Mixamo, Rigify, UE mannequin, Meshy, ...) falls back to
## Character3D.canonical_bone() through humanoid_map().
static func build_humanoid_bone_map(skeleton: Skeleton3D) -> BoneMap:
	var bone_map := BoneMap.new()
	var profile := SkeletonProfileHumanoid.new()
	bone_map.profile = profile
	if skeleton == null:
		return bone_map
	var assigned := {}
	for i in profile.get_bone_size():
		var profile_name: String = str(profile.get_bone_name(i))
		var exact: int = skeleton.find_bone(profile_name)
		if exact >= 0:
			bone_map.set_skeleton_bone_name(StringName(profile_name), StringName(skeleton.get_bone_name(exact)))
			assigned[profile_name] = true
	var human: Dictionary = canonical_map_for_skeleton(skeleton)
	var spine_count: int = int(human.get("spine_count", 0))
	for key_v: Variant in human.keys():
		var key: String = str(key_v)
		if key == "spine_count":
			continue
		var profile_name2: String = profile_bone_for(key, spine_count)
		if profile_name2 == "" or assigned.has(profile_name2) or profile.find_bone(StringName(profile_name2)) < 0:
			continue
		var idx: int = int(human[key])
		if idx < 0 or idx >= skeleton.get_bone_count():
			continue
		bone_map.set_skeleton_bone_name(StringName(profile_name2), StringName(skeleton.get_bone_name(idx)))
		assigned[profile_name2] = true
	return bone_map


## Inverse of build_humanoid_bone_map: canonical key -> skeleton bone index.
static func canonical_from_bone_map(bone_map: BoneMap, skeleton: Skeleton3D) -> Dictionary:
	var out := {}
	if bone_map == null or skeleton == null:
		return out
	var spine_count := 0
	for k: String in ["spine0", "spine1", "spine2"]:
		if str(bone_map.get_skeleton_bone_name(StringName(profile_bone_for(k, 3)))) != "":
			spine_count += 1
	for key: String in _candidate_keys():
		var pname: String = profile_bone_for(key, 3)
		if pname == "":
			continue
		var bone_name: String = str(bone_map.get_skeleton_bone_name(StringName(pname)))
		if bone_name == "":
			continue
		var idx: int = skeleton.find_bone(bone_name)
		if idx >= 0:
			out[key] = idx
	if spine_count > 0:
		out["spine_count"] = spine_count
	return out


static func is_requested(config: Dictionary) -> bool:
	var persona: Variant = config.get("persona", null)
	if persona is Dictionary and not (persona as Dictionary).is_empty():
		return true
	if persona is String and str(persona).strip_edges() != "":
		return true
	var plan: Variant = config.get("performance_plan", null)
	if plan is Dictionary and not (plan as Dictionary).is_empty():
		return true
	if plan is Array and not (plan as Array).is_empty():
		return true
	return false


# ------------------------------------------------------------------ setup

func setup(owner_node: Node3D, skeleton: Skeleton3D, target: Dictionary, config: Dictionary, opts: Dictionary = {}) -> bool:
	if owner_node == null or skeleton == null or target.is_empty():
		return false
	_owner = owner_node
	_skeleton = skeleton
	_target = target
	_actor_id = str(opts.get("actor_id", config.get("id", "")))
	_height_m = maxf(float(opts.get("height_m", config.get("height_m", 1.7))), 0.5)
	_scale_h = _height_m / 1.7
	_model_scale = maxf(float(opts.get("model_scale", 1.0)), 0.0001)
	_skel_xform = target.get("skel_xform", Transform3D.IDENTITY) as Transform3D
	var foot_rest_v: Variant = opts.get("foot_rest", {})
	_foot_rest = foot_rest_v as Dictionary if foot_rest_v is Dictionary else {}
	var axes_v: Variant = opts.get("finger_curl_axes", {})
	_finger_axes = axes_v as Dictionary if axes_v is Dictionary else {}
	var gr_v: Variant = opts.get("grip_pose_r", {})
	_grip_pose_r = gr_v as Dictionary if gr_v is Dictionary else {}
	var gl_v: Variant = opts.get("grip_pose_l", {})
	_grip_pose_l = gl_v as Dictionary if gl_v is Dictionary else {}
	_seed_phase = float(posmod(absi(_actor_id.hash()), 997)) / 997.0

	_bone_map = build_humanoid_bone_map(skeleton)
	_human = (target.get("human", {}) as Dictionary).duplicate()
	var from_map: Dictionary = canonical_from_bone_map(_bone_map, skeleton)
	for key_v: Variant in from_map.keys():
		if not _human.has(key_v):
			_human[key_v] = from_map[key_v]

	_parse_config(config)
	_resolve_bones()
	_setup_feet()
	return true


func attach_facial(facial: Node) -> void:
	_facial = facial
	_blink_cycle_seen = -1
	if _facial != null:
		_facial.set("_next_blink_interval", _blink_interval(0))


func get_bone_map() -> BoneMap:
	return _bone_map


func _parse_config(config: Dictionary) -> void:
	var plan_v: Variant = config.get("performance_plan", null)
	_plan = {}
	if plan_v is Dictionary:
		_plan = (plan_v as Dictionary).duplicate(true)
	elif plan_v is Array:
		_plan = {"gestures": (plan_v as Array).duplicate(true)}
	var persona_raw: Variant = config.get("persona", null)
	if (persona_raw == null or (persona_raw is String and str(persona_raw).strip_edges() == "")) and _plan.has("persona"):
		persona_raw = _plan["persona"]
	_persona = _resolve_persona(persona_raw)
	_gestures = _dict_array(_plan.get("gestures", _plan.get("beats", [])))
	_finger_plan = _dict_array(_plan.get("fingers", []))
	_look_plan = _dict_array(_plan.get("look", []))
	_layer_mode = str(_plan.get("layer_mode", "manual")).strip_edges().to_lower()
	var loco_v: Variant = _plan.get("locomotion", {})
	var loco: Dictionary = loco_v as Dictionary if loco_v is Dictionary else {}
	var source: String = str(loco.get("translation_source", TRANSLATION_TRAJECTORY)).strip_edges().to_lower()
	_translation_source = TRANSLATION_ROOT_MOTION if source == TRANSLATION_ROOT_MOTION else TRANSLATION_TRAJECTORY
	_foot_lock_enabled = bool(loco.get("foot_lock", true))
	_turn_step_deg = clampf(float(loco.get("turn_step_deg", TURN_STEP_DEG)), 8.0, 90.0)
	_ease_cadence = bool(loco.get("ease_cadence", false))
	var blink_v: Variant = _plan.get("blink", {})
	if blink_v is Dictionary and (blink_v as Dictionary).has("period_s"):
		_persona["blink_period_s"] = clampf(float((blink_v as Dictionary)["period_s"]), 1.2, 9.0)


func _resolve_persona(raw: Variant) -> Dictionary:
	var out: Dictionary = PERSONA_DEFAULT.duplicate()
	var archetype := ""
	var overrides: Dictionary = {}
	if raw is String:
		archetype = str(raw).strip_edges().to_lower()
	elif raw is Dictionary:
		overrides = raw as Dictionary
		archetype = str(overrides.get("archetype", overrides.get("name", overrides.get("type", "")))).strip_edges().to_lower()
	if PERSONA_ALIASES.has(archetype):
		archetype = str(PERSONA_ALIASES[archetype])
	if not PERSONA_PRESETS.has(archetype):
		var found := ""
		for preset_key: Variant in PERSONA_PRESETS.keys():
			if archetype != "" and archetype.contains(str(preset_key)):
				found = str(preset_key)
				break
		archetype = found if found != "" else "neutral"
	out["archetype"] = archetype
	var preset: Dictionary = PERSONA_PRESETS[archetype]
	for key_v: Variant in preset.keys():
		out[key_v] = preset[key_v]
	for key_v: Variant in overrides.keys():
		var key: String = str(key_v)
		if out.has(key) and key != "archetype":
			out[key] = float(overrides[key_v])
	return out


func _resolve_bones() -> void:
	_hips = int(_human.get("hips", -1))
	_neck = int(_human.get("neck", -1))
	_head = int(_human.get("head", -1))
	_spine.clear()
	var count: int = int(_human.get("spine_count", 0))
	for i in count:
		var b: int = int(_human.get("spine%d" % i, -1))
		if b >= 0:
			_spine.append(b)
	_chest = _spine[_spine.size() - 1] if not _spine.is_empty() else -1
	_eye_l = _find_eye("l")
	_eye_r = _find_eye("r")


func _find_eye(prefix: String) -> int:
	for key: String in ["%s_eye" % prefix]:
		if _human.has(key):
			return int(_human[key])
	var profile_name := "LeftEye" if prefix == "l" else "RightEye"
	if _bone_map != null:
		var mapped: String = str(_bone_map.get_skeleton_bone_name(StringName(profile_name)))
		if mapped != "":
			return _skeleton.find_bone(mapped)
	for i in _skeleton.get_bone_count():
		var n: String = _skeleton.get_bone_name(i).to_lower()
		if not n.contains("eye") or n.contains("brow") or n.contains("lash") or n.contains("lid"):
			continue
		var is_left: bool = n.ends_with("_l") or n.ends_with(".l") or n.contains("left") or n.ends_with("l")
		if (prefix == "l") == is_left:
			return i
	return -1


func _setup_feet() -> void:
	_feet.clear()
	_legs_valid = false
	if _hips < 0:
		return
	var valid := 0
	for side_key: String in ["left", "right"]:
		var ft := FootTrack.new()
		ft.side = side_key
		ft.prefix = "l" if side_key == "left" else "r"
		ft.upper = int(_human.get("%s_upper_leg" % ft.prefix, -1))
		ft.lower = int(_human.get("%s_lower_leg" % ft.prefix, -1))
		ft.foot = int(_human.get("%s_foot" % ft.prefix, -1))
		ft.toes = int(_human.get("%s_toes" % ft.prefix, -1))
		if ft.upper >= 0 and ft.lower >= 0 and ft.foot >= 0:
			var gu: Vector3 = _skeleton.get_bone_global_rest(ft.upper).origin
			var gl: Vector3 = _skeleton.get_bone_global_rest(ft.lower).origin
			var gf: Vector3 = _skeleton.get_bone_global_rest(ft.foot).origin
			ft.len_upper = gu.distance_to(gl)
			ft.len_lower = gl.distance_to(gf)
			var rest_world: Vector3 = _sk_xf() * gf
			if ft.toes >= 0:
				rest_world = (rest_world + _sk_xf() * _skeleton.get_bone_global_rest(ft.toes).origin) * 0.5
			ft.rest_local = _owner_xf().affine_inverse() * rest_world
			valid += 1
		_feet.append(ft)
	_legs_valid = valid == 2


# ------------------------------------------------------------ time & ctx

func begin_frame(dt: float) -> void:
	_dt = clampf(dt, 0.0005, 0.25)
	_time += _dt
	_frame_serial += 1
	_touched.clear()
	_hips_offset_world = Vector3.ZERO
	_events_this_frame.clear()
	for ft: FootTrack in _feet:
		ft.strike = false


func set_frame_info(frame_index: int, fps: int) -> void:
	_frame = frame_index
	_fps = maxi(fps, 1)
	_has_frame = true


func set_speech(is_speaking: bool, energy: float) -> void:
	_speaking = is_speaking
	_speech_energy = clampf(energy, 0.0, 1.0) if energy >= 0.0 else (0.55 if is_speaking else 0.0)


func current_frame() -> int:
	return _frame if _has_frame else int(round(_time * float(_fps)))


## Eased speed + acceleration state. Called once per frame before the clip step.
func set_motion(speed_mps: float, moving: bool, loco_state: String, gait: Dictionary, loco_phase: float) -> void:
	_speed_in = maxf(speed_mps, 0.0)
	_moving = moving or _speed_in > 0.06
	_loco_state = loco_state
	_gait = gait
	_loco_phase = loco_phase
	var rising: bool = _speed_in > _speed_eased
	var before: float = _speed_eased
	_speed_eased = maxf(_smooth_damp("speed", _speed_eased, _speed_in, 0.30 if rising else 0.24), 0.0)
	_accel = (_speed_eased - before) / _dt
	_lean_accel_deg = clampf(_accel * 1.15, -4.0, 5.0)
	_move_blend = smoothstep(0.0, 1.2, _speed_eased)
	if _moving:
		_stationary_frames = 0
	else:
		_stationary_frames += 1


## Optional cadence easing. Off unless plan.locomotion.ease_cadence is true so
## the stride never drifts from the stage trajectory by default.
func ease_anim_speed(anim_speed: float) -> float:
	if not _ease_cadence or _speed_in < 0.08:
		return anim_speed
	var ratio: float = clampf(_speed_eased / maxf(_speed_in, 0.1), 0.85, 1.1)
	return anim_speed * lerpf(1.0, ratio, 0.35)


func eased_speed() -> float:
	return _speed_eased


func translation_source() -> String:
	return _translation_source


# ------------------------------------------------------------ transforms

func _owner_xf() -> Transform3D:
	return _owner.global_transform if _owner.is_inside_tree() else _owner.transform


func _sk_xf() -> Transform3D:
	return _skeleton.global_transform if _skeleton.is_inside_tree() else (_owner.transform * _skeleton.transform)


func _owner_yaw() -> float:
	var fwd: Vector3 = _owner_xf().basis * Vector3(0.0, 0.0, 1.0)
	return atan2(fwd.x, fwd.z)


func _axis_skel(axis_actor: Vector3) -> Vector3:
	var v: Vector3 = _sk_xf().basis.inverse() * (_owner_xf().basis * axis_actor)
	return v.normalized()


func _ankle_world(bone: int) -> Vector3:
	return _sk_xf() * _skeleton.get_bone_global_pose(bone).origin


func _bone_lift(bone: int) -> float:
	if bone < 0 or not _foot_rest.has(bone):
		return 0.0
	var y: float = (_skel_xform * _skeleton.get_bone_global_pose(bone).origin).y
	return (y - float(_foot_rest[bone])) * _model_scale + _ground_offset


## Sole reference point: midpoint of ankle and ball (same as Character3D's foot QC).
func _foot_ref_world(ft: FootTrack) -> Vector3:
	var a: Vector3 = _ankle_world(ft.foot)
	if ft.toes < 0:
		return a
	return (a + _ankle_world(ft.toes)) * 0.5


func _sole_lift(ft: FootTrack) -> float:
	var low: float = _bone_lift(ft.foot)
	if ft.toes >= 0:
		low = minf(low, _bone_lift(ft.toes))
	return low


# ------------------------------------------------------------ pose edit

func _resolve_base_rot(bone: int, current: Quaternion) -> Quaternion:
	if _written_rot.has(bone) and _base_rot.has(bone):
		var written: Quaternion = _written_rot[bone]
		if written.is_equal_approx(current):
			return _base_rot[bone]
	_base_rot[bone] = current
	return current


func _compose_rot(bone: int, mult: Quaternion) -> void:
	if bone < 0:
		return
	var cur: Quaternion = _skeleton.get_bone_pose_rotation(bone)
	if not _touched.has(bone):
		cur = _resolve_base_rot(bone, cur)
		_touched[bone] = true
	var q: Quaternion = (cur * mult).normalized()
	_written_rot[bone] = q
	_skeleton.set_bone_pose_rotation(bone, q)


func _rot_global(bone: int, axis_actor: Vector3, angle: float) -> void:
	if bone < 0 or absf(angle) < 0.00001:
		return
	var gp: Transform3D = _skeleton.get_bone_global_pose(bone)
	var axis_local: Vector3 = (gp.basis.inverse() * _axis_skel(axis_actor)).normalized()
	if axis_local.length_squared() < 0.5:
		return
	_compose_rot(bone, Quaternion(axis_local, angle))


func _pitch(bone: int, deg: float) -> void:
	_rot_global(bone, Vector3.RIGHT, deg_to_rad(deg))  # + leans forward


func _roll(bone: int, deg: float) -> void:
	_rot_global(bone, Vector3.BACK, deg_to_rad(deg))   # + tilts toward actor right


func _yaw(bone: int, deg: float) -> void:
	_rot_global(bone, Vector3.UP, deg_to_rad(deg))     # + turns toward actor left


func _hips_base_pos() -> Vector3:
	var cur: Vector3 = _skeleton.get_bone_pose_position(_hips)
	if not _touched.has(-100 - _hips):
		if _written_pos.has(_hips) and _base_pos.has(_hips):
			var written: Vector3 = _written_pos[_hips]
			if written.is_equal_approx(cur):
				cur = _base_pos[_hips]
		_base_pos[_hips] = cur
		_touched[-100 - _hips] = true
	return _base_pos[_hips]


## Hip offsets accumulate within a frame (root guard, then pelvis correction).
func _add_hips_offset_world(delta_world: Vector3) -> void:
	if _hips < 0:
		return
	var base: Vector3 = _hips_base_pos()
	_hips_offset_world += delta_world
	var delta_skel: Vector3 = _sk_xf().basis.inverse() * _hips_offset_world
	var parent: int = _skeleton.get_bone_parent(_hips)
	var delta_local: Vector3 = delta_skel
	if parent >= 0:
		delta_local = _skeleton.get_bone_global_pose(parent).basis.inverse() * delta_skel
	var pos: Vector3 = base + delta_local
	_written_pos[_hips] = pos
	_skeleton.set_bone_pose_position(_hips, pos)


func _smooth_damp(key: String, current: float, target: float, smooth_time: float) -> float:
	var st: float = maxf(smooth_time, 0.0001)
	var omega: float = 2.0 / st
	var x: float = omega * _dt
	var e: float = 1.0 / (1.0 + x + 0.48 * x * x + 0.235 * x * x * x)
	var change: float = current - target
	var vel: float = float(_vel.get(key, 0.0))
	var temp: float = (vel + omega * change) * _dt
	_vel[key] = (vel - omega * temp) * e
	return target + (change + temp) * e


## Under-damped spring: overshoot is the follow-through, deterministic sub-steps.
func _spring_step(key: String, target: float, freq_hz: float, zeta: float) -> Vector2:
	var state: Vector2 = _spring.get(key, Vector2.ZERO)
	var omega: float = TAU * freq_hz
	var steps := 4
	var h: float = _dt / float(steps)
	for _i in steps:
		var acc: float = omega * omega * (target - state.x) - 2.0 * zeta * omega * state.y
		state.y += acc * h
		state.x += state.y * h
	_spring[key] = state
	return state


# ============================================================== LAYER 0

## Locomotion layer. Pins stance feet to the floor and corrects pelvis.
## `enable_lock` is false for authored skids/halts that are meant to slide.
func apply_locomotion(enable_lock: bool, ground_offset: float) -> void:
	_ground_offset = ground_offset
	_guard_root_translation()
	_lock_active = false
	if not _legs_valid or not _foot_lock_enabled or not enable_lock:
		for ft: FootTrack in _feet:
			ft.planted = false
			ft.pin_valid = false
			ft.step_t = -1.0
			ft.ik_w = 0.0
			ft.slide_mm = 0.0
		_pelvis_shift = _pelvis_shift.lerp(Vector3.ZERO, 0.5)
		_pelvis_drop = lerpf(_pelvis_drop, 0.0, 0.5)
		return
	var yaw: float = _owner_yaw()
	for ft: FootTrack in _feet:
		ft.ankle = _ankle_world(ft.foot)
		ft.ref = _foot_ref_world(ft)
		ft.ankle_basis = _sk_xf().basis.orthonormalized() * _skeleton.get_bone_global_pose(ft.foot).basis.orthonormalized()
		ft.prev_lift = ft.lift
		ft.lift = _sole_lift(ft)
		ft.clip_lift = ft.lift
		ft.vy = (ft.lift - ft.prev_lift) / _dt
	_update_plant_states(yaw)
	_update_turn_stepping(yaw)
	_pelvis_correction(yaw)
	for ft: FootTrack in _feet:
		_lock_stance_foot(ft, yaw)
	_lock_active = true


## Layer 0 must never double-apply translation. Trajectory mode owns XZ, so any
## horizontal hip travel baked into the clip beyond a sway envelope is removed.
## Root-motion mode keeps the clip travel and must not also clip it: applying
## root motion and clipping that same travel cancels the stride and pins both feet.
func _guard_root_translation() -> void:
	_root_guard_mm = 0.0
	if _hips < 0 or _translation_source != TRANSLATION_TRAJECTORY:
		return
	var gp: Vector3 = _skeleton.get_bone_global_pose(_hips).origin
	var rest: Vector3 = _skeleton.get_bone_global_rest(_hips).origin
	var d_world: Vector3 = _sk_xf().basis * (gp - rest)
	d_world.y = 0.0
	var limit: float = 0.07 * _scale_h
	var len: float = d_world.length()
	if len <= limit:
		return
	var excess: Vector3 = d_world.normalized() * (len - limit)
	_root_guard_mm = (len - limit) * 1000.0
	_double_translation_hits += 1
	_add_hips_offset_world(-excess)


func _update_plant_states(yaw: float) -> void:
	var enter: float = PLANT_ENTER_LIFT_M * _scale_h
	var leave: float = PLANT_EXIT_LIFT_M * _scale_h
	var hold_lift: float = QC_SWING_CLEAR_M * maxf(_scale_h, 0.5)
	for ft: FootTrack in _feet:
		if ft.step_t >= 0.0:
			ft.planted = false
			continue
		# Standing idle keeps both low feet planted. Clip travel and the
		# weight-shift wave must not release the pin: that is the 4–11 cm
		# slide while the sole is still inside the QC plant band.
		if not _moving:
			if ft.lift <= leave or (ft.pin_valid and ft.lift <= hold_lift):
				_hold_plant(ft, yaw)
			else:
				ft.planted = false
			continue
		var travel := _foot_travel(ft)
		if ft.planted:
			ft.plant_time += _dt
			if ft.lift > leave:
				ft.planted = false
				ft.pin_valid = false
			# Keep the world pin. Snapping it onto a drifted clip foot is a
			# 300 mm stance slide in a single frame.
		elif ft.lift < enter and ft.vy < 0.4 * _scale_h and travel <= STANCE_FRAME_LIMIT_M:
			_hold_plant(ft, yaw)


func _hold_plant(ft: FootTrack, yaw: float) -> void:
	if not ft.pin_valid:
		ft.pin = Vector3(ft.ref.x, 0.0, ft.ref.z)
		ft.pin_valid = true
		ft.plant_time = 0.0
		ft.plant_yaw = yaw
	else:
		ft.plant_time += _dt
	ft.planted = true


func _update_turn_stepping(yaw: float) -> void:
	if _moving:
		if _turn_state != "":
			for ft: FootTrack in _feet:
				ft.step_t = -1.0
			_turn_state = ""
		return
	var limit: float = deg_to_rad(_turn_step_deg)
	if _turn_state == "":
		if _stationary_frames < 3:
			return
		var best: FootTrack = null
		var best_dev := 0.0
		for ft: FootTrack in _feet:
			if not ft.planted:
				continue
			var dev: float = wrapf(yaw - ft.plant_yaw, -PI, PI)
			if absf(dev) > limit and absf(dev) > absf(best_dev):
				best = ft
				best_dev = dev
		if best == null:
			return
		# The foot on the side we turn toward leads (turn left -> left foot).
		var lead: FootTrack = _foot_on_side("left" if best_dev > 0.0 else "right")
		if lead == null or not lead.planted:
			lead = best
		_begin_step(lead, yaw, best_dev)
		_turn_state = "lead"
		return
	var stepping: FootTrack = null
	for ft: FootTrack in _feet:
		if ft.step_t >= 0.0:
			stepping = ft
	if stepping == null:
		_turn_state = ""
		return
	stepping.step_t += _dt
	var u: float = clampf(stepping.step_t / maxf(stepping.step_dur, 0.05), 0.0, 1.0)
	if u >= 1.0:
		stepping.step_t = -1.0
		stepping.planted = true
		stepping.plant_time = 0.0
		stepping.pin = Vector3(stepping.step_to.x, 0.0, stepping.step_to.z)
		stepping.pin_valid = true
		stepping.plant_yaw = yaw
		if _turn_state == "lead":
			var trail: FootTrack = _other_foot(stepping)
			var dev2: float = wrapf(yaw - trail.plant_yaw, -PI, PI)
			if trail.planted and absf(dev2) > deg_to_rad(6.0):
				_begin_step(trail, yaw, dev2)
				_turn_state = "trail"
				return
		_turn_state = ""
		_turn_steps += 1


func _foot_on_side(side: String) -> FootTrack:
	for ft: FootTrack in _feet:
		if ft.side == side:
			return ft
	return null


func _other_foot(ft: FootTrack) -> FootTrack:
	for other: FootTrack in _feet:
		if other != ft:
			return other
	return ft


func _begin_step(ft: FootTrack, yaw: float, dev: float) -> void:
	ft.step_from = Vector3(ft.pin.x, 0.0, ft.pin.z)
	var rest_world: Vector3 = _owner_xf() * Vector3(ft.rest_local.x, 0.0, ft.rest_local.z)
	ft.step_to = Vector3(rest_world.x, 0.0, rest_world.z)
	ft.step_yaw_from = wrapf(yaw - ft.plant_yaw, -PI, PI)
	ft.step_t = 0.0
	ft.step_dur = TURN_STEP_DURATION_S * clampf(absf(dev) / deg_to_rad(60.0), 0.8, 1.4)
	ft.planted = false
	ft.pin_valid = false


func _pelvis_correction(yaw: float) -> void:
	var shift_target := Vector3.ZERO
	var primary: FootTrack = null
	var planted_count := 0
	for ft: FootTrack in _feet:
		if ft.planted:
			planted_count += 1
			if primary == null or ft.plant_time > primary.plant_time:
				primary = ft
	if planted_count == 2 and not _moving:
		# Drift the pelvis between the two pins. Chasing one clip foot by the
		# full stance error drags the other sole with the hips.
		var mid_pin := Vector3.ZERO
		var mid_ref := Vector3.ZERO
		for ft: FootTrack in _feet:
			if not ft.planted:
				continue
			var pin_xz: Vector3 = ft.pin if ft.pin_valid else ft.ref
			mid_pin += Vector3(pin_xz.x, 0.0, pin_xz.z)
			mid_ref += Vector3(ft.ref.x, 0.0, ft.ref.z)
		mid_pin /= 2.0
		mid_ref /= 2.0
		shift_target = Vector3(mid_pin.x - mid_ref.x, 0.0, mid_pin.z - mid_ref.z)
		var right: Vector3 = _owner_xf().basis * Vector3(-1.0, 0.0, 0.0)
		var wave: float = sin(TAU * float(_persona["weight_shift_hz"]) * _time + _seed_phase * TAU)
		shift_target += right * wave * float(_persona["weight_shift_m"]) * _scale_h
	elif primary != null:
		shift_target = Vector3(primary.pin.x - primary.ref.x, 0.0, primary.pin.z - primary.ref.z)
	var max_shift: float = 0.06 * _scale_h
	if shift_target.length() > max_shift:
		shift_target = shift_target.normalized() * max_shift
	_pelvis_shift = _pelvis_shift.lerp(shift_target, 1.0 - exp(-_dt * 14.0))

	# Pelvis height: lower the hips when a pinned foot would be out of reach.
	var drop_target := 0.0
	for ft: FootTrack in _feet:
		if not (ft.planted or ft.step_t >= 0.0):
			continue
		var hip_joint: Vector3 = _sk_xf() * _skeleton.get_bone_global_pose(ft.upper).origin + _pelvis_shift
		var ref_x: float = ft.pin.x if ft.planted else lerpf(ft.step_from.x, ft.step_to.x, 0.5)
		var ref_z: float = ft.pin.z if ft.planted else lerpf(ft.step_from.z, ft.step_to.z, 0.5)
		var tx: float = ft.ankle.x + ref_x - ft.ref.x
		var tz: float = ft.ankle.z + ref_z - ft.ref.z
		var horiz: float = Vector2(hip_joint.x - tx, hip_joint.z - tz).length()
		var reach: float = (ft.len_upper + ft.len_lower) * _model_scale * 0.985
		var vertical: float = hip_joint.y - ft.ankle.y
		var dist: float = sqrt(horiz * horiz + vertical * vertical)
		if dist > reach and horiz < reach:
			var needed_v: float = sqrt(maxf(reach * reach - horiz * horiz, 0.0))
			drop_target = maxf(drop_target, vertical - needed_v)
	drop_target = clampf(drop_target, 0.0, 0.07 * _scale_h)
	var rate: float = 20.0 if drop_target > _pelvis_drop else 8.0
	_pelvis_drop = lerpf(_pelvis_drop, drop_target, 1.0 - exp(-_dt * rate))
	_add_hips_offset_world(_pelvis_shift + Vector3(0.0, -_pelvis_drop, 0.0))


func _foot_travel(ft: FootTrack) -> float:
	if not ft.has_prev_ref:
		return 0.0
	return Vector2(ft.ref.x - ft.prev_ref.x, ft.ref.z - ft.prev_ref.z).length()


func _remember_foot_ref(ft: FootTrack) -> void:
	ft.prev_ref = ft.ref
	ft.has_prev_ref = true


## Clip travel of the foot that is not the stable plant. That foot is the swing.
func _swing_foot() -> FootTrack:
	if not _moving or _feet.size() < 2:
		return null
	var best: FootTrack = null
	var best_score := 0.0
	for ft: FootTrack in _feet:
		if ft.step_t >= 0.0:
			continue
		var travel := _foot_travel(ft)
		if travel <= STANCE_FRAME_LIMIT_M and ft.lift < 0.025:
			continue
		var score: float = ft.lift * 4.0 + travel
		if not ft.planted:
			score += 0.02
		if score > best_score:
			best_score = score
			best = ft
	return best


func _reported_sole(ft: FootTrack) -> Vector3:
	if _owner != null and _owner.has_method("foot_sole_world_position"):
		var sole: Variant = _owner.call("foot_sole_world_position", ft.side)
		if sole is Vector3:
			return sole
	return Vector3(ft.ref.x, ft.lift, ft.ref.z)


func _raise_swing_foot(ft: FootTrack) -> void:
	var clear: float = QC_SWING_CLEAR_M * maxf(_scale_h, 0.5)
	for _pass in 3:
		var sole := _reported_sole(ft)
		if sole.y >= clear - 0.004:
			ft.lift = sole.y
			return
		var ankle := _ankle_world(ft.foot)
		ankle.y += clear - sole.y
		var basis := _sk_xf().basis.orthonormalized() * _skeleton.get_bone_global_pose(ft.foot).basis.orthonormalized()
		_leg_ik(ft, ankle, 1.0, basis)
		ft.lift = _reported_sole(ft).y


func _stick_stance_foot(ft: FootTrack, passes: int = 2) -> void:
	if ft.step_t >= 0.0:
		return
	var sole := _reported_sole(ft)
	if not ft.planted:
		ft.planted = true
		ft.plant_time = 0.0
		if not ft.pin_valid:
			if _moving and ft.has_prev_ref:
				ft.pin = Vector3(ft.prev_ref.x, 0.0, ft.prev_ref.z)
			else:
				ft.pin = Vector3(sole.x, 0.0, sole.z)
			ft.pin_valid = true
			ft.plant_yaw = _owner_yaw()
	for _pass in maxi(passes, 1):
		sole = _reported_sole(ft)
		var ankle := _ankle_world(ft.foot)
		ankle.x += ft.pin.x - sole.x
		ankle.z += ft.pin.z - sole.z
		ankle.y += 0.0 - sole.y
		var basis := _sk_xf().basis.orthonormalized() * _skeleton.get_bone_global_pose(ft.foot).basis.orthonormalized()
		_leg_ik(ft, ankle, 1.0, basis)


## Last foot edit, after floor grounding. Raises the swing sole above the 30 mm
## plant band and holds the stance pin without a one-frame teleport.
func settle_grounded_feet() -> void:
	if not _lock_active or not _legs_valid or not _foot_lock_enabled:
		return
	if not _moving:
		_settle_idle_feet()
		return
	# Decide from the clip, not from a sole we already lifted. Otherwise the
	# swing never lands and the stance is dragged until it floats.
	var stance: FootTrack = null
	var stance_key := INF
	for ft: FootTrack in _feet:
		if ft.foot < 0 or ft.step_t >= 0.0:
			continue
		var travel := _foot_travel(ft)
		var key: float = ft.clip_lift * 4.0 + travel
		if travel > STANCE_FRAME_LIMIT_M:
			key += 0.35
		if key < stance_key:
			stance_key = key
			stance = ft
	for ft: FootTrack in _feet:
		if ft.foot < 0:
			continue
		if stance != null and ft == stance:
			_stick_stance_foot(ft)
		else:
			if ft.step_t < 0.0:
				ft.planted = false
				ft.pin_valid = false
			_raise_swing_foot(ft)
		ft.prev_ref = ft.ref
		ft.has_prev_ref = true


## Both idle soles stay on their pins. Weight shift moves the pelvis only.
func _settle_idle_feet() -> void:
	var band: float = QC_PLANTED_Y_M + 0.001
	var yaw: float = _owner_yaw()
	var lowest: FootTrack = null
	var lowest_y := INF
	for ft: FootTrack in _feet:
		if ft.foot < 0 or ft.step_t >= 0.0:
			continue
		var probe := _reported_sole(ft)
		if probe.y < lowest_y:
			lowest_y = probe.y
			lowest = ft
	for ft: FootTrack in _feet:
		if ft.foot < 0:
			continue
		if ft.step_t >= 0.0:
			ft.planted = false
			_raise_swing_foot(ft)
			_remember_foot_ref(ft)
			continue
		var sole := _reported_sole(ft)
		var err := 0.0
		if ft.pin_valid:
			err = Vector2(sole.x - ft.pin.x, sole.z - ft.pin.z).length()
		# The lowest sole is the stance even when a recoil lifts it a few
		# centimetres. Raising that foot too leaves the body floating.
		var support := ft == lowest or sole.y <= band
		if ft.pin_valid and err <= IDLE_PIN_REACQUIRE_M and sole.y <= QC_SWING_CLEAR_M:
			support = true
		if not support:
			ft.planted = false
			ft.pin_valid = false
			_raise_swing_foot(ft)
		else:
			if not ft.pin_valid or err > IDLE_PIN_REACQUIRE_M:
				if err > IDLE_PIN_REACQUIRE_M:
					_repin_count += 1
				ft.pin = Vector3(sole.x, 0.0, sole.z)
				ft.pin_valid = true
				ft.plant_time = 0.0
				ft.plant_yaw = yaw
			ft.planted = true
			ft.ik_w = 1.0
			_stick_stance_foot(ft, 4)
		_remember_foot_ref(ft)
	# If a straight leg could not reach the pin, move the hips toward the miss
	# and solve again. The sole, not the pelvis, is what QC measures.
	var missed := Vector3.ZERO
	var missed_n := 0
	for ft: FootTrack in _feet:
		if ft.foot < 0 or not ft.planted or ft.step_t >= 0.0 or not ft.pin_valid:
			continue
		var sole_now := _reported_sole(ft)
		var dx: float = ft.pin.x - sole_now.x
		var dz: float = ft.pin.z - sole_now.z
		if Vector2(dx, dz).length() > 0.004:
			missed += Vector3(dx, 0.0, dz)
			missed_n += 1
	if missed_n > 0:
		_add_hips_offset_world(missed / float(missed_n))
		for ft: FootTrack in _feet:
			if ft.foot < 0 or not ft.planted or ft.step_t >= 0.0:
				continue
			ft.ik_w = 1.0
			_stick_stance_foot(ft, 4)


## Pins one stance foot (or drives a stepping foot) with pelvis already corrected.
func _lock_stance_foot(ft: FootTrack, yaw: float) -> void:
	# A foot that is still travelling is the swing. Hold it above the QC plant
	# band so its horizontal travel is not scored as a stance slide.
	if _moving and not ft.planted and ft.step_t < 0.0:
		_raise_swing_foot(ft)
		return
	var want := 0.0
	if ft.planted or ft.step_t >= 0.0:
		want = 1.0
	var ramp_in: float = _dt / 0.06
	var ramp_out: float = _dt / 0.09
	ft.ik_w = clampf(ft.ik_w + (ramp_in if want > 0.5 else -ramp_out), 0.0, 1.0)
	# A partial idle blend leaves the weight shift on the sole. QC scores that
	# as a stance slide even when the pin itself did not move.
	if not _moving and ft.planted and ft.step_t < 0.0:
		ft.ik_w = 1.0
	if ft.ik_w <= 0.001:
		ft.slide_mm = 0.0
		return
	# Translate the whole foot rigidly so its sole reference lands on the pin.
	var target := Vector3(ft.ankle.x + ft.pin.x - ft.ref.x, ft.ankle.y, ft.ankle.z + ft.pin.z - ft.ref.z)
	var yaw_corr: float = -wrapf(yaw - ft.plant_yaw, -PI, PI)
	if ft.step_t >= 0.0:
		var u: float = clampf(ft.step_t / maxf(ft.step_dur, 0.05), 0.0, 1.0)
		var e: float = u * u * (3.0 - 2.0 * u)
		var xz: Vector3 = ft.step_from.lerp(ft.step_to, e)
		var hop: float = sin(PI * u) * 0.07 * _scale_h
		if u > 0.001:
			hop = maxf(hop, QC_SWING_CLEAR_M * _scale_h)
		target = Vector3(ft.ankle.x + xz.x - ft.ref.x, ft.ankle.y + hop, ft.ankle.z + xz.z - ft.ref.z)
		ft.pin = Vector3(xz.x, 0.0, xz.z)
		yaw_corr = lerpf(-ft.step_yaw_from, 0.0, e)
	var desired_basis: Basis = Basis(Vector3.UP, yaw_corr) * ft.ankle_basis
	_leg_ik(ft, target, smoothstep(0.0, 1.0, ft.ik_w), desired_basis)


## Analytic two-bone leg IK. Keeps the clip's knee direction so it never flips.
func _leg_ik(ft: FootTrack, target_world: Vector3, weight: float, foot_basis_world: Basis) -> void:
	var inv: Transform3D = _sk_xf().affine_inverse()
	var target: Vector3 = inv * target_world
	var gu: Transform3D = _skeleton.get_bone_global_pose(ft.upper)
	var gl: Transform3D = _skeleton.get_bone_global_pose(ft.lower)
	var gf: Transform3D = _skeleton.get_bone_global_pose(ft.foot)
	var s: Vector3 = gu.origin
	var e: Vector3 = gl.origin
	var w: Vector3 = gf.origin
	var a: float = s.distance_to(e)
	var b: float = e.distance_to(w)
	if a < 0.001 or b < 0.001:
		return
	var to_t: Vector3 = target - s
	var d: float = clampf(to_t.length(), absf(a - b) + 0.01, (a + b) * 0.998)
	var u: Vector3 = to_t.normalized()
	var chord: Vector3 = (w - s).normalized()
	var knee_off: Vector3 = (e - s) - chord * (e - s).dot(chord)
	var pole: Vector3
	if knee_off.length() > 0.004:
		pole = knee_off.normalized()
	else:
		pole = (inv.basis * (_owner_xf().basis * Vector3(0.0, 0.0, 1.0))).normalized()
	var v: Vector3 = (pole - u * pole.dot(u)).normalized()
	if v.length_squared() < 0.01:
		v = Vector3.FORWARD
	var cos_a: float = clampf((a * a + d * d - b * b) / (2.0 * a * d), -1.0, 1.0)
	var knee: Vector3 = s + u * a * cos_a + v * a * sqrt(maxf(1.0 - cos_a * cos_a, 0.0))
	var upper_rot: Quaternion = gu.basis.get_rotation_quaternion()
	var new_upper: Quaternion = (Quaternion((e - s).normalized(), (knee - s).normalized()) * upper_rot).normalized()
	var parent: int = _skeleton.get_bone_parent(ft.upper)
	var parent_rot: Quaternion = Quaternion.IDENTITY if parent < 0 else _skeleton.get_bone_global_pose(parent).basis.get_rotation_quaternion()
	var lower_local: Quaternion = _skeleton.get_bone_pose_rotation(ft.lower)
	var lower_offset: Vector3 = _skeleton.get_bone_pose_position(ft.lower)
	var foot_offset: Vector3 = _skeleton.get_bone_pose_position(ft.foot)
	var lower_rot: Quaternion = new_upper * lower_local
	var knee_now: Vector3 = s + Basis(new_upper) * lower_offset
	var ankle_now: Vector3 = knee_now + Basis(lower_rot) * foot_offset
	var new_lower: Quaternion = (Quaternion((ankle_now - knee_now).normalized(), (target - knee_now).normalized()) * lower_rot).normalized()
	var upper_local_ik: Quaternion = (parent_rot.inverse() * new_upper).normalized()
	var lower_local_ik: Quaternion = (new_upper.inverse() * new_lower).normalized()
	var upper_now: Quaternion = _skeleton.get_bone_pose_rotation(ft.upper)
	var foot_local_now: Quaternion = _skeleton.get_bone_pose_rotation(ft.foot)
	if upper_local_ik.dot(upper_now) < 0.0:
		upper_local_ik = -upper_local_ik
	if lower_local_ik.dot(lower_local) < 0.0:
		lower_local_ik = -lower_local_ik
	var upper_final: Quaternion = upper_now.slerp(upper_local_ik, weight)
	var lower_final: Quaternion = lower_local.slerp(lower_local_ik, weight)
	_skeleton.set_bone_pose_rotation(ft.upper, upper_final)
	_skeleton.set_bone_pose_rotation(ft.lower, lower_final)
	# Keep the sole flat: restore the desired world orientation of the foot.
	var lower_global: Quaternion = ((parent_rot * upper_final).normalized() * lower_final).normalized()
	var want_skel: Quaternion = (inv.basis.orthonormalized() * foot_basis_world).get_rotation_quaternion()
	var foot_local_ik: Quaternion = (lower_global.inverse() * want_skel).normalized()
	if foot_local_ik.dot(foot_local_now) < 0.0:
		foot_local_ik = -foot_local_ik
	_skeleton.set_bone_pose_rotation(ft.foot, foot_local_now.slerp(foot_local_ik, weight))


## Measured after grounding: contact edges for footsteps + supporting-foot slide.
func finish_frame(ground_offset: float) -> void:
	_ground_offset = ground_offset
	if _feet.is_empty():
		return
	var slide_now := 0.0
	var s: float = _scale_h
	for ft: FootTrack in _feet:
		ft.sole_lift = _sole_lift(ft)
		if not ft.contact_init:
			ft.contact = ft.sole_lift < CONTACT_ENTER_LIFT_M * s
			ft.contact_init = true
		elif not ft.contact:
			if ft.sole_lift < CONTACT_ENTER_LIFT_M * s and _time - ft.last_strike_t >= CONTACT_MIN_INTERVAL_S:
				ft.contact = true
				ft.strike = true
				ft.strike_count += 1
				ft.last_strike_t = _time
				_emit_foot_event(ft)
		elif ft.sole_lift > CONTACT_EXIT_LIFT_M * s:
			ft.contact = false
		if ft.planted and ft.step_t < 0.0 and ft.ik_w > 0.5:
			var pos: Vector3 = _foot_ref_world(ft)
			ft.slide_mm = Vector2(pos.x - ft.pin.x, pos.z - ft.pin.z).length() * 1000.0
		else:
			ft.slide_mm = 0.0
		ft.max_slide_mm = maxf(ft.max_slide_mm, ft.slide_mm)
		slide_now = maxf(slide_now, ft.slide_mm)
	_stance_slide_mm = slide_now
	_max_stance_slide_mm = maxf(_max_stance_slide_mm, slide_now)
	if slide_now > 0.0:
		_slide_samples += 1
		if slide_now > SLIDE_BUDGET_MM:
			_slide_over_budget += 1


func _emit_foot_event(ft: FootTrack) -> void:
	var pos: Vector3 = _ankle_world(ft.foot)
	var rec := {
		"foot": ft.side,
		"frame": current_frame(),
		"time_s": snappedf(_time, 0.0001),
		"pos": [snappedf(pos.x, 0.001), snappedf(0.0, 0.001), snappedf(pos.z, 0.001)],
		"speed_mps": snappedf(_speed_in, 0.001),
	}
	_events_this_frame.append(rec)
	_foot_events.append(rec)
	if _foot_events.size() > MAX_FOOT_EVENTS:
		_foot_events.pop_front()


# ============================================================== LAYER 1

## Persona idle offset + breathing. Dialogue lean from the perf controller is
## still applied by Character3D, so this layer only adds the persona baseline.
func apply_posture() -> void:
	if _spine.is_empty():
		return
	var t: float = _time + _seed_phase * 13.0
	var amp: float = float(_persona["breath_amp"])
	var breath: float = sin(TAU * float(_persona["breath_hz"]) * t)
	breath *= 1.0 + 0.15 * sin(TAU * 0.07 * t + 1.3)
	var low: int = _spine[0]
	var mid: int = _spine[maxi(_spine.size() / 2, 0)]
	var lean: float = float(_persona["spine_lean_deg"]) - float(_persona["chest_open_deg"]) * 0.5
	var gait_lean: float = float(_gait.get("spine_pitch_deg", 0.0)) * _move_blend
	var total_lean: float = lean + gait_lean + _lean_accel_deg * _move_blend
	if _loco_state == "decelerate":
		total_lean -= 2.0
	_pitch(low, total_lean * 0.2)
	if mid != low:
		_pitch(mid, total_lean * 0.3)
	_pitch(_chest, total_lean * 0.5 + 1.0 * amp * breath)
	# Idle sway is a slow weight shift in the spine, suppressed as the actor walks.
	var idle_w: float = 1.0 - _move_blend
	var sway: float = float(_persona["sway_deg"]) * sin(TAU * float(_persona["sway_hz"]) * t + _seed_phase * TAU) * idle_w
	_roll(mid, sway)
	if _moving and _move_blend > 0.05:
		_roll(_chest, float(_gait.get("shoulder_roll_deg", 2.0)) * sin(_loco_phase) * _move_blend)
	# Shoulder set + breathing lift. Left bone rolls +, right bone rolls -.
	var set_deg: float = float(_persona["shoulder_set_deg"]) + 0.55 * amp * breath
	var l_sh: int = int(_human.get("l_shoulder", -1))
	var r_sh: int = int(_human.get("r_shoulder", -1))
	if l_sh >= 0:
		_roll(l_sh, set_deg)
	if r_sh >= 0:
		_roll(r_sh, -set_deg)
	if _head >= 0 and absf(float(_persona["head_tilt_deg"])) > 0.01:
		_roll(_head, float(_persona["head_tilt_deg"]) * (1.0 - 0.4 * _look_weight))


# ============================================================== LAYER 2

func _gesture_params(kind: String) -> Dictionary:
	var key: String = kind.strip_edges().to_lower()
	if GESTURE_ALIASES.has(key):
		key = str(GESTURE_ALIASES[key])
	if GESTURE_KINDS.has(key):
		return GESTURE_KINDS[key]
	return GESTURE_KINDS["open_explain"]


## Plan envelope in [-0.15, 1]: wind-up dip, eased stroke, hold, eased release.
func _plan_gesture(side: String, frame: int) -> Dictionary:
	var best := {"env": 0.0, "kind": "", "intensity": 1.0}
	var fps_f: float = float(_fps)
	for g: Dictionary in _gestures:
		var gside: String = str(g.get("side", "right")).to_lower()
		if gside != "both" and gside != side:
			continue
		var a: int = int(g.get("from", g.get("start_frame", 0)))
		var b: int = int(g.get("to", g.get("end_frame", a + 24)))
		if frame < a or frame >= b:
			continue
		var t: float = float(frame - a) / fps_f
		var dur: float = float(b - a) / fps_f
		var ant: float = clampf(float(g.get("anticipation_s", 0.16)), 0.0, dur * 0.4)
		var follow: float = clampf(float(g.get("follow_through_s", 0.28)), 0.04, dur * 0.5)
		var env := 1.0
		if t < ant:
			var ua: float = t / maxf(ant, 0.001)
			env = -0.14 * sin(PI * clampf(ua, 0.0, 1.0))
		elif t < ant + 0.18:
			var us: float = (t - ant) / 0.18
			env = us * us * (3.0 - 2.0 * us)
		elif t > dur - follow:
			var ur: float = clampf((t - (dur - follow)) / follow, 0.0, 1.0)
			env = 1.0 - ur * ur * (3.0 - 2.0 * ur)
		if env >= float(best["env"]) or str(best["kind"]) == "":
			best = {"env": env, "kind": str(g.get("kind", g.get("gesture", "open_explain"))), "intensity": float(g.get("intensity", 1.0))}
	return best


func apply_arm_gestures(perf: Dictionary, reach_side: String, reach_weight: float, holding_r: bool, holding_l: bool) -> void:
	var frame: int = current_frame()
	var scale_p: float = float(_persona["gesture_scale"])
	var amp_speech: float = lerpf(0.85, 1.15, _speech_energy) if _speaking else 1.0
	var peak := 0.0
	for side: String in ["right", "left"]:
		var prefix: String = "r" if side == "right" else "l"
		var plan: Dictionary = _plan_gesture(side, frame)
		var env: float = float(plan["env"])
		var kind: String = str(plan["kind"])
		var intensity: float = float(plan["intensity"])
		# Perf-controller driven dialogue gestures use the same layer.
		var perf_w: float = float(perf.get("right_reach_weight" if side == "right" else "left_reach_weight", 0.0))
		var perf_kind: String = str(perf.get("gesture", "none"))
		if perf_w > 0.01 and perf_kind not in ["none", "listen_attentive", ""]:
			var penv: float = clampf(perf_w / 0.6, 0.0, 1.0)
			if penv > env:
				env = penv
				kind = perf_kind
				intensity = 1.0
		if env <= 0.0 and kind == "":
			kind = str(_gesture_kind[side])
		if kind != "":
			_gesture_kind[side] = kind
		var holding: bool = holding_r if side == "right" else holding_l
		var gate := 1.0
		if reach_weight > 0.001 and reach_side == side:
			gate = 1.0 - clampf(reach_weight * 1.25, 0.0, 1.0)
		if holding:
			gate = minf(gate, 0.2)
		var sp: Vector2 = _spring_step("gesture_%s" % side, env * gate, 2.4, 0.55)
		var g: float = sp.x - 0.035 * maxf(sp.y, 0.0)
		g = clampf(g, -0.12, 1.15)
		_gesture_env[side] = g
		peak = maxf(peak, absf(sp.y) * 0.25 + maxf(g, 0.0))
		if absf(g) < 0.004:
			continue
		var params: Dictionary = _gesture_params(str(_gesture_kind[side]))
		var k: float = scale_p * amp_speech * intensity
		var sgn: float = 1.0 if prefix == "l" else -1.0
		var raise: float = float(params["raise"]) * g * k
		var abd: float = (float(params["abd"]) * g + float(params["arc"]) * sin(PI * clampf(g, 0.0, 1.0))) * k
		var elbow: float = float(params["elbow"]) * g * k
		var beat: float = float(params["beat"])
		if beat > 0.0 and g > 0.5:
			elbow += beat * sin(TAU * 2.1 * _time + _seed_phase * TAU) * (0.5 + 0.5 * _speech_energy) * clampf(g, 0.0, 1.0)
		var shoulder: int = int(_human.get("%s_shoulder" % prefix, -1))
		var upper: int = int(_human.get("%s_upper_arm" % prefix, -1))
		var lower: int = int(_human.get("%s_lower_arm" % prefix, -1))
		var hand: int = int(_human.get("%s_hand" % prefix, -1))
		if shoulder >= 0:
			_rot_global(shoulder, Vector3.BACK, deg_to_rad(sgn * raise * 0.12))
		if upper >= 0:
			_rot_global(upper, Vector3.BACK, deg_to_rad(sgn * abd))
			_rot_global(upper, Vector3.RIGHT, deg_to_rad(-raise))
		if lower >= 0:
			_rot_global(lower, Vector3.RIGHT, deg_to_rad(-elbow))
		if hand >= 0:
			_rot_global(hand, Vector3.RIGHT, deg_to_rad(float(params["wrist"]) * g * k))
	_gesture_peak = peak


# ============================================================== LAYER 3

func set_look_target(world_target: Vector3, weight: float) -> void:
	_look_world = world_target
	_look_weight = clampf(weight, 0.0, 1.0)
	_look_has = true


## Returns {} or {point, weight} for the active plan look entry (explicit direction).
func plan_look_override(frame: int) -> Dictionary:
	for entry: Dictionary in _look_plan:
		var a: int = int(entry.get("from", 0))
		var b: int = int(entry.get("to", a + 24))
		if frame < a or frame >= b:
			continue
		var point: Variant = _resolve_look_point(entry.get("target", null))
		if point is Vector3:
			var ramp: float = maxf(0.2 * float(_fps), 1.0)
			var w: float = minf(clampf(float(frame - a) / ramp, 0.0, 1.0), clampf(float(b - frame) / ramp, 0.0, 1.0))
			return {"point": point, "weight": clampf(float(entry.get("weight", 0.85)), 0.0, 1.0) * (w * w * (3.0 - 2.0 * w))}
	return {}


func _resolve_look_point(target: Variant) -> Variant:
	if target is Array and (target as Array).size() >= 3:
		var arr: Array = target as Array
		return Vector3(float(arr[0]), float(arr[1]), float(arr[2]))
	if target is String and _owner != null and _owner.get_parent() != null:
		var other: Node = _owner.get_parent().get_node_or_null("Actor_%s" % str(target))
		if other != null and other.has_method("eye_world_position"):
			return other.call("eye_world_position")
	return null


func apply_gaze_chain() -> void:
	var weight: float = _look_weight if _look_has else 0.0
	var yaw_t := 0.0
	var pitch_t := 0.0
	if weight > 0.01:
		var head_world: Vector3 = _sk_xf() * _skeleton.get_bone_global_pose(_head).origin if _head >= 0 else _owner_xf().origin + Vector3.UP * _height_m * 0.9
		var rel: Vector3 = _owner_xf().affine_inverse() * _look_world
		var rel_head: Vector3 = _owner_xf().affine_inverse() * head_world
		var dx: float = rel.x - rel_head.x
		var dz: float = rel.z - rel_head.z
		var dy: float = rel.y - rel_head.y
		yaw_t = clampf(rad_to_deg(atan2(dx, dz)), -60.0, 60.0) * weight
		pitch_t = clampf(rad_to_deg(atan2(dy, maxf(Vector2(dx, dz).length(), 0.05))), -25.0, 25.0) * weight
	_gaze_yaw_deg = yaw_t
	_gaze_pitch_deg = pitch_t
	# Without a facial controller the rig turns neck and head itself, neck first.
	if _facial == null and weight > 0.01:
		_neck_yaw_deg = _smooth_damp("neck_yaw", _neck_yaw_deg, yaw_t * 0.35, 0.10)
		_yaw(_neck, _neck_yaw_deg)
		_yaw(_head, yaw_t * 0.4)
		_pitch(_head, -pitch_t * 0.6)
	# The chest and upper spine follow later and with a smaller share, so the
	# neck/head lead and the torso settles into the turn, never snapping with it.
	_chest_yaw_deg = _smooth_damp("chest_yaw", _chest_yaw_deg, yaw_t * GAZE_CHEST_SHARE, 0.22)
	_spine_yaw_deg = _smooth_damp("spine_yaw", _spine_yaw_deg, yaw_t * GAZE_SPINE_SHARE, 0.36)
	if _chest >= 0:
		_yaw(_chest, _chest_yaw_deg)
	if _spine.size() > 1:
		_yaw(_spine[maxi(_spine.size() / 2, 0)], _spine_yaw_deg)
	# Eyes saccade first (fast), residual after the head's own turn.
	if _eye_l >= 0 or _eye_r >= 0:
		var head_yaw: float = 0.0
		if _facial != null:
			head_yaw = rad_to_deg(float(_facial.get("_gaze_yaw")))
		var eye_yaw_t: float = clampf(yaw_t - head_yaw - _chest_yaw_deg, -18.0, 18.0)
		var eye_pitch_t: float = clampf(-pitch_t * 0.4, -10.0, 10.0)
		_eye_yaw_deg = _smooth_damp("eye_yaw", _eye_yaw_deg, eye_yaw_t, 0.045)
		_eye_pitch_deg = _smooth_damp("eye_pitch", _eye_pitch_deg, eye_pitch_t, 0.045)
		for eye: int in [_eye_l, _eye_r]:
			if eye >= 0:
				_yaw(eye, _eye_yaw_deg)
				_pitch(eye, _eye_pitch_deg)
	_look_has = false


# ============================================================== LAYER 4

func _plan_finger(prefix: String, frame: int) -> String:
	var side: String = "left" if prefix == "l" else "right"
	for entry: Dictionary in _finger_plan:
		var eside: String = str(entry.get("side", "right")).to_lower()
		if eside != "both" and eside != side:
			continue
		var a: int = int(entry.get("from", 0))
		var b: int = int(entry.get("to", a + 24))
		if frame >= a and frame < b:
			return _normalize_pose(str(entry.get("pose", "relaxed")))
	return ""


func _normalize_pose(pose: String) -> String:
	var p: String = pose.strip_edges().to_lower()
	match p:
		"grip", "grip_prop", "hold", "closed":
			return "grip_prop"
		"release", "open", "spread":
			return "open"
		"point", "index":
			return "point"
		"fist", "clench":
			return "fist"
		"relaxed", "rest", "":
			return "relaxed" if p != "" else ""
	return p if FINGER_POSES.has(p) else "relaxed"


func resolve_finger_pose(prefix: String, legacy_mode: String, holding: bool, perf: Dictionary, idle_style: String) -> String:
	var frame: int = current_frame()
	var planned: String = _plan_finger(prefix, frame)
	if planned != "":
		return planned
	var legacy: String = _normalize_pose(legacy_mode)
	if legacy in ["point", "open", "fist"] or (legacy == "grip_prop" and holding):
		return legacy
	if holding:
		return "grip_prop"
	var side: String = "left" if prefix == "l" else "right"
	var g: float = float(_gesture_env[side])
	if g > 0.35:
		var hint: String = str(_gesture_params(str(_gesture_kind[side])).get("fingers", "relaxed"))
		if hint != "relaxed":
			return hint
	if float(perf.get("open_hand_weight", 0.0)) > 0.2:
		return "open"
	if idle_style == "combat_idle" and not _moving:
		return "fist"
	return legacy if legacy != "" else "relaxed"


func apply_fingers(prefix: String, pose: String) -> void:
	var weights: Dictionary = _finger_w[prefix]
	var rate: float = _dt / 0.14
	for p: String in FINGER_POSES:
		var cur: float = float(weights.get(p, 1.0 if p == "relaxed" else 0.0))
		var tgt: float = 1.0 if p == pose else 0.0
		weights[p] = clampf(cur + clampf(tgt - cur, -rate, rate), 0.0, 1.0)
	var total := 0.0
	for p: String in FINGER_POSES:
		total += float(weights[p])
	if total < 0.001:
		return
	_finger_pose_now[prefix] = pose
	var grip_map: Dictionary = _grip_pose_r if prefix == "r" else _grip_pose_l
	for finger: String in FINGER_NAMES:
		for digit in [1, 2, 3]:
			var key := "%s_%s%d" % [prefix, finger, digit]
			if not _human.has(key):
				continue
			var b: int = int(_human[key])
			if not _finger_axes.has(b):
				continue
			var axis: Vector3 = _finger_axes[b] as Vector3
			var rest_q: Quaternion = _skeleton.get_bone_rest(b).basis.get_rotation_quaternion()
			var deg := 0.0
			for p: String in FINGER_POSES:
				var w: float = float(weights[p]) / total
				if w <= 0.0005:
					continue
				deg += w * _curl_deg(p, finger, digit)
			var q: Quaternion = (rest_q * Quaternion(axis, deg_to_rad(deg))).normalized()
			var grip_w: float = float(weights["grip_prop"]) / total
			if grip_w > 0.001 and grip_map.has(b):
				var baked: Quaternion = grip_map[b] as Quaternion
				var extra: float = 28.0 if finger == "thumb" else (32.0 if digit == 1 else (42.0 if digit == 2 else 34.0))
				var q_grip: Quaternion = (baked * Quaternion(axis, deg_to_rad(extra * 0.35))).normalized()
				if q_grip.dot(q) < 0.0:
					q_grip = -q_grip
				q = q.slerp(q_grip, grip_w)
			_skeleton.set_bone_pose_rotation(b, q)


func _curl_deg(pose: String, finger: String, digit: int) -> float:
	var table: Dictionary = FINGER_CURL_DEG[pose]
	var row: Array = []
	if finger == "thumb":
		row = table["thumb"]
	elif table.has(finger):
		row = table[finger]
	else:
		row = table["finger"]
	return float(row[clampi(digit - 1, 0, 2)])


# ============================================================== LAYER 5

func _blink_interval(cycle: int) -> float:
	var h1: int = posmod(cycle * 7919 + int(_seed_phase * 997.0) * 131 + 17, 1009)
	var h2: int = posmod(cycle * 6007 + int(_seed_phase * 991.0) * 59 + 3, 997)
	var u1: float = float(h1) / 1008.0
	var u2: float = float(h2) / 996.0
	var base: float = float(_persona["blink_period_s"])
	# Humans blink irregularly, roughly one in five as a quick double blink.
	if u2 > 0.8:
		return lerpf(0.18, 0.34, u1)
	var interval: float = base * (0.55 + 1.1 * u1)
	if _speaking:
		interval *= 1.15
	return interval


## Run right after FacialAnimationController.update_expression().
func post_face(is_speaking: bool, speech_energy: float) -> void:
	set_speech(is_speaking, speech_energy)
	if _facial == null:
		_was_speaking = is_speaking
		return
	var cycle: int = int(_facial.get("_blink_cycle"))
	if cycle != _blink_cycle_seen:
		if _blink_cycle_seen >= 0:
			_blink_count += 1
		_blink_cycle_seen = cycle
		_facial.set("_next_blink_interval", _blink_interval(cycle + 1))
	# A speaker blinks as a line ends (the thought finishes).
	if _was_speaking and not is_speaking and float(_facial.get("_blink_progress")) < 0.0:
		var interval: float = float(_facial.get("_next_blink_interval"))
		_facial.set("_blink_timer", maxf(float(_facial.get("_blink_timer")), interval - 0.06))
	_was_speaking = is_speaking
	# Brows lift with the gesture stroke but never fight the mouth: open jaw damps them.
	var weights: Dictionary = _facial.get("_current_weights") as Dictionary
	var bindings: Dictionary = _facial.get("_shape_bindings") as Dictionary
	_brow_extra = 0.0
	if weights == null or bindings == null:
		return
	var jaw: float = float(weights.get("jawOpen", 0.0))
	var want: float = clampf(_gesture_peak * 0.12, 0.0, 0.14) * (1.0 - clampf(jaw * 1.4, 0.0, 0.6))
	var blink: float = float(weights.get("eyeBlink", 0.0))
	want *= 1.0 - clampf(blink, 0.0, 1.0)
	if want <= 0.002:
		return
	var brow_now: float = float(weights.get("browUp", 0.0))
	var final_brow: float = clampf(brow_now + want, 0.0, 0.76)
	_brow_extra = final_brow - brow_now
	weights["browUp"] = final_brow
	if bindings.has("browUp"):
		for binding_v: Variant in bindings["browUp"] as Array:
			var binding: Dictionary = binding_v as Dictionary
			var mi: MeshInstance3D = binding["mesh"] as MeshInstance3D
			if mi != null and is_instance_valid(mi):
				mi.set_blend_shape_value(int(binding["index"]), final_brow)


# ============================================================ AnimationTree

## Builds the bone-filtered blend tree (layers 1/2/4). Call once after the
## AnimationPlayer owns its base clips. The manual layers stay the default.
func build_layer_tree(player: AnimationPlayer, parent: Node, skeleton_path: String, base_clips: Array[String]) -> AnimationTree:
	if player == null or parent == null or base_clips.is_empty():
		return null
	var library := AnimationLibrary.new()
	library.add_animation(&"layer_posture", _make_posture_animation(skeleton_path))
	library.add_animation(&"layer_gesture", _make_gesture_animation(skeleton_path))
	library.add_animation(&"layer_fingers", _make_finger_animation(skeleton_path))
	if player.has_animation_library(&"cinematic_layers"):
		player.remove_animation_library(&"cinematic_layers")
	player.add_animation_library(&"cinematic_layers", library)

	var root := AnimationNodeBlendTree.new()
	var base_tr := AnimationNodeTransition.new()
	base_tr.input_count = base_clips.size()
	base_tr.xfade_time = 0.18
	root.add_node(&"base_tr", base_tr, Vector2(0.0, 0.0))
	for i in base_clips.size():
		var clip_node := AnimationNodeAnimation.new()
		clip_node.animation = StringName(base_clips[i])
		var node_name := StringName("clip_%d" % i)
		root.add_node(node_name, clip_node, Vector2(-300.0, 120.0 * float(i)))
		base_tr.set_input_name(i, base_clips[i])
		root.connect_node(&"base_tr", i, node_name)

	var posture_anim := AnimationNodeAnimation.new()
	posture_anim.animation = &"cinematic_layers/layer_posture"
	root.add_node(&"posture_anim", posture_anim, Vector2(0.0, 300.0))
	var upper_blend := AnimationNodeBlend2.new()
	upper_blend.filter_enabled = true
	root.add_node(&"upper_blend", upper_blend, Vector2(300.0, 0.0))
	root.connect_node(&"upper_blend", 0, &"base_tr")
	root.connect_node(&"upper_blend", 1, &"posture_anim")
	for bone: int in _posture_bones():
		upper_blend.set_filter_path(NodePath("%s:%s" % [skeleton_path, _skeleton.get_bone_name(bone)]), true)

	var gesture_anim := AnimationNodeAnimation.new()
	gesture_anim.animation = &"cinematic_layers/layer_gesture"
	root.add_node(&"gesture_anim", gesture_anim, Vector2(300.0, 300.0))
	var arm_add := AnimationNodeAdd2.new()
	arm_add.filter_enabled = true
	root.add_node(&"arm_add", arm_add, Vector2(600.0, 0.0))
	root.connect_node(&"arm_add", 0, &"upper_blend")
	root.connect_node(&"arm_add", 1, &"gesture_anim")
	for bone: int in _arm_bones():
		arm_add.set_filter_path(NodePath("%s:%s" % [skeleton_path, _skeleton.get_bone_name(bone)]), true)

	var finger_anim := AnimationNodeAnimation.new()
	finger_anim.animation = &"cinematic_layers/layer_fingers"
	root.add_node(&"finger_anim", finger_anim, Vector2(600.0, 300.0))
	var finger_add := AnimationNodeAdd2.new()
	finger_add.filter_enabled = true
	root.add_node(&"finger_add", finger_add, Vector2(900.0, 0.0))
	root.connect_node(&"finger_add", 0, &"arm_add")
	root.connect_node(&"finger_add", 1, &"finger_anim")
	for bone: int in _finger_bones():
		finger_add.set_filter_path(NodePath("%s:%s" % [skeleton_path, _skeleton.get_bone_name(bone)]), true)
	root.connect_node(&"output", 0, &"finger_add")

	_tree = AnimationTree.new()
	_tree.name = "CinematicLayerTree"
	_tree.callback_mode_process = AnimationMixer.ANIMATION_CALLBACK_MODE_PROCESS_MANUAL
	parent.add_child(_tree)
	_tree.tree_root = root
	_tree.anim_player = _tree.get_path_to(player)
	_tree.active = true
	_tree_nodes = {"clips": base_clips.duplicate()}
	set_tree_layer_weights(base_clips[0], 0.0, 0.0, 0.0)
	return _tree


func uses_tree() -> bool:
	return _tree != null and is_instance_valid(_tree) and _tree.active


func wants_tree() -> bool:
	return _layer_mode == "tree"


func set_tree_layer_weights(clip: String, posture_w: float, gesture_w: float, finger_w: float) -> void:
	if _tree == null:
		return
	var clips: Array = _tree_nodes.get("clips", [])
	var idx: int = clips.find(clip)
	if idx >= 0:
		_tree.set("parameters/base_tr/transition_request", clip)
	_tree.set("parameters/upper_blend/blend_amount", clampf(posture_w, 0.0, 1.0))
	_tree.set("parameters/arm_add/add_amount", clampf(gesture_w, 0.0, 1.0))
	_tree.set("parameters/finger_add/add_amount", clampf(finger_w, 0.0, 1.0))


func advance_tree(clip: String, dt: float) -> void:
	if _tree == null:
		return
	set_tree_layer_weights(clip, 1.0, clampf(float(_gesture_env["right"]), 0.0, 1.0), 1.0)
	_tree.advance(dt)


func _posture_bones() -> Array[int]:
	var out: Array[int] = []
	for b: int in _spine:
		out.append(b)
	for key: String in ["neck", "head", "l_shoulder", "r_shoulder"]:
		var idx: int = int(_human.get(key, -1))
		if idx >= 0:
			out.append(idx)
	return out


func _arm_bones() -> Array[int]:
	var out: Array[int] = []
	for prefix: String in ["l", "r"]:
		for part: String in ["upper_arm", "lower_arm", "hand"]:
			var idx: int = int(_human.get("%s_%s" % [prefix, part], -1))
			if idx >= 0:
				out.append(idx)
	return out


func _finger_bones() -> Array[int]:
	var out: Array[int] = []
	for prefix: String in ["l", "r"]:
		for finger: String in FINGER_NAMES:
			for digit in [1, 2, 3]:
				var idx: int = int(_human.get("%s_%s%d" % [prefix, finger, digit], -1))
				if idx >= 0:
					out.append(idx)
	return out


func _bone_track(anim: Animation, skeleton_path: String, bone: int) -> int:
	var track: int = anim.add_track(Animation.TYPE_ROTATION_3D)
	anim.track_set_path(track, NodePath("%s:%s" % [skeleton_path, _skeleton.get_bone_name(bone)]))
	return track


## Delta rotations (post-multiplied onto the base layer by Blend2/Add2).
func _make_posture_animation(skeleton_path: String) -> Animation:
	var anim := Animation.new()
	var period: float = 1.0 / maxf(float(_persona["breath_hz"]), 0.05)
	anim.length = period
	anim.loop_mode = Animation.LOOP_LINEAR
	var amp: float = float(_persona["breath_amp"])
	for bone: int in _posture_bones():
		var track: int = _bone_track(anim, skeleton_path, bone)
		var tilt_deg: float = 1.0 * amp if bone == _chest else 0.3 * amp
		var lean_deg: float = float(_persona["spine_lean_deg"]) * 0.3 if _spine.has(bone) else 0.0
		for i in 5:
			var u: float = float(i) / 4.0
			var q := Quaternion(Vector3.RIGHT, deg_to_rad(lean_deg + tilt_deg * sin(TAU * u)))
			anim.rotation_track_insert_key(track, period * u, q)
	return anim


func _make_gesture_animation(skeleton_path: String) -> Animation:
	var anim := Animation.new()
	anim.length = 1.0
	anim.loop_mode = Animation.LOOP_NONE
	var params: Dictionary = GESTURE_KINDS["open_explain"]
	for prefix: String in ["l", "r"]:
		var sgn: float = 1.0 if prefix == "l" else -1.0
		var upper: int = int(_human.get("%s_upper_arm" % prefix, -1))
		var lower: int = int(_human.get("%s_lower_arm" % prefix, -1))
		if upper >= 0:
			var tu: int = _bone_track(anim, skeleton_path, upper)
			for i in 5:
				var u: float = float(i) / 4.0
				var arc: float = float(params["abd"]) * u + float(params["arc"]) * sin(PI * u)
				var q: Quaternion = Quaternion(Vector3.BACK, deg_to_rad(sgn * arc)) * Quaternion(Vector3.RIGHT, deg_to_rad(-float(params["raise"]) * u))
				anim.rotation_track_insert_key(tu, u, q)
		if lower >= 0:
			var tl: int = _bone_track(anim, skeleton_path, lower)
			for i in 5:
				var u2: float = float(i) / 4.0
				anim.rotation_track_insert_key(tl, u2, Quaternion(Vector3.RIGHT, deg_to_rad(-float(params["elbow"]) * u2)))
	return anim


func _make_finger_animation(skeleton_path: String) -> Animation:
	var anim := Animation.new()
	anim.length = 1.0
	anim.loop_mode = Animation.LOOP_NONE
	for prefix: String in ["l", "r"]:
		for finger: String in FINGER_NAMES:
			for digit in [1, 2, 3]:
				var idx: int = int(_human.get("%s_%s%d" % [prefix, finger, digit], -1))
				if idx < 0 or not _finger_axes.has(idx):
					continue
				var axis: Vector3 = _finger_axes[idx] as Vector3
				var track: int = _bone_track(anim, skeleton_path, idx)
				for i in 3:
					var u: float = float(i) / 2.0
					anim.rotation_track_insert_key(track, u, Quaternion(axis, deg_to_rad(_curl_deg("grip_prop", finger, digit) * u)))
	return anim


# ================================================================== QC

func get_foot_strike(side: String) -> bool:
	var ft: FootTrack = _foot_on_side(side)
	return ft != null and ft.strike


func get_stance_slide_mm() -> float:
	return _stance_slide_mm


func get_qc() -> Dictionary:
	var left: FootTrack = _foot_on_side("left")
	var right: FootTrack = _foot_on_side("right")
	var l_strike: bool = left != null and left.strike
	var r_strike: bool = right != null and right.strike
	return {
		"version": 1,
		"active": true,
		"layers": LAYER_NAMES,
		"layer_mode": _layer_mode,
		"tree_active": uses_tree(),
		"persona": str(_persona["archetype"]),
		"translation_source": _translation_source,
		"root_guard_mm": snappedf(_root_guard_mm, 0.01),
		"translation_guard_hits": _double_translation_hits,
		"foot_lock_active": _lock_active,
		"stance_foot_slide_mm": snappedf(_stance_slide_mm, 0.01),
		"max_stance_foot_slide_mm": snappedf(_max_stance_slide_mm, 0.01),
		"slide_budget_mm": SLIDE_BUDGET_MM,
		"slide_over_budget_frames": _slide_over_budget,
		"slide_samples": _slide_samples,
		"left_foot_strike": l_strike,
		"right_foot_strike": r_strike,
		"left_foot_contact_event": l_strike,
		"right_foot_contact_event": r_strike,
		"left_foot_contact": left != null and left.contact,
		"right_foot_contact": right != null and right.contact,
		"left_foot_planted": left != null and left.planted,
		"right_foot_planted": right != null and right.planted,
		"left_foot_strikes": left.strike_count if left != null else 0,
		"right_foot_strikes": right.strike_count if right != null else 0,
		"foot_events": _events_this_frame.duplicate(true),
		"turn_step_state": _turn_state,
		"turn_steps": _turn_steps,
		"repin_count": _repin_count,
		"eased_speed_mps": snappedf(_speed_eased, 0.001),
		"pelvis_shift_mm": snappedf(_pelvis_shift.length() * 1000.0, 0.1),
		"pelvis_drop_mm": snappedf(_pelvis_drop * 1000.0, 0.1),
		"gesture_right": snappedf(float(_gesture_env["right"]), 0.001),
		"gesture_left": snappedf(float(_gesture_env["left"]), 0.001),
		"gaze_chain_deg": {
			"target_yaw": snappedf(_gaze_yaw_deg, 0.1),
			"chest": snappedf(_chest_yaw_deg, 0.1),
			"spine": snappedf(_spine_yaw_deg, 0.1),
			"eye": snappedf(_eye_yaw_deg, 0.1),
		},
		"finger_pose_right": str(_finger_pose_now["r"]),
		"finger_pose_left": str(_finger_pose_now["l"]),
		"blink_count": _blink_count,
		"brow_extra": snappedf(_brow_extra, 0.001),
	}


func get_foot_event_log() -> Array[Dictionary]:
	return _foot_events.duplicate(true)


func _dict_array(value: Variant) -> Array[Dictionary]:
	var out: Array[Dictionary] = []
	if value is Array:
		for item: Variant in value as Array:
			if item is Dictionary:
				out.append(item as Dictionary)
	return out
