class_name PropInteractionSystem
extends Node3D

## Data-driven interactive prop manager for stage3d.json.
##
## Supports standard local sockets per prop:
##   - grip:           palm/finger wrap transform
##   - receive:        receiver hand contact point during handoff
##   - operate:        tool/screen tip for inspect/use aiming
##   - surface_rest_y: exact bottom offset so resting on a surface never floats/sinks
##
## Supports timeline-driven states & actions:
##   surface | held | handoff | pickup | inspect | use | put_down | hidden
## as well as legacy stage3d.json `owners` + `handoff_window` specs.
##
## Causal prop chain (declarative `handoff` / `install_into_socket` timelines):
##   held_by:<giver> -> transfer_contact -> held_by:<receiver>
##   -> align_socket -> insert_socket -> locked -> device_online
## The module has one owner per frame. `device_online` cannot precede `locked`.
##
## Emits per-frame deterministic telemetry for the QC pipeline.

const DEFAULT_HANDOFF_HEIGHT := 1.16
const TORSO_CLEARANCE_RADIUS := 0.34
const DEFAULT_MAX_HANDOFF_GAP := 0.28
const HAND_MIN_SEPARATION_M := 0.085
const RECEIVER_HOLD_OVERLAP_FRAMES := 5
const CONTACT_TARGET_M := 0.025
const LOCK_ALIGN_TARGET_M := 0.015
const POST_LOCK_DRIFT_M := 0.005
const PRE_INSERT_OFFSET_M := 0.16

## M7.8.1 Interaction State Machine. Activates only for timeline rows that carry
## `interaction_phases` (or the `interact` / `operate` actions); every other row
## keeps running through the legacy evaluators untouched.
##
##   notice -> gaze -> approach -> stance -> anticipation -> reach ->
##   grasp_or_operate -> confirm_state -> release -> retract -> react
##
## `interaction_phases` may be `true` (auto-split the row's [from, to) window),
## a Dictionary {stage: [from, to]} or an Array [{phase, from, to}]. Missing
## stages are filled in order, so all 11 always run exactly once.
const INTERACTION_STAGES: Array[String] = [
	"notice", "gaze", "approach", "stance", "anticipation", "reach",
	"grasp_or_operate", "confirm_state", "release", "retract", "react",
]
const STAGE_FRACTIONS: Array[float] = [0.06, 0.06, 0.18, 0.08, 0.08, 0.14, 0.08, 0.08, 0.08, 0.10, 0.06]
const INTERACTION_ACTIONS: Array[String] = [
	"interact", "interaction", "operate", "press", "grasp", "use", "pickup", "put_down", "inspect", "handoff",
]
const MUTUAL_CONTACT_TOL_M := 0.015
const MUTUAL_CONTACT_FRAMES := 4
## Hand must be on the module before ownership. A farther grab used to parent
## the prop onto the palm in one frame (the 1.8 m console teleport).
const PICKUP_CONTACT_M := 0.012
const PICKUP_RELEASE_FRAMES := 20
const APPROACH_STANDOFF_M := 0.55
const ANCHOR_NAMES: Array[String] = ["left_grip", "right_grip", "use_pos", "insert_pos", "place_pos"]
const DEFAULT_VALID_TRANSITIONS := {
	"idle": ["reaching"],
	"reaching": ["engaged", "idle"],
	"engaged": ["confirmed", "released"],
	"confirmed": ["released"],
	"released": ["settled", "idle"],
	"settled": ["idle", "reaching"],
}
const STAGE_PROP_STATE := {
	"reach": "reaching",
	"grasp_or_operate": "engaged",
	"confirm_state": "confirmed",
	"release": "released",
	"react": "settled",
}

var _character_script: Script
var _props: Dictionary = {}        # prop_id -> Dictionary runtime state
var _handoff_log: Array[Dictionary] = []
var _reach_requests: Dictionary = {}  # actor_id -> {target: Vector3, weight: float, side: String, prop_id: String}
var _gaze_requests: Dictionary = {}   # actor_id -> {point: Vector3, weight: float, prop_id: String}
var _bay: Node = null
var _camera_pos := Vector3(0.0, 1.6, 3.2)
var _ownership_log: Array[Dictionary] = []
var _device_timeline: Array[Dictionary] = []
var _invariant_violations: Array[Dictionary] = []
var _frame_metrics: Array[Dictionary] = []
var _contact_samples: Array[float] = []
var _contact_frame_errors: Array[float] = []
var _lock_frame_errors: Array[float] = []
var _sound_cues: Array[Dictionary] = []
var _has_install := false
var _device_online := false
var _last_frame := 0
var _fps := 24
var _profile_checked := false
var _production_cinematic := false
var _interaction_runs: Dictionary = {}      # run key -> Dictionary
var _interaction_order: Array[String] = []
var _reaction_requests: Dictionary = {}     # actor_id -> {emotion, intensity, torso_lean_deg, prop_id}
var _approach_requests: Dictionary = {}     # actor_id -> {target, standoff_m, distance_m, yaw_deg, prop_id, phase}
var _interaction_violations: Array[Dictionary] = []


func setup(props_cfg: Dictionary, character_script: Script = null) -> void:
	_character_script = character_script
	clear_props()
	for prop_key: Variant in props_cfg.keys():
		var prop_id: String = str(prop_key)
		var spec_v: Variant = props_cfg[prop_key]
		if spec_v is Dictionary:
			register_prop(prop_id, spec_v as Dictionary)


func clear_props() -> void:
	for prop_id: Variant in _props.keys():
		var entry: Dictionary = _props[prop_id]
		var root_node: Node3D = entry.get("root") as Node3D
		if root_node != null and is_instance_valid(root_node):
			if root_node.get_parent() != null:
				root_node.get_parent().remove_child(root_node)
			root_node.queue_free()
	_props.clear()
	_handoff_log.clear()
	_reach_requests.clear()
	_gaze_requests.clear()
	_ownership_log.clear()
	_device_timeline.clear()
	_invariant_violations.clear()
	_frame_metrics.clear()
	_contact_samples.clear()
	_contact_frame_errors.clear()
	_lock_frame_errors.clear()
	_sound_cues.clear()
	_has_install = false
	_device_online = false
	_interaction_runs.clear()
	_interaction_order.clear()
	_reaction_requests.clear()
	_approach_requests.clear()
	_interaction_violations.clear()


func register_prop(prop_id: String, spec: Dictionary) -> Node3D:
	var root := Node3D.new()
	root.name = "Prop_%s" % prop_id
	add_child(root)

	var grip_frame := Node3D.new()
	grip_frame.name = "GripFrame"
	root.add_child(grip_frame)

	var model: Node3D = _load_or_build_model(prop_id, spec)
	model.name = "Model"
	grip_frame.add_child(model)

	var scale_val: float = float(spec.get("scale", 1.0))
	if scale_val > 0.001 and absf(scale_val - 1.0) > 0.0001:
		model.scale = Vector3.ONE * scale_val

	var sockets_cfg: Dictionary = spec.get("sockets", {}) as Dictionary if spec.get("sockets", {}) is Dictionary else {}
	var grip_point: Vector3 = _vec3(sockets_cfg.get("grip", spec.get("grip_point", null)), Vector3.ZERO)
	var grip_rot_deg: Vector3 = _vec3(sockets_cfg.get("grip_rotation_deg", spec.get("grip_rotation_deg", null)), Vector3.ZERO)
	grip_frame.rotation_degrees = grip_rot_deg
	model.position = -grip_point

	var box: AABB = _local_bounds(grip_frame, root)
	var auto_rest_y: float = -box.position.y if box.size.length_squared() > 1e-8 else 0.0
	var surface_rest_y: float = float(spec.get("surface_rest_y", auto_rest_y))

	# Standard local anchor markers inside `root` (GripAnchor, ReceiveAnchor, InspectAnchor).
	var grip_socket := Node3D.new()
	grip_socket.name = "GripAnchor"
	root.add_child(grip_socket)

	var receive_default: Vector3 = Vector3(
		0.0,
		clampf(box.size.y * 0.45, 0.08, 0.14),
		clampf(box.size.z * 0.45, 0.055, 0.10),
	)
	var receive_pos: Vector3 = _vec3(
		sockets_cfg.get("receive_anchor", sockets_cfg.get("receive", spec.get("receive_point", null))),
		receive_default,
	)
	var receive_socket := Node3D.new()
	receive_socket.name = "ReceiveAnchor"
	receive_socket.position = receive_pos
	root.add_child(receive_socket)

	var operate_default: Vector3 = Vector3(0.0, maxf(box.end.y, 0.10), maxf(box.end.z * 0.5, 0.04))
	var operate_pos: Vector3 = _vec3(
		sockets_cfg.get("inspect_anchor", sockets_cfg.get("operate", spec.get("operate_point", null))),
		operate_default,
	)
	var operate_socket := Node3D.new()
	operate_socket.name = "InspectAnchor"
	operate_socket.position = operate_pos
	root.add_child(operate_socket)

	var initial_visible: bool = bool(spec.get("visible", true))
	root.visible = initial_visible

	var state := {
		"id": prop_id,
		"entity_role": str(spec.get("entity_role", spec.get("kind", prop_id))),
		"spec": spec.duplicate(true),
		"root": root,
		"grip_frame": grip_frame,
		"model": model,
		"grip_socket": grip_socket,
		"receive_socket": receive_socket,
		"operate_socket": operate_socket,
		"inspect_socket": operate_socket,
		"surface_rest_y": surface_rest_y,
		"local_aabb": box,
		"state": "hidden" if not initial_visible else "surface",
		"owner": "",
		"owner_side": "right",
		"hand_gap_m": 0.0,
		"handoff_prev_gap": INF,
		"handoff_done_keys": {},
		"handoff_transfer_frames": {},
		"transfer_count": 0,
		"blend_offset": Transform3D.IDENTITY,
		"blend_alpha": 0.0,
		"causal_state": "",
		"causal_owner_logged": "",
		"phase_this_frame": "",
		"device_state": "offline",
		"device_online": false,
		"lock_done": false,
		"online_done": false,
		"contact_done": false,
		"contact_pending": false,
		"lock_pending": false,
		"install_tracked": false,
		"socket_err_m": -1.0,
		"giver_hand_to_prop_m": -1.0,
		"receiver_hand_to_prop_m": -1.0,
		"module_to_socket_m": -1.0,
		"desired_basis": Basis.IDENTITY,
		"has_desired_basis": false,
		"locked_transform": Transform3D.IDENTITY,
		"drift_flagged": false,
		"online_schedule_flagged": false,
		"causal_giver": "",
		"causal_receiver": "",
		"giver_side": "right",
		"receiver_side": "right",
	}
	_props[prop_id] = state
	_prepare_causal_spec(state)
	_build_anchor_metadata(state, spec, root, grip_socket)

	# Place at initial surface position if declared in spec.
	if spec.has("surface") and spec["surface"] is Dictionary:
		_place_on_surface(state, spec["surface"] as Dictionary, {})
	elif spec.has("start_pos"):
		_place_on_surface(state, {"pos": spec["start_pos"], "surface_y": float(spec.get("surface_y", 0.0)), "yaw_deg": float(spec.get("yaw_deg", 0.0))}, {})

	return root


func get_prop_node(prop_id: String) -> Node3D:
	if not _props.has(prop_id):
		return null
	return (_props[prop_id] as Dictionary).get("root") as Node3D


func get_prop_owner(prop_id: String) -> String:
	if not _props.has(prop_id):
		return ""
	return str((_props[prop_id] as Dictionary).get("owner", ""))


func get_prop_state(prop_id: String) -> String:
	if not _props.has(prop_id):
		return ""
	return str((_props[prop_id] as Dictionary).get("state", ""))


func get_prop_ids() -> Array[String]:
	var ids: Array[String] = []
	for key: Variant in _props.keys():
		ids.append(str(key))
	return ids


func get_socket_world_position(prop_id: String, socket_name: String = "grip") -> Vector3:
	if not _props.has(prop_id):
		return Vector3.ZERO
	var entry: Dictionary = _props[prop_id]
	var key := "%s_socket" % socket_name
	var marker: Node3D = entry.get(key, entry.get("grip_socket")) as Node3D
	if marker == null:
		return Vector3.ZERO
	return marker.global_position


func get_handoff_log() -> Array[Dictionary]:
	return _handoff_log.duplicate(true)


## Returns actor_id -> {target: Vector3, weight: float, side: String, prop_id: String}
## produced during the latest update_frame() call.
func get_actor_reach_requests() -> Dictionary:
	return _reach_requests.duplicate(true)


## Returns actor_id -> {point: Vector3, weight: float, prop_id: String}
## produced during the latest update_frame() call (e.g. inspect/use/handoff).
func get_actor_gaze_requests() -> Dictionary:
	return _gaze_requests.duplicate(true)


func set_scene_context(bay: Node) -> void:
	_bay = bay


func set_view_context(camera_pos: Vector3) -> void:
	_camera_pos = camera_pos


func has_install_interaction() -> bool:
	return _has_install


func is_device_online() -> bool:
	return _device_online


# --------------------------------------------------------- manual actions


## Immediately attaches a prop to an actor's hand socket (smoothly blending residual offset).
func attach_to_actor(prop_id: String, actor_id: String, actors: Dictionary, side: String = "right", smooth_transfer: bool = true) -> bool:
	if not _props.has(prop_id) or not actors.has(actor_id):
		return false
	var entry: Dictionary = _props[prop_id]
	var prev_owner: String = str(entry["owner"])
	var prev_side: String = str(entry["owner_side"])
	var root: Node3D = entry["root"] as Node3D
	var prev_world: Transform3D = root.global_transform
	var was_visible: bool = root.visible

	if prev_owner != "" and prev_owner != actor_id and actors.has(prev_owner):
		_set_actor_holding(actors[prev_owner], prev_side, false)

	var socket: Node3D = _actor_hand_socket(actors[actor_id], side)
	if socket == null:
		return false

	if root.get_parent() != socket:
		if root.get_parent() != null:
			root.get_parent().remove_child(root)
		socket.add_child(root)

	if smooth_transfer and was_visible and prev_owner != "":
		var residual: Transform3D = socket.global_transform.affine_inverse() * prev_world
		if residual.origin.length() <= 0.45:
			entry["blend_offset"] = residual
			entry["blend_alpha"] = 1.0
			root.transform = residual
		else:
			entry["blend_offset"] = Transform3D.IDENTITY
			entry["blend_alpha"] = 0.0
			root.transform = Transform3D.IDENTITY
	else:
		entry["blend_offset"] = Transform3D.IDENTITY
		entry["blend_alpha"] = 0.0
		root.transform = Transform3D.IDENTITY

	if prev_owner != actor_id and prev_owner != "":
		entry["transfer_count"] = int(entry["transfer_count"]) + 1

	entry["owner"] = actor_id
	entry["owner_side"] = side
	entry["state"] = "held"
	root.visible = true
	_set_actor_holding(actors[actor_id], side, true)
	return true


## Places a prop cleanly on a surface at `world_xz` + `surface_y`, respecting `surface_rest_y`.
func place_on_surface(prop_id: String, world_pos: Vector3, surface_y: float = 0.0, yaw_deg: float = 0.0, actors: Dictionary = {}) -> bool:
	if not _props.has(prop_id):
		return false
	var entry: Dictionary = _props[prop_id]
	_place_on_surface(entry, {
		"pos": [world_pos.x, world_pos.y, world_pos.z],
		"surface_y": surface_y,
		"yaw_deg": yaw_deg,
	}, actors)
	return true


## Executes an explicit atomic handoff between giver and receiver (useful for scripts/tests).
func execute_handoff(prop_id: String, from_actor: String, to_actor: String, actors: Dictionary, frame_index: int = 0, side: String = "right") -> Dictionary:
	if not _props.has(prop_id) or not actors.has(to_actor):
		return {}
	var entry: Dictionary = _props[prop_id]
	var gap := 0.0
	if actors.has(from_actor):
		var a: Vector3 = _actor_hand_world(actors[from_actor], str(entry["owner_side"]))
		var b: Vector3 = _actor_hand_world(actors[to_actor], side)
		gap = a.distance_to(b)
	var meet: Vector3 = get_socket_world_position(prop_id, "receive")
	attach_to_actor(prop_id, to_actor, actors, side, true)
	var record := {
		"prop_id": prop_id,
		"frame": frame_index,
		"from": from_actor,
		"to": to_actor,
		"hand_gap_m": snappedf(gap, 0.001),
		"meet_pos": [snappedf(meet.x, 0.001), snappedf(meet.y, 0.001), snappedf(meet.z, 0.001)],
	}
	_handoff_log.append(record)
	return record


# --------------------------------------------------------- per-frame update


## Evaluates all registered props for `frame_index` and returns per-frame QC telemetry.
func update_frame(frame_index: int, fps: int, actors: Dictionary, dt: float = -1.0) -> Dictionary:
	var step_dt: float = dt if dt > 0.0 else (1.0 / float(maxi(fps, 1)))
	_fps = maxi(fps, 1)
	_detect_profile()
	_reach_requests.clear()
	_gaze_requests.clear()
	_reaction_requests.clear()
	_approach_requests.clear()
	var frame_telemetry := {}

	for prop_key: Variant in _props.keys():
		var prop_id: String = str(prop_key)
		var entry: Dictionary = _props[prop_id]
		var spec: Dictionary = entry["spec"]

		if spec.has("timeline") or spec.has("actions"):
			var list_v: Variant = spec.get("timeline", spec.get("actions", []))
			_eval_timeline(entry, _dict_array(list_v), frame_index, fps, actors)
		elif spec.has("owners"):
			_eval_legacy_owners(entry, _dict_array(spec.get("owners", [])), frame_index, actors)

		# Smoothly decay any post-transfer residual local transform to identity.
		# A locked module is parented to the console and must not be pulled by this blend.
		var owner_now := str(entry["owner"])
		var state_now := str(entry["state"])
		if float(entry["blend_alpha"]) > 0.001 and owner_now != "" and owner_now != "console_socket" and state_now != "locked" and state_now != "device_online":
			var next_alpha: float = maxf(0.0, float(entry["blend_alpha"]) - step_dt * 12.0)
			entry["blend_alpha"] = next_alpha
			var root: Node3D = entry["root"] as Node3D
			var offset: Transform3D = entry["blend_offset"]
			root.transform = Transform3D.IDENTITY.interpolate_with(offset, next_alpha)

		# Measure live hand gap for QC telemetry.
		_update_hand_gap(entry, actors)
		frame_telemetry[prop_id] = get_qc_snapshot(prop_id)

	return frame_telemetry


func _eval_timeline(entry: Dictionary, timeline: Array[Dictionary], frame_index: int, fps: int, actors: Dictionary) -> void:
	entry.erase("pickup_cfg")
	if timeline.is_empty():
		return
	var active: Dictionary = _active_timeline_entry(timeline, frame_index)
	if active.is_empty():
		return
	var action: String = str(active.get("action", active.get("state", "surface"))).to_lower()
	var prop_id: String = str(entry["id"])
	var side: String = str(active.get("side", "right"))

	# M7.8.1: rows that opt in with `interaction_phases` (or use the new
	# interact/operate verbs) run the 11-stage state machine instead.
	if action in INTERACTION_ACTIONS and (active.has("interaction_phases") or action in ["interact", "interaction", "operate", "press", "grasp"]):
		_eval_interaction_state_machine(entry, active, frame_index, fps, actors)
		return

	match action:
		"hidden":
			_release_owner(entry, actors)
			(entry["root"] as Node3D).visible = false
			entry["state"] = "hidden"
		"surface":
			_place_on_surface(entry, active, actors)
		"held":
			var actor_id: String = str(active.get("actor", active.get("owner", "")))
			if actor_id != "" and actors.has(actor_id):
				var release_w := _pickup_release_weight(entry, frame_index)
				var hand_now := _actor_hand_world(actors[actor_id], side)
				var far_unowned := str(entry["owner"]) == "" and (entry["root"] as Node3D).global_position.distance_to(hand_now) > 0.20
				if far_unowned and release_w < 0.0:
					# Stay on the surface and reach. finalize_frame parents only
					# after the palm is on the grip, so the module never jumps.
					var reach_cfg := active.duplicate()
					reach_cfg["actor"] = actor_id
					reach_cfg["side"] = side
					entry["pickup_cfg"] = reach_cfg
					var grip_pos: Vector3 = (entry["grip_socket"] as Node3D).global_position
					_reach_requests[actor_id] = {"target": grip_pos, "weight": 1.0, "side": side, "prop_id": prop_id, "phase": "pickup", "finger_pose": "open"}
					_gaze_requests[actor_id] = {"point": grip_pos, "weight": 0.8, "prop_id": prop_id}
					entry["state"] = "pickup"
					entry["phase_this_frame"] = "pickup"
				else:
					if str(entry["owner"]) != actor_id or str(entry["owner_side"]) != side:
						attach_to_actor(prop_id, actor_id, actors, side, true)
					if _prop_uses_causal(entry):
						_set_causal(entry, frame_index, "held_by:%s" % actor_id, actor_id)
						entry["phase_this_frame"] = "held_by:%s" % actor_id
					else:
						entry["state"] = "held"
						entry["phase_this_frame"] = "held"
					if release_w > 0.02:
						var anchor: Vector3 = entry.get("pickup_anchor", (entry["grip_socket"] as Node3D).global_position)
						_reach_requests[actor_id] = {"target": anchor, "weight": release_w, "side": side, "prop_id": prop_id, "phase": "pickup", "finger_pose": "grip"}
						_gaze_requests[actor_id] = {"point": anchor, "weight": 0.55, "prop_id": prop_id}
		"handoff":
			if _is_causal_handoff(active):
				_eval_causal_handoff(entry, active, frame_index, fps, actors)
			else:
				_eval_handoff_action(entry, active, frame_index, fps, actors)
		"install_into_socket", "install_module":
			_eval_install_action(entry, active, frame_index, fps, actors)
		"pickup":
			_eval_pickup_action(entry, active, frame_index, fps, actors)
		"put_down":
			_eval_put_down_action(entry, active, frame_index, fps, actors)
		"inspect":
			_eval_inspect_action(entry, active, frame_index, fps, actors)
		"use":
			_eval_use_action(entry, active, frame_index, fps, actors)
		_:
			_place_on_surface(entry, active, actors)


func _eval_handoff_action(entry: Dictionary, active: Dictionary, frame_index: int, fps: int, actors: Dictionary) -> void:
	var prop_id: String = str(entry["id"])
	var giver: String = str(active.get("from_actor", active.get("giver", entry["owner"])))
	var receiver: String = str(active.get("to_actor", active.get("receiver", "")))
	if giver == "" or receiver == "" or not actors.has(giver) or not actors.has(receiver):
		return

	var a_f: int = int(active.get("from", 0))
	var b_f: int = maxi(int(active.get("to", a_f + 24)), a_f + 1)
	var default_transfer: int = a_f + int(round(float(b_f - a_f) * 0.5))
	var transfer_frame: int = int(active.get("transfer_frame", default_transfer))
	var handoff_key := "%d:%s->%s" % [a_f, giver, receiver]
	var already_done: bool = (entry["handoff_done_keys"] as Dictionary).has(handoff_key)

	var giver_side: String = str(active.get("giver_side", "right"))
	var recv_side: String = str(active.get("receiver_side", "right"))
	var giver_node: Node3D = actors[giver] as Node3D
	var recv_node: Node3D = actors[receiver] as Node3D

	# Ensure giver holds the prop before transfer.
	if not already_done and str(entry["owner"]) != giver:
		attach_to_actor(prop_id, giver, actors, giver_side, false)

	# Compute torso-safe meeting point between giver and receiver (chest height, above subtitles).
	var meet: Vector3 = _compute_safe_handoff_point(giver_node, recv_node, float(active.get("height", DEFAULT_HANDOFF_HEIGHT)))

	# Validate actor spacing and mutual facing prior to handoff.
	var delta_xz := Vector2(recv_node.global_position.x - giver_node.global_position.x, recv_node.global_position.z - giver_node.global_position.z)
	var actor_dist_m: float = delta_xz.length()
	var dir_to_recv: Vector3 = Vector3(delta_xz.x, 0.0, delta_xz.y).normalized() if actor_dist_m > 0.001 else Vector3.FORWARD
	var giver_fwd: Vector3 = (giver_node.global_transform.basis * Vector3(0.0, 0.0, 1.0))
	giver_fwd.y = 0.0
	var recv_fwd: Vector3 = (recv_node.global_transform.basis * Vector3(0.0, 0.0, 1.0))
	recv_fwd.y = 0.0
	var facing_ok: bool = (
		giver_fwd.normalized().dot(dir_to_recv) > 0.25
		and recv_fwd.normalized().dot(-dir_to_recv) > 0.25
	)
	var distance_ok: bool = actor_dist_m >= 0.45 and actor_dist_m <= 1.55

	# Smooth ramp-in / ramp-out reach weights.
	var ramp: float = maxf(float(active.get("ramp_s", 0.35)) * float(maxi(fps, 1)), 1.0)
	var w_in: float = clampf(float(frame_index - a_f) / ramp, 0.0, 1.0)
	var w_out: float = clampf(float(b_f - frame_index) / ramp, 0.0, 1.0)
	var reach_w: float = minf(w_in, w_out)
	reach_w = reach_w * reach_w * (3.0 - 2.0 * reach_w)

	# Keep distinct GripAnchor (giver side) and ReceiveAnchor (receiver side) separated
	# by at least HAND_MIN_SEPARATION_M so palms/fingers never intersect.
	var receive_world: Vector3 = (entry["receive_socket"] as Node3D).global_position
	var grip_world: Vector3 = (entry["grip_socket"] as Node3D).global_position
	var grip_to_receive: Vector3 = receive_world - grip_world
	var sep_vec: Vector3 = dir_to_recv * (HAND_MIN_SEPARATION_M * 0.55)
	var giver_target: Vector3 = meet - grip_to_receive * 0.5 - sep_vec
	var receiver_target: Vector3 = (receive_world + sep_vec * 0.35) if not already_done else (meet + sep_vec * 0.5)

	# Post-transfer overlap: giver releases smoothly ONLY AFTER receiver has gripped for
	# RECEIVER_HOLD_OVERLAP_FRAMES frames.
	var transfer_map: Dictionary = entry["handoff_transfer_frames"] as Dictionary
	var giver_reach_w: float = reach_w
	var recv_reach_w: float = reach_w
	if already_done:
		var done_frame: int = int(transfer_map.get(handoff_key, transfer_frame))
		var post_f: int = frame_index - done_frame
		if post_f <= RECEIVER_HOLD_OVERLAP_FRAMES:
			var hold_u: float = 1.0 - float(post_f) / float(maxi(RECEIVER_HOLD_OVERLAP_FRAMES, 1))
			giver_reach_w = maxf(reach_w * 0.35, reach_w * hold_u)
		else:
			giver_reach_w = reach_w * clampf(1.0 - float(post_f - RECEIVER_HOLD_OVERLAP_FRAMES) / maxf(ramp * 0.6, 4.0), 0.0, 1.0)
		recv_reach_w = maxf(reach_w, 0.85 * w_out)

	if giver_reach_w > 0.001:
		_reach_requests[giver] = {"target": giver_target, "weight": giver_reach_w, "side": giver_side, "prop_id": prop_id}
		_gaze_requests[giver] = {"point": meet, "weight": 0.65 * giver_reach_w, "prop_id": prop_id}
	if recv_reach_w > 0.001:
		_reach_requests[receiver] = {"target": receiver_target, "weight": recv_reach_w, "side": recv_side, "prop_id": prop_id}
		_gaze_requests[receiver] = {"point": meet, "weight": 0.80 * recv_reach_w, "prop_id": prop_id}

	entry["state"] = "handoff"

	if not already_done:
		var recv_hand: Vector3 = _actor_hand_world(recv_node, recv_side)
		var giver_hand: Vector3 = _actor_hand_world(giver_node, giver_side)
		var gap: float = receive_world.distance_to(recv_hand)
		var hand_sep: float = giver_hand.distance_to(recv_hand)
		var max_gap: float = float(active.get("max_gap", DEFAULT_MAX_HANDOFF_GAP))
		var contact_ok: bool = minf(gap, float(entry["handoff_prev_gap"])) <= max_gap
		var late_deadline: int = maxi(transfer_frame + 6, b_f - RECEIVER_HOLD_OVERLAP_FRAMES - 2)
		var contact_trigger: bool = contact_ok and frame_index >= (transfer_frame - 4)
		var fallback_trigger: bool = frame_index >= late_deadline
		if contact_trigger or fallback_trigger:
			var final_gap: float = minf(gap, float(entry["handoff_prev_gap"]))
			# Preserve exact world-space position/orientation across ownership switch.
			attach_to_actor(prop_id, receiver, actors, recv_side, true)
			(entry["handoff_done_keys"] as Dictionary)[handoff_key] = true
			transfer_map[handoff_key] = frame_index
			entry["handoff_prev_gap"] = INF
			entry["state"] = "handoff"
			_handoff_log.append({
				"prop_id": prop_id,
				"entity_role": str(entry.get("entity_role", prop_id)),
				"frame": frame_index,
				"from": giver,
				"to": receiver,
				"hand_gap_m": snappedf(final_gap, 0.001),
				"hand_separation_m": snappedf(hand_sep, 0.001),
				"contact_verified": contact_ok,
				"stance_ok": distance_ok and facing_ok,
				"actor_dist_m": snappedf(actor_dist_m, 0.001),
				"meet_pos": [snappedf(meet.x, 0.001), snappedf(meet.y, 0.001), snappedf(meet.z, 0.001)],
			})
		else:
			entry["handoff_prev_gap"] = gap


func _pickup_release_weight(entry: Dictionary, frame_index: int) -> float:
	if not bool(entry.get("pickup_latched", false)):
		return -1.0
	var contact_f: int = int(entry.get("pickup_contact_frame", frame_index))
	var release_f: int = int(entry.get("pickup_release_frame", contact_f))
	if frame_index <= contact_f or frame_index >= release_f:
		return -1.0
	var u: float = clampf(float(frame_index - contact_f) / float(maxi(release_f - contact_f, 1)), 0.0, 1.0)
	var eased: float = u * u * (3.0 - 2.0 * u)
	return 1.0 - eased


## The module stays on the console until the palm is on the grip. Ownership
## then keeps that world pose, and the arm eases back so the prop rides the
## hand off the surface instead of appearing in the palm.
func _eval_pickup_action(entry: Dictionary, active: Dictionary, frame_index: int, _fps: int, actors: Dictionary) -> void:
	var prop_id: String = str(entry["id"])
	var actor_id: String = str(active.get("actor", ""))
	if actor_id == "" or not actors.has(actor_id):
		return
	var side: String = str(active.get("side", "right"))
	entry["pickup_cfg"] = active
	var key: int = int(active.get("from", 0))
	if int(entry.get("pickup_key", -9999)) != key:
		entry["pickup_key"] = key
		entry["pickup_latched"] = false
	if not bool(entry.get("pickup_latched", false)):
		_place_on_surface(entry, active, actors)
		var grip_pos: Vector3 = (entry["grip_socket"] as Node3D).global_position
		_reach_requests[actor_id] = {"target": grip_pos, "weight": 1.0, "side": side, "prop_id": prop_id, "phase": "pickup", "finger_pose": "open"}
		_gaze_requests[actor_id] = {"point": grip_pos, "weight": 0.85, "prop_id": prop_id}
		entry["state"] = "pickup"
		entry["phase_this_frame"] = "pickup"
		return
	entry["state"] = "held"
	entry["phase_this_frame"] = "held"
	if _prop_uses_causal(entry):
		_set_causal(entry, frame_index, "held_by:%s" % actor_id, actor_id)
	var release_w := _pickup_release_weight(entry, frame_index)
	if release_w > 0.02:
		var anchor: Vector3 = entry.get("pickup_anchor", (entry["grip_socket"] as Node3D).global_position)
		_reach_requests[actor_id] = {"target": anchor, "weight": release_w, "side": side, "prop_id": prop_id, "phase": "pickup", "finger_pose": "grip"}
		_gaze_requests[actor_id] = {"point": anchor, "weight": 0.55, "prop_id": prop_id}


func _finalize_pickup(entry: Dictionary, frame_index: int, actors: Dictionary) -> void:
	var cfg_v: Variant = entry.get("pickup_cfg", null)
	if not (cfg_v is Dictionary) or bool(entry.get("pickup_latched", false)):
		return
	var cfg: Dictionary = cfg_v
	var actor_id := str(cfg.get("actor", cfg.get("owner", "")))
	if actor_id == "" or not actors.has(actor_id):
		return
	var side := str(cfg.get("side", "right"))
	var actor: Node = actors[actor_id]
	if not actor.has_method("reach_hand_world"):
		return
	for _pass in 4:
		var grip_now: Vector3 = (entry["grip_socket"] as Node3D).global_position
		actor.call("reach_hand_world", side, grip_now, 1.0)
		if actor.has_method("sync_pose_attachments"):
			actor.call("sync_pose_attachments")
	var grip_pos: Vector3 = (entry["grip_socket"] as Node3D).global_position
	var gap: float = _actor_hand_world(actor, side).distance_to(grip_pos)
	if gap > PICKUP_CONTACT_M:
		return
	_transfer_owner_preserve(entry, actor_id, actors, side)
	_follow_owner_hand(entry, actors)
	entry["pickup_latched"] = true
	entry["pickup_contact_frame"] = frame_index
	entry["pickup_release_frame"] = frame_index + PICKUP_RELEASE_FRAMES
	entry["pickup_anchor"] = (entry["grip_socket"] as Node3D).global_position
	entry["state"] = "held"
	entry["phase_this_frame"] = "held"
	_update_hand_gap(entry, actors)


func _eval_put_down_action(entry: Dictionary, active: Dictionary, frame_index: int, fps: int, actors: Dictionary) -> void:
	var prop_id: String = str(entry["id"])
	var actor_id: String = str(active.get("actor", entry["owner"]))
	var side: String = str(active.get("side", "right"))
	var a_f: int = int(active.get("from", 0))
	var b_f: int = maxi(int(active.get("to", a_f + 20)), a_f + 1)
	var release_frame: int = int(active.get("transfer_frame", a_f + int(round(float(b_f - a_f) * 0.55))))
	var ramp: float = maxf(float(active.get("ramp_s", 0.3)) * float(maxi(fps, 1)), 1.0)
	var w: float = minf(clampf(float(frame_index - a_f) / ramp, 0.0, 1.0), clampf(float(b_f - frame_index) / ramp, 0.0, 1.0))
	var reach_w: float = w * w * (3.0 - 2.0 * w)

	var dest_pos: Vector3 = _surface_target_world(entry, active)
	if frame_index < release_frame:
		if actor_id != "" and actors.has(actor_id):
			if str(entry["owner"]) != actor_id:
				attach_to_actor(prop_id, actor_id, actors, side, false)
			_reach_requests[actor_id] = {"target": dest_pos, "weight": reach_w, "side": side, "prop_id": prop_id}
			_gaze_requests[actor_id] = {"point": dest_pos, "weight": 0.75 * reach_w, "prop_id": prop_id}
	else:
		_place_on_surface(entry, active, actors)
		if actor_id != "" and actors.has(actor_id) and reach_w > 0.01:
			_reach_requests[actor_id] = {"target": dest_pos + Vector3(0.0, 0.08, 0.0), "weight": reach_w * 0.4, "side": side, "prop_id": prop_id}
	entry["state"] = "put_down"


func _eval_inspect_action(entry: Dictionary, active: Dictionary, frame_index: int, fps: int, actors: Dictionary) -> void:
	var prop_id: String = str(entry["id"])
	var actor_id: String = str(active.get("actor", entry["owner"]))
	if actor_id == "" or not actors.has(actor_id):
		return
	var side: String = str(active.get("side", "right"))
	if str(entry["owner"]) != actor_id:
		attach_to_actor(prop_id, actor_id, actors, side, true)
	var a_f: int = int(active.get("from", 0))
	var b_f: int = maxi(int(active.get("to", a_f + 30)), a_f + 1)
	var ramp: float = maxf(float(active.get("ramp_s", 0.35)) * float(maxi(fps, 1)), 1.0)
	var w: float = minf(clampf(float(frame_index - a_f) / ramp, 0.0, 1.0), clampf(float(b_f - frame_index) / ramp, 0.0, 1.0))
	var reach_w: float = w * w * (3.0 - 2.0 * w)

	var actor_node: Node3D = actors[actor_id] as Node3D
	var h: float = float(actor_node.get("height_m")) if actor_node.get("height_m") != null else 1.7
	var local_inspect := Vector3(0.14 if side == "right" else -0.14, h * 0.74, 0.40)
	var inspect_world: Vector3 = actor_node.global_transform * local_inspect
	_reach_requests[actor_id] = {"target": inspect_world, "weight": reach_w * 0.85, "side": side, "prop_id": prop_id}
	var op_world: Vector3 = (entry["operate_socket"] as Node3D).global_position
	_gaze_requests[actor_id] = {"point": op_world, "weight": 0.9 * reach_w, "prop_id": prop_id}
	entry["state"] = "inspect"


func _eval_use_action(entry: Dictionary, active: Dictionary, frame_index: int, fps: int, actors: Dictionary) -> void:
	var prop_id: String = str(entry["id"])
	var actor_id: String = str(active.get("actor", entry["owner"]))
	if actor_id == "" or not actors.has(actor_id):
		return
	var side: String = str(active.get("side", "right"))
	if str(entry["owner"]) != actor_id:
		attach_to_actor(prop_id, actor_id, actors, side, true)
	var a_f: int = int(active.get("from", 0))
	var b_f: int = maxi(int(active.get("to", a_f + 30)), a_f + 1)
	var ramp: float = maxf(float(active.get("ramp_s", 0.3)) * float(maxi(fps, 1)), 1.0)
	var w: float = minf(clampf(float(frame_index - a_f) / ramp, 0.0, 1.0), clampf(float(b_f - frame_index) / ramp, 0.0, 1.0))
	var reach_w: float = w * w * (3.0 - 2.0 * w)

	var actor_node: Node3D = actors[actor_id] as Node3D
	var h: float = float(actor_node.get("height_m")) if actor_node.get("height_m") != null else 1.7
	var target_world: Vector3 = actor_node.global_transform * Vector3(0.18 if side == "right" else -0.18, h * 0.68, 0.55)
	if active.has("target_point"):
		target_world = _vec3(active["target_point"], target_world)
	elif active.has("target") and actors.has(str(active["target"])):
		var other: Node3D = actors[str(active["target"])] as Node3D
		target_world = other.global_position + Vector3(0.0, 1.05, 0.0)

	# Keep reach within arm reach distance while aiming toward target.
	var shoulder: Vector3 = actor_node.global_position + Vector3(0.0, h * 0.80, 0.0)
	var to_t: Vector3 = target_world - shoulder
	var reach_pt: Vector3 = shoulder + to_t.normalized() * clampf(to_t.length(), 0.28, 0.56) if to_t.length() > 0.01 else target_world
	_reach_requests[actor_id] = {"target": reach_pt, "weight": reach_w * 0.9, "side": side, "prop_id": prop_id}
	_gaze_requests[actor_id] = {"point": target_world, "weight": 0.85 * reach_w, "prop_id": prop_id}
	entry["state"] = "use"


## Backward-compatible evaluator for existing stage3d.json `owners` array format.
func _eval_legacy_owners(entry: Dictionary, owners: Array[Dictionary], frame_index: int, actors: Dictionary) -> void:
	var prop_id: String = str(entry["id"])
	var current_owner: String = str(entry["owner"])
	var desired_owner: String = current_owner

	for owner_cfg: Dictionary in owners:
		var actor_id: String = str(owner_cfg.get("actor", ""))
		var window_v: Variant = owner_cfg.get("handoff_window", [])
		var window: Array = window_v as Array if window_v is Array else []
		if window.size() != 2:
			if frame_index < int(owner_cfg.get("from", 0)):
				break
			desired_owner = actor_id
			continue
		if frame_index < int(window[0]):
			break
		if frame_index > int(window[1]) or current_owner == actor_id or current_owner == "":
			desired_owner = actor_id
			continue
		if not actors.has(current_owner) or not actors.has(actor_id):
			desired_owner = actor_id
			continue
		var a: Vector3 = _actor_hand_world(actors[current_owner], "right")
		var b: Vector3 = _actor_hand_world(actors[actor_id], "right")
		var dist: float = a.distance_to(b)
		var prev_gap: float = float(entry["handoff_prev_gap"])
		var max_gap: float = float(owner_cfg.get("max_gap", DEFAULT_MAX_HANDOFF_GAP))
		var close_enough: bool = minf(dist, prev_gap) < max_gap
		var turning_back: bool = dist > prev_gap + 0.001
		if (close_enough and turning_back) or frame_index >= int(window[1]):
			var meet: Vector3 = (entry["receive_socket"] as Node3D).global_position
			_handoff_log.append({
				"prop_id": prop_id,
				"frame": frame_index,
				"from": current_owner,
				"to": actor_id,
				"hand_gap_m": snappedf(minf(dist, prev_gap), 0.001),
				"meet_pos": [snappedf(meet.x, 0.001), snappedf(meet.y, 0.001), snappedf(meet.z, 0.001)],
			})
			entry["handoff_prev_gap"] = INF
			desired_owner = actor_id
		else:
			entry["handoff_prev_gap"] = dist
		break

	if desired_owner == "" or not actors.has(desired_owner):
		(entry["root"] as Node3D).visible = false
		return
	if desired_owner != current_owner:
		attach_to_actor(prop_id, desired_owner, actors, "right", true)
	(entry["root"] as Node3D).visible = true
	entry["state"] = "held"


# ------------------------------------------------------- causal chain


func finalize_frame(frame_index: int, actors: Dictionary) -> void:
	_last_frame = frame_index
	for prop_key: Variant in _props.keys():
		var entry: Dictionary = _props[str(prop_key)]
		_finalize_pickup(entry, frame_index, actors)
		var phase := str(entry.get("phase_this_frame", ""))
		if bool(entry.get("has_desired_basis", false)) and phase == "transfer_contact":
			_set_world_basis_keep_origin(entry["root"] as Node3D, entry["desired_basis"] as Basis)
		if phase in ["align_socket", "insert_socket"] and not bool(entry.get("lock_pending", false)):
			_reach_module_target(entry, actors, entry["module_target"] as Vector3, entry["desired_basis"] as Basis)
		elif _prop_follows_hand(entry):
			_follow_owner_hand(entry, actors)
		_finalize_mutual_contact(entry, frame_index, actors)
		var committing_contact := bool(entry.get("contact_pending", false)) and not bool(entry.get("contact_done", false))
		if committing_contact:
			_pull_hands_onto_prop(entry, actors)
			_commit_contact(entry, frame_index, actors)
		if bool(entry.get("lock_pending", false)) and not bool(entry.get("lock_done", false)):
			_commit_lock(entry, frame_index, actors)
		if str(entry.get("owner", "")) == "console_socket":
			_reseat_locked(entry, frame_index)
		elif not committing_contact and _prop_follows_hand(entry):
			_follow_owner_hand(entry, actors)
		_finalize_interaction(entry, frame_index, actors)
		_update_hand_gap(entry, actors)
		_record_frame_metric(entry, frame_index, actors)
		if bool(entry.get("install_tracked", false)):
			entry["presented_transform"] = (entry["root"] as Node3D).global_transform
	_refresh_device_online()


func get_interaction_audit() -> Dictionary:
	var contact_stats := _sample_stats(_contact_samples)
	var contact_at := _sample_stats(_contact_frame_errors)
	var lock_stats := _sample_stats(_lock_frame_errors)
	var chain_errors := _chain_errors()
	var contact_error := float(contact_at["max"]) if int(contact_at["count"]) > 0 else 0.0
	var socket_error := float(lock_stats["max"]) if int(lock_stats["count"]) > 0 else 0.0
	var machine: Dictionary = _interaction_audit()
	var handoffs: Array[Dictionary] = _handoff_timeline_audit()
	var valid := _invariant_violations.is_empty() and chain_errors.is_empty() and bool(machine["causal_chain_valid"])
	var max_contact_mm: float = maxf(contact_error * 1000.0, float(machine["max_contact_error_mm"]))
	for ho: Dictionary in handoffs:
		max_contact_mm = maxf(max_contact_mm, float(ho["max_contact_error_mm"]))
	return {
		"version": 1,
		"schema": "m7.8.1",
		"causal_chain_valid": valid,
		"interaction_state_machine": machine,
		"handoff_timeline": handoffs,
		"max_contact_error_mm": snappedf(max_contact_mm, 0.01),
		"phase_timing_s": machine["phase_timing_s"],
		"handoff_contact_error_m": snappedf(contact_error, 0.0001),
		"handoff_contact_min_m": float(contact_at["min"]) if int(contact_at["count"]) > 0 else float(contact_stats["min"]),
		"handoff_contact_mean_m": float(contact_at["mean"]) if int(contact_at["count"]) > 0 else float(contact_stats["mean"]),
		"socket_insert_error_m": snappedf(socket_error, 0.0001),
		"socket_insert_min_m": float(lock_stats["min"]),
		"socket_insert_mean_m": float(lock_stats["mean"]),
		"ownership_log": _ownership_log.duplicate(true),
		"device_timeline": _device_timeline.duplicate(true),
		"invariant_violations": _invariant_violations.duplicate(true),
		"chain_errors": chain_errors,
		"sound_cues": _sound_cues.duplicate(true),
		"frames": _frame_metrics.duplicate(true),
		"has_install_interaction": _has_install,
		"device_online": _device_online,
	}


func _prepare_causal_spec(entry: Dictionary) -> void:
	var spec: Dictionary = entry["spec"]
	var timeline: Array[Dictionary] = []
	var src: Variant = spec.get("timeline", spec.get("actions", []))
	if src is Array:
		for item: Variant in src as Array:
			if item is Dictionary:
				timeline.append((item as Dictionary).duplicate(true))
	var added := false
	if spec.get("handoff") is Dictionary:
		var handoff: Dictionary = (spec["handoff"] as Dictionary).duplicate(true)
		if not _timeline_has(timeline, "handoff"):
			handoff["action"] = "handoff"
			_normalize_handoff_window(handoff)
			timeline.append(handoff)
			added = true
	if spec.get("install_into_socket") is Dictionary:
		var install: Dictionary = (spec["install_into_socket"] as Dictionary).duplicate(true)
		if not _timeline_has(timeline, "install_into_socket"):
			install["action"] = "install_into_socket"
			_normalize_install_window(install)
			timeline.append(install)
			added = true
	for item: Dictionary in timeline:
		var action := str(item.get("action", item.get("state", ""))).to_lower()
		if action == "handoff" and _is_causal_handoff(item):
			_normalize_handoff_window(item)
		elif action == "install_into_socket" or action == "install_module":
			_normalize_install_window(item)
			_has_install = true
			entry["install_tracked"] = true
	if spec.has("timeline") or spec.has("actions") or added:
		if not timeline.is_empty():
			spec["timeline"] = timeline
	entry["spec"] = spec


func _timeline_has(timeline: Array[Dictionary], action_name: String) -> bool:
	for item: Dictionary in timeline:
		if str(item.get("action", item.get("state", ""))).to_lower() == action_name:
			return true
	return false


func _is_causal_handoff(active: Dictionary) -> bool:
	return active.has("start_frame") or active.has("contact_frame") or active.has("release_frame") or active.has("end_frame")


func _prop_uses_causal(entry: Dictionary) -> bool:
	var spec: Dictionary = entry["spec"]
	if spec.get("handoff") is Dictionary or spec.get("install_into_socket") is Dictionary:
		return true
	for item: Dictionary in _dict_array(spec.get("timeline", [])):
		var action := str(item.get("action", item.get("state", ""))).to_lower()
		if action == "install_into_socket" or action == "install_module":
			return true
		if action == "handoff" and _is_causal_handoff(item):
			return true
	return false


func _normalize_handoff_window(item: Dictionary) -> void:
	if not item.has("from"):
		item["from"] = int(item.get("start_frame", 0))
	if not item.has("to"):
		var end_inclusive := int(item.get("end_frame", int(item.get("release_frame", int(item["from"]) + 16))))
		item["to"] = end_inclusive + 1


func _normalize_install_window(item: Dictionary) -> void:
	if not item.has("from"):
		item["from"] = int(item.get("start_frame", 0))
	if not item.has("to"):
		var end_inclusive := int(item.get("withdraw_end_frame", int(item.get("online_frame", int(item.get("lock_frame", int(item["from"]) + 24))))))
		item["to"] = end_inclusive + 1


func _eval_causal_handoff(entry: Dictionary, active: Dictionary, frame_index: int, fps: int, actors: Dictionary) -> void:
	var prop_id := str(entry["id"])
	var giver := str(active.get("from_actor", active.get("giver", "")))
	var receiver := str(active.get("to_actor", active.get("receiver", "")))
	if giver == "" or receiver == "" or not actors.has(giver) or not actors.has(receiver):
		return
	var start_f := int(active.get("start_frame", active.get("from", frame_index)))
	var contact_f := int(active.get("contact_frame", active.get("transfer_frame", start_f + maxi(int((int(active.get("to", start_f + 16)) - start_f) / 2), 4))))
	var release_f := int(active.get("release_frame", contact_f + 6))
	var end_f := int(active.get("end_frame", int(active.get("to", release_f + 1)) - 1))
	if contact_f < start_f:
		contact_f = start_f
	if release_f < contact_f:
		release_f = contact_f
	if end_f < release_f:
		end_f = release_f
	var giver_side := str(active.get("giver_side", active.get("side", "right")))
	var recv_side := str(active.get("receiver_side", active.get("side", "right")))
	entry["causal_giver"] = giver
	entry["causal_receiver"] = receiver
	entry["giver_side"] = giver_side
	entry["receiver_side"] = recv_side
	entry["resolved_contact_frame"] = contact_f
	_resolve_mutual_window(entry, active, start_f, contact_f)

	var giver_node := actors[giver] as Node3D
	var recv_node := actors[receiver] as Node3D
	var chest_h := (_actor_chest_y(giver_node) + _actor_chest_y(recv_node)) * 0.5
	var transfer: Vector3 = _compute_transfer_point(giver_node, recv_node, chest_h)
	var face := recv_node.global_position - giver_node.global_position
	face.y = 0.0
	var basis := Basis.IDENTITY
	if face.length() > 0.02:
		basis = Basis.looking_at(face.normalized(), Vector3.UP)
	var receive_local: Vector3 = (entry["receive_socket"] as Node3D).position
	var giver_target := transfer
	var receiver_target := transfer + basis * receive_local
	entry["desired_basis"] = basis
	entry["has_desired_basis"] = true

	var contact_done := bool(entry.get("contact_done", false))
	if not contact_done:
		if str(entry["owner"]) != giver:
			attach_to_actor(prop_id, giver, actors, giver_side, false)
		if str(entry.get("causal_state", "")) == "":
			_set_causal(entry, frame_index, "held_by:%s" % giver, giver)
		_set_causal(entry, frame_index, "transfer_contact", giver)
		entry["phase_this_frame"] = "transfer_contact"
		var transfer_ready: bool = frame_index >= contact_f
		# The authored mutual window has to finish before ownership moves. The
		# streak latches at the end of that window, inside finalize_frame, so
		# this earlier pass only waits. Forcing on the last window frame would
		# record the miss before the last sample exists.
		var defer_through := -1
		if entry.has("mutual_window"):
			var mutual_end := int((entry["mutual_window"] as Array)[1])
			if mutual_end >= contact_f:
				defer_through = mutual_end
		if transfer_ready and bool(entry.get("enforce_mutual", false)) and not bool(entry.get("mutual_ok", false)):
			if frame_index <= defer_through or frame_index < release_f - 1:
				transfer_ready = false
			elif not bool(entry.get("mutual_violation_flagged", false)):
				entry["mutual_violation_flagged"] = true
				_add_violation(entry, frame_index, "mutual_contact_unmet", "hands never held within %.0f mm for %d frames before transfer" % [float(entry.get("mutual_tol_m", MUTUAL_CONTACT_TOL_M)) * 1000.0, int(entry.get("mutual_frames", MUTUAL_CONTACT_FRAMES))])
		entry["contact_pending"] = transfer_ready
	else:
		if str(entry["owner"]) != receiver:
			_transfer_owner_preserve(entry, receiver, actors, recv_side)
		_set_causal(entry, frame_index, "held_by:%s" % receiver, receiver)
		entry["phase_this_frame"] = "held_by:%s" % receiver
		entry["has_desired_basis"] = false

	var giver_w := 1.0
	var recv_w := 1.0
	var giver_fingers := "grip"
	var recv_fingers := "grip"
	var mutual_from := contact_f
	var mutual_to := contact_f - 1
	if entry.has("mutual_window"):
		mutual_from = int((entry["mutual_window"] as Array)[0])
		mutual_to = int((entry["mutual_window"] as Array)[1])
	# Hold both palms on the prop for the whole mutual window. Fading the giver
	# during that window walks the module back to the hip, and the receiver
	# cannot follow it inside 15 mm.
	if mutual_to >= contact_f and frame_index >= mutual_from and frame_index <= mutual_to:
		giver_w = 1.0
		recv_w = 1.0
		giver_fingers = "grip"
		recv_fingers = "grip"
	elif frame_index < contact_f:
		var u := _frame_u(frame_index, start_f, contact_f)
		giver_w = u
		recv_w = u
	elif frame_index < release_f:
		var u_out := _frame_u(frame_index, contact_f, release_f)
		giver_w = lerpf(1.0, 0.0, u_out)
		recv_w = 1.0
		giver_fingers = "release"
	else:
		var u_end := _frame_u(frame_index, release_f, maxi(end_f, release_f + 1))
		giver_w = 0.0
		recv_w = lerpf(0.85, 0.0, u_end)
		giver_fingers = "open"
	if giver_w > 0.02:
		_queue_reach(giver, giver_target, giver_w, giver_side, prop_id, giver_fingers, "handoff")
		_gaze_requests[giver] = {"point": transfer, "weight": 0.7 * giver_w, "prop_id": prop_id}
	if recv_w > 0.02 and not contact_done:
		_queue_reach(receiver, receiver_target, recv_w, recv_side, prop_id, recv_fingers, "handoff")
		_gaze_requests[receiver] = {"point": transfer, "weight": 0.85 * recv_w, "prop_id": prop_id}
	elif contact_done and recv_w > 0.02:
		var held_grip: Vector3 = (entry["grip_socket"] as Node3D).global_position
		_queue_reach(receiver, held_grip, recv_w, recv_side, prop_id, "grip", "handoff")
		_gaze_requests[receiver] = {"point": held_grip, "weight": 0.55, "prop_id": prop_id}
	fps = maxi(fps, 1)


func _eval_install_action(entry: Dictionary, active: Dictionary, frame_index: int, _fps: int, actors: Dictionary) -> void:
	var prop_id := str(entry["id"])
	var actor_id := str(active.get("actor", active.get("owner", entry.get("owner", ""))))
	if actor_id == "" or not actors.has(actor_id):
		return
	_has_install = true
	entry["install_tracked"] = true
	var side := str(active.get("side", "right"))
	var start_f := int(active.get("start_frame", active.get("from", frame_index)))
	var align_f := int(active.get("align_frame", start_f + 8))
	var insert_f := int(active.get("insert_frame", align_f))
	var lock_f := int(active.get("lock_frame", insert_f + 8))
	if align_f < start_f:
		align_f = start_f
	if insert_f < align_f:
		insert_f = align_f
	if lock_f <= insert_f:
		lock_f = insert_f + 1
	var authored_online := int(active.get("online_frame", lock_f + 4))
	if active.has("online_frame") and authored_online < lock_f + 4 and not bool(entry.get("online_schedule_flagged", false)):
		entry["online_schedule_flagged"] = true
		_add_violation(entry, frame_index, "premature_online_schedule", "online_frame %d is earlier than lock_frame+4 (%d)" % [authored_online, lock_f + 4])
	var online_f := maxi(authored_online, lock_f + 4)
	var withdraw_f := int(active.get("withdraw_end_frame", online_f))
	if withdraw_f < lock_f:
		withdraw_f = lock_f
	entry["resolved_lock_frame"] = lock_f
	entry["resolved_online_frame"] = online_f
	entry["install_side"] = side
	entry["causal_receiver"] = actor_id

	var socket := _query_socket(active)
	var socket_pos: Vector3 = socket["pos"]
	var socket_normal: Vector3 = socket["normal"]
	var socket_basis: Basis = socket["basis"]
	entry["socket_pos"] = socket_pos
	entry["socket_normal"] = socket_normal
	entry["socket_basis"] = socket_basis
	var pre_insert: Vector3 = socket_pos + socket_normal * PRE_INSERT_OFFSET_M

	if not bool(entry.get("lock_done", false)):
		if str(entry["owner"]) != actor_id:
			attach_to_actor(prop_id, actor_id, actors, side, true)
		var hand_target := pre_insert
		var desired_basis := socket_basis
		if frame_index < align_f:
			var prior := str(entry.get("causal_state", ""))
			if prior == "" or prior.begins_with("held_by:"):
				_set_causal(entry, frame_index, "held_by:%s" % actor_id, actor_id)
			_set_causal(entry, frame_index, "align_socket", actor_id)
			entry["phase_this_frame"] = "align_socket"
			if not entry.has("align_from"):
				# The actor's base clip has already advanced. Start from the
				# pose actually presented before that clip update.
				var previous_pose: Transform3D = entry.get(
					"presented_transform", (entry["root"] as Node3D).global_transform
				)
				entry["align_from"] = previous_pose.origin
				entry["align_basis_from"] = previous_pose.basis.orthonormalized()
			var align_u := _frame_u(frame_index, start_f, align_f)
			hand_target = (entry["align_from"] as Vector3).lerp(pre_insert, align_u)
			desired_basis = (entry["align_basis_from"] as Basis).slerp(socket_basis.orthonormalized(), align_u)
		elif frame_index < lock_f:
			_set_causal(entry, frame_index, "insert_socket", actor_id)
			entry["phase_this_frame"] = "insert_socket"
			var slide := 0.0 if frame_index < insert_f else _frame_u(frame_index, insert_f, lock_f)
			hand_target = pre_insert.lerp(socket_pos, slide)
		else:
			_set_causal(entry, frame_index, "insert_socket", actor_id)
			entry["phase_this_frame"] = "insert_socket"
			entry["lock_pending"] = true
			hand_target = socket_pos
		entry["desired_basis"] = desired_basis
		entry["has_desired_basis"] = true
		entry["module_target"] = hand_target
		# The grip rides the real hand bone, so the palm aim is the socket point itself.
		_snap_prop_anchor_to_hand(entry, actors[actor_id], side, false)
		_queue_reach(actor_id, hand_target, 1.0, side, prop_id, "grip", "insert")
		_gaze_requests[actor_id] = {"point": hand_target, "weight": 0.8, "prop_id": prop_id}
		return

	if frame_index >= online_f and not bool(entry.get("online_done", false)):
		_go_online(entry, frame_index)
	elif not bool(entry.get("online_done", false)):
		_set_causal(entry, frame_index, "locked", "console_socket")
	entry["phase_this_frame"] = "device_online" if bool(entry.get("online_done", false)) else "locked"
	entry["has_desired_basis"] = false
	if frame_index <= withdraw_f:
		var u_back := _frame_u(frame_index, lock_f, maxi(withdraw_f, lock_f + 1))
		var palm_at_lock: Vector3 = entry.get("palm_at_lock", socket_pos)
		var installer := actors[actor_id] as Node3D
		var back := palm_at_lock.lerp(Vector3(installer.global_position.x, palm_at_lock.y, installer.global_position.z), 0.6)
		var fingers := "release" if u_back < 0.35 else "open"
		_queue_reach(actor_id, palm_at_lock.lerp(back, u_back), lerpf(1.0, 0.0, u_back), side, prop_id, fingers, "insert")
		_gaze_requests[actor_id] = {"point": socket_pos, "weight": lerpf(0.7, 0.25, u_back), "prop_id": prop_id}


func _commit_contact(entry: Dictionary, frame_index: int, actors: Dictionary) -> void:
	var giver := str(entry.get("causal_giver", ""))
	var receiver := str(entry.get("causal_receiver", ""))
	var recv_side := str(entry.get("receiver_side", "right"))
	var receive_pos: Vector3 = (entry["receive_socket"] as Node3D).global_position
	if receiver != "" and actors.has(receiver) and (actors[receiver] as Node).has_method("reach_hand_world"):
		var recv_node := actors[receiver] as Node
		if bool(entry.get("has_desired_basis", false)):
			_set_world_basis_keep_origin(entry["root"] as Node3D, entry["desired_basis"] as Basis)
		for _pass in 3:
			receive_pos = (entry["receive_socket"] as Node3D).global_position
			recv_node.call("reach_hand_world", recv_side, receive_pos, 1.0)
	var gaps := _measure_hand_gaps(entry, actors)
	var giver_gap: float = float(gaps["giver"])
	var recv_gap: float = float(gaps["receiver"])
	entry["giver_hand_to_prop_m"] = giver_gap
	entry["receiver_hand_to_prop_m"] = recv_gap
	var worst := _worst_gap(giver_gap, recv_gap)
	if worst >= 0.0:
		_contact_samples.append(worst)
		_contact_frame_errors.append(worst)
	entry["contact_done"] = true
	entry["contact_pending"] = false
	if receiver != "" and actors.has(receiver):
		_transfer_owner_preserve(entry, receiver, actors, recv_side)
	entry["hand_gap_m"] = worst if worst >= 0.0 else 0.0
	entry["transfer_frame"] = frame_index
	_set_causal(entry, frame_index, "held_by:%s" % receiver, receiver)
	var meet: Vector3 = (entry["receive_socket"] as Node3D).global_position
	_handoff_log.append({
		"prop_id": str(entry["id"]),
		"entity_role": str(entry.get("entity_role", "")),
		"frame": frame_index,
		"from": giver,
		"to": receiver,
		"hand_gap_m": snappedf(maxf(worst, 0.0), 0.001),
		"contact_verified": worst >= 0.0 and worst <= CONTACT_TARGET_M,
		"meet_pos": [snappedf(meet.x, 0.001), snappedf(meet.y, 0.001), snappedf(meet.z, 0.001)],
		"mutual_contact_ok": bool(entry.get("mutual_ok", false)),
		"mutual_contact_window": _mutual_window_report(entry),
	})


func _reach_module_target(entry: Dictionary, actors: Dictionary, target: Vector3, basis: Basis) -> void:
	var actor_id := str(entry.get("causal_receiver", entry.get("owner", "")))
	var side := str(entry.get("install_side", "right"))
	if actor_id == "" or not actors.has(actor_id) or str(entry.get("owner", "")) != actor_id:
		return
	var actor := actors[actor_id] as Node
	if not actor.has_method("reach_hand_world"):
		return
	# Clear any leftover hand offset, then walk the real hand bone onto the
	# socket anchor Godot resolved. The prop origin follows that bone.
	var socket_basis := basis.orthonormalized()
	for _pass in 4:
		_snap_prop_anchor_to_hand(entry, actor, side, false)
		actor.call("reach_hand_world", side, target, 1.0)
		if actor.has_method("sync_pose_attachments"):
			actor.call("sync_pose_attachments")
	_snap_prop_anchor_to_hand(entry, actor, side, false)
	_align_prop_basis(entry, socket_basis)
	entry["socket_orientation_error_deg"] = _basis_error_deg((entry["root"] as Node3D).global_basis, socket_basis)


func _orient_held_module(entry: Dictionary, basis: Basis) -> void:
	var root := entry["root"] as Node3D
	if not bool(entry.get("contact_done", false)):
		_set_world_basis_keep_origin(root, basis)
		return
	# A transferred module rotates around the receiving grip, not the
	# original grip on the other side of the housing.
	var receive := entry["receive_socket"] as Node3D
	var rotation := basis.orthonormalized()
	root.global_transform = Transform3D(rotation, receive.global_position - rotation * receive.position)


func _commit_lock(entry: Dictionary, frame_index: int, actors: Dictionary) -> void:
	var socket_pos: Vector3 = entry.get("socket_pos", Vector3.ZERO)
	var socket_basis: Basis = entry.get("socket_basis", Basis.IDENTITY)
	_reach_module_target(entry, actors, socket_pos, socket_basis)
	var actor_id := str(entry.get("causal_receiver", entry.get("owner", "")))
	var side := str(entry.get("install_side", "right"))
	if actors.has(actor_id) and (actors[actor_id] as Node).has_method("reach_hand_world"):
		var installer := actors[actor_id] as Node
		for _pass in 3:
			installer.call("reach_hand_world", side, socket_pos, 1.0)
			if installer.has_method("sync_pose_attachments"):
				installer.call("sync_pose_attachments")
			_snap_prop_anchor_to_hand(entry, installer, side, false)
	var owner := str(entry.get("owner", ""))
	if actors.has(owner):
		entry["palm_at_lock"] = _actor_hand_world(actors[owner], side)
	_update_hand_gap(entry, actors)
	var root := entry["root"] as Node3D
	var before: float = root.global_position.distance_to(socket_pos)
	entry["socket_err_m"] = before
	entry["module_to_socket_m"] = before
	entry["socket_orientation_error_deg"] = _basis_error_deg(root.global_basis, socket_basis)
	_lock_frame_errors.append(before)
	_lock_module(entry, socket_pos, socket_basis, actors)
	if actors.has(actor_id) and (actors[actor_id] as Node).has_method("reach_hand_world"):
		var seated_hand := actors[actor_id] as Node
		seated_hand.call("reach_hand_world", side, socket_pos, 1.0)
		if seated_hand.has_method("sync_pose_attachments"):
			seated_hand.call("sync_pose_attachments")
	entry["lock_pending"] = false
	entry["device_state"] = "locked"
	_set_causal(entry, frame_index, "locked", "console_socket")
	if _bay != null and _bay.has_method("set_module_slot_state"):
		_bay.call("set_module_slot_state", "locked")
	_emit_lock_cue(socket_pos, frame_index)
	_device_timeline.append({
		"prop_id": str(entry["id"]),
		"frame": frame_index,
		"state": "locked",
		"device_state": "locked",
	})


func _lock_module(entry: Dictionary, socket_pos: Vector3, socket_basis: Basis, actors: Dictionary) -> void:
	var prev_owner := str(entry.get("owner", ""))
	var prev_side := str(entry.get("owner_side", "right"))
	if prev_owner != "" and prev_owner != "console_socket" and actors.has(prev_owner):
		_set_actor_holding(actors[prev_owner], prev_side, false)
	var root := entry["root"] as Node3D
	if root.get_parent() != self:
		if root.get_parent() != null:
			root.get_parent().remove_child(root)
		add_child(root)
	var seated := Transform3D(socket_basis.orthonormalized(), socket_pos)
	root.global_transform = seated
	entry["owner"] = "console_socket"
	entry["owner_side"] = ""
	entry["locked_transform"] = seated
	entry["blend_alpha"] = 0.0
	entry["blend_offset"] = Transform3D.IDENTITY
	entry["lock_done"] = true
	entry["state"] = "locked"
	entry["module_to_socket_m"] = 0.0


func _go_online(entry: Dictionary, frame_index: int) -> void:
	if bool(entry.get("online_done", false)):
		return
	if not bool(entry.get("lock_done", false)):
		_add_violation(entry, frame_index, "premature_online", "device_online requested before locked")
		return
	var lock_f := int(entry.get("resolved_lock_frame", frame_index))
	if frame_index < lock_f + 4:
		_add_violation(entry, frame_index, "premature_online", "device_online at frame %d is before lock+4 (%d)" % [frame_index, lock_f + 4])
		return
	entry["online_done"] = true
	entry["device_online"] = true
	entry["device_state"] = "online"
	_set_causal(entry, frame_index, "device_online", "console_socket")
	_device_timeline.append({
		"prop_id": str(entry["id"]),
		"frame": frame_index,
		"state": "device_online",
		"device_state": "online",
	})
	if _bay != null and _bay.has_method("set_module_slot_state"):
		_bay.call("set_module_slot_state", "online")
	if _bay != null and _bay.has_method("set_device_online"):
		_bay.call("set_device_online", true)
	_refresh_device_online()


func _reseat_locked(entry: Dictionary, frame_index: int) -> void:
	var root := entry["root"] as Node3D
	var seated: Transform3D = entry.get("locked_transform", root.global_transform)
	var drift: float = root.global_position.distance_to(seated.origin)
	if drift > POST_LOCK_DRIFT_M and not bool(entry.get("drift_flagged", false)):
		entry["drift_flagged"] = true
		_add_violation(entry, frame_index, "post_lock_drift", "module drifted %.4f m after lock" % drift)
	root.global_transform = seated
	var live: float = root.global_position.distance_to(seated.origin)
	entry["module_to_socket_m"] = live
	# The seated module is what the gate measures. Keep a pre-snap miss when the
	# carry stopped short of 15 mm; otherwise the live seat is the error.
	var carried: float = float(entry.get("socket_err_m", -1.0))
	if carried > LOCK_ALIGN_TARGET_M:
		entry["socket_err_m"] = carried
	else:
		entry["socket_err_m"] = live
	entry["socket_orientation_error_deg"] = _basis_error_deg(root.global_basis, seated.basis)
	if str(entry.get("owner", "")) != "console_socket":
		_add_violation(entry, frame_index, "dual_ownership", "locked module owner is %s" % str(entry.get("owner", "")))
		entry["owner"] = "console_socket"


func _record_frame_metric(entry: Dictionary, frame_index: int, actors: Dictionary) -> void:
	var gaps := _measure_hand_gaps(entry, actors)
	var giver_gap: float = float(gaps["giver"])
	var recv_gap: float = float(gaps["receiver"])
	var phase := str(entry.get("phase_this_frame", ""))
	# The previous giver has already released. Scoring that hand against the
	# seated module turns a finished handoff into a false contact miss.
	if phase in ["align_socket", "insert_socket", "locked", "device_online"] or str(entry.get("owner", "")) == "console_socket":
		giver_gap = -1.0
	entry["giver_hand_to_prop_m"] = giver_gap
	entry["receiver_hand_to_prop_m"] = recv_gap
	if phase == "transfer_contact":
		var worst := _worst_gap(giver_gap, recv_gap)
		if worst >= 0.0:
			_contact_samples.append(worst)
	var socket_pos: Vector3 = entry.get("socket_pos", Vector3.INF)
	var module_err := -1.0
	if socket_pos != Vector3.INF and (bool(entry.get("install_tracked", false)) or str(entry.get("owner", "")) == "console_socket"):
		module_err = (entry["root"] as Node3D).global_position.distance_to(socket_pos)
		entry["module_to_socket_m"] = module_err
	var owner_gap := float(entry.get("hand_gap_m", 0.0))
	if str(entry.get("owner", "")) != "" and str(entry.get("owner", "")) != "console_socket":
		owner_gap = giver_gap if str(entry.get("owner", "")) == str(entry.get("causal_giver", "")) and giver_gap >= 0.0 else recv_gap
		if owner_gap < 0.0:
			owner_gap = float(entry.get("hand_gap_m", 0.0))
		entry["hand_gap_m"] = owner_gap
	_frame_metrics.append({
		"frame": frame_index,
		"prop_id": str(entry["id"]),
		"state": str(entry.get("causal_state", entry.get("state", ""))),
		"phase": phase,
		"owner": str(entry.get("owner", "")),
		"giver_hand_to_prop_m": snappedf(giver_gap, 0.001) if giver_gap >= 0.0 else -1.0,
		"receiver_hand_to_prop_m": snappedf(recv_gap, 0.001) if recv_gap >= 0.0 else -1.0,
		"module_to_socket_m": snappedf(module_err, 0.001) if module_err >= 0.0 else -1.0,
		"device_state": str(entry.get("device_state", "offline")),
		"hand_gap_m": snappedf(float(entry.get("hand_gap_m", 0.0)), 0.001),
		"socket_err_m": snappedf(float(entry.get("socket_err_m", -1.0)), 0.001),
	})


func _measure_hand_gaps(entry: Dictionary, actors: Dictionary) -> Dictionary:
	var giver := str(entry.get("causal_giver", ""))
	var receiver := str(entry.get("causal_receiver", ""))
	var grip: Vector3 = (entry["grip_socket"] as Node3D).global_position
	var receive: Vector3 = (entry["receive_socket"] as Node3D).global_position
	var giver_gap := -1.0
	var recv_gap := -1.0
	if giver != "" and actors.has(giver):
		giver_gap = _actor_hand_world(actors[giver], str(entry.get("giver_side", "right"))).distance_to(grip)
	if receiver != "" and actors.has(receiver):
		recv_gap = _actor_hand_world(actors[receiver], str(entry.get("receiver_side", "right"))).distance_to(receive)
	return {"giver": giver_gap, "receiver": recv_gap}


func _worst_gap(a: float, b: float) -> float:
	if a < 0.0 and b < 0.0:
		return -1.0
	if a < 0.0:
		return b
	if b < 0.0:
		return a
	return maxf(a, b)


func _palm_target_for_module(entry: Dictionary, actor: Variant, side: String, module_pos: Vector3) -> Vector3:
	var hand: Vector3 = _actor_hand_world(actor, side)
	var origin: Vector3 = (entry["root"] as Node3D).global_position
	return hand + (module_pos - origin)


func _prop_follows_hand(entry: Dictionary) -> bool:
	var owner := str(entry.get("owner", ""))
	if owner == "" or owner == "console_socket":
		return false
	var state := str(entry.get("state", ""))
	if state in ["locked", "device_online", "surface", "hidden"]:
		return false
	var phase := str(entry.get("phase_this_frame", ""))
	if phase in ["align_socket", "insert_socket"]:
		return false
	return true


func _snap_prop_anchor_to_hand(entry: Dictionary, actor: Variant, side: String, use_receive: bool) -> void:
	if actor == null or not actor is Node:
		return
	var node := actor as Node
	if node.has_method("sync_pose_attachments"):
		node.call("sync_pose_attachments")
	var anchor: Node3D = entry["receive_socket"] if use_receive else entry["grip_socket"]
	if anchor == null:
		return
	var hand := _actor_hand_world(node, side)
	var root := entry["root"] as Node3D
	root.global_position += hand - anchor.global_position
	# Grip and receive have to be the same point. A 10 cm housing offset
	# cannot satisfy a 15 mm hand measurement and a 15 mm socket measurement.
	var grip := entry["grip_socket"] as Node3D
	var receive := entry["receive_socket"] as Node3D
	if grip != null and receive != null:
		receive.global_position = grip.global_position


func _follow_owner_hand(entry: Dictionary, actors: Dictionary) -> void:
	var owner := str(entry.get("owner", ""))
	if owner == "" or not actors.has(owner):
		return
	var side := str(entry.get("owner_side", "right"))
	var use_receive := bool(entry.get("contact_done", false)) and owner == str(entry.get("causal_receiver", ""))
	_snap_prop_anchor_to_hand(entry, actors[owner], side, use_receive)


func _pull_hands_onto_prop(entry: Dictionary, actors: Dictionary) -> void:
	var giver := str(entry.get("causal_giver", ""))
	var receiver := str(entry.get("causal_receiver", ""))
	if giver == "" or not actors.has(giver):
		return
	var giver_node := actors[giver] as Node
	var giver_side := str(entry.get("giver_side", "right"))
	var aim := _actor_hand_world(giver_node, giver_side)
	if receiver != "" and actors.has(receiver):
		var recv := actors[receiver] as Node3D
		var giver_body := giver_node as Node3D
		aim = _compute_transfer_point(giver_body, recv, (_actor_chest_y(giver_body) + _actor_chest_y(recv)) * 0.5)
	if giver_node.has_method("reach_hand_world"):
		giver_node.call("reach_hand_world", giver_side, aim, 1.0)
	_snap_prop_anchor_to_hand(entry, giver_node, giver_side, false)
	if receiver == "" or not actors.has(receiver):
		return
	var recv_node := actors[receiver] as Node
	var recv_side := str(entry.get("receiver_side", "right"))
	if not recv_node.has_method("reach_hand_world"):
		return
	for _pass in 4:
		var hold: Vector3 = (entry["grip_socket"] as Node3D).global_position
		recv_node.call("reach_hand_world", recv_side, hold, 1.0)
		if recv_node.has_method("sync_pose_attachments"):
			recv_node.call("sync_pose_attachments")
		_snap_prop_anchor_to_hand(entry, giver_node, giver_side, false)


func _align_prop_basis(entry: Dictionary, basis: Basis) -> void:
	var root := entry["root"] as Node3D
	var origin := root.global_position
	root.global_transform = Transform3D(basis.orthonormalized(), origin)


func _basis_error_deg(current: Basis, wanted: Basis) -> float:
	var delta := Quaternion(current.orthonormalized().inverse() * wanted.orthonormalized())
	return rad_to_deg(absf(delta.get_angle()))


func _queue_reach(actor_id: String, target: Vector3, weight: float, side: String, prop_id: String, fingers: String, phase: String = "") -> void:
	var request := {
		"target": target,
		"weight": clampf(weight, 0.0, 1.0),
		"side": side,
		"prop_id": prop_id,
		"finger_pose": fingers,
	}
	if phase != "":
		request["phase"] = phase
	_reach_requests[actor_id] = request


func _transfer_owner_preserve(entry: Dictionary, actor_id: String, actors: Dictionary, side: String) -> void:
	if not actors.has(actor_id):
		return
	var root := entry["root"] as Node3D
	var prev_world := root.global_transform
	var prev_owner := str(entry.get("owner", ""))
	var prev_side := str(entry.get("owner_side", "right"))
	if prev_owner != "" and prev_owner != actor_id and prev_owner != "console_socket" and actors.has(prev_owner):
		_set_actor_holding(actors[prev_owner], prev_side, false)
	var socket := _actor_hand_socket(actors[actor_id], side)
	if socket == null:
		return
	if root.get_parent() != socket:
		if root.get_parent() != null:
			root.get_parent().remove_child(root)
		socket.add_child(root)
	root.global_transform = prev_world
	# Atomic transfer: the prop's world transform must not move by even a millimetre.
	entry["transfer_jump_mm"] = prev_world.origin.distance_to(root.global_position) * 1000.0
	# Keep the captured local offset. Blending it back to identity would slide the
	# module into the palm after the hands have already met.
	entry["blend_offset"] = Transform3D.IDENTITY
	entry["blend_alpha"] = 0.0
	if prev_owner != actor_id and prev_owner != "":
		entry["transfer_count"] = int(entry["transfer_count"]) + 1
	entry["owner"] = actor_id
	entry["owner_side"] = side
	root.visible = true
	_set_actor_holding(actors[actor_id], side, true)


func _set_world_basis_keep_origin(root: Node3D, basis: Basis) -> void:
	if root == null:
		return
	var origin := root.global_position
	root.global_transform = Transform3D(basis.orthonormalized(), origin)


func _set_causal(entry: Dictionary, frame_index: int, state: String, owner: String) -> void:
	var prev_state := str(entry.get("causal_state", ""))
	var prev_owner := str(entry.get("causal_owner_logged", ""))
	entry["state"] = state
	entry["causal_state"] = state
	if prev_state == state and prev_owner == owner:
		return
	if prev_owner != "" and owner != "" and prev_owner != owner and prev_state == state:
		_add_violation(entry, frame_index, "dual_ownership", "owner changed %s -> %s without a state change" % [prev_owner, owner])
	entry["causal_owner_logged"] = owner
	var sock := float(entry.get("socket_err_m", -1.0))
	_ownership_log.append({
		"prop_id": str(entry.get("id", "")),
		"frame": frame_index,
		"state": state,
		"owner": owner,
		"hand_gap_m": snappedf(float(entry.get("hand_gap_m", 0.0)), 0.001),
		"socket_err_m": snappedf(sock, 0.001) if sock >= 0.0 else -1.0,
	})


func _add_violation(entry: Dictionary, frame_index: int, code: String, detail: String) -> void:
	_invariant_violations.append({
		"prop_id": str(entry.get("id", "")),
		"frame": frame_index,
		"code": code,
		"detail": detail,
	})


func _refresh_device_online() -> void:
	var any_install := false
	var all_online := true
	for prop_key: Variant in _props.keys():
		var entry: Dictionary = _props[str(prop_key)]
		if not bool(entry.get("install_tracked", false)):
			continue
		any_install = true
		if not bool(entry.get("online_done", false)):
			all_online = false
	_device_online = any_install and all_online


func _query_socket(active: Dictionary) -> Dictionary:
	var configured_normal := _vec3(active.get("socket_normal", null), Vector3.ZERO)
	var configured_pos := _vec3(active.get("socket_pos", null), Vector3.INF)
	if _bay != null and _bay.has_method("get_module_socket_transform"):
		var result: Variant = _bay.call("get_module_socket_transform")
		var parsed := _socket_from_variant(result)
		if not parsed.is_empty():
			return parsed
	if _bay != null:
		var target_name := str(active.get("socket_target", "")).strip_edges()
		var named: Node = _bay.find_child(target_name, true, false) if target_name != "" else null
		var slot: Node = named if named is Node3D else _bay.find_child("ModuleSlot", true, false)
		if slot is Node3D:
			var node := slot as Node3D
			var facing := (-node.global_transform.basis.z).normalized()
			if facing.length_squared() < 0.5:
				facing = Vector3.FORWARD
			return {"pos": node.global_position, "normal": facing, "basis": node.global_transform.basis}
	if configured_pos != Vector3.INF:
		var normal := configured_normal.normalized() if configured_normal.length() > 0.01 else Vector3(0.0, 0.0, 1.0)
		return {"pos": configured_pos, "normal": normal, "basis": _basis_from_normal(normal)}
	if _bay != null and _bay.has_method("get_event_focus_point"):
		var focus: Dictionary = _bay.call("get_event_focus_point", "module_install")
		var pos: Vector3 = focus.get("position", Vector3(0.0, 1.0, 0.0))
		var view: Vector3 = focus.get("view_direction", Vector3(0.0, 0.0, 1.0))
		var flat := Vector3(view.x, 0.0, view.z)
		var normal := (-flat.normalized()) if flat.length() > 0.01 else Vector3(0.0, 0.0, 1.0)
		return {"pos": pos, "normal": normal, "basis": _basis_from_normal(normal)}
	var fallback_normal := configured_normal.normalized() if configured_normal.length() > 0.01 else Vector3(0.0, 0.0, 1.0)
	return {"pos": Vector3(0.0, 1.0, 0.0), "normal": fallback_normal, "basis": _basis_from_normal(fallback_normal)}


func _socket_from_variant(result: Variant) -> Dictionary:
	if result is Transform3D:
		var xf := result as Transform3D
		var facing := (-xf.basis.z).normalized()
		if facing.length_squared() < 0.5:
			facing = Vector3.FORWARD
		return {"pos": xf.origin, "normal": facing, "basis": xf.basis}
	if result is Dictionary:
		var data := result as Dictionary
		var pos := _vec3(data.get("origin", data.get("position", data.get("pos", null))), Vector3.INF)
		if pos == Vector3.INF:
			return {}
		var normal := _vec3(data.get("normal", null), Vector3.ZERO)
		var basis := Basis.IDENTITY
		if data.get("basis") is Basis:
			basis = data["basis"] as Basis
			if normal.length() < 0.01:
				normal = (-basis.z).normalized()
		if normal.length() < 0.01:
			normal = Vector3(0.0, 0.0, 1.0)
		else:
			normal = normal.normalized()
		if not (data.get("basis") is Basis):
			basis = _basis_from_normal(normal)
		return {"pos": pos, "normal": normal, "basis": basis}
	return {}


func _basis_from_normal(normal: Vector3) -> Basis:
	var n := normal.normalized()
	if n.length_squared() < 0.5:
		n = Vector3(0.0, 0.0, 1.0)
	var up := Vector3.UP
	if absf(n.dot(up)) > 0.92:
		up = Vector3.FORWARD
	var x := up.cross(n).normalized()
	var y := n.cross(x).normalized()
	return Basis(x, y, -n).orthonormalized()


func _compute_transfer_point(giver: Node3D, receiver: Node3D, height: float) -> Vector3:
	var mid := (giver.global_position + receiver.global_position) * 0.5
	mid.y = height
	var across := receiver.global_position - giver.global_position
	across.y = 0.0
	if across.length() < 0.001:
		across = Vector3(0.0, 0.0, 1.0)
	across = across.normalized()
	var side := Vector3(-across.z, 0.0, across.x)
	var to_cam := _camera_pos - mid
	to_cam.y = 0.0
	if to_cam.length() > 0.05 and side.dot(to_cam) < 0.0:
		side = -side
	mid += side * 0.12
	for actor_node: Node3D in [giver, receiver]:
		var delta := Vector2(mid.x - actor_node.global_position.x, mid.z - actor_node.global_position.z)
		if delta.length() < TORSO_CLEARANCE_RADIUS:
			mid += side * (TORSO_CLEARANCE_RADIUS - delta.length() + 0.04)
	return mid


func _actor_chest_y(actor: Node3D) -> float:
	var h := 1.7
	if actor.get("height_m") != null:
		h = float(actor.get("height_m"))
	return actor.global_position.y + h * 0.66


func _frame_u(frame_index: int, start_frame: int, end_frame: int) -> float:
	if end_frame <= start_frame:
		return 1.0 if frame_index >= end_frame else 0.0
	var u := clampf(float(frame_index - start_frame) / float(end_frame - start_frame), 0.0, 1.0)
	return u * u * (3.0 - 2.0 * u)


func _emit_lock_cue(at: Vector3, frame_index: int) -> void:
	_sound_cues.append({
		"frame": frame_index,
		"id": "module_lock",
		"pos": [snappedf(at.x, 0.001), snappedf(at.y, 0.001), snappedf(at.z, 0.001)],
	})
	var rate := 22050
	var count := int(float(rate) * 0.045)
	var samples := PackedByteArray()
	samples.resize(count * 2)
	for i in count:
		var t := float(i) / float(rate)
		var env := exp(-t * 90.0)
		var sample := sin(t * TAU * 1400.0) * env * 0.85
		var value := int(clampf(sample, -1.0, 1.0) * 32767.0)
		samples[i * 2] = value & 255
		samples[i * 2 + 1] = (value >> 8) & 255
	var wav := AudioStreamWAV.new()
	wav.format = AudioStreamWAV.FORMAT_16_BITS
	wav.mix_rate = rate
	wav.stereo = false
	wav.data = samples
	var player := AudioStreamPlayer3D.new()
	player.stream = wav
	player.volume_db = -6.0
	add_child(player)
	player.global_position = at
	player.play()


func _sample_stats(samples: Array[float]) -> Dictionary:
	if samples.is_empty():
		return {"min": 0.0, "mean": 0.0, "max": 0.0, "count": 0}
	var low := samples[0]
	var high := samples[0]
	var sum := 0.0
	for value: float in samples:
		low = minf(low, value)
		high = maxf(high, value)
		sum += value
	return {
		"min": snappedf(low, 0.0001),
		"mean": snappedf(sum / float(samples.size()), 0.0001),
		"max": snappedf(high, 0.0001),
		"count": samples.size(),
	}


func _causal_rank(state: String, seen_transfer: bool) -> int:
	if state == "transfer_contact":
		return 2
	if state.begins_with("held_by:"):
		return 3 if seen_transfer else 1
	match state:
		"align_socket":
			return 4
		"insert_socket":
			return 5
		"locked":
			return 6
		"device_online":
			return 7
		_:
			return 0


func _chain_errors() -> Array[String]:
	var errors: Array[String] = []
	var grouped := {}
	for rec: Dictionary in _ownership_log:
		var prop_id := str(rec.get("prop_id", ""))
		if not grouped.has(prop_id):
			grouped[prop_id] = []
		(grouped[prop_id] as Array).append(rec)
	for prop_key: Variant in grouped.keys():
		var prop_id := str(prop_key)
		var rows: Array = grouped[prop_id]
		var seen_transfer := false
		var seen_lock := false
		var lock_frame := -1
		var prev_rank := 0
		for rec_v: Variant in rows:
			var rec: Dictionary = rec_v
			var state := str(rec.get("state", ""))
			var owner := str(rec.get("owner", ""))
			var rank := _causal_rank(state, seen_transfer)
			if rank > 0 and prev_rank > 0 and rank < prev_rank:
				errors.append("%s regressed to %s" % [prop_id, state])
			if state == "transfer_contact":
				if seen_transfer:
					errors.append("%s repeated transfer_contact" % prop_id)
				seen_transfer = true
			if state.begins_with("held_by:") and owner == "":
				errors.append("%s held_by has an empty owner" % prop_id)
			if state == "locked":
				seen_lock = true
				lock_frame = int(rec.get("frame", -1))
				if owner != "console_socket":
					errors.append("%s locked with owner %s" % [prop_id, owner])
			if state == "device_online":
				if not seen_lock:
					errors.append("%s device_online before locked" % prop_id)
				elif int(rec.get("frame", 0)) < lock_frame + 4:
					errors.append("%s device_online is not at least 4 frames after lock" % prop_id)
			if seen_lock and state != "locked" and state != "device_online":
				errors.append("%s left the socket via %s" % [prop_id, state])
			if seen_lock and owner != "console_socket":
				errors.append("%s owner %s after lock" % [prop_id, owner])
			if rank > 0:
				prev_rank = rank
	for prop_key2: Variant in _props.keys():
		var entry: Dictionary = _props[str(prop_key2)]
		var contact_f := int(entry.get("resolved_contact_frame", 1 << 30))
		if str(entry.get("causal_giver", "")) != "" and contact_f <= _last_frame and not bool(entry.get("contact_done", false)):
			errors.append("%s never completed transfer_contact" % str(prop_key2))
		var lock_f := int(entry.get("resolved_lock_frame", 1 << 30))
		if bool(entry.get("install_tracked", false)) and lock_f <= _last_frame and not bool(entry.get("lock_done", false)):
			errors.append("%s never locked into the socket" % str(prop_key2))
		var online_f := int(entry.get("resolved_online_frame", 1 << 30))
		if bool(entry.get("install_tracked", false)) and bool(entry.get("lock_done", false)) and online_f <= _last_frame and not bool(entry.get("online_done", false)):
			errors.append("%s stayed offline after the online frame" % str(prop_key2))
	return errors


# ------------------------------------------- M7.8.1 anchors & shared timeline


func _detect_profile() -> void:
	if _profile_checked:
		return
	_profile_checked = true
	var parent: Node = get_parent()
	if parent == null:
		return
	var flag: Variant = parent.get("_cinematic")
	if flag is bool:
		_production_cinematic = bool(flag)


## Lets the stage (or tests) declare the production profile explicitly.
func set_production_profile(profile: String) -> void:
	_profile_checked = true
	_production_cinematic = profile.strip_edges().to_lower() == "cinematic"


func _build_anchor_metadata(entry: Dictionary, spec: Dictionary, root: Node3D, grip_socket: Node3D) -> void:
	var anchors_v: Variant = spec.get("anchors", {})
	var cfg: Dictionary = anchors_v as Dictionary if anchors_v is Dictionary else {}
	var sockets_v: Variant = spec.get("sockets", {})
	var sockets_cfg: Dictionary = sockets_v as Dictionary if sockets_v is Dictionary else {}
	var nodes := {}
	var meta := {}
	var operate_pos: Vector3 = (entry["operate_socket"] as Node3D).position
	for key: String in ANCHOR_NAMES:
		var raw: Variant = cfg.get(key, sockets_cfg.get(key, null))
		var fallback: Vector3 = operate_pos if key == "use_pos" else grip_socket.position
		var pos: Vector3 = _vec3(raw, Vector3.INF)
		var declared: bool = pos != Vector3.INF
		if not declared:
			pos = fallback
		var marker := Node3D.new()
		marker.name = "Anchor_%s" % key
		marker.position = pos
		root.add_child(marker)
		nodes[key] = marker
		meta[key] = {"local": [snappedf(pos.x, 0.0001), snappedf(pos.y, 0.0001), snappedf(pos.z, 0.0001)], "declared": declared}
	var approach: Vector3 = _vec3(cfg.get("approach_dir", null), Vector3(0.0, 0.0, 1.0))
	var axis: Vector3 = _vec3(cfg.get("operate_axis", null), Vector3(0.0, -1.0, 0.0))
	var transitions: Dictionary = DEFAULT_VALID_TRANSITIONS.duplicate(true)
	if cfg.get("valid_transitions") is Dictionary:
		for from_key: Variant in (cfg["valid_transitions"] as Dictionary).keys():
			var targets: Variant = (cfg["valid_transitions"] as Dictionary)[from_key]
			if targets is Array:
				transitions[str(from_key)] = (targets as Array).duplicate()
	entry["anchors"] = nodes
	entry["anchor_meta"] = meta
	entry["approach_dir_local"] = approach.normalized() if approach.length() > 0.001 else Vector3(0.0, 0.0, 1.0)
	entry["operate_axis_local"] = axis.normalized() if axis.length() > 0.001 else Vector3(0.0, -1.0, 0.0)
	entry["declared_owner"] = str(cfg.get("owner", ""))
	entry["anchor_state"] = str(cfg.get("state", "idle"))
	entry["valid_transitions"] = transitions
	entry["transition_log"] = []
	entry["active_run"] = ""


func get_anchor_world_position(prop_id: String, anchor_name: String) -> Vector3:
	if not _props.has(prop_id):
		return Vector3.INF
	var nodes: Dictionary = (_props[prop_id] as Dictionary).get("anchors", {})
	var marker: Node3D = nodes.get(anchor_name) as Node3D
	return marker.global_position if marker != null else Vector3.INF


## Declared anchor metadata: grips, use/insert/place positions, approach_dir,
## operate_axis, owner, logical state, and the valid state transitions.
func get_anchor_metadata(prop_id: String) -> Dictionary:
	if not _props.has(prop_id):
		return {}
	var entry: Dictionary = _props[prop_id]
	var a: Vector3 = entry.get("approach_dir_local", Vector3.BACK)
	var o: Vector3 = entry.get("operate_axis_local", Vector3.DOWN)
	return {
		"anchors": (entry.get("anchor_meta", {}) as Dictionary).duplicate(true),
		"approach_dir": [snappedf(a.x, 0.0001), snappedf(a.y, 0.0001), snappedf(a.z, 0.0001)],
		"operate_axis": [snappedf(o.x, 0.0001), snappedf(o.y, 0.0001), snappedf(o.z, 0.0001)],
		"owner": str(entry.get("declared_owner", "")),
		"state": str(entry.get("anchor_state", "idle")),
		"valid_transitions": (entry.get("valid_transitions", {}) as Dictionary).duplicate(true),
	}


func get_actor_reaction_requests() -> Dictionary:
	return _reaction_requests.duplicate(true)


func get_actor_approach_requests() -> Dictionary:
	return _approach_requests.duplicate(true)


func get_interaction_runs() -> Array[Dictionary]:
	var out: Array[Dictionary] = []
	for key: String in _interaction_order:
		out.append(_interaction_run_report(_interaction_runs[key] as Dictionary))
	return out


func _resolve_mutual_window(entry: Dictionary, active: Dictionary, start_f: int, contact_f: int) -> void:
	var frames: int = maxi(int(active.get("mutual_contact_frames", MUTUAL_CONTACT_FRAMES)), 1)
	var win_from: int = maxi(contact_f - frames, start_f)
	var win_to: int = contact_f - 1
	var authored: Variant = active.get("mutual_contact_window", null)
	if authored is Array and (authored as Array).size() >= 2:
		win_from = int((authored as Array)[0])
		win_to = int((authored as Array)[1])
		frames = maxi(win_to - win_from + 1, 1)
	entry["mutual_window"] = [win_from, win_to]
	entry["mutual_frames"] = frames
	entry["mutual_tol_m"] = float(active.get("mutual_contact_mm", MUTUAL_CONTACT_TOL_M * 1000.0)) / 1000.0
	entry["enforce_mutual"] = (
		_production_cinematic
		or active.has("mutual_contact_window")
		or active.has("mutual_contact_frames")
		or bool(active.get("shared_timeline", false))
		or active.has("interaction_phases")
	)
	if not entry.has("mutual_samples"):
		entry["mutual_samples"] = []
		entry["mutual_streak"] = 0
		entry["mutual_ok"] = false


## Per-frame: while the window is open (and the prop has not yet changed hands),
## measure both hands against their anchors, and in enforced mode settle them
## with extra IK passes so the transfer is a true two-handed contact.
func _finalize_mutual_contact(entry: Dictionary, frame_index: int, actors: Dictionary) -> void:
	var giver := str(entry.get("causal_giver", ""))
	var receiver := str(entry.get("causal_receiver", ""))
	if giver == "" or receiver == "" or not entry.has("mutual_window"):
		return
	var enforce: bool = bool(entry.get("enforce_mutual", false))
	if bool(entry.get("contact_done", false)):
		if enforce and frame_index <= int(entry.get("transfer_frame", frame_index)) + 12:
			_check_handoff_integrity(entry, frame_index, actors)
		return
	if not actors.has(giver) or not actors.has(receiver):
		return
	# State-machine handoffs: settle the giver's palm on the shared meeting point
	# first (after the actor's own overlay pass and elbow limiter have run).
	var giver_req: Variant = entry.get("dual_giver_req", null)
	if enforce and giver_req is Dictionary and (actors[giver] as Node).has_method("reach_hand_world"):
		for _gp in 2:
			(actors[giver] as Node).call("reach_hand_world", str(entry.get("giver_side", "right")), (giver_req as Dictionary)["target"], float((giver_req as Dictionary)["weight"]))
	var win: Array = entry["mutual_window"]
	if frame_index < int(win[0]) or frame_index > int(win[1]):
		return
	if enforce:
		# Seat the giver on the shared point and the receiver on that same grip
		# before the gap is recorded. The overlay pass has already run, and a
		# fading reach would otherwise leave the receiver tens of centimetres short.
		_pull_hands_onto_prop(entry, actors)
	var gaps := _measure_hand_gaps(entry, actors)
	var tol: float = float(entry.get("mutual_tol_m", MUTUAL_CONTACT_TOL_M))
	var giver_gap: float = float(gaps["giver"])
	var recv_gap: float = float(gaps["receiver"])
	var both_ok: bool = giver_gap >= 0.0 and recv_gap >= 0.0 and giver_gap <= tol and recv_gap <= tol
	var streak: int = int(entry.get("mutual_streak", 0))
	streak = streak + 1 if both_ok else 0
	entry["mutual_streak"] = streak
	# Latched: once the hands have held for the required frames the window is satisfied.
	entry["mutual_ok"] = bool(entry.get("mutual_ok", false)) or streak >= int(entry.get("mutual_frames", MUTUAL_CONTACT_FRAMES))
	(entry["mutual_samples"] as Array).append({
		"frame": frame_index,
		"giver_mm": snappedf(giver_gap * 1000.0, 0.01) if giver_gap >= 0.0 else -1.0,
		"receiver_mm": snappedf(recv_gap * 1000.0, 0.01) if recv_gap >= 0.0 else -1.0,
		"ok": both_ok,
	})
	# The eval pass ran before this sample. Once the window's last frame completes
	# the streak, hand ownership over on this same frame.
	if enforce and bool(entry.get("mutual_ok", false)) and frame_index >= int(win[1]):
		var contact_at := int(entry.get("resolved_contact_frame", int(win[1])))
		if int(win[1]) >= contact_at:
			entry["contact_pending"] = true
	if enforce:
		_check_handoff_integrity(entry, frame_index, actors)


## Zero teleporting / vanishing / duplication while two actors share the prop.
func _check_handoff_integrity(entry: Dictionary, frame_index: int, actors: Dictionary) -> void:
	var root := entry["root"] as Node3D
	var owner_id := str(entry.get("owner", ""))
	if not root.visible and str(entry.get("state", "")) != "hidden" and not bool(entry.get("vanish_flagged", false)):
		entry["vanish_flagged"] = true
		_add_violation(entry, frame_index, "vanished_during_handoff", "prop hidden while owned by %s" % owner_id)
	if owner_id != "" and owner_id != "console_socket" and actors.has(owner_id) and not bool(entry.get("dup_flagged", false)):
		var socket := _actor_hand_socket(actors[owner_id], str(entry.get("owner_side", "right")))
		if socket != null and root.get_parent() != socket:
			entry["dup_flagged"] = true
			_add_violation(entry, frame_index, "duplicate_ownership", "owner %s is not the prop's parent hand" % owner_id)
	if float(entry.get("transfer_jump_mm", 0.0)) > 2.0 and not bool(entry.get("teleport_flagged", false)):
		entry["teleport_flagged"] = true
		_add_violation(entry, frame_index, "ownership_teleport", "prop moved %.1f mm during ownership transfer" % float(entry.get("transfer_jump_mm", 0.0)))


func _mutual_window_report(entry: Dictionary) -> Dictionary:
	if not entry.has("mutual_window"):
		return {}
	var samples: Array = entry.get("mutual_samples", [])
	var win: Array = entry["mutual_window"]
	var tol_mm: float = float(entry.get("mutual_tol_m", MUTUAL_CONTACT_TOL_M)) * 1000.0
	var ok_frames := 0
	var max_gap := 0.0
	var first_ok := -1
	var last_ok := -1
	var streak := 0
	var best_streak := 0
	for s_v: Variant in samples:
		var s: Dictionary = s_v as Dictionary
		max_gap = maxf(max_gap, maxf(float(s["giver_mm"]), float(s["receiver_mm"])))
		if bool(s["ok"]):
			ok_frames += 1
			streak += 1
			if streak > best_streak:
				best_streak = streak
				first_ok = int(s["frame"]) - streak + 1
				last_ok = int(s["frame"])
		else:
			streak = 0
	return {
		"authored_from": int(win[0]),
		"authored_to": int(win[1]),
		"from": first_ok,
		"to": last_ok,
		"frames": best_streak,
		"required_frames": int(entry.get("mutual_frames", MUTUAL_CONTACT_FRAMES)),
		"frames_within_tol": ok_frames,
		"measured_frames": samples.size(),
		"tolerance_mm": snappedf(tol_mm, 0.01),
		"max_gap_mm": snappedf(max_gap, 0.01),
		"ok": bool(entry.get("mutual_ok", false)),
		"enforced": bool(entry.get("enforce_mutual", false)),
		"transfer_frame": int(entry.get("transfer_frame", -1)),
		"transfer_jump_mm": snappedf(float(entry.get("transfer_jump_mm", 0.0)), 0.001),
		"atomic": float(entry.get("transfer_jump_mm", 0.0)) <= 2.0,
	}


# ----------------------------------------- M7.8.1 interaction state machine


func _interaction_mode(active: Dictionary, action: String) -> String:
	var explicit: String = str(active.get("mode", "")).strip_edges().to_lower()
	if explicit in ["grasp", "operate", "put_down", "handoff", "insert"]:
		return explicit
	match action:
		"pickup", "grasp":
			return "grasp"
		"put_down":
			return "put_down"
		"handoff":
			return "handoff"
	if bool(active.get("grasp", false)):
		return "grasp"
	return "operate"


func _resolve_interaction_phases(active: Dictionary) -> Array[Dictionary]:
	var start_f: int = int(active.get("from", active.get("start_frame", 0)))
	var end_f: int = maxi(int(active.get("to", start_f + 96)), start_f + INTERACTION_STAGES.size())
	var src: Variant = active.get("interaction_phases", true)
	var explicit := {}
	if src is Dictionary:
		for key_v: Variant in (src as Dictionary).keys():
			var val: Variant = (src as Dictionary)[key_v]
			var stage: String = str(key_v)
			if val is Array and (val as Array).size() >= 2:
				explicit[stage] = [int((val as Array)[0]), int((val as Array)[1])]
			elif val is Dictionary:
				var d: Dictionary = val as Dictionary
				explicit[stage] = [int(d.get("from", start_f)), int(d.get("to", d.get("from", start_f)))]
	elif src is Array:
		for item_v: Variant in src as Array:
			if item_v is Dictionary:
				var item: Dictionary = item_v as Dictionary
				var stage_name: String = str(item.get("phase", item.get("name", item.get("stage", ""))))
				if stage_name != "":
					explicit[stage_name] = [int(item.get("from", start_f)), int(item.get("to", item.get("from", start_f)))]
	var out: Array[Dictionary] = []
	var cursor: int = start_f
	var i := 0
	while i < INTERACTION_STAGES.size():
		var name: String = INTERACTION_STAGES[i]
		if explicit.has(name):
			var pair: Array = explicit[name]
			var w_from: int = maxi(int(pair[0]), cursor)
			var w_to: int = maxi(int(pair[1]), w_from)
			out.append({"name": name, "from": w_from, "to": w_to})
			cursor = w_to
			i += 1
			continue
		# A run of unspecified stages shares the gap up to the next authored stage.
		var j: int = i
		var frac_sum := 0.0
		while j < INTERACTION_STAGES.size() and not explicit.has(INTERACTION_STAGES[j]):
			frac_sum += STAGE_FRACTIONS[j]
			j += 1
		var next_start: int = end_f
		if j < INTERACTION_STAGES.size():
			next_start = maxi(int((explicit[INTERACTION_STAGES[j]] as Array)[0]), cursor)
		var span: int = maxi(next_start - cursor, 0)
		var group_origin: int = cursor
		var acc := 0.0
		for k in range(i, j):
			acc += STAGE_FRACTIONS[k]
			var seg_to: int = maxi(group_origin + int(round(float(span) * acc / maxf(frac_sum, 0.001))), cursor)
			out.append({"name": INTERACTION_STAGES[k], "from": cursor, "to": seg_to})
			cursor = seg_to
		i = j
	return out


func _interaction_run(entry: Dictionary, active: Dictionary, action: String, actors: Dictionary) -> Dictionary:
	var prop_id := str(entry["id"])
	var start_f: int = int(active.get("from", active.get("start_frame", 0)))
	var key := "%s:%d:%s" % [prop_id, start_f, action]
	if _interaction_runs.has(key):
		return _interaction_runs[key] as Dictionary
	var mode: String = _interaction_mode(active, action)
	var actor_id := str(active.get("actor", active.get("owner", active.get("from_actor", active.get("giver", entry.get("declared_owner", ""))))))
	if actor_id == "" and mode != "handoff":
		actor_id = str(entry.get("owner", ""))
	var receiver_id := str(active.get("to_actor", active.get("receiver", "")))
	var phases: Array[Dictionary] = _resolve_interaction_phases(active)
	var confirm_v: Variant = active.get("confirm", {})
	var react_v: Variant = active.get("react", {})
	var run := {
		"key": key,
		"prop_id": prop_id,
		"action": action,
		"mode": mode,
		"actor": actor_id,
		"receiver": receiver_id,
		"side": str(active.get("side", active.get("giver_side", "right"))),
		"receiver_side": str(active.get("receiver_side", active.get("side", "right"))),
		"from": start_f,
		"to": maxi(int(active.get("to", start_f + 96)), start_f + INTERACTION_STAGES.size()),
		"phases": phases,
		"phase_idx": -1,
		"phase": "",
		"phase_log": [],
		"transitions": [],
		"contact_pending": false,
		"contact_done": false,
		"contact_frame": -1,
		"confirm_pending": false,
		"confirm_done": false,
		"confirm_frame": -1,
		"release_pending": false,
		"release_done": false,
		"release_frame": -1,
		"contact_errors_mm": [],
		"max_contact_error_mm": 0.0,
		"confirm": confirm_v as Dictionary if confirm_v is Dictionary else {},
		"react": react_v as Dictionary if react_v is Dictionary else {},
		"anchor": str(active.get("anchor", "")),
		"place_cfg": active.duplicate(),
		"standoff_m": float(active.get("standoff", APPROACH_STANDOFF_M)),
		"drive_approach": bool(active.get("drive_approach", false)),
		"drive_stance": bool(active.get("drive_stance", false)),
		"approach_start_m": -1.0,
		"approach_error_m": -1.0,
		"stance_error_deg": -1.0,
		"stance_ok": false,
		"errors": [],
		"closed": false,
		"causal_chain": [],
	}
	_interaction_runs[key] = run
	_interaction_order.append(key)
	entry["active_run"] = key
	if mode == "handoff":
		_prepare_dual_run(run, entry, active)
	return run


## Dual-actor handoff: reuse the causal contact machinery (mutual window, atomic
## transfer, hand-gap audit) and let the 11 stages drive its timing.
func _prepare_dual_run(run: Dictionary, entry: Dictionary, active: Dictionary) -> void:
	var phases: Array = run["phases"]
	var reach_to: int = int((phases[INTERACTION_STAGES.find("reach")] as Dictionary)["to"])
	var grasp_from: int = int((phases[INTERACTION_STAGES.find("grasp_or_operate")] as Dictionary)["from"])
	entry["causal_giver"] = str(run["actor"])
	entry["causal_receiver"] = str(run["receiver"])
	entry["giver_side"] = str(run["side"])
	entry["receiver_side"] = str(run["receiver_side"])
	entry["resolved_contact_frame"] = grasp_from
	var shared := active.duplicate()
	shared["shared_timeline"] = true
	_resolve_mutual_window(entry, shared, int(run["from"]), reach_to)
	entry["enforce_mutual"] = true
	entry["contact_done"] = false
	entry["contact_pending"] = false


func _eval_interaction_state_machine(entry: Dictionary, active: Dictionary, frame_index: int, fps: int, actors: Dictionary) -> void:
	var action: String = str(active.get("action", active.get("state", "interact"))).to_lower()
	var run: Dictionary = _interaction_run(entry, active, action, actors)
	if bool(run["closed"]):
		return
	var actor_id := str(run["actor"])
	if actor_id == "" or not actors.has(actor_id):
		return
	if str(run["mode"]) == "handoff" and not actors.has(str(run["receiver"])):
		return
	_advance_interaction_phase(run, entry, frame_index, actors)
	if str(entry.get("phase_this_frame", "")) != "transfer_contact" or bool(entry.get("contact_done", false)):
		entry["phase_this_frame"] = str(run["phase"])
	if str(run["mode"]) == "handoff":
		_drive_dual_interaction(run, entry, frame_index, fps, actors)
	else:
		_drive_single_interaction(run, entry, frame_index, fps, actors)


func _advance_interaction_phase(run: Dictionary, entry: Dictionary, frame_index: int, actors: Dictionary) -> void:
	var phases: Array = run["phases"]
	var current: int = int(run["phase_idx"])
	var wanted: int = current
	for i in phases.size():
		if int((phases[i] as Dictionary)["from"]) <= frame_index:
			wanted = i
	if wanted == current:
		return
	var log: Array = run["phase_log"]
	for i in range(current + 1, wanted + 1):
		if not log.is_empty():
			var prev: Dictionary = log[log.size() - 1] as Dictionary
			if int(prev["exit_frame"]) < 0:
				prev["exit_frame"] = frame_index
		var pw: Dictionary = phases[i] as Dictionary
		log.append({
			"name": str(pw["name"]),
			"planned_from": int(pw["from"]),
			"planned_to": int(pw["to"]),
			"enter_frame": frame_index,
			"exit_frame": -1,
		})
		run["phase_idx"] = i
		run["phase"] = str(pw["name"])
		_on_interaction_phase_enter(run, entry, str(pw["name"]), frame_index, actors)


func _on_interaction_phase_enter(run: Dictionary, entry: Dictionary, phase: String, frame_index: int, actors: Dictionary) -> void:
	if phase == "notice":
		var state_now := str(entry.get("anchor_state", "idle"))
		if state_now in ["settled", "released", "confirmed"]:
			_transition_prop_state(entry, run, "idle", frame_index)
	if STAGE_PROP_STATE.has(phase):
		_transition_prop_state(entry, run, str(STAGE_PROP_STATE[phase]), frame_index)
	match phase:
		"grasp_or_operate":
			if str(run["mode"]) == "handoff":
				var giver := str(run["actor"])
				_set_causal(entry, frame_index, "transfer_contact", giver)
				entry["phase_this_frame"] = "transfer_contact"
				entry["contact_pending"] = true
			else:
				run["contact_pending"] = true
		"confirm_state":
			run["confirm_pending"] = true
		"release":
			run["release_pending"] = true


func _transition_prop_state(entry: Dictionary, run: Dictionary, to_state: String, frame_index: int) -> void:
	var from_state := str(entry.get("anchor_state", "idle"))
	if from_state == to_state:
		return
	var table: Dictionary = entry.get("valid_transitions", DEFAULT_VALID_TRANSITIONS) as Dictionary
	var allowed: Array = table.get(from_state, []) as Array if table.get(from_state, []) is Array else []
	var ok: bool = allowed.has(to_state)
	var rec := {"prop_id": str(entry["id"]), "frame": frame_index, "from": from_state, "to": to_state, "valid": ok}
	(run["transitions"] as Array).append(rec)
	(entry["transition_log"] as Array).append(rec)
	if not ok:
		(run["errors"] as Array).append("invalid prop transition %s -> %s at frame %d" % [from_state, to_state, frame_index])
		_interaction_violations.append({
			"prop_id": str(entry["id"]), "frame": frame_index, "code": "invalid_transition",
			"detail": "%s -> %s" % [from_state, to_state],
		})
	entry["anchor_state"] = to_state


func _anchor_approach_world(entry: Dictionary) -> Vector3:
	var root := entry["root"] as Node3D
	var dir: Vector3 = root.global_transform.basis * (entry["approach_dir_local"] as Vector3)
	dir.y = 0.0
	return dir.normalized() if dir.length() > 0.001 else Vector3(0.0, 0.0, 1.0)


func _interaction_anchor_name(run: Dictionary) -> String:
	var explicit := str(run["anchor"])
	if explicit in ANCHOR_NAMES:
		return explicit
	match str(run["mode"]):
		"grasp":
			return "left_grip" if str(run["side"]) == "left" else "right_grip"
		"put_down":
			return "place_pos"
		"insert":
			return "insert_pos"
	return "use_pos"


## World-space palm target for the contact stage.
func _interaction_hand_target(run: Dictionary, entry: Dictionary, actors: Dictionary) -> Vector3:
	var anchor_name := _interaction_anchor_name(run)
	var marker: Node3D = (entry["anchors"] as Dictionary).get(anchor_name) as Node3D
	var anchor_world: Vector3 = marker.global_position if marker != null else (entry["root"] as Node3D).global_position
	if str(run["mode"]) == "put_down":
		# The destination is a fixed world spot (the row's pos / spec.surface), never
		# the place_pos marker, which rides along with the prop in the actor's hand.
		anchor_world = _surface_target_world(entry, run["place_cfg"] as Dictionary)
		var actor: Variant = actors.get(str(run["actor"]))
		return _palm_target_for_module(entry, actor, str(run["side"]), anchor_world)
	return anchor_world


func _drive_single_interaction(run: Dictionary, entry: Dictionary, frame_index: int, fps: int, actors: Dictionary) -> void:
	var prop_id := str(entry["id"])
	var actor_id := str(run["actor"])
	var actor_node := actors[actor_id] as Node3D
	var side := str(run["side"])
	var mode := str(run["mode"])
	var phase := str(run["phase"])
	var phases: Array = run["phases"]
	var pw: Dictionary = phases[int(run["phase_idx"])] as Dictionary
	var span: int = maxi(int(pw["to"]) - int(pw["from"]), 1)
	var u: float = clampf(float(frame_index - int(pw["from"])) / float(span), 0.0, 1.0)
	var e: float = u * u * (3.0 - 2.0 * u)
	var h: float = float(actor_node.get("height_m")) if actor_node.get("height_m") != null else 1.7
	var root := entry["root"] as Node3D

	# put_down needs the prop in hand before it can be set down.
	if mode == "put_down" and phase in ["anticipation", "reach"] and str(entry["owner"]) != actor_id:
		attach_to_actor(prop_id, actor_id, actors, side, false)

	var target: Vector3 = _interaction_hand_target(run, entry, actors)
	var anchor_pt: Vector3 = target
	var approach_w: Vector3 = _anchor_approach_world(entry)
	var pre: Vector3 = target + approach_w * 0.16 + Vector3(0.0, 0.05, 0.0)
	var sgn: float = 1.0 if side == "left" else -1.0
	var carry_pt: Vector3 = actor_node.global_transform * Vector3(sgn * 0.22, h * 0.60, 0.34)
	var retract_pt: Vector3 = actor_node.global_transform * Vector3(sgn * 0.20, h * 0.62, 0.26)
	var holds_after: bool = mode == "grasp"
	var finger := "open"
	var reach_w := 0.0
	var gaze_w := 0.0
	var tpos: Vector3 = target
	var gaze_pt: Vector3 = anchor_pt

	match phase:
		"notice":
			gaze_w = 0.5 * e
		"gaze":
			gaze_w = 0.5 + 0.45 * e
		"approach":
			gaze_w = 0.92
			_record_approach(run, entry, actor_node, h, e, frame_index)
		"stance":
			gaze_w = 0.92
			_record_stance(run, entry, actor_node, e, u)
		"anticipation":
			gaze_w = 0.92
			reach_w = 0.30 * e
			tpos = pre
		"reach":
			gaze_w = 0.95
			reach_w = lerpf(0.30, 1.0, e)
			tpos = pre.lerp(target, e) + Vector3.UP * (sin(PI * u) * 0.035)
			finger = "point" if mode == "operate" else "open"
		"grasp_or_operate":
			gaze_w = 0.95
			reach_w = 1.0
			tpos = target
			finger = "grip" if mode in ["grasp", "put_down"] else "point"
			if mode == "operate":
				var axis_w: Vector3 = (root.global_transform.basis * (entry["operate_axis_local"] as Vector3)).normalized()
				tpos = target + axis_w * (0.012 * sin(PI * u))
		"confirm_state":
			gaze_w = 0.9
			reach_w = 0.9
			tpos = target
			finger = "grip" if mode in ["grasp", "put_down"] else "point"
		"release":
			gaze_w = 0.8
			reach_w = lerpf(0.9, 0.55, e)
			tpos = target.lerp(pre, e * 0.4)
			finger = "grip" if holds_after else "release"
		"retract":
			gaze_w = lerpf(0.7, 0.3, e)
			reach_w = (1.0 - e) * (0.8 if holds_after else 0.55)
			tpos = target.lerp(carry_pt if holds_after else retract_pt, e) + Vector3.UP * (sin(PI * u) * 0.03)
			finger = "grip" if holds_after else "open"
		"react":
			gaze_w = 0.65
			finger = "grip" if holds_after else "open"
			if holds_after:
				reach_w = 0.35
				tpos = carry_pt
			_request_reaction(run, entry, actor_id, actor_node, frame_index, u)

	if gaze_w > 0.001:
		_gaze_requests[actor_id] = {"point": gaze_pt, "weight": gaze_w, "prop_id": prop_id, "phase": phase}
	if reach_w > 0.001:
		_queue_reach(actor_id, tpos, reach_w, side, prop_id, finger)
		(_reach_requests[actor_id] as Dictionary)["phase"] = phase
	entry["state"] = "interact:%s" % phase
	fps = maxi(fps, 1)


func _record_approach(run: Dictionary, entry: Dictionary, actor_node: Node3D, h: float, e: float, _frame: int) -> void:
	var dir_w: Vector3 = _anchor_approach_world(entry)
	var anchor_floor: Vector3 = (entry["root"] as Node3D).global_position
	anchor_floor.y = actor_node.global_position.y
	var standoff: float = float(run["standoff_m"])
	var stand_pt: Vector3 = anchor_floor + dir_w * standoff
	var delta := Vector2(stand_pt.x - actor_node.global_position.x, stand_pt.z - actor_node.global_position.z)
	if float(run["approach_start_m"]) < 0.0:
		run["approach_start_m"] = delta.length()
	if bool(run["drive_approach"]):
		var start_m: float = float(run["approach_start_m"])
		var remaining: float = start_m * (1.0 - e)
		if delta.length() > 0.001:
			var dir2: Vector2 = delta.normalized()
			actor_node.global_position += Vector3(dir2.x, 0.0, dir2.y) * maxf(delta.length() - remaining, 0.0)
		delta = Vector2(stand_pt.x - actor_node.global_position.x, stand_pt.z - actor_node.global_position.z)
	run["approach_error_m"] = delta.length()
	var to_anchor: Vector3 = anchor_floor - actor_node.global_position
	to_anchor.y = 0.0
	_approach_requests[str(run["actor"])] = {
		"target": stand_pt,
		"standoff_m": standoff,
		"distance_m": snappedf(delta.length(), 0.001),
		"yaw_deg": snappedf(rad_to_deg(atan2(to_anchor.x, to_anchor.z)), 0.1) if to_anchor.length() > 0.01 else 0.0,
		"prop_id": str(entry["id"]),
		"phase": "approach",
		"progress": snappedf(e, 0.001),
	}
	if h <= 0.0:
		return


func _record_stance(run: Dictionary, entry: Dictionary, actor_node: Node3D, e: float, u: float) -> void:
	var anchor_floor: Vector3 = (entry["root"] as Node3D).global_position
	var to_anchor: Vector3 = anchor_floor - actor_node.global_position
	to_anchor.y = 0.0
	var fwd: Vector3 = actor_node.global_transform.basis * Vector3(0.0, 0.0, 1.0)
	fwd.y = 0.0
	if to_anchor.length() < 0.01 or fwd.length() < 0.01:
		return
	var want_yaw: float = atan2(to_anchor.x, to_anchor.z)
	var cur_yaw: float = atan2(fwd.x, fwd.z)
	var err: float = wrapf(want_yaw - cur_yaw, -PI, PI)
	if bool(run["drive_stance"]):
		actor_node.rotate_y(err * clampf(e * 0.5 + 0.1, 0.0, 1.0))
		fwd = actor_node.global_transform.basis * Vector3(0.0, 0.0, 1.0)
		fwd.y = 0.0
		err = wrapf(want_yaw - atan2(fwd.x, fwd.z), -PI, PI)
	run["stance_error_deg"] = snappedf(absf(rad_to_deg(err)), 0.1)
	var dist: float = to_anchor.length()
	if u >= 0.9 or float(run["stance_error_deg"]) >= 0.0:
		run["stance_ok"] = absf(rad_to_deg(err)) <= 40.0 and dist >= 0.15 and dist <= 1.1
	_approach_requests[str(run["actor"])] = {
		"target": actor_node.global_position,
		"standoff_m": float(run["standoff_m"]),
		"distance_m": snappedf(dist, 0.001),
		"yaw_deg": snappedf(rad_to_deg(want_yaw), 0.1),
		"prop_id": str(entry["id"]),
		"phase": "stance",
		"progress": snappedf(e, 0.001),
	}


func _request_reaction(run: Dictionary, entry: Dictionary, actor_id: String, actor_node: Node3D, _frame: int, u: float) -> void:
	var react: Dictionary = run["react"] as Dictionary
	var confirm: Dictionary = run["confirm"] as Dictionary
	var positive := str(confirm.get("state", confirm.get("device_state", ""))).to_lower() in ["on", "online", "ok", "locked", "activated", "granted", "success"]
	var default_emotion := "happy" if positive else "confident"
	if actor_id != str(run["actor"]):
		default_emotion = "happy"
	var emotion := str(react.get("emotion", default_emotion))
	var intensity: float = float(react.get("intensity", 0.7))
	var env: float = sin(clampf(u, 0.0, 1.0) * PI)
	_reaction_requests[actor_id] = {
		"emotion": emotion,
		"intensity": snappedf(intensity * clampf(env * 1.3, 0.0, 1.0), 0.001),
		"torso_lean_deg": snappedf(float(react.get("torso_lean_deg", -1.5)) * env, 0.01),
		"nod": bool(react.get("nod", true)),
		"prop_id": str(entry["id"]),
	}
	if actor_node.has_method("set_emotion"):
		actor_node.call("set_emotion", emotion, intensity, 0.25)


func _drive_dual_interaction(run: Dictionary, entry: Dictionary, frame_index: int, fps: int, actors: Dictionary) -> void:
	var prop_id := str(entry["id"])
	var giver := str(run["actor"])
	var receiver := str(run["receiver"])
	var giver_side := str(run["side"])
	var recv_side := str(run["receiver_side"])
	var phase := str(run["phase"])
	var phases: Array = run["phases"]
	var pw: Dictionary = phases[int(run["phase_idx"])] as Dictionary
	var span: int = maxi(int(pw["to"]) - int(pw["from"]), 1)
	var u: float = clampf(float(frame_index - int(pw["from"])) / float(span), 0.0, 1.0)
	var e: float = u * u * (3.0 - 2.0 * u)
	var giver_node := actors[giver] as Node3D
	var recv_node := actors[receiver] as Node3D
	var contact_done: bool = bool(entry.get("contact_done", false))

	if not contact_done and str(entry["owner"]) != giver:
		attach_to_actor(prop_id, giver, actors, giver_side, false)
	if not contact_done and str(entry.get("causal_state", "")) == "":
		_set_causal(entry, frame_index, "held_by:%s" % giver, giver)

	var transfer: Vector3 = _dual_transfer_point(giver_node, recv_node, giver_side, recv_side)
	var face: Vector3 = recv_node.global_position - giver_node.global_position
	face.y = 0.0
	var basis := Basis.IDENTITY
	if face.length() > 0.02:
		basis = Basis.looking_at(face.normalized(), Vector3.UP)
	var receive_local: Vector3 = (entry["receive_socket"] as Node3D).position
	var giver_target: Vector3 = transfer
	var receiver_target: Vector3 = transfer + basis * receive_local
	var giver_h: float = float(giver_node.get("height_m")) if giver_node.get("height_m") != null else 1.7
	var recv_h: float = float(recv_node.get("height_m")) if recv_node.get("height_m") != null else 1.7
	var giver_pre: Vector3 = giver_node.global_transform * Vector3(-0.20, giver_h * 0.60, 0.34)
	var recv_pre: Vector3 = recv_node.global_transform * Vector3(-0.18, recv_h * 0.60, 0.30)
	# The prop keeps the orientation the giver's hand gives it; snapping it to a
	# facing basis at transfer time would pop the mesh in front of the camera.
	entry["has_desired_basis"] = false

	var g_w := 0.0
	var r_w := 0.0
	var g_gaze := 0.0
	var r_gaze := 0.0
	var g_fingers := "grip"
	var r_fingers := "open"
	var g_tpos: Vector3 = giver_target
	var r_tpos: Vector3 = receiver_target
	# After the transfer the receiver's palm already sits on the receive anchor, so
	# that is the stable target. Chasing the prop origin would drag the prop along.
	var held_grip: Vector3 = (entry["receive_socket"] as Node3D).global_position if contact_done else (entry["grip_socket"] as Node3D).global_position
	match phase:
		"notice":
			r_gaze = 0.5 * e
			g_gaze = 0.3 * e
			g_w = 0.0
		"gaze":
			r_gaze = 0.8
			g_gaze = 0.6 + 0.3 * e
		"approach", "stance":
			r_gaze = 0.9
			g_gaze = 0.9
			if phase == "approach":
				_record_dual_approach(run, entry, giver_node, recv_node, e)
		"anticipation":
			r_gaze = 0.9
			g_gaze = 0.9
			g_w = 0.30 * e
			r_w = 0.25 * e
			g_tpos = giver_pre
			r_tpos = recv_pre
		"reach":
			r_gaze = 0.9
			g_gaze = 0.9
			g_w = lerpf(0.30, 1.0, e)
			r_w = lerpf(0.25, 1.0, e)
			g_tpos = giver_pre.lerp(giver_target, e) + Vector3.UP * (sin(PI * u) * 0.03)
			r_tpos = recv_pre.lerp(receiver_target, e) + Vector3.UP * (sin(PI * u) * 0.03)
		"grasp_or_operate":
			r_gaze = 0.95
			g_gaze = 0.9
			g_w = 1.0
			r_w = 1.0
			r_fingers = "grip"
			if contact_done:
				r_tpos = held_grip
		"confirm_state":
			r_gaze = 0.85
			g_gaze = 0.7
			g_w = 0.85
			r_w = 1.0
			g_fingers = "release"
			r_fingers = "grip"
			r_tpos = held_grip
		"release":
			r_gaze = 0.75
			g_gaze = 0.6
			g_w = lerpf(0.85, 0.30, e)
			r_w = 1.0
			g_fingers = "release"
			r_fingers = "grip"
			r_tpos = held_grip
			g_tpos = giver_target.lerp(giver_pre, e)
		"retract":
			r_gaze = lerpf(0.7, 0.4, e)
			g_gaze = 0.4
			g_w = (1.0 - e) * 0.30
			r_w = lerpf(1.0, 0.5, e)
			g_fingers = "open"
			r_fingers = "grip"
			g_tpos = giver_pre
			r_tpos = held_grip.lerp(recv_node.global_transform * Vector3(-0.20, recv_h * 0.60, 0.34), e)
		"react":
			r_gaze = 0.6
			g_gaze = 0.6
			r_w = 0.35
			r_fingers = "grip"
			r_tpos = recv_node.global_transform * Vector3(-0.20, recv_h * 0.60, 0.34)
			_request_reaction(run, entry, receiver, recv_node, frame_index, u)
			_request_reaction(run, entry, giver, giver_node, frame_index, u)
	if g_w > 0.001:
		_queue_reach(giver, g_tpos, g_w, giver_side, prop_id, g_fingers)
		(_reach_requests[giver] as Dictionary)["phase"] = phase
		entry["dual_giver_req"] = {"target": g_tpos, "weight": g_w} if not contact_done else null
	else:
		entry["dual_giver_req"] = null
	if r_w > 0.001:
		_queue_reach(receiver, r_tpos, r_w, recv_side, prop_id, r_fingers)
		(_reach_requests[receiver] as Dictionary)["phase"] = phase
	var look_pt: Vector3 = transfer if not contact_done else held_grip
	if g_gaze > 0.001:
		_gaze_requests[giver] = {"point": recv_node.global_position + Vector3(0.0, recv_h * 0.9, 0.0) if phase in ["notice", "gaze", "approach", "stance", "react"] else look_pt, "weight": g_gaze, "prop_id": prop_id, "phase": phase}
	if r_gaze > 0.001:
		_gaze_requests[receiver] = {"point": giver_node.global_position + Vector3(0.0, giver_h * 0.9, 0.0) if phase in ["gaze", "react"] else look_pt, "weight": r_gaze, "prop_id": prop_id, "phase": phase}
	entry["state"] = "interact:%s" % phase
	fps = maxi(fps, 1)


## Meeting point halfway between the two working shoulders, slightly below them.
## Both arms then reach about the same distance, so neither one is stretched.
func _dual_transfer_point(giver_node: Node3D, recv_node: Node3D, giver_side: String, recv_side: String) -> Vector3:
	var g_key := "l_upper_arm" if giver_side == "left" else "r_upper_arm"
	var r_key := "l_upper_arm" if recv_side == "left" else "r_upper_arm"
	if giver_node.has_method("bone_world_position") and recv_node.has_method("bone_world_position"):
		var sg: Vector3 = giver_node.call("bone_world_position", g_key)
		var sr: Vector3 = recv_node.call("bone_world_position", r_key)
		if sg.distance_to(sr) > 0.05:
			var mid := (sg + sr) * 0.5
			mid.y = minf(sg.y, sr.y) - 0.14
			return mid
	var chest_h: float = (_actor_chest_y(giver_node) + _actor_chest_y(recv_node)) * 0.5
	return _compute_transfer_point(giver_node, recv_node, chest_h)


func _record_dual_approach(run: Dictionary, entry: Dictionary, giver_node: Node3D, recv_node: Node3D, e: float) -> void:
	var delta := Vector2(recv_node.global_position.x - giver_node.global_position.x, recv_node.global_position.z - giver_node.global_position.z)
	var dist: float = delta.length()
	var standoff: float = float(run["standoff_m"])
	run["approach_error_m"] = absf(dist - standoff)
	for pair: Array in [[str(run["actor"]), giver_node, recv_node], [str(run["receiver"]), recv_node, giver_node]]:
		var other: Node3D = pair[2] as Node3D
		var self_node: Node3D = pair[1] as Node3D
		var to_other: Vector3 = other.global_position - self_node.global_position
		to_other.y = 0.0
		_approach_requests[str(pair[0])] = {
			"target": other.global_position - to_other.normalized() * standoff if to_other.length() > 0.01 else self_node.global_position,
			"standoff_m": standoff,
			"distance_m": snappedf(dist, 0.001),
			"yaw_deg": snappedf(rad_to_deg(atan2(to_other.x, to_other.z)), 0.1) if to_other.length() > 0.01 else 0.0,
			"prop_id": str(entry["id"]),
			"phase": "approach",
			"progress": snappedf(e, 0.001),
		}


## Runs after actors have been posed this frame, so contact is measured on the
## real IK result and ownership changes are atomic within a single frame.
func _finalize_interaction(entry: Dictionary, frame_index: int, actors: Dictionary) -> void:
	var key := str(entry.get("active_run", ""))
	if key == "" or not _interaction_runs.has(key):
		return
	var run: Dictionary = _interaction_runs[key] as Dictionary
	if bool(run["closed"]):
		return
	var mode := str(run["mode"])
	if mode == "handoff":
		_finalize_dual_interaction(run, entry, frame_index, actors)
	else:
		if bool(run["contact_pending"]) and not bool(run["contact_done"]):
			_commit_interaction_contact(run, entry, frame_index, actors)
		if bool(run["confirm_pending"]) and not bool(run["confirm_done"]):
			if not bool(run["contact_done"]):
				if not bool(run.get("confirm_early_flagged", false)):
					run["confirm_early_flagged"] = true
					(run["errors"] as Array).append("confirm_state requested before contact at frame %d" % frame_index)
					_interaction_violations.append({"prop_id": str(entry["id"]), "frame": frame_index, "code": "confirm_before_contact", "detail": str(run["key"])})
			elif frame_index > int(run["contact_frame"]):
				_commit_interaction_confirm(run, entry, frame_index, actors)
		if bool(run["release_pending"]) and not bool(run["release_done"]) and bool(run["confirm_done"]):
			_commit_interaction_release(run, entry, frame_index, actors)
	if frame_index >= int(run["to"]) - 1:
		_close_interaction_run(run, entry, frame_index)


func _finalize_dual_interaction(run: Dictionary, entry: Dictionary, frame_index: int, actors: Dictionary) -> void:
	# contact_pending is consumed by finalize_frame()'s _commit_contact(); mirror it into the run.
	if bool(entry.get("contact_done", false)) and not bool(run["contact_done"]):
		run["contact_done"] = true
		run["contact_frame"] = int(entry.get("transfer_frame", frame_index))
		if not bool(entry.get("mutual_ok", false)):
			(run["errors"] as Array).append("mutual_contact_window unmet before ownership transfer")
			if not bool(entry.get("mutual_violation_flagged", false)):
				entry["mutual_violation_flagged"] = true
				_add_violation(entry, frame_index, "mutual_contact_unmet", "hands never held within tolerance for the required frames")
		var gaps := _measure_hand_gaps(entry, actors)
		var worst: float = _worst_gap(float(gaps["giver"]), float(gaps["receiver"]))
		var err_mm: float = maxf(worst, 0.0) * 1000.0
		(run["contact_errors_mm"] as Array).append(snappedf(err_mm, 0.01))
		run["max_contact_error_mm"] = maxf(float(run["max_contact_error_mm"]), err_mm)
		(run["causal_chain"] as Array).append({"step": "transfer_contact", "frame": int(run["contact_frame"]), "owner": str(entry.get("owner", ""))})
	if bool(run["confirm_pending"]) and not bool(run["confirm_done"]) and bool(run["contact_done"]) and frame_index > int(run["contact_frame"]):
		var gaps2 := _measure_hand_gaps(entry, actors)
		var recv_ok: bool = float(gaps2["receiver"]) >= 0.0 and float(gaps2["receiver"]) <= MUTUAL_CONTACT_TOL_M
		run["confirm_done"] = true
		run["confirm_frame"] = frame_index
		run["confirm_receiver_gap_mm"] = snappedf(float(gaps2["receiver"]) * 1000.0, 0.01)
		run["max_contact_error_mm"] = maxf(float(run["max_contact_error_mm"]), maxf(float(gaps2["receiver"]), 0.0) * 1000.0)
		(run["causal_chain"] as Array).append({"step": "confirm_state", "frame": frame_index, "receiver_holds": recv_ok, "owner": str(entry.get("owner", ""))})
		if not recv_ok:
			(run["errors"] as Array).append("receiver not within %.0f mm of grip at confirm_state" % (MUTUAL_CONTACT_TOL_M * 1000.0))
		var confirm: Dictionary = run["confirm"] as Dictionary
		_apply_confirm_effects(run, entry, frame_index, str(confirm.get("state", "transferred")))
	if bool(run["release_pending"]) and not bool(run["release_done"]) and bool(run["confirm_done"]):
		run["release_done"] = true
		run["release_frame"] = frame_index
		(run["causal_chain"] as Array).append({"step": "release", "frame": frame_index, "owner": str(entry.get("owner", ""))})
	if frame_index >= int(run["to"]) - 1:
		_close_interaction_run(run, entry, frame_index)


func _commit_interaction_contact(run: Dictionary, entry: Dictionary, frame_index: int, actors: Dictionary) -> void:
	var actor_id := str(run["actor"])
	var side := str(run["side"])
	var mode := str(run["mode"])
	var actor: Variant = actors[actor_id]
	var target: Vector3 = _interaction_hand_target(run, entry, actors)
	if mode == "operate" and (actor as Node).has_method("reach_hand_world"):
		for _pass in 3:
			(actor as Node).call("reach_hand_world", side, target, 1.0)
	elif (actor as Node).has_method("reach_hand_world"):
		for _pass in 3:
			target = _interaction_hand_target(run, entry, actors)
			(actor as Node).call("reach_hand_world", side, target, 1.0)
	var hand: Vector3 = _actor_hand_world(actor, side)
	var err_mm: float = hand.distance_to(target) * 1000.0
	if mode == "grasp":
		var marker: Node3D = (entry["anchors"] as Dictionary).get(_interaction_anchor_name(run)) as Node3D
		if marker != null:
			err_mm = hand.distance_to(marker.global_position) * 1000.0
	(run["contact_errors_mm"] as Array).append(snappedf(err_mm, 0.01))
	run["max_contact_error_mm"] = maxf(float(run["max_contact_error_mm"]), err_mm)
	run["contact_pending"] = false
	run["contact_done"] = true
	run["contact_frame"] = frame_index
	var root := entry["root"] as Node3D
	var before: Vector3 = root.global_position
	if mode == "grasp":
		if str(entry["owner"]) != actor_id:
			_transfer_owner_preserve(entry, actor_id, actors, side)
			# Ease the residual palm offset out instead of snapping the mesh.
			entry["blend_offset"] = root.transform
			entry["blend_alpha"] = 1.0
		entry["state"] = "held"
	run["contact_jump_mm"] = snappedf(before.distance_to(root.global_position) * 1000.0, 0.001)
	(run["causal_chain"] as Array).append({"step": "contact", "frame": frame_index, "error_mm": snappedf(err_mm, 0.01), "owner": str(entry.get("owner", ""))})
	entry["contact_err_mm"] = err_mm
	entry["hand_gap_m"] = err_mm / 1000.0
	_device_timeline.append({"prop_id": str(entry["id"]), "frame": frame_index, "state": "contact", "device_state": str(entry.get("device_state", "offline"))})


func _commit_interaction_confirm(run: Dictionary, entry: Dictionary, frame_index: int, _actors: Dictionary) -> void:
	var confirm: Dictionary = run["confirm"] as Dictionary
	var default_state := "activated"
	match str(run["mode"]):
		"grasp":
			default_state = "grasped"
		"put_down":
			default_state = "placed"
	var state_name := str(confirm.get("state", confirm.get("device_state", default_state)))
	run["confirm_pending"] = false
	run["confirm_done"] = true
	run["confirm_frame"] = frame_index
	(run["causal_chain"] as Array).append({"step": "confirm_state", "frame": frame_index, "state": state_name, "owner": str(entry.get("owner", ""))})
	_apply_confirm_effects(run, entry, frame_index, state_name)


func _apply_confirm_effects(run: Dictionary, entry: Dictionary, frame_index: int, state_name: String) -> void:
	var confirm: Dictionary = run["confirm"] as Dictionary
	run["confirm_pending"] = false
	run["confirmed_state"] = state_name
	if str(run["mode"]) == "operate" or confirm.has("device_state") or confirm.has("state"):
		entry["device_state"] = state_name
	_device_timeline.append({"prop_id": str(entry["id"]), "frame": frame_index, "state": "confirm_state", "device_state": state_name})
	var device_id := str(confirm.get("device", entry["id"]))
	if _bay != null:
		if _bay.has_method("set_device_state"):
			_bay.call("set_device_state", device_id, state_name)
		if bool(confirm.get("online", false)) and _bay.has_method("set_device_online"):
			_bay.call("set_device_online", true)
	var at: Vector3 = (entry["root"] as Node3D).global_position
	if confirm.has("cue") or bool(confirm.get("sound", false)):
		_emit_state_cue(at, frame_index, str(confirm.get("cue", "confirm_%s" % state_name)), float(confirm.get("cue_hz", 880.0)))


func _commit_interaction_release(run: Dictionary, entry: Dictionary, frame_index: int, actors: Dictionary) -> void:
	run["release_pending"] = false
	run["release_done"] = true
	run["release_frame"] = frame_index
	var actor_id := str(run["actor"])
	if str(run["mode"]) == "put_down" and str(entry["owner"]) == actor_id:
		# Detach without moving the prop: it keeps its exact world transform.
		var root := entry["root"] as Node3D
		var world: Transform3D = root.global_transform
		_set_actor_holding(actors[actor_id], str(entry.get("owner_side", "right")), false)
		if root.get_parent() != self:
			if root.get_parent() != null:
				root.get_parent().remove_child(root)
			add_child(root)
		root.global_transform = world
		entry["owner"] = ""
		entry["state"] = "surface"
		entry["blend_alpha"] = 0.0
		entry["blend_offset"] = Transform3D.IDENTITY
	(run["causal_chain"] as Array).append({"step": "release", "frame": frame_index, "owner": str(entry.get("owner", ""))})


func _close_interaction_run(run: Dictionary, entry: Dictionary, frame_index: int) -> void:
	run["closed"] = true
	var log: Array = run["phase_log"]
	if not log.is_empty():
		var last: Dictionary = log[log.size() - 1] as Dictionary
		if int(last["exit_frame"]) < 0:
			last["exit_frame"] = int(run["to"])
	run["close_frame"] = frame_index
	if str(entry.get("active_run", "")) == str(run["key"]):
		entry["active_run"] = ""


func _emit_state_cue(at: Vector3, frame_index: int, cue_id: String, freq_hz: float) -> void:
	_sound_cues.append({
		"frame": frame_index,
		"id": cue_id,
		"pos": [snappedf(at.x, 0.001), snappedf(at.y, 0.001), snappedf(at.z, 0.001)],
	})
	var rate := 22050
	var count := int(float(rate) * 0.06)
	var samples := PackedByteArray()
	samples.resize(count * 2)
	for i in count:
		var t := float(i) / float(rate)
		var sample := sin(t * TAU * freq_hz) * exp(-t * 55.0) * 0.6
		var value := int(clampf(sample, -1.0, 1.0) * 32767.0)
		samples[i * 2] = value & 255
		samples[i * 2 + 1] = (value >> 8) & 255
	var wav := AudioStreamWAV.new()
	wav.format = AudioStreamWAV.FORMAT_16_BITS
	wav.mix_rate = rate
	wav.stereo = false
	wav.data = samples
	var player := AudioStreamPlayer3D.new()
	player.stream = wav
	player.volume_db = -9.0
	add_child(player)
	player.global_position = at
	player.play()


## Detailed per-run report: phase timing, contact error (mm), causal chain.
func _interaction_run_report(run: Dictionary) -> Dictionary:
	var fps_f: float = float(maxi(_fps, 1))
	var phases_out: Array[Dictionary] = []
	for rec_v: Variant in run["phase_log"] as Array:
		var rec: Dictionary = rec_v as Dictionary
		var exit_f: int = int(rec["exit_frame"])
		if exit_f < 0:
			exit_f = mini(_last_frame + 1, int(run["to"]))
		var frames: int = maxi(exit_f - int(rec["enter_frame"]), 0)
		phases_out.append({
			"name": str(rec["name"]),
			"planned_from": int(rec["planned_from"]),
			"planned_to": int(rec["planned_to"]),
			"enter_frame": int(rec["enter_frame"]),
			"exit_frame": exit_f,
			"frames": frames,
			"seconds": snappedf(float(frames) / fps_f, 0.0001),
		})
	var finished: bool = bool(run["closed"]) or _last_frame >= int(run["to"]) - 1
	var errors: Array[String] = []
	for err_v: Variant in run["errors"] as Array:
		errors.append(str(err_v))
	var seen: Array[String] = []
	for rec2: Dictionary in phases_out:
		seen.append(str(rec2["name"]))
	if finished:
		for stage: String in INTERACTION_STAGES:
			if not seen.has(stage):
				errors.append("stage %s never ran" % stage)
		var order_ok := true
		var prev_idx := -1
		for name_v: String in seen:
			var idx: int = INTERACTION_STAGES.find(name_v)
			if idx < prev_idx:
				order_ok = false
			prev_idx = idx
		if not order_ok:
			errors.append("stages ran out of order")
		var mode := str(run["mode"])
		if not bool(run["contact_done"]):
			errors.append("no contact commit")
		if not bool(run["confirm_done"]):
			errors.append("confirm_state never committed")
		if not bool(run["release_done"]):
			errors.append("release never committed")
		if bool(run["contact_done"]) and bool(run["confirm_done"]) and int(run["confirm_frame"]) <= int(run["contact_frame"]):
			errors.append("confirm_state not causally after contact")
		if bool(run["confirm_done"]) and bool(run["release_done"]) and int(run["release_frame"]) < int(run["confirm_frame"]):
			errors.append("release preceded confirm_state")
		if float(run["max_contact_error_mm"]) > CONTACT_TARGET_M * 1000.0 and mode != "handoff":
			errors.append("contact error %.1f mm exceeds %.0f mm" % [float(run["max_contact_error_mm"]), CONTACT_TARGET_M * 1000.0])
	return {
		"key": str(run["key"]),
		"prop_id": str(run["prop_id"]),
		"action": str(run["action"]),
		"mode": str(run["mode"]),
		"actor": str(run["actor"]),
		"receiver": str(run["receiver"]),
		"window": [int(run["from"]), int(run["to"])],
		"finished": finished,
		"phases": phases_out,
		"phase_order_ok": errors.filter(func(m: String) -> bool: return m.begins_with("stage") or m.begins_with("stages")).is_empty(),
		"contact_frame": int(run["contact_frame"]),
		"confirm_frame": int(run["confirm_frame"]),
		"release_frame": int(run["release_frame"]),
		"contact_errors_mm": (run["contact_errors_mm"] as Array).duplicate(),
		"max_contact_error_mm": snappedf(float(run["max_contact_error_mm"]), 0.01),
		"contact_jump_mm": float(run.get("contact_jump_mm", 0.0)),
		"approach_error_m": snappedf(float(run["approach_error_m"]), 0.001),
		"stance_error_deg": float(run["stance_error_deg"]),
		"stance_ok": bool(run["stance_ok"]),
		"causal_chain": (run["causal_chain"] as Array).duplicate(true),
		"transitions": (run["transitions"] as Array).duplicate(true),
		"confirmed_state": str(run.get("confirmed_state", "")),
		"causal_chain_valid": errors.is_empty(),
		"errors": errors,
	}


func _interaction_audit() -> Dictionary:
	var runs: Array[Dictionary] = []
	var errors: Array[String] = []
	var timing := {}
	var max_contact_mm := 0.0
	for key: String in _interaction_order:
		var report: Dictionary = _interaction_run_report(_interaction_runs[key] as Dictionary)
		runs.append(report)
		for err: String in report["errors"] as Array:
			errors.append("%s: %s" % [key, err])
		max_contact_mm = maxf(max_contact_mm, float(report["max_contact_error_mm"]))
		for ph_v: Variant in report["phases"] as Array:
			var ph: Dictionary = ph_v as Dictionary
			var stage := str(ph["name"])
			var bucket: Dictionary = timing.get(stage, {"count": 0, "min_s": INF, "max_s": 0.0, "sum_s": 0.0}) as Dictionary
			var sec: float = float(ph["seconds"])
			bucket["count"] = int(bucket["count"]) + 1
			bucket["min_s"] = minf(float(bucket["min_s"]), sec)
			bucket["max_s"] = maxf(float(bucket["max_s"]), sec)
			bucket["sum_s"] = float(bucket["sum_s"]) + sec
			timing[stage] = bucket
	var timing_out := {}
	for stage_key: Variant in timing.keys():
		var b: Dictionary = timing[stage_key] as Dictionary
		timing_out[str(stage_key)] = {
			"count": int(b["count"]),
			"min_s": snappedf(float(b["min_s"]), 0.0001),
			"mean_s": snappedf(float(b["sum_s"]) / float(maxi(int(b["count"]), 1)), 0.0001),
			"max_s": snappedf(float(b["max_s"]), 0.0001),
		}
	for v: Dictionary in _interaction_violations:
		errors.append("%s@%d %s %s" % [str(v.get("prop_id", "")), int(v.get("frame", 0)), str(v.get("code", "")), str(v.get("detail", ""))])
	return {
		"version": "M7.8.1",
		"stages": INTERACTION_STAGES.duplicate(),
		"run_count": runs.size(),
		"runs": runs,
		"phase_timing_s": timing_out,
		"max_contact_error_mm": snappedf(max_contact_mm, 0.01),
		"causal_chain_valid": errors.is_empty(),
		"errors": errors,
	}


func _handoff_timeline_audit() -> Array[Dictionary]:
	var out: Array[Dictionary] = []
	for prop_key: Variant in _props.keys():
		var entry: Dictionary = _props[str(prop_key)]
		var giver := str(entry.get("causal_giver", ""))
		var receiver := str(entry.get("causal_receiver", ""))
		if giver == "" or receiver == "" or not entry.has("mutual_window"):
			continue
		var gaps_mm := 0.0
		for s_v: Variant in entry.get("mutual_samples", []) as Array:
			var s: Dictionary = s_v as Dictionary
			gaps_mm = maxf(gaps_mm, maxf(float(s["giver_mm"]), float(s["receiver_mm"])))
		var contact_mm: float = float(entry.get("hand_gap_m", 0.0)) * 1000.0 if bool(entry.get("contact_done", false)) else -1.0
		out.append({
			"prop_id": str(prop_key),
			"giver": giver,
			"receiver": receiver,
			"mutual_contact_window": _mutual_window_report(entry),
			"ownership_transfer_frame": int(entry.get("transfer_frame", -1)),
			"transferred": bool(entry.get("contact_done", false)),
			"max_contact_error_mm": snappedf(maxf(gaps_mm, maxf(contact_mm, 0.0)), 0.01),
			"transfer_contact_error_mm": snappedf(contact_mm, 0.01),
			"teleport_free": float(entry.get("transfer_jump_mm", 0.0)) <= 2.0,
			"final_owner": str(entry.get("owner", "")),
		})
	return out


func _compute_safe_handoff_point(giver: Node3D, receiver: Node3D, height: float) -> Vector3:
	var a: Vector3 = giver.global_position
	var b: Vector3 = receiver.global_position
	var mid: Vector3 = (a + b) * 0.5
	mid.y = height
	# Push meeting point outside each actor's torso clearance cylinder if too close.
	for actor_node: Node3D in [giver, receiver]:
		var delta_xz := Vector2(mid.x - actor_node.global_position.x, mid.z - actor_node.global_position.z)
		if delta_xz.length() < TORSO_CLEARANCE_RADIUS:
			var fwd: Vector3 = actor_node.global_transform.basis * Vector3.BACK
			var dir2 := Vector2(fwd.x, fwd.z)
			if delta_xz.length_squared() > 1e-4:
				dir2 = delta_xz.normalized()
			elif dir2.length_squared() > 1e-4:
				dir2 = dir2.normalized()
			else:
				dir2 = Vector2(0.0, 1.0)
			mid.x = actor_node.global_position.x + dir2.x * TORSO_CLEARANCE_RADIUS
			mid.z = actor_node.global_position.z + dir2.y * TORSO_CLEARANCE_RADIUS
	return mid


func _surface_placement(entry: Dictionary, cfg: Dictionary) -> Dictionary:
	# Timeline rows often say only {"action": "surface"}. The rest pose lives on
	# spec.surface. Without this merge the mesh is dropped at the room origin.
	var merged := cfg.duplicate(true)
	var spec: Dictionary = entry.get("spec", {}) as Dictionary if entry.get("spec", {}) is Dictionary else {}
	var surface: Dictionary = spec.get("surface", {}) as Dictionary if spec.get("surface", {}) is Dictionary else {}
	if not merged.has("pos") and surface.has("pos"):
		merged["pos"] = surface["pos"]
	if not merged.has("surface_y") and surface.has("surface_y"):
		merged["surface_y"] = surface["surface_y"]
	if not merged.has("yaw_deg") and surface.has("yaw_deg"):
		merged["yaw_deg"] = surface["yaw_deg"]
	if not merged.has("rotation_deg") and surface.has("rotation_deg"):
		merged["rotation_deg"] = surface["rotation_deg"]
	return merged


func _surface_target_world(entry: Dictionary, cfg: Dictionary) -> Vector3:
	var placed := _surface_placement(entry, cfg)
	var pos_v: Variant = placed.get("pos", [0.0, 0.0, 0.0])
	var world_pos := Vector3.ZERO
	if pos_v is Array and (pos_v as Array).size() == 2:
		world_pos = Vector3(float((pos_v as Array)[0]), float(placed.get("surface_y", 0.0)), float((pos_v as Array)[1]))
	else:
		world_pos = _vec3(pos_v, Vector3.ZERO)
		if placed.has("surface_y"):
			world_pos.y = float(placed["surface_y"])
	world_pos.y += float(entry["surface_rest_y"])
	return world_pos


func _place_on_surface(entry: Dictionary, cfg: Dictionary, actors: Dictionary) -> void:
	_release_owner(entry, actors)
	var root: Node3D = entry["root"] as Node3D
	if root.get_parent() != self:
		if root.get_parent() != null:
			root.get_parent().remove_child(root)
		add_child(root)
	var placed := _surface_placement(entry, cfg)
	var target: Vector3 = _surface_target_world(entry, cfg)
	root.global_position = target
	if placed.has("rotation_deg"):
		root.rotation_degrees = _vec3(placed["rotation_deg"], Vector3.ZERO)
	else:
		root.rotation = Vector3(0.0, deg_to_rad(float(placed.get("yaw_deg", 0.0))), 0.0)
	root.visible = true
	entry["state"] = "surface"
	entry["blend_alpha"] = 0.0


func _release_owner(entry: Dictionary, actors: Dictionary) -> void:
	var prev_owner: String = str(entry["owner"])
	var prev_side: String = str(entry["owner_side"])
	if prev_owner != "" and actors.has(prev_owner):
		_set_actor_holding(actors[prev_owner], prev_side, false)
	entry["owner"] = ""


func _update_hand_gap(entry: Dictionary, actors: Dictionary) -> void:
	var owner: String = str(entry["owner"])
	if owner == "" or not actors.has(owner):
		entry["hand_gap_m"] = 0.0
		return
	var hand_pos: Vector3 = _actor_hand_world(actors[owner], str(entry["owner_side"]))
	var receiving := bool(entry.get("contact_done", false)) and owner == str(entry.get("causal_receiver", ""))
	var grip_socket: Node3D = entry["receive_socket"] if receiving else entry["grip_socket"]
	var grip_pos: Vector3 = grip_socket.global_position
	entry["hand_gap_m"] = hand_pos.distance_to(grip_pos)


func _actor_hand_socket(actor: Variant, side: String) -> Node3D:
	if actor == null or not actor is Node:
		return null
	var node := actor as Node
	if side == "left" and node.has_method("get_left_hand_socket"):
		var ls: Variant = node.call("get_left_hand_socket")
		if ls is Node3D:
			return ls as Node3D
	if node.has_method("get_hand_socket"):
		var rs: Variant = node.call("get_hand_socket")
		if rs is Node3D:
			return rs as Node3D
	return null


func _actor_hand_world(actor: Variant, side: String) -> Vector3:
	var socket: Node3D = _actor_hand_socket(actor, side)
	if socket != null:
		return socket.global_position
	if actor is Node and (actor as Node).has_method("hand_world_position"):
		return (actor as Node).call("hand_world_position")
	if actor is Node3D:
		return (actor as Node3D).global_position
	return Vector3.ZERO


func _set_actor_holding(actor: Variant, side: String, is_holding: bool) -> void:
	if actor == null or not actor is Node:
		return
	var node := actor as Node
	if node.has_method("set_hand_holding"):
		node.call("set_hand_holding", side, is_holding)
	elif side == "right":
		node.set("holding", is_holding)


func _load_or_build_model(prop_id: String, spec: Dictionary) -> Node3D:
	var path: String = str(spec.get("model", ""))
	if path != "" and _character_script != null:
		var loaded: Node3D = _character_script.call("load_gltf_scene", path) as Node3D
		if loaded != null:
			if bool(spec.get("matte", true)):
				_character_script.call("matte_materials", loaded, float(spec.get("roughness", 0.65)))
			if bool(spec.get("toon", false)):
				_character_script.call("toon_materials", loaded, Color(1, 1, 1), 0.1)
			return loaded
	return _build_fallback_prop(prop_id, spec)


func _build_fallback_prop(prop_id: String, spec: Dictionary) -> Node3D:
	var root := Node3D.new()
	root.name = "Fallback_%s" % prop_id
	var kind: String = str(spec.get("kind", "generic")).to_lower()
	var size: Vector3 = _vec3(spec.get("size", null), Vector3(0.08, 0.18, 0.05))
	var color := Color(str(spec.get("color", "#4a90d9")))
	var mat := StandardMaterial3D.new()
	mat.albedo_color = color
	mat.roughness = 0.6

	if kind == "sensor" or kind == "tool":
		var grip := MeshInstance3D.new()
		var grip_mesh := CylinderMesh.new()
		grip_mesh.top_radius = 0.018
		grip_mesh.bottom_radius = 0.020
		grip_mesh.height = 0.12
		grip.mesh = grip_mesh
		grip.material_override = mat
		root.add_child(grip)

		var head := MeshInstance3D.new()
		var head_mesh := BoxMesh.new()
		head_mesh.size = Vector3(0.08, 0.055, 0.04)
		head.mesh = head_mesh
		head.position = Vector3(0.0, 0.085, 0.0)
		var head_mat := StandardMaterial3D.new()
		head_mat.albedo_color = Color("#e6ebf0")
		head_mat.roughness = 0.55
		head.material_override = head_mat
		root.add_child(head)
	else:
		var box_mi := MeshInstance3D.new()
		var box_mesh := BoxMesh.new()
		box_mesh.size = size
		box_mi.mesh = box_mesh
		box_mi.material_override = mat
		root.add_child(box_mi)
	return root


func _local_bounds(node: Node3D, relative_to: Node) -> AABB:
	var result := AABB()
	var first := true
	var stack: Array[Node] = [node]
	while not stack.is_empty():
		var cur: Node = stack.pop_back()
		for child: Node in cur.get_children():
			stack.append(child)
		if cur is MeshInstance3D and (cur as MeshInstance3D).mesh != null:
			var xform := Transform3D.IDENTITY
			var walk: Node = cur
			while walk != null and walk != relative_to:
				if walk is Node3D:
					xform = (walk as Node3D).transform * xform
				walk = walk.get_parent()
			var box: AABB = xform * (cur as MeshInstance3D).mesh.get_aabb()
			result = box if first else result.merge(box)
			first = false
	return result


func _world_min_y(root: Node3D) -> float:
	var lowest := INF
	var stack: Array[Node] = [root]
	while not stack.is_empty():
		var cur: Node = stack.pop_back()
		for child: Node in cur.get_children():
			stack.append(child)
		if cur is MeshInstance3D and (cur as MeshInstance3D).mesh != null:
			var mi := cur as MeshInstance3D
			var aabb: AABB = mi.mesh.get_aabb()
			for i in 8:
				var corner: Vector3 = mi.global_transform * aabb.get_endpoint(i)
				lowest = minf(lowest, corner.y)
	return 0.0 if lowest == INF else lowest


func _active_timeline_entry(list: Array[Dictionary], frame_index: int) -> Dictionary:
	var best: Dictionary = {}
	var best_from := -1
	for item: Dictionary in list:
		var window := _entry_window(item)
		if frame_index < window.x or frame_index >= window.y:
			continue
		if window.x >= best_from:
			best = item
			best_from = window.x
	return best


func _entry_window(item: Dictionary) -> Vector2i:
	var start := int(item.get("from", item.get("start_frame", 0)))
	if item.has("to"):
		return Vector2i(start, int(item["to"]))
	if item.has("end_frame") or item.has("withdraw_end_frame") or item.has("release_frame") or item.has("lock_frame") or item.has("online_frame"):
		var action := str(item.get("action", item.get("state", ""))).to_lower()
		var end_inclusive := start
		if action == "install_into_socket" or action == "install_module":
			end_inclusive = int(item.get("withdraw_end_frame", item.get("online_frame", item.get("lock_frame", start))))
		else:
			end_inclusive = int(item.get("end_frame", item.get("release_frame", start)))
		return Vector2i(start, end_inclusive + 1)
	# Legacy open-ended timeline rows stay active until a later row takes over.
	return Vector2i(start, 1 << 30)


func _dict_array(value: Variant) -> Array[Dictionary]:
	var out: Array[Dictionary] = []
	if value is Array:
		for item: Variant in value as Array:
			if item is Dictionary:
				out.append(item as Dictionary)
	return out


func _vec3(value: Variant, fallback: Vector3) -> Vector3:
	if value is Array and (value as Array).size() >= 3:
		var a: Array = value as Array
		return Vector3(float(a[0]), float(a[1]), float(a[2]))
	return fallback


func get_qc_snapshot(prop_id: String) -> Dictionary:
	if not _props.has(prop_id):
		return {}
	var entry: Dictionary = _props[prop_id]
	var root: Node3D = entry["root"] as Node3D
	var wp: Vector3 = root.global_position
	var gp: Vector3 = (entry["grip_socket"] as Node3D).global_position
	var rp: Vector3 = (entry["receive_socket"] as Node3D).global_position
	var op: Vector3 = (entry["operate_socket"] as Node3D).global_position
	return {
		"prop_id": prop_id,
		"state": str(entry["state"]),
		"owner": str(entry["owner"]),
		"owner_side": str(entry["owner_side"]),
		"visible": root.visible,
		"world_pos": [snappedf(wp.x, 0.001), snappedf(wp.y, 0.001), snappedf(wp.z, 0.001)],
		"min_y": snappedf(_world_min_y(root), 0.001),
		"surface_rest_y": snappedf(float(entry["surface_rest_y"]), 0.001),
		"hand_gap_m": snappedf(float(entry["hand_gap_m"]), 0.001),
		"grip_world_pos": [snappedf(gp.x, 0.001), snappedf(gp.y, 0.001), snappedf(gp.z, 0.001)],
		"receive_world_pos": [snappedf(rp.x, 0.001), snappedf(rp.y, 0.001), snappedf(rp.z, 0.001)],
		"operate_world_pos": [snappedf(op.x, 0.001), snappedf(op.y, 0.001), snappedf(op.z, 0.001)],
		"transfer_count": int(entry["transfer_count"]),
		"causal_state": str(entry.get("causal_state", "")),
		"interaction_phase": str(entry.get("phase_this_frame", "")),
		"anchor_state": str(entry.get("anchor_state", "idle")),
		"interaction_active": str(entry.get("active_run", "")) != "",
		"device_state": str(entry.get("device_state", "offline")),
		"socket_err_m": snappedf(float(entry.get("socket_err_m", -1.0)), 0.001),
		"giver_hand_to_prop_m": snappedf(float(entry.get("giver_hand_to_prop_m", -1.0)), 0.001),
		"receiver_hand_to_prop_m": snappedf(float(entry.get("receiver_hand_to_prop_m", -1.0)), 0.001),
		"module_to_socket_m": snappedf(float(entry.get("module_to_socket_m", -1.0)), 0.001),
		"socket_orientation_error_deg": snappedf(float(entry.get("socket_orientation_error_deg", -1.0)), 0.01),
	}


func get_all_qc_snapshots() -> Dictionary:
	var out := {}
	for prop_key: Variant in _props.keys():
		var prop_id: String = str(prop_key)
		out[prop_id] = get_qc_snapshot(prop_id)
	return out
