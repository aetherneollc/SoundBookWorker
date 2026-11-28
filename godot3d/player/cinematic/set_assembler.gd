class_name CinematicSetAssembler
extends Node3D

## M7 cinematic set assembler. Replaces bay.gd ONLY when production_profile == "cinematic".
##
## Same duck-typed interface main.gd expects from Bay: build(), clamp_camera(), is_camera_clear(),
## set_camera_dof(), update_lighting(), apply_scene_events(), find_nearest_device(),
## get_event_focus_point(), get_obstacle_aabbs(), get_lighting_rig() plus the cinematic additions
## apply_event_lighting(), set_screen_state(), set_alert_state(), get_room_bounds().
##
## Consumes stage3d.json `set`: bounds/room, architecture, modules[], hero_props[], practical_fixtures[],
## foreground_elements[], backdrop, door, window, camera_bounds, lighting_profile.
##
## Everything is built from beveled, vertex-color-AO primitives (merged per material part), optional external
## GLB modules (GLTFDocument) normalized through CinematicMaterialFactory, and MultiMeshInstance3D repeats.
## No Forward+ features: AO is baked into vertex colors, shadows come from the directional key + selective lights.

const FactoryScript := preload("res://player/cinematic/material_factory.gd")
const LightingScript := preload("res://player/lighting_profiles.gd")

const WALL_T := 0.3
const AO_REACH := 0.5
const CORRIDOR_LIGHT_ENERGY := 0.0

const OBSTACLE_KINDS: Array[String] = [
	"console_desk", "medical_bed", "holo_table", "anomaly_core", "pillar_beveled", "crate_beveled", "generic_box",
]
const CEILING_KINDS: Array[String] = ["ceiling_baffle", "light_trough"]
const DEVICE_KINDS := {
	"console_desk": "console",
	"medical_bed": "medical_bed",
	"holo_table": "command_table",
	"anomaly_core": "screen",
}
const KIND_DEFAULT_SIZE := {
	"structural_rib": Vector3(14.0, 3.4, 0.34),
	"bulkhead_wall": Vector3(4.0, 3.4, 0.3),
	"recessed_door": Vector3(1.6, 2.4, 0.4),
	"deck_grate": Vector3(1.8, 0.05, 3.0),
	"ceiling_baffle": Vector3(3.0, 0.55, 2.0),
	"light_trough": Vector3(3.2, 0.3, 0.5),
	"console_desk": Vector3(1.9, 1.05, 0.9),
	"medical_bed": Vector3(0.95, 0.92, 2.1),
	"holo_table": Vector3(1.7, 0.98, 1.7),
	"anomaly_core": Vector3(1.8, 2.7, 1.8),
	"conduit_bundle": Vector3(4.0, 0.35, 0.35),
	"viewport_window": Vector3(8.0, 1.9, 0.4),
	"pillar_beveled": Vector3(0.5, 3.4, 0.5),
	"crate_beveled": Vector3(1.0, 0.8, 0.8),
	"wall_panel_inset": Vector3(1.4, 1.0, 0.08),
	"generic_box": Vector3(1.0, 1.0, 1.0),
}
const PRESET_ALIASES := {
	"day_bay": "cold_industrial",
	"night_alert": "red_alert",
	"storm_exterior": "night_exterior",
	"dim_corridor": "low_key_suspense",
	"med_lab": "soft_dialogue",
}

const BACKDROP_SHADER := """
shader_type spatial;
render_mode unshaded, fog_disabled, cull_disabled;

uniform vec4 top_color : source_color = vec4(0.03, 0.05, 0.08, 1.0);
uniform vec4 horizon_color : source_color = vec4(0.16, 0.23, 0.29, 1.0);
uniform vec4 bottom_color : source_color = vec4(0.08, 0.11, 0.15, 1.0);
uniform float horizon = 0.55;
uniform float star_density = 0.004;
uniform sampler2D image_tex : source_color, filter_linear_mipmap, repeat_disable;
uniform bool use_image = false;
uniform float image_gain = 0.85;

void fragment() {
	if (use_image) {
		ALBEDO = texture(image_tex, UV).rgb * image_gain;
	} else {
		float t = clamp(UV.y / horizon, 0.0, 1.0);
		vec3 sky = mix(top_color.rgb, horizon_color.rgb, pow(t, 1.6));
		vec3 ground = mix(horizon_color.rgb, bottom_color.rgb, clamp((UV.y - horizon) / max(1.0 - horizon, 0.001), 0.0, 1.0));
		vec3 c = UV.y < horizon ? sky : ground;
		float h = fract(sin(dot(floor(UV * vec2(1100.0, 480.0)), vec2(12.9898, 78.233))) * 43758.5453);
		float star = step(1.0 - star_density, h) * (1.0 - t) * step(UV.y, horizon);
		ALBEDO = c + vec3(star) * 0.55;
	}
}
"""

# --- Bay-compatible public state (read through Object.get() by main.gd / telemetry) ---
var scene_type := "cinematic_set"
var lighting_profile_name := "cold_industrial"
var room_min := Vector3(-7.0, 0.0, -4.5)
var room_max := Vector3(7.0, 3.4, 4.0)
var door_x := 0.0
var door_width := 1.6
var door_height := 2.4
var corridor_depth := 0.0
var window_x := Vector2(-5.5, 5.5)
var window_y := Vector2(0.95, 3.0)
var camera_min := Vector3(-6.7, 0.3, -4.15)
var camera_max := Vector3(6.7, 3.1, 3.75)
var corridor_camera_max_z := 6.8
var props_loaded := 0
var props_failed := 0
var style_bible: Dictionary = {}

var _factory: FactoryScript
var _lighting_rig: Node3D
var _character_script: Script
var _obstacle_aabbs: Array[AABB] = []
var _doorframe_aabbs: Array[AABB] = []
var _interactive_devices: Array[Dictionary] = []
var _screens: Array[Dictionary] = []
var _rotators: Array[Dictionary] = []
var _fixtures: Array[Dictionary] = []
var _focus_points: Dictionary = {}
var _hero_targets: Array[Vector3] = []
var _accent_target := Vector3.INF
var _mesh_cache: Dictionary = {}
var _glb_cache: Dictionary = {}
var _mat_cache: Dictionary = {}
var _module_count := 0
var _screen_state := "normal"
var _screen_applied := ""
var _alert := false
var _shot_alert := false
var _device_online := false
var _module_slot_state := "empty_offline"
var _has_front_window := false
var _window_rect := Rect2(-5.5, 0.95, 11.0, 2.05)
var _has_door := false
var _dof_enabled := false
var _dof_focus := 2.4
var _dof_blur := 0.08
var _last_time := 0.0
var _set_cfg: Dictionary = {}

# vertex-AO bake state (module-space heights)
var _ao_floor_y := 0.0
var _ao_floor := 0.62
var _ao_ceil_y := 3.4
var _ao_ceil := 0.82
var _ao_reach := AO_REACH


# ======================================================================== configuration

func configure(bible: Dictionary, factory: RefCounted = null) -> void:
	style_bible = bible.duplicate(true)
	if factory != null:
		_factory = factory as FactoryScript
	if _factory == null:
		_factory = FactoryScript.new(style_bible)


func get_factory() -> RefCounted:
	return _factory


func _vec3(value: Variant, fallback: Vector3) -> Vector3:
	if value is Array and (value as Array).size() >= 3:
		var a: Array = value as Array
		return Vector3(float(a[0]), float(a[1]), float(a[2]))
	return fallback


func _dict(value: Variant) -> Dictionary:
	return value as Dictionary if value is Dictionary else {}


func _array(value: Variant) -> Array:
	return value as Array if value is Array else []


# ======================================================================== build

func build(set_cfg: Dictionary, character_script: Script) -> void:
	_character_script = character_script
	_set_cfg = set_cfg
	if _factory == null:
		var bible_v: Variant = set_cfg.get("style_bible", null)
		style_bible = (bible_v as Dictionary).duplicate(true) if bible_v is Dictionary else style_bible
		_factory = FactoryScript.new(style_bible)
	for child: Node in get_children():
		child.queue_free()
	_obstacle_aabbs.clear()
	_doorframe_aabbs.clear()
	_interactive_devices.clear()
	_screens.clear()
	_rotators.clear()
	_fixtures.clear()
	_focus_points.clear()
	_hero_targets.clear()
	_mesh_cache.clear()
	_mat_cache.clear()
	_accent_target = Vector3.INF
	_module_count = 0
	props_loaded = 0
	props_failed = 0

	_parse_bounds(set_cfg)
	var arch: Dictionary = _dict(set_cfg.get("architecture", {}))
	var modules: Array = _array(set_cfg.get("modules", []))
	if modules.is_empty():
		var sm: Variant = set_cfg.get("set_modules", [])
		if sm is Dictionary:
			modules = _array((sm as Dictionary).get("modules", []))
		else:
			modules = _array(sm)

	_has_front_window = false
	for mv: Variant in modules:
		if mv is Dictionary and str((mv as Dictionary).get("kind", "")) == "viewport_window":
			_derive_window_from_module(mv as Dictionary)
	if not _has_front_window:
		var win: Dictionary = _dict(set_cfg.get("window", {}))
		if not win.is_empty() or bool(arch.get("front_window", false)):
			_has_front_window = true
			var wx0: float = float(win.get("x_min", window_x.x))
			var wx1: float = float(win.get("x_max", window_x.y))
			var wy0: float = float(win.get("y_min", window_y.x))
			var wy1: float = float(win.get("y_max", window_y.y))
			_window_rect = Rect2(wx0, wy0, maxf(wx1 - wx0, 0.5), maxf(wy1 - wy0, 0.5))

	_build_shell(arch, bool(arch.get("auto_dress", true)))

	for mv2: Variant in modules:
		if mv2 is Dictionary:
			var mod: Dictionary = mv2 as Dictionary
			_place_module(mod, "module")

	var hero: Array = _array(set_cfg.get("hero_props", []))
	if hero.is_empty():
		hero = _array(set_cfg.get("props", []))
	for hv: Variant in hero:
		if hv is Dictionary:
			var hp: Dictionary = (hv as Dictionary).duplicate(true)
			if not hp.has("kind"):
				hp["kind"] = "generic_box" if str(hp.get("glb", hp.get("model", ""))) == "" else "glb_prop"
			hp["is_hero"] = true
			var holder: Node3D = _place_module(hp, "hero")
			if holder != null:
				var hsize: Vector3 = _vec3(hp.get("size", null), Vector3(0.6, 0.6, 0.6))
				var target: Vector3 = holder.position + Vector3(0.0, hsize.y * 0.6, 0.0)
				_hero_targets.append(target)
				if bool(hp.get("accent", false)) and _accent_target == Vector3.INF:
					_accent_target = target

	for fv: Variant in _array(set_cfg.get("foreground_elements", [])):
		if fv is Dictionary:
			var fe: Dictionary = (fv as Dictionary).duplicate(true)
			if not fe.has("obstacle"):
				fe["obstacle"] = false
			_place_module(fe, "foreground")

	for pv: Variant in _array(set_cfg.get("practical_fixtures", [])):
		if pv is Dictionary:
			_build_fixture(pv as Dictionary)

	_build_backdrop(_dict(set_cfg.get("backdrop", {})))
	if _accent_target == Vector3.INF:
		if _focus_points.has("anomaly"):
			_accent_target = _focus_points["anomaly"] as Vector3
		elif not _hero_targets.is_empty():
			_accent_target = _hero_targets[0]
	_build_lighting(set_cfg)
	_screen_applied = ""
	_apply_alert_visuals()
	_refresh_screens(true)


func _parse_bounds(set_cfg: Dictionary) -> void:
	var bounds: Dictionary = _dict(set_cfg.get("bounds", {}))
	var room: Dictionary = _dict(set_cfg.get("room", {}))
	var src: Dictionary = bounds if not bounds.is_empty() else room
	room_min = _vec3(src.get("min", null), room_min)
	room_max = _vec3(src.get("max", null), room_max)
	var door: Dictionary = _dict(set_cfg.get("door", {}))
	door_x = float(door.get("x", door_x))
	door_width = float(door.get("width", door_width))
	door_height = float(door.get("height", door_height))
	corridor_depth = float(door.get("corridor_depth", 0.0 if door.is_empty() else 3.0))
	_has_door = not door.is_empty() or corridor_depth > 0.1
	var cam: Dictionary = _dict(set_cfg.get("camera_bounds", {}))
	camera_min = _vec3(cam.get("min", null), Vector3(room_min.x + 0.35, 0.25, room_min.z + 0.35))
	camera_max = _vec3(cam.get("max", null), Vector3(room_max.x - 0.35, room_max.y - 0.25, room_max.z - 0.35))
	corridor_camera_max_z = float(cam.get("corridor_max_z", room_max.z + corridor_depth - 0.4))
	var win: Dictionary = _dict(set_cfg.get("window", {}))
	if not win.is_empty():
		window_x = Vector2(float(win.get("x_min", window_x.x)), float(win.get("x_max", window_x.y)))
		window_y = Vector2(float(win.get("y_min", window_y.x)), float(win.get("y_max", window_y.y)))
	_ao_ceil_y = room_max.y


func _derive_window_from_module(m: Dictionary) -> void:
	var size: Vector3 = _vec3(m.get("size", null), KIND_DEFAULT_SIZE["viewport_window"] as Vector3)
	var pos: Vector3 = _vec3(m.get("pos", m.get("position", null)), Vector3((room_min.x + room_max.x) * 0.5, 1.0, room_min.z))
	_has_front_window = true
	_window_rect = Rect2(pos.x - size.x * 0.5, pos.y, size.x, size.y)
	window_x = Vector2(pos.x - size.x * 0.5, pos.x + size.x * 0.5)
	window_y = Vector2(pos.y, pos.y + size.y)


# ======================================================================== public interface (Bay-compatible)

func get_lighting_rig() -> Node3D:
	return _lighting_rig


func get_obstacle_aabbs() -> Array[AABB]:
	var out: Array[AABB] = []
	out.append_array(_obstacle_aabbs)
	return out


func get_room_bounds() -> Dictionary:
	return {
		"min": room_min,
		"max": room_max,
		"camera_min": camera_min,
		"camera_max": camera_max,
		"door_x": door_x,
		"door_width": door_width,
		"door_height": door_height,
		"corridor_depth": corridor_depth,
		"corridor_camera_max_z": corridor_camera_max_z,
	}


func update_lighting(time_sec: float) -> void:
	_last_time = time_sec
	for rot: Dictionary in _rotators:
		var node: Node3D = rot.get("node", null) as Node3D
		if node == null or not is_instance_valid(node):
			continue
		var axis: Vector3 = rot.get("axis", Vector3.UP) as Vector3
		var speed: float = float(rot.get("speed", 0.4)) * (2.2 if _alert else 1.0)
		var base: Basis = rot.get("base", Basis.IDENTITY) as Basis
		node.basis = base * Basis(axis, time_sec * speed + float(rot.get("phase", 0.0)))
	if _alert and _factory != null:
		_factory.set_alert_pulse(0.5 + 0.5 * sin(time_sec * TAU * 1.1))


## DoF is a Forward+/Mobile feature; on gl_compatibility this only records the request.
func set_camera_dof(focus_distance: float, enabled: bool, blur_amount: float = 0.08) -> void:
	_dof_focus = focus_distance
	_dof_enabled = enabled
	_dof_blur = blur_amount
	if _lighting_rig != null:
		LightingScript.set_dof_focus(_lighting_rig, focus_distance, enabled, blur_amount)


## Normal (#44C8E2) vs alert (#EF4237) across anomaly machinery, screens and state practicals.
func set_alert_state(active: bool) -> void:
	if active == _alert:
		return
	_alert = active
	_apply_alert_visuals()


func is_alert_state() -> bool:
	return _alert


## A red_alert shot-lighting preset (or `alert: true`) forces the alert state for the shot, even without an event.
func set_shot_alert(active: bool) -> void:
	_shot_alert = active
	if active:
		set_alert_state(true)
		set_screen_state("alert")


func _apply_alert_visuals() -> void:
	if _factory != null:
		_factory.set_alert_state(_alert)
		if not _alert:
			_factory.set_alert_pulse(0.0)
	if _lighting_rig != null:
		LightingScript.set_practical_alert(_lighting_rig, _alert, 0.0)
	_refresh_screens()


## state: normal | nominal | alert | red_alert | offline | signal_lost | sensor_error | locked_carrier
func set_screen_state(state: String) -> void:
	var mapped: String = "normal"
	match state.to_lower():
		"alert", "red_alert", "critical":
			mapped = "alert"
		"offline", "signal_lost", "sensor_error", "off":
			mapped = "offline"
		_:
			mapped = "normal"
	_screen_state = mapped
	_refresh_screens()


func _refresh_screens(force: bool = false) -> void:
	var effective: String = _screen_state
	if _alert and _screen_state == "normal":
		effective = "alert"
	if effective == _screen_applied and not force:
		return
	_screen_applied = effective
	for entry: Dictionary in _screens:
		var mat: StandardMaterial3D = entry.get("material", null) as StandardMaterial3D
		if mat != null and is_instance_valid(mat):
			_factory.apply_screen_state(mat, effective)


## alert_pulse/storm/signal feed matches LightingProfile.apply_event_feedback; also drives the alert state.
func apply_event_lighting(alert_pulse: float, storm_intensity: float = 0.0, signal_lost: bool = false, time_sec: float = 0.0, event_state: Dictionary = {}) -> void:
	var screen_mode: String = str(event_state.get("screen_mode", "nominal"))
	var active: bool = alert_pulse > 0.04 or screen_mode == "red_alert" or _shot_alert
	set_alert_state(active)
	if signal_lost and screen_mode == "nominal":
		set_screen_state("signal_lost")
	elif active:
		set_screen_state("alert")
	else:
		set_screen_state(screen_mode)
	if _factory != null and active:
		_factory.set_alert_pulse(clampf(alert_pulse, 0.0, 1.0))
	if _lighting_rig != null:
		LightingScript.set_practical_alert(_lighting_rig, active, clampf(alert_pulse, 0.0, 1.0))
		LightingScript.apply_event_feedback(_lighting_rig, alert_pulse, storm_intensity, signal_lost, time_sec, event_state)


## SceneEventController hook (same contract as Bay.apply_scene_events).
func apply_scene_events(state: Dictionary) -> void:
	var pulse: float = clampf(float(state.get("alert_pulse", 0.0)), 0.0, 1.0)
	var mode: String = str(state.get("screen_mode", "nominal"))
	var active: bool = pulse > 0.04 or mode == "red_alert" or _shot_alert
	set_alert_state(active)
	if active:
		set_screen_state("alert")
	elif bool(state.get("signal_lost", false)) and mode == "nominal":
		set_screen_state("signal_lost")
	else:
		set_screen_state(mode)
	if _factory != null and active:
		_factory.set_alert_pulse(pulse)


func set_device_online(online: bool) -> void:
	_device_online = online


func set_module_slot_state(state: String) -> void:
	_module_slot_state = state


func get_event_visual_state() -> Dictionary:
	return {
		"alert": _alert,
		"screen_state": _screen_state,
		"device_online": _device_online,
		"module_slot_state": _module_slot_state,
		"modules": _module_count,
		"state_emissives": _factory.state_emissive_count() if _factory != null else 0,
		"screens": _screens.size(),
	}


func get_event_focus_point(event_type: String) -> Dictionary:
	var key: String = event_type.strip_edges().to_lower()
	var center: Vector3 = (room_min + room_max) * 0.5
	var position: Vector3 = Vector3(center.x, 1.4, center.z)
	var origin: Vector3 = position + Vector3(0.0, 0.2, 2.2)
	match key:
		"array_restore", "anomaly":
			if _focus_points.has("anomaly"):
				position = _focus_points["anomaly"] as Vector3
				origin = Vector3(position.x, 1.6, position.z + 3.0)
		"module_install", "table_impact":
			var tgt: String = "console" if _focus_points.has("console") else ("table" if _focus_points.has("table") else "")
			if tgt != "":
				position = _focus_points[tgt] as Vector3
				origin = position + Vector3(0.42, 0.58, 1.45)
		"door_open", "door_close":
			position = Vector3(door_x, door_height * 0.5, room_max.z - 0.04)
			origin = Vector3(door_x, 1.55, room_max.z - 2.45)
		_:
			pass
	origin.x = clampf(origin.x, room_min.x + 0.7, room_max.x - 0.7)
	origin.y = clampf(origin.y, 1.35, minf(room_max.y - 0.4, 1.9))
	origin.z = clampf(origin.z, room_min.z + 0.75, room_max.z - 0.75)
	var direction: Vector3 = position - origin
	direction = direction.normalized() if direction.length_squared() > 1e-6 else Vector3(0.0, 0.0, -1.0)
	return {"event_type": key, "position": position, "view_origin": origin, "view_direction": direction}


func find_nearest_device(world_pos: Vector3) -> Dictionary:
	var best: Dictionary = {}
	var best_d := 999.0
	for dev: Dictionary in _interactive_devices:
		var anc: Vector3 = dev["interaction_anchor"] as Vector3
		var d: float = Vector2(world_pos.x - anc.x, world_pos.z - anc.z).length()
		if d < best_d:
			best_d = d
			best = dev.duplicate()
			best["distance_m"] = d
	return best


## Keeps a camera inside the room, or inside the doorway corridor.
func clamp_camera(position: Vector3) -> Vector3:
	var p := position
	var half: float = door_width * 0.5 - 0.22
	if corridor_depth > 0.1 and p.z > camera_max.z and absf(p.x - door_x) <= half + 0.4:
		p.x = clampf(p.x, door_x - half, door_x + half)
		p.y = clampf(p.y, camera_min.y, door_height - 0.2)
		p.z = minf(p.z, corridor_camera_max_z)
		return p
	p.x = clampf(p.x, camera_min.x, camera_max.x)
	p.y = clampf(p.y, camera_min.y, camera_max.y)
	p.z = clampf(p.z, camera_min.z, camera_max.z)
	return p


func is_camera_clear(cam_pos: Vector3, look_target: Vector3, wall_margin: float = 0.35) -> bool:
	var in_room: bool = (
		cam_pos.x >= room_min.x + wall_margin and cam_pos.x <= room_max.x - wall_margin
		and cam_pos.y >= room_min.y + 0.2 and cam_pos.y <= room_max.y - 0.2
		and cam_pos.z >= room_min.z + wall_margin and cam_pos.z <= room_max.z - wall_margin
	)
	var in_corridor := false
	if not in_room and corridor_depth > 0.2:
		var half: float = maxf(door_width * 0.5 - wall_margin, 0.1)
		in_corridor = (
			absf(cam_pos.x - door_x) <= half
			and cam_pos.y >= room_min.y + 0.2 and cam_pos.y <= door_height - 0.2
			and cam_pos.z >= room_max.z + wall_margin * 0.5
			and cam_pos.z <= room_max.z + WALL_T + corridor_depth - wall_margin
		)
	if not in_room and not in_corridor:
		return false
	for jamb: AABB in _doorframe_aabbs:
		if jamb.grow(wall_margin).has_point(cam_pos):
			return false
		if _segment_intersects_aabb(cam_pos, look_target, jamb.grow(0.05), 0.15):
			return false
	for obs: AABB in _obstacle_aabbs:
		if obs.grow(0.18).has_point(cam_pos):
			return false
		if _segment_intersects_aabb(cam_pos, look_target, obs, 0.35):
			return false
	return true


func _segment_intersects_aabb(a: Vector3, b: Vector3, box: AABB, end_trim_m: float = 0.0) -> bool:
	var delta: Vector3 = b - a
	var seg_len: float = delta.length()
	if seg_len <= 0.001:
		return box.has_point(a)
	var t_max_limit: float = clampf((seg_len - end_trim_m) / seg_len, 0.0, 1.0)
	if t_max_limit <= 0.01:
		return false
	var t_min := 0.0
	var t_max := t_max_limit
	var lo: Vector3 = box.position
	var hi: Vector3 = box.end
	for axis in 3:
		var orig: float = a[axis]
		var dir: float = delta[axis]
		if absf(dir) < 1e-6:
			if orig < lo[axis] or orig > hi[axis]:
				return false
		else:
			var inv_d: float = 1.0 / dir
			var t1: float = (lo[axis] - orig) * inv_d
			var t2: float = (hi[axis] - orig) * inv_d
			if t1 > t2:
				var tmp: float = t1
				t1 = t2
				t2 = tmp
			t_min = maxf(t_min, t1)
			t_max = minf(t_max, t2)
			if t_min > t_max:
				return false
	return t_max >= 0.0 and t_min <= t_max_limit


# ======================================================================== lighting rig

func _build_lighting(set_cfg: Dictionary) -> void:
	var raw: String = str(set_cfg.get("lighting_profile", "")).strip_edges().to_lower()
	var preset: String = str(PRESET_ALIASES.get(raw, raw))
	if not LightingScript.CINEMATIC_PRESETS.has(preset):
		preset = "red_alert" if raw.contains("alert") else LightingScript.CINEMATIC_DEFAULT_PRESET
	lighting_profile_name = preset
	var spec: Dictionary = {}
	var cfg_overrides: Dictionary = _dict(set_cfg.get("lighting", {}))
	for k: Variant in cfg_overrides.keys():
		if str(k) in ["key", "fill", "rim", "ambient", "fog", "tonemap", "grade", "background_light", "accent_light"]:
			spec[str(k)] = cfg_overrides[k]
	spec["preset"] = preset
	spec["practicals"] = _select_fixtures(LightingScript.CINEMATIC_MAX_PRACTICALS)
	if _accent_target != Vector3.INF:
		spec["accent_target"] = [_accent_target.x, _accent_target.y, _accent_target.z]
	var rig_v: Variant = set_cfg.get("lighting_rig", null)
	if rig_v is Dictionary:
		for k2: Variant in (rig_v as Dictionary).keys():
			spec[str(k2)] = (rig_v as Dictionary)[k2]
	_lighting_rig = LightingScript.apply_shot_rig(self, spec, room_min, room_max, style_bible)


## Picks the practicals nearest the room's z-center first so lit fixtures are spread across the action plane.
func _select_fixtures(limit: int) -> Array:
	var center_z: float = (room_min.z + room_max.z) * 0.5
	var explicit: Array[Dictionary] = []
	var auto: Array[Dictionary] = []
	for fx: Dictionary in _fixtures:
		if bool(fx.get("explicit", false)):
			explicit.append(fx)
		else:
			auto.append(fx)
	auto.sort_custom(func(a: Dictionary, b: Dictionary) -> bool:
		return absf((a["pos"] as Vector3).z - center_z) < absf((b["pos"] as Vector3).z - center_z)
	)
	var out: Array = []
	for fx2: Dictionary in explicit:
		if out.size() >= limit:
			break
		out.append(_fixture_to_spec(fx2))
	for fx3: Dictionary in auto:
		if out.size() >= limit:
			break
		out.append(_fixture_to_spec(fx3))
	return out


func _fixture_to_spec(fx: Dictionary) -> Dictionary:
	var pos: Vector3 = fx["pos"] as Vector3
	var out: Dictionary = {
		"id": str(fx.get("id", "fx")),
		"pos": [pos.x, pos.y, pos.z],
		"kind": str(fx.get("light_kind", "omni")),
		"range": float(fx.get("range", 5.5)),
		"role": str(fx.get("role", "normal")),
		"shadow": bool(fx.get("shadow", false)),
	}
	if fx.has("energy"):
		out["energy"] = float(fx["energy"])
	if fx.has("color"):
		out["color"] = fx["color"]
	if fx.has("dir"):
		var d: Vector3 = fx["dir"] as Vector3
		out["dir"] = [d.x, d.y, d.z]
	if fx.has("angle"):
		out["angle"] = float(fx["angle"])
	return out


# ======================================================================== materials / mesh accumulation

## Environment surfaces cap metallic: gl_compatibility has no reflection probes, so fully metallic
## surfaces would only mirror the dark background color and go black.
func _surface_mat(category: String, ao: bool = true, tone: String = "") -> Material:
	var key: String = "%s|%s|%s" % [category, ao, tone]
	if _mat_cache.has(key):
		return _mat_cache[key] as Material
	var rule: Dictionary = _factory.get_rule(category)
	var opts: Dictionary = {"ao": ao, "metallic": minf(float(rule.get("metallic", 0.0)), 0.28)}
	if tone == "plate" or tone == "wall":
		var mix: float = 0.3 if tone == "plate" else 0.14
		opts["color"] = _factory.palette_color("secondary", Color("#344554")).lerp(_factory.palette_color("neutral_mid", Color("#79858F")), mix)
	_mat_cache[key] = _factory.make_material(category, opts)
	return _mat_cache[key] as Material


func _part_material(part_key: String, main_cat: String) -> Material:
	match part_key:
		"metal":
			if main_cat == "wall":
				return _surface_mat("matte_plastic", true, "wall")
			return _surface_mat(main_cat)
		"plate":
			return _surface_mat("matte_plastic", true, "plate")
		"trim":
			return _surface_mat("bare_metal")
		"dark":
			return _surface_mat("rubber")
		"fabric":
			return _surface_mat("fabric")
		"glass":
			return _surface_mat("glass", false)
		"emissive":
			if not _mat_cache.has("emissive_state"):
				_mat_cache["emissive_state"] = _factory.make_emissive("state", {"energy": 0.95})
			return _mat_cache["emissive_state"] as Material
		"emissive_soft":
			if not _mat_cache.has("emissive_soft"):
				_mat_cache["emissive_soft"] = _factory.make_emissive("state", {"energy": 0.6})
			return _mat_cache["emissive_soft"] as Material
		"emissive_normal":
			if not _mat_cache.has("emissive_normal"):
				_mat_cache["emissive_normal"] = _factory.make_emissive("normal", {"energy": 0.95})
			return _mat_cache["emissive_normal"] as Material
		_:
			return _surface_mat(main_cat)


func _acc(parts: Dictionary, key: String) -> SurfaceTool:
	if not parts.has(key):
		var st := SurfaceTool.new()
		st.begin(Mesh.PRIMITIVE_TRIANGLES)
		parts[key] = st
	return parts[key] as SurfaceTool


func _ao_color(y: float) -> Color:
	var f: float = lerpf(_ao_floor, 1.0, smoothstep(0.0, _ao_reach, y - _ao_floor_y))
	var c: float = lerpf(_ao_ceil, 1.0, smoothstep(0.0, _ao_reach, _ao_ceil_y - y))
	var ao: float = clampf(f * c, 0.5, 1.0)
	return Color(ao, ao, ao, 1.0)


func _emit_tri(st: SurfaceTool, p0: Vector3, p1: Vector3, p2: Vector3, out_dir: Vector3) -> void:
	var n: Vector3 = (p1 - p0).cross(p2 - p0)
	if n.length_squared() < 1e-12:
		return
	var nrm: Vector3 = n.normalized()
	var a: Vector3 = p0
	var b: Vector3 = p1
	var c: Vector3 = p2
	if nrm.dot(out_dir) > 0.0:
		# CCW from outside: swap for Godot's clockwise front faces.
		b = p2
		c = p1
	else:
		nrm = -nrm
	var ax: float = absf(nrm.x)
	var ay: float = absf(nrm.y)
	var az: float = absf(nrm.z)
	for p: Vector3 in [a, b, c]:
		st.set_normal(nrm)
		st.set_color(_ao_color(p.y))
		if ax >= ay and ax >= az:
			st.set_uv(Vector2(p.z, p.y))
		elif ay >= az:
			st.set_uv(Vector2(p.x, p.z))
		else:
			st.set_uv(Vector2(p.x, p.y))
		st.add_vertex(p)


func _emit_quad(st: SurfaceTool, xf: Transform3D, a: Vector3, b: Vector3, c: Vector3, d: Vector3, out_local: Vector3) -> void:
	var pa: Vector3 = xf * a
	var pb: Vector3 = xf * b
	var pc: Vector3 = xf * c
	var pd: Vector3 = xf * d
	var out_dir: Vector3 = xf.basis * out_local
	_emit_tri(st, pa, pb, pc, out_dir)
	_emit_tri(st, pa, pc, pd, out_dir)


## Vertical quad (bl, br, tr, tl) split at the AO band heights so the vertex-color gradient is real.
func _emit_vquad(st: SurfaceTool, xf: Transform3D, bl: Vector3, br: Vector3, tr: Vector3, tl: Vector3, out_local: Vector3, subdiv: bool) -> void:
	if not subdiv:
		_emit_quad(st, xf, bl, br, tr, tl, out_local)
		return
	var y0: float = (xf * bl).y
	var y1: float = (xf * tl).y
	var span: float = y1 - y0
	if span < 0.2:
		_emit_quad(st, xf, bl, br, tr, tl, out_local)
		return
	var ts: Array[float] = [0.0]
	var levels: Array[float] = []
	for f: float in [0.0, 0.33, 0.66, 1.0]:
		levels.append(_ao_floor_y + _ao_reach * f)
		levels.append(_ao_ceil_y - _ao_reach * f)
	levels.sort()
	for y: float in levels:
		var t: float = (y - y0) / span
		if t > 0.02 and t < 0.98 and absf(t - ts[ts.size() - 1]) > 0.01:
			ts.append(t)
	ts.append(1.0)
	for i in range(ts.size() - 1):
		var ta: float = ts[i]
		var tb: float = ts[i + 1]
		_emit_quad(st, xf, bl.lerp(tl, ta), br.lerp(tr, ta), br.lerp(tr, tb), bl.lerp(tl, tb), out_local)


## Beveled box (flat-shaded chamfers catch the rim). bevel < 0.004 emits a plain 6-face box.
func _add_box(parts: Dictionary, key: String, size: Vector3, center: Vector3, bevel: float = 0.02, basis: Basis = Basis.IDENTITY) -> void:
	if size.x <= 0.0005 or size.y <= 0.0005 or size.z <= 0.0005:
		return
	var st: SurfaceTool = _acc(parts, key)
	var h: Vector3 = size * 0.5
	var b: float = clampf(bevel, 0.0, minf(minf(h.x, h.y), h.z) * 0.9)
	var subdiv: bool = absf(basis.y.y) > 0.999
	var xf := Transform3D(basis, center)
	var hi: Vector3 = h - Vector3(b, b, b)
	if b < 0.004:
		hi = h
	for sx: float in [-1.0, 1.0]:
		_emit_vquad(st, xf, Vector3(sx * h.x, -hi.y, -hi.z), Vector3(sx * h.x, -hi.y, hi.z), Vector3(sx * h.x, hi.y, hi.z), Vector3(sx * h.x, hi.y, -hi.z), Vector3(sx, 0.0, 0.0), subdiv)
	for sz: float in [-1.0, 1.0]:
		_emit_vquad(st, xf, Vector3(-hi.x, -hi.y, sz * h.z), Vector3(hi.x, -hi.y, sz * h.z), Vector3(hi.x, hi.y, sz * h.z), Vector3(-hi.x, hi.y, sz * h.z), Vector3(0.0, 0.0, sz), subdiv)
	for sy: float in [-1.0, 1.0]:
		_emit_quad(st, xf, Vector3(-hi.x, sy * h.y, -hi.z), Vector3(hi.x, sy * h.y, -hi.z), Vector3(hi.x, sy * h.y, hi.z), Vector3(-hi.x, sy * h.y, hi.z), Vector3(0.0, sy, 0.0))
	if b < 0.004:
		return
	for sx2: float in [-1.0, 1.0]:
		for sz2: float in [-1.0, 1.0]:
			_emit_vquad(st, xf, Vector3(sx2 * h.x, -hi.y, sz2 * hi.z), Vector3(sx2 * hi.x, -hi.y, sz2 * h.z), Vector3(sx2 * hi.x, hi.y, sz2 * h.z), Vector3(sx2 * h.x, hi.y, sz2 * hi.z), Vector3(sx2, 0.0, sz2), subdiv)
	for sy2: float in [-1.0, 1.0]:
		for sz3: float in [-1.0, 1.0]:
			_emit_quad(st, xf, Vector3(-hi.x, sy2 * h.y, sz3 * hi.z), Vector3(hi.x, sy2 * h.y, sz3 * hi.z), Vector3(hi.x, sy2 * hi.y, sz3 * h.z), Vector3(-hi.x, sy2 * hi.y, sz3 * h.z), Vector3(0.0, sy2, sz3))
		for sx3: float in [-1.0, 1.0]:
			_emit_quad(st, xf, Vector3(sx3 * hi.x, sy2 * h.y, -hi.z), Vector3(sx3 * hi.x, sy2 * h.y, hi.z), Vector3(sx3 * h.x, sy2 * hi.y, hi.z), Vector3(sx3 * h.x, sy2 * hi.y, -hi.z), Vector3(sx3, sy2, 0.0))
	for cx: float in [-1.0, 1.0]:
		for cy: float in [-1.0, 1.0]:
			for cz: float in [-1.0, 1.0]:
				_emit_tri(st, xf * Vector3(cx * h.x, cy * hi.y, cz * hi.z), xf * Vector3(cx * hi.x, cy * h.y, cz * hi.z), xf * Vector3(cx * hi.x, cy * hi.y, cz * h.z), xf.basis * Vector3(cx, cy, cz))


## Flat-shaded cylinder along local Y (use `basis` to lay it along X / Z).
func _add_cylinder(parts: Dictionary, key: String, radius: float, height: float, center: Vector3, segments: int = 12, basis: Basis = Basis.IDENTITY) -> void:
	var st: SurfaceTool = _acc(parts, key)
	var xf := Transform3D(basis, center)
	var subdiv: bool = absf(basis.y.y) > 0.999
	var hh: float = height * 0.5
	for i in range(segments):
		var a0: float = TAU * float(i) / float(segments)
		var a1: float = TAU * float(i + 1) / float(segments)
		var p0 := Vector3(cos(a0) * radius, -hh, sin(a0) * radius)
		var p1 := Vector3(cos(a1) * radius, -hh, sin(a1) * radius)
		var mid: float = (a0 + a1) * 0.5
		var out := Vector3(cos(mid), 0.0, sin(mid))
		_emit_vquad(st, xf, p0, p1, Vector3(p1.x, hh, p1.z), Vector3(p0.x, hh, p0.z), out, subdiv)
		_emit_tri(st, xf * Vector3(0.0, hh, 0.0), xf * Vector3(p0.x, hh, p0.z), xf * Vector3(p1.x, hh, p1.z), basis * Vector3.UP)
		_emit_tri(st, xf * Vector3(0.0, -hh, 0.0), xf * p0, xf * p1, basis * Vector3.DOWN)


## Low-poly faceted sphere (octahedron subdivided once).
func _add_gem(parts: Dictionary, key: String, radius: float, center: Vector3) -> void:
	var st: SurfaceTool = _acc(parts, key)
	var v: Array[Vector3] = [Vector3.RIGHT, Vector3.LEFT, Vector3.UP, Vector3.DOWN, Vector3.BACK, Vector3.FORWARD]
	var faces: Array[Vector3i] = [
		Vector3i(0, 2, 4), Vector3i(4, 2, 1), Vector3i(1, 2, 5), Vector3i(5, 2, 0),
		Vector3i(4, 3, 0), Vector3i(1, 3, 4), Vector3i(5, 3, 1), Vector3i(0, 3, 5),
	]
	for f: Vector3i in faces:
		var a: Vector3 = v[f.x]
		var b: Vector3 = v[f.y]
		var c: Vector3 = v[f.z]
		var ab: Vector3 = ((a + b) * 0.5).normalized()
		var bc: Vector3 = ((b + c) * 0.5).normalized()
		var ca: Vector3 = ((c + a) * 0.5).normalized()
		_gem_tri(st, center, radius, a, ab, ca)
		_gem_tri(st, center, radius, ab, b, bc)
		_gem_tri(st, center, radius, ca, bc, c)
		_gem_tri(st, center, radius, ab, bc, ca)


func _gem_tri(st: SurfaceTool, center: Vector3, radius: float, a: Vector3, b: Vector3, c: Vector3) -> void:
	var centroid: Vector3 = (a + b + c) / 3.0
	_emit_tri(st, center + a * radius, center + b * radius, center + c * radius, centroid)


## Flat reveal + inset panel on an axis-aligned face (reads as a recessed, framed panel).
func _add_inset_panel(parts: Dictionary, center: Vector3, normal: Vector3, w: float, h: float, panel_key: String = "plate") -> void:
	var n: Vector3 = normal.normalized()
	var reveal_depth := 0.014
	var panel_depth := 0.026
	var reveal_size: Vector3
	var panel_size: Vector3
	if absf(n.z) > 0.5:
		reveal_size = Vector3(w + 0.05, h + 0.05, reveal_depth)
		panel_size = Vector3(w, h, panel_depth)
	elif absf(n.x) > 0.5:
		reveal_size = Vector3(reveal_depth, h + 0.05, w + 0.05)
		panel_size = Vector3(panel_depth, h, w)
	else:
		reveal_size = Vector3(w + 0.05, reveal_depth, h + 0.05)
		panel_size = Vector3(w, panel_depth, h)
	_add_box(parts, "dark", reveal_size, center + n * reveal_depth * 0.5, 0.0)
	_add_box(parts, panel_key, panel_size, center + n * panel_depth * 0.5, 0.008)


func _commit_parts(parts: Dictionary, parent: Node3D, main_cat: String, label: String, xforms: Array[Transform3D], shadows: bool = true) -> void:
	for key_v: Variant in parts.keys():
		var part_key: String = str(key_v)
		var st: SurfaceTool = parts[key_v] as SurfaceTool
		var mesh: ArrayMesh = st.commit()
		if mesh == null or mesh.get_surface_count() == 0:
			continue
		var is_emissive: bool = part_key.begins_with("emissive") or part_key == "screen"
		var mat: Material = _part_material(part_key, main_cat)
		var shadow_mode: GeometryInstance3D.ShadowCastingSetting = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF if (is_emissive or not shadows) else GeometryInstance3D.SHADOW_CASTING_SETTING_ON
		if xforms.is_empty():
			var mi := MeshInstance3D.new()
			mi.name = "%s_%s" % [label, part_key]
			mi.mesh = mesh
			mi.material_override = mat
			mi.cast_shadow = shadow_mode
			parent.add_child(mi)
		else:
			var mm := MultiMesh.new()
			mm.transform_format = MultiMesh.TRANSFORM_3D
			mm.mesh = mesh
			mm.instance_count = xforms.size()
			for i in range(xforms.size()):
				mm.set_instance_transform(i, xforms[i])
			var mmi := MultiMeshInstance3D.new()
			mmi.name = "%s_%s_x%d" % [label, part_key, xforms.size()]
			mmi.multimesh = mm
			mmi.material_override = mat
			mmi.cast_shadow = shadow_mode
			parent.add_child(mmi)


func _set_ao_for(base_y: float, floor_ao: float = 0.62, ceil_ao: float = 0.82) -> void:
	_ao_floor_y = room_min.y - base_y
	_ao_ceil_y = room_max.y - base_y
	_ao_floor = floor_ao
	_ao_ceil = ceil_ao
	_ao_reach = AO_REACH


# ======================================================================== shell (floor / walls / ceiling / corridor)

func _wall_module(label: String, pos: Vector3, yaw_deg: float, width: float, height: float, opening: Dictionary = {}) -> void:
	var m: Dictionary = {
		"kind": "bulkhead_wall",
		"id": label,
		"pos": [pos.x, pos.y, pos.z],
		"yaw_deg": yaw_deg,
		"size": [width, height, WALL_T],
		"material": "wall",
		"obstacle": false,
		"shell": true,
	}
	if not opening.is_empty():
		m["opening"] = opening
	_place_module(m, "shell")


func _build_shell(arch: Dictionary, auto_dress: bool) -> void:
	var cx: float = (room_min.x + room_max.x) * 0.5
	var cz: float = (room_min.z + room_max.z) * 0.5
	var w: float = room_max.x - room_min.x
	var d: float = room_max.z - room_min.z
	var h: float = room_max.y - room_min.y
	var stub: float = corridor_depth if _has_door else 0.0

	# --- floor slab + paneling (geometry seams instead of a repeated texture) ---
	var floor_parts: Dictionary = {}
	_set_ao_for(0.0, 1.0, 1.0)
	var z_lo: float = room_min.z - WALL_T
	var z_hi: float = room_max.z + WALL_T + stub
	_add_box(floor_parts, "plate", Vector3(w + WALL_T * 2.0, 0.3, z_hi - z_lo), Vector3(cx, room_min.y - 0.005 - 0.15, (z_lo + z_hi) * 0.5), 0.0)
	var floor_node := Node3D.new()
	floor_node.name = "Floor"
	add_child(floor_node)
	_commit_parts(floor_parts, floor_node, "matte_plastic", "slab", [], false)
	var cols: int = maxi(int(round(w / 2.2)), 2)
	var rows: int = maxi(int(round(d / 2.6)), 2)
	var pw: float = w / float(cols)
	var pd: float = d / float(rows)
	var panels_a: Array[Transform3D] = []
	var panels_b: Array[Transform3D] = []
	for ix in range(cols):
		for iz in range(rows):
			var t := Transform3D(Basis.IDENTITY, Vector3(room_min.x + pw * (float(ix) + 0.5), room_min.y, room_min.z + pd * (float(iz) + 0.5)))
			if (ix + iz) % 2 == 0:
				panels_a.append(t)
			else:
				panels_b.append(t)
	var panel_parts_a: Dictionary = {}
	var panel_parts_b: Dictionary = {}
	_set_ao_for(0.0, 1.0, 1.0)
	_add_box(panel_parts_a, "metal", Vector3(pw - 0.05, 0.009, pd - 0.05), Vector3(0.0, 0.0005, 0.0), 0.003)
	_add_box(panel_parts_b, "plate", Vector3(pw - 0.05, 0.009, pd - 0.05), Vector3(0.0, 0.0005, 0.0), 0.003)
	_commit_parts(panel_parts_a, floor_node, "painted_metal", "panelsA", panels_a, false)
	_commit_parts(panel_parts_b, floor_node, "matte_plastic", "panelsB", panels_b, false)

	# --- walls as bulkhead_wall modules ---
	var back_opening: Dictionary = {}
	if _has_door:
		# The back wall faces -Z (yaw 180), so its local +X is world -X.
		back_opening = {"x": -(door_x - cx), "w": door_width, "y0": 0.0, "y1": door_height}
	var front_opening: Dictionary = {}
	if _has_front_window:
		front_opening = {"x": _window_rect.position.x + _window_rect.size.x * 0.5 - cx, "w": _window_rect.size.x, "y0": _window_rect.position.y, "y1": _window_rect.position.y + _window_rect.size.y}
	var total_z: float = d + WALL_T * 2.0
	_wall_module("WallLeft", Vector3(room_min.x - WALL_T * 0.5, room_min.y, cz), 90.0, total_z, h)
	_wall_module("WallRight", Vector3(room_max.x + WALL_T * 0.5, room_min.y, cz), -90.0, total_z, h)
	_wall_module("WallFront", Vector3(cx, room_min.y, room_min.z - WALL_T * 0.5), 0.0, w, h, front_opening)
	_wall_module("WallBack", Vector3(cx, room_min.y, room_max.z + WALL_T * 0.5), 180.0, w, h, back_opening)

	# --- ceiling slab ---
	var ceil_parts: Dictionary = {}
	_set_ao_for(0.0, 1.0, 0.9)
	_add_box(ceil_parts, "metal", Vector3(w + WALL_T * 2.0, 0.3, d + WALL_T * 2.0), Vector3(cx, room_max.y + 0.15, cz), 0.0)
	var ceil_node := Node3D.new()
	ceil_node.name = "Ceiling"
	add_child(ceil_node)
	_commit_parts(ceil_parts, ceil_node, "wall", "slab", [], false)

	if _has_door:
		_build_door_frame_and_corridor()

	if not auto_dress:
		return

	# --- default architectural kit: ribs between light troughs, baffles, conduits, deck grate ---
	var bays: int = clampi(int(round(d / 3.2)), 2, 5)
	var rib_xforms: Array[Dictionary] = []
	for i in range(bays):
		var rz: float = room_min.z + d * (float(i) + 0.5) / float(bays)
		rib_xforms.append({"pos": [cx, room_min.y, rz], "yaw_deg": 0.0})
	_place_module({
		"kind": "structural_rib", "id": "DefaultRibs", "size": [w, h, 0.34],
		"instances": rib_xforms, "material": "painted_metal", "obstacle": false, "shell": true,
	}, "shell")
	for j in range(bays + 1):
		var edge_lo: float = room_min.z if j == 0 else room_min.z + d * float(j) / float(bays)
		var edge_hi: float = room_max.z if j == bays else room_min.z + d * (float(j) + 1.0) / float(bays)
		var bay_z: float = (edge_lo + edge_hi) * 0.5
		if j == bays or j == 0:
			continue
		var kind_for_bay: String = "light_trough" if j % 2 == 1 else "ceiling_baffle"
		if kind_for_bay == "light_trough":
			_place_module({
				"kind": "light_trough", "id": "Trough_%d" % j, "pos": [cx, room_max.y, bay_z],
				"size": [w * 0.46, 0.3, 0.55], "obstacle": false, "shell": true,
			}, "shell")
		else:
			_place_module({
				"kind": "ceiling_baffle", "id": "Baffle_%d" % j, "pos": [cx, room_max.y, bay_z],
				"size": [w * 0.34, 0.55, minf(d / float(bays) - 0.7, 2.4)], "obstacle": false, "shell": true,
			}, "shell")
			_place_module({
				"kind": "conduit_bundle", "id": "Conduit_%d" % j, "pos": [cx - w * 0.3, room_max.y - 0.42, bay_z],
				"size": [w * 0.34, 0.34, 0.34], "obstacle": false, "shell": true,
			}, "shell")
	if _has_door:
		_place_module({
			"kind": "deck_grate", "id": "DoorRunway", "pos": [door_x, room_min.y, room_max.z - 1.7],
			"size": [door_width + 0.5, 0.04, 3.2], "obstacle": false, "shell": true,
		}, "shell")


func _build_door_frame_and_corridor() -> void:
	var holder := Node3D.new()
	holder.name = "DoorFrame"
	add_child(holder)
	var parts: Dictionary = {}
	_set_ao_for(0.0, 0.7, 0.85)
	var zf: float = room_max.z
	var jamb_w := 0.18
	var proud := 0.05
	_add_box(parts, "trim", Vector3(jamb_w, door_height + 0.1, 0.08), Vector3(door_x - door_width * 0.5 - jamb_w * 0.5 + 0.02, (door_height + 0.1) * 0.5, zf - proud * 0.5), 0.02)
	_add_box(parts, "trim", Vector3(jamb_w, door_height + 0.1, 0.08), Vector3(door_x + door_width * 0.5 + jamb_w * 0.5 - 0.02, (door_height + 0.1) * 0.5, zf - proud * 0.5), 0.02)
	_add_box(parts, "trim", Vector3(door_width + jamb_w * 2.0 - 0.04, 0.16, 0.08), Vector3(door_x, door_height + 0.08, zf - proud * 0.5), 0.02)
	_add_box(parts, "emissive_soft", Vector3(0.7, 0.04, 0.02), Vector3(door_x, door_height + 0.2, zf - proud - 0.005), 0.0)
	_commit_parts(parts, holder, "painted_metal", "frame", [])
	# Jamb / lintel colliders for the camera clearance test.
	_doorframe_aabbs.append(AABB(Vector3(door_x - door_width * 0.5 - jamb_w, room_min.y, zf - 0.12), Vector3(jamb_w, door_height, 0.5)))
	_doorframe_aabbs.append(AABB(Vector3(door_x + door_width * 0.5, room_min.y, zf - 0.12), Vector3(jamb_w, door_height, 0.5)))

	# Corridor stub: dark enclosed run so the doorway never opens onto the void.
	var cp: Dictionary = {}
	_set_ao_for(0.0, 0.62, 0.8)
	var depth: float = corridor_depth
	var ch: float = door_height + 0.4
	var cw: float = door_width
	_add_box(cp, "plate", Vector3(cw + 0.6, 0.2, depth + WALL_T), Vector3(door_x, room_min.y - 0.1, zf + (depth + WALL_T) * 0.5), 0.0)
	_add_box(cp, "plate", Vector3(cw + 0.6, 0.2, depth + WALL_T), Vector3(door_x, room_min.y + ch + 0.1, zf + (depth + WALL_T) * 0.5), 0.0)
	_add_box(cp, "metal", Vector3(0.3, ch, depth + WALL_T), Vector3(door_x - cw * 0.5 - 0.15, room_min.y + ch * 0.5, zf + (depth + WALL_T) * 0.5), 0.03)
	_add_box(cp, "metal", Vector3(0.3, ch, depth + WALL_T), Vector3(door_x + cw * 0.5 + 0.15, room_min.y + ch * 0.5, zf + (depth + WALL_T) * 0.5), 0.03)
	_add_box(cp, "dark", Vector3(cw + 0.6, ch, 0.12), Vector3(door_x, room_min.y + ch * 0.5, zf + depth + WALL_T * 0.5 + 0.06), 0.0)
	_add_box(cp, "emissive_soft", Vector3(0.06, 0.03, depth * 0.7), Vector3(door_x, room_min.y + ch - 0.02, zf + depth * 0.5), 0.0)
	var cn := Node3D.new()
	cn.name = "CorridorStub"
	add_child(cn)
	_commit_parts(cp, cn, "painted_metal", "stub", [])


# ======================================================================== module placement

func _resolve_path(raw: String) -> String:
	var p: String = raw.strip_edges().replace("\\", "/")
	if p == "":
		return ""
	if p.begins_with("res://") or p.begins_with("user://") or p.is_absolute_path():
		return p
	var project_dir: String = ProjectSettings.globalize_path("res://").simplify_path()
	for candidate: String in [project_dir.path_join(p), project_dir.get_base_dir().path_join(p)]:
		if FileAccess.file_exists(candidate):
			return candidate.simplify_path()
	return p


func _load_texture(path: String) -> Texture2D:
	var resolved: String = _resolve_path(path)
	if resolved == "" or not FileAccess.file_exists(resolved):
		return null
	var img := Image.new()
	if img.load(resolved) != OK:
		return null
	img.generate_mipmaps()
	return ImageTexture.create_from_image(img)


func _load_glb(path: String) -> Node3D:
	var resolved: String = _resolve_path(path)
	if resolved == "" or not FileAccess.file_exists(resolved):
		return null
	var doc: GLTFDocument
	var state: GLTFState
	if _glb_cache.has(resolved):
		var cached: Dictionary = _glb_cache[resolved] as Dictionary
		doc = cached["doc"] as GLTFDocument
		state = cached["state"] as GLTFState
	else:
		doc = GLTFDocument.new()
		state = GLTFState.new()
		if doc.append_from_file(resolved, state) != OK:
			push_warning("CinematicSetAssembler: GLB load failed: %s" % resolved)
			return null
		_glb_cache[resolved] = {"doc": doc, "state": state}
	var scene: Node = doc.generate_scene(state)
	if scene == null:
		return null
	if scene is Node3D:
		return scene as Node3D
	var wrapper := Node3D.new()
	wrapper.add_child(scene)
	return wrapper


func _collect_aabb(node: Node, xf: Transform3D, acc: Array[AABB]) -> void:
	var local_xf: Transform3D = xf
	if node is Node3D:
		local_xf = xf * (node as Node3D).transform
	if node is MeshInstance3D and (node as MeshInstance3D).mesh != null:
		var box: AABB = local_xf * (node as MeshInstance3D).mesh.get_aabb()
		if acc.is_empty():
			acc.append(box)
		else:
			acc[0] = acc[0].merge(box)
	for child: Node in node.get_children():
		_collect_aabb(child, local_xf, acc)


func _default_pos_for(kind: String, size: Vector3) -> Vector3:
	var cx: float = (room_min.x + room_max.x) * 0.5
	var cz: float = (room_min.z + room_max.z) * 0.5
	if kind in CEILING_KINDS:
		return Vector3(cx, room_max.y, cz)
	return Vector3(cx, room_min.y, cz)


## Builds one module (single holder, or MultiMesh repeats when `instances` is provided).
func _place_module(m: Dictionary, group: String) -> Node3D:
	var kind: String = str(m.get("kind", "crate_beveled")).strip_edges().to_lower()
	var id: String = str(m.get("id", "%s_%d" % [kind, _module_count]))
	_module_count += 1
	var default_size: Vector3 = KIND_DEFAULT_SIZE.get(kind, Vector3(1.0, 1.0, 1.0)) as Vector3
	var size: Vector3 = _vec3(m.get("size", null), default_size)
	var scale_v: Variant = m.get("scale", null)
	if scale_v is float or scale_v is int:
		size *= float(scale_v)
	elif scale_v is Array:
		var sv: Vector3 = _vec3(scale_v, Vector3.ONE)
		size = Vector3(size.x * sv.x, size.y * sv.y, size.z * sv.z)
	var pos: Vector3 = _vec3(m.get("pos", m.get("position", null)), _default_pos_for(kind, size))
	var rot_v: Variant = m.get("rotation_deg", null)
	var yaw: float = float(m.get("yaw_deg", 0.0))
	if rot_v is Array:
		yaw = _vec3(rot_v, Vector3.ZERO).y
	elif rot_v is float or rot_v is int:
		yaw = float(rot_v)
	var main_cat: String = str(m.get("material", "painted_metal"))
	if kind == "bulkhead_wall" and not m.has("material"):
		main_cat = "painted_metal"
	var holder := Node3D.new()
	holder.name = id
	holder.position = pos
	holder.rotation_degrees = Vector3(0.0, yaw, 0.0)
	add_child(holder)

	var glb_path: String = str(m.get("glb", m.get("module_glb", m.get("model", ""))))
	if glb_path != "":
		var scene: Node3D = _load_glb(glb_path)
		if scene != null:
			_factory.normalize_root(scene, main_cat, {})
			var aabbs: Array[AABB] = []
			_collect_aabb(scene, Transform3D.IDENTITY, aabbs)
			if not aabbs.is_empty() and aabbs[0].size.length() > 0.001:
				var box: AABB = aabbs[0]
				var fit: float = 1.0
				if m.has("size"):
					fit = size.y / maxf(box.size.y, 0.001) if str(m.get("fit", "height")) == "height" else minf(size.x / maxf(box.size.x, 0.001), minf(size.y / maxf(box.size.y, 0.001), size.z / maxf(box.size.z, 0.001)))
				scene.scale = Vector3.ONE * fit
				var c: Vector3 = box.get_center()
				scene.position = Vector3(-c.x * fit, -box.position.y * fit, -c.z * fit)
				if m.has("size"):
					size = box.size * fit
				else:
					size = box.size
			holder.add_child(scene)
			props_loaded += 1
			_register_module_logic(m, kind, id, holder, size, group)
			return holder
		props_failed += 1
		if kind == "glb_prop":
			kind = "crate_beveled"

	_set_ao_for(pos.y)
	var parts: Dictionary = {}
	_build_kit(kind, parts, size, m, holder, main_cat)
	var xforms: Array[Transform3D] = []
	var inst: Variant = m.get("instances", null)
	var inst_list: Array = []
	if inst is Array:
		inst_list = inst as Array
	elif inst is Dictionary:
		var idict: Dictionary = inst as Dictionary
		var count: int = clampi(int(idict.get("count", 0)), 0, 512)
		var start: Vector3 = _vec3(idict.get("start", null), pos)
		var step: Vector3 = _vec3(idict.get("step", null), Vector3(0.0, 0.0, 1.0))
		for i in range(count):
			var p: Vector3 = start + step * float(i)
			inst_list.append({"pos": [p.x, p.y, p.z], "yaw_deg": float(idict.get("yaw_deg", 0.0))})
	if not inst_list.is_empty():
		for iv: Variant in inst_list:
			if not iv is Dictionary:
				continue
			var idata: Dictionary = iv as Dictionary
			var ipos: Vector3 = _vec3(idata.get("pos", idata.get("position", null)), pos)
			var iyaw: float = float(idata.get("yaw_deg", yaw))
			var iscale: float = float(idata.get("scale", 1.0))
			xforms.append(Transform3D(Basis(Vector3.UP, deg_to_rad(iyaw)).scaled(Vector3.ONE * iscale), ipos))
		holder.position = Vector3.ZERO
		holder.rotation = Vector3.ZERO
		_set_ao_for(0.0)
	var shadows: bool = bool(m.get("shadows", not (kind == "deck_grate" or kind == "wall_panel_inset")))
	_commit_parts(parts, holder, main_cat, id, xforms, shadows)
	_register_module_logic(m, kind, id, holder, size, group)
	return holder


func _register_module_logic(m: Dictionary, kind: String, id: String, holder: Node3D, size: Vector3, group: String) -> void:
	var is_obstacle_default: bool = kind in OBSTACLE_KINDS and group != "shell"
	var wants_obstacle: bool = bool(m.get("obstacle", is_obstacle_default))
	if wants_obstacle:
		var osize: Vector3 = _vec3(m.get("obstacle_size", null), size)
		_register_box_obstacle(holder.position + Vector3(0.0, osize.y * 0.5, 0.0), osize, holder.rotation.y)
	if DEVICE_KINDS.has(kind):
		_register_device(id, str(DEVICE_KINDS[kind]), holder, size)
	match kind:
		"anomaly_core":
			_focus_points["anomaly"] = holder.position + Vector3(0.0, size.y * 0.5, 0.0)
		"console_desk":
			if not _focus_points.has("console"):
				_focus_points["console"] = holder.position + Vector3(0.0, size.y * 0.9, 0.0)
		"holo_table":
			_focus_points["table"] = holder.position + Vector3(0.0, size.y, 0.0)
		"medical_bed":
			if not _focus_points.has("table"):
				_focus_points["table"] = holder.position + Vector3(0.0, size.y, 0.0)
		_:
			pass
	if group == "hero" and holder.get_node_or_null("ModuleSlot") == null and bool(m.get("module_slot", false)):
		var slot := Node3D.new()
		slot.name = "ModuleSlot"
		slot.position = Vector3(0.0, size.y, 0.0)
		holder.add_child(slot)


func _register_box_obstacle(center: Vector3, size: Vector3, yaw: float) -> void:
	var basis := Basis(Vector3.UP, yaw)
	var lo := Vector3(INF, INF, INF)
	var hi := Vector3(-INF, -INF, -INF)
	for sx: float in [-0.5, 0.5]:
		for sy: float in [-0.5, 0.5]:
			for sz: float in [-0.5, 0.5]:
				var p: Vector3 = center + basis * Vector3(size.x * sx, size.y * sy, size.z * sz)
				lo = Vector3(minf(lo.x, p.x), minf(lo.y, p.y), minf(lo.z, p.z))
				hi = Vector3(maxf(hi.x, p.x), maxf(hi.y, p.y), maxf(hi.z, p.z))
	_obstacle_aabbs.append(AABB(lo, hi - lo))


func _register_device(dev_id: String, kind: String, holder: Node3D, size: Vector3) -> void:
	var xf: Transform3D = holder.transform
	var anchor_local := Vector3(0.0, clampf(size.y * 0.72, 0.86, 1.15), size.z * 0.36)
	var look_local := Vector3(0.0, clampf(size.y * 0.92, 1.05, 1.48), 0.0)
	var stand_local := Vector3(0.0, 0.0, size.z * 0.5 + 0.58)
	if kind == "command_table":
		anchor_local = Vector3(0.0, size.y * 0.96, size.z * 0.42)
		look_local = Vector3(0.0, size.y + 0.12, 0.0)
	_interactive_devices.append({
		"id": dev_id,
		"kind": kind,
		"interaction_anchor": xf * anchor_local,
		"look_target": xf * look_local,
		"stand_point": xf * stand_local,
	})


# ======================================================================== architectural kits (module-local space, origin = base center)

func _build_kit(kind: String, parts: Dictionary, size: Vector3, m: Dictionary, holder: Node3D, main_cat: String) -> bool:
	match kind:
		"structural_rib":
			_kit_rib(parts, size, m)
		"bulkhead_wall":
			_kit_bulkhead(parts, size, m)
		"recessed_door":
			_kit_door(parts, size, m)
		"deck_grate":
			_kit_grate(parts, size)
		"ceiling_baffle":
			_kit_baffle(parts, size)
		"light_trough":
			_kit_trough(parts, size, m, holder)
		"console_desk":
			_kit_console(parts, size, m, holder)
		"medical_bed":
			_kit_bed(parts, size, holder)
		"holo_table":
			_kit_holo_table(parts, size, holder)
		"anomaly_core":
			_kit_anomaly_core(parts, size, m, holder)
		"conduit_bundle":
			_kit_conduit(parts, size)
		"viewport_window":
			_kit_viewport_window(parts, size)
		"pillar_beveled":
			_kit_pillar(parts, size, m)
		"wall_panel_inset":
			_kit_wall_panel(parts, size)
		_:
			_kit_crate(parts, size, m)
	return kind in ["console_desk", "holo_table", "anomaly_core", "medical_bed", "light_trough"]


func _kit_rib(parts: Dictionary, size: Vector3, _m: Dictionary) -> void:
	var w: float = size.x
	var h: float = size.y
	var d: float = size.z
	var col_t := 0.26
	var beam_h := 0.42
	for sx: float in [-1.0, 1.0]:
		_add_box(parts, "metal", Vector3(col_t, h - beam_h, d), Vector3(sx * (w * 0.5 - col_t * 0.5 - 0.02), (h - beam_h) * 0.5, 0.0), 0.04)
		_add_box(parts, "trim", Vector3(0.025, h - beam_h - 0.3, d * 0.5), Vector3(sx * (w * 0.5 - col_t - 0.02 - 0.0125), (h - beam_h) * 0.5 + 0.1, 0.0), 0.0)
		_add_box(parts, "dark", Vector3(col_t + 0.1, 0.14, d + 0.1), Vector3(sx * (w * 0.5 - col_t * 0.5 - 0.02), 0.07, 0.0), 0.02)
		_add_box(parts, "trim", Vector3(col_t + 0.06, 0.05, d + 0.04), Vector3(sx * (w * 0.5 - col_t * 0.5 - 0.02), h - beam_h - 0.03, 0.0), 0.012)
	_add_box(parts, "metal", Vector3(w - 0.04, beam_h, d), Vector3(0.0, h - beam_h * 0.5, 0.0), 0.05)
	_add_box(parts, "trim", Vector3(w - col_t * 2.0 - 0.1, 0.03, d * 0.55), Vector3(0.0, h - beam_h - 0.015, 0.0), 0.0)
	_add_box(parts, "dark", Vector3(w - col_t * 2.0 - 0.3, 0.1, d + 0.02), Vector3(0.0, h - beam_h * 0.5, 0.0), 0.0)


func _kit_pillar(parts: Dictionary, size: Vector3, m: Dictionary) -> void:
	var w: float = size.x
	var h: float = size.y
	var d: float = size.z
	_add_box(parts, "dark", Vector3(w + 0.14, 0.2, d + 0.14), Vector3(0.0, 0.1, 0.0), 0.03)
	_add_box(parts, "metal", Vector3(w, h - 0.4, d), Vector3(0.0, 0.2 + (h - 0.4) * 0.5, 0.0), minf(0.05, w * 0.12))
	_add_box(parts, "trim", Vector3(w + 0.08, 0.1, d + 0.08), Vector3(0.0, h - 0.25, 0.0), 0.02)
	_add_box(parts, "metal", Vector3(w + 0.06, 0.16, d + 0.06), Vector3(0.0, h - 0.08, 0.0), 0.03)
	for sz: float in [-1.0, 1.0]:
		_add_box(parts, "trim", Vector3(0.03, h - 1.0, 0.02), Vector3(0.0, h * 0.5, sz * (d * 0.5 + 0.004)), 0.0)
	if bool(m.get("accent", false)):
		_add_box(parts, "emissive_soft", Vector3(0.025, h * 0.6, 0.02), Vector3(w * 0.5 + 0.006, h * 0.5, 0.0), 0.0)


func _kit_crate(parts: Dictionary, size: Vector3, _m: Dictionary) -> void:
	var w: float = size.x
	var h: float = size.y
	var d: float = size.z
	_add_box(parts, "metal", size, Vector3(0.0, h * 0.5, 0.0), minf(0.06, minf(w, minf(h, d)) * 0.14))
	_add_box(parts, "dark", Vector3(w + 0.02, 0.07, d + 0.02), Vector3(0.0, 0.035, 0.0), 0.012)
	for sx: float in [-1.0, 1.0]:
		for sz: float in [-1.0, 1.0]:
			_add_box(parts, "trim", Vector3(0.07, h * 0.96, 0.07), Vector3(sx * (w * 0.5 - 0.02), h * 0.5, sz * (d * 0.5 - 0.02)), 0.015)
	if w > 0.5 and h > 0.4:
		_add_inset_panel(parts, Vector3(0.0, h * 0.52, d * 0.5), Vector3(0.0, 0.0, 1.0), w * 0.55, h * 0.45)
		_add_inset_panel(parts, Vector3(0.0, h * 0.52, -d * 0.5), Vector3(0.0, 0.0, -1.0), w * 0.55, h * 0.45)
		_add_inset_panel(parts, Vector3(w * 0.5, h * 0.52, 0.0), Vector3(1.0, 0.0, 0.0), d * 0.55, h * 0.45)
		_add_inset_panel(parts, Vector3(-w * 0.5, h * 0.52, 0.0), Vector3(-1.0, 0.0, 0.0), d * 0.55, h * 0.45)


func _kit_wall_panel(parts: Dictionary, size: Vector3) -> void:
	_add_box(parts, "dark", Vector3(size.x + 0.06, size.y + 0.06, size.z * 0.4), Vector3(0.0, size.y * 0.5, size.z * 0.2), 0.0)
	_add_box(parts, "plate", Vector3(size.x, size.y, size.z), Vector3(0.0, size.y * 0.5, size.z * 0.5), 0.015)
	_add_box(parts, "trim", Vector3(size.x * 0.9, 0.025, 0.012), Vector3(0.0, size.y - 0.08, size.z + 0.006), 0.0)
	_add_box(parts, "trim", Vector3(size.x * 0.9, 0.025, 0.012), Vector3(0.0, 0.08, size.z + 0.006), 0.0)


## Wall: slab with its +Z face toward the room, base trim, trim bands, stiffeners and inset panels.
## `opening` {x, w, y0, y1} (module-local x) leaves a hole (door / window).
func _kit_bulkhead(parts: Dictionary, size: Vector3, m: Dictionary) -> void:
	var w: float = size.x
	var h: float = size.y
	var t: float = size.z
	var opening: Dictionary = _dict(m.get("opening", {}))
	var has_open: bool = not opening.is_empty()
	var ox: float = float(opening.get("x", 0.0))
	var ow: float = float(opening.get("w", 0.0))
	var oy0: float = float(opening.get("y0", 0.0))
	var oy1: float = float(opening.get("y1", 0.0))
	if not has_open:
		_add_box(parts, "metal", Vector3(w, h, t), Vector3(0.0, h * 0.5, 0.0), 0.03)
	else:
		var left_w: float = (ox - ow * 0.5) - (-w * 0.5)
		var right_w: float = (w * 0.5) - (ox + ow * 0.5)
		if left_w > 0.01:
			_add_box(parts, "metal", Vector3(left_w, h, t), Vector3(-w * 0.5 + left_w * 0.5, h * 0.5, 0.0), 0.03)
		if right_w > 0.01:
			_add_box(parts, "metal", Vector3(right_w, h, t), Vector3(w * 0.5 - right_w * 0.5, h * 0.5, 0.0), 0.03)
		if h - oy1 > 0.01:
			_add_box(parts, "metal", Vector3(ow, h - oy1, t), Vector3(ox, oy1 + (h - oy1) * 0.5, 0.0), 0.03)
		if oy0 > 0.01:
			_add_box(parts, "metal", Vector3(ow, oy0, t), Vector3(ox, oy0 * 0.5, 0.0), 0.03)
		# dark recess reveal inside the opening so it reads as a deep frame, not a hole in a box.
		_add_box(parts, "dark", Vector3(ow + 0.02, 0.06, t + 0.01), Vector3(ox, oy1 + 0.03, 0.0), 0.0)
	var face_z: float = t * 0.5
	# base plinth + upper cap
	_add_box(parts, "dark", Vector3(w, 0.16, 0.05), Vector3(0.0, 0.08, face_z + 0.025), 0.012)
	_add_box(parts, "trim", Vector3(w, 0.035, 0.03), Vector3(0.0, 0.18, face_z + 0.015), 0.006)
	_add_box(parts, "trim", Vector3(w, 0.05, 0.04), Vector3(0.0, h - 0.18, face_z + 0.02), 0.008)
	_add_box(parts, "dark", Vector3(w, 0.1, 0.05), Vector3(0.0, h - 0.05, face_z + 0.025), 0.01)
	# brushed trim band at hip height
	var band_y: float = clampf(h * 0.32, 0.9, 1.2)
	var cell_w := 1.5
	var cols: int = maxi(int(round(w / cell_w)), 1)
	var step: float = w / float(cols)
	for i in range(cols):
		var cx: float = -w * 0.5 + step * (float(i) + 0.5)
		var cell_lo: float = cx - step * 0.5
		var cell_hi: float = cx + step * 0.5
		var in_open: bool = has_open and cell_hi > ox - ow * 0.5 and cell_lo < ox + ow * 0.5
		if in_open:
			continue
		var pw: float = step - 0.34
		var lower_h: float = band_y - 0.28
		var upper_h: float = h - band_y - 0.62
		if pw > 0.3 and lower_h > 0.3:
			_add_inset_panel(parts, Vector3(cx, 0.26 + lower_h * 0.5, face_z), Vector3(0.0, 0.0, 1.0), pw, lower_h)
		if pw > 0.3 and upper_h > 0.3:
			_add_inset_panel(parts, Vector3(cx, band_y + 0.12 + upper_h * 0.5, face_z), Vector3(0.0, 0.0, 1.0), pw, upper_h)
		if i < cols - 1:
			var sx: float = cx + step * 0.5
			var sx_in_open: bool = has_open and absf(sx - ox) < ow * 0.5 + 0.1
			if not sx_in_open:
				_add_box(parts, "metal", Vector3(0.12, h - 0.2, 0.06), Vector3(sx, h * 0.5, face_z + 0.03), 0.02)
				_add_box(parts, "trim", Vector3(0.025, h - 0.5, 0.012), Vector3(sx, h * 0.5, face_z + 0.066), 0.0)
	var band_segments: Array[Vector2] = []
	if has_open and oy0 < band_y and oy1 > band_y:
		band_segments.append(Vector2(-w * 0.5, ox - ow * 0.5 - 0.05))
		band_segments.append(Vector2(ox + ow * 0.5 + 0.05, w * 0.5))
	else:
		band_segments.append(Vector2(-w * 0.5, w * 0.5))
	for seg: Vector2 in band_segments:
		if seg.y - seg.x > 0.1:
			_add_box(parts, "trim", Vector3(seg.y - seg.x, 0.05, 0.035), Vector3((seg.x + seg.y) * 0.5, band_y, face_z + 0.0175), 0.008)


func _kit_door(parts: Dictionary, size: Vector3, _m: Dictionary) -> void:
	var w: float = size.x
	var h: float = size.y
	var d: float = size.z
	var jamb := 0.18
	for sx: float in [-1.0, 1.0]:
		_add_box(parts, "metal", Vector3(jamb, h, d), Vector3(sx * (w * 0.5 + jamb * 0.5), h * 0.5, 0.0), 0.035)
		_add_box(parts, "trim", Vector3(0.025, h - 0.3, d * 0.6), Vector3(sx * (w * 0.5 + 0.0125), h * 0.5, 0.0), 0.0)
	_add_box(parts, "metal", Vector3(w + jamb * 2.0, 0.28, d), Vector3(0.0, h + 0.14, 0.0), 0.04)
	_add_box(parts, "dark", Vector3(w, h, 0.08), Vector3(0.0, h * 0.5, -d * 0.35), 0.0)
	_add_box(parts, "plate", Vector3(w - 0.12, h - 0.1, 0.07), Vector3(0.0, (h - 0.1) * 0.5 + 0.02, -d * 0.18), 0.02)
	_add_box(parts, "trim", Vector3(0.03, h - 0.4, 0.02), Vector3(0.0, h * 0.5, -d * 0.18 + 0.045), 0.0)
	_add_box(parts, "emissive_soft", Vector3(0.7, 0.04, 0.02), Vector3(0.0, h + 0.3, d * 0.5 - 0.02), 0.0)


func _kit_grate(parts: Dictionary, size: Vector3) -> void:
	var w: float = size.x
	var d: float = size.z
	var bar_h: float = maxf(size.y, 0.03)
	_add_box(parts, "dark", Vector3(w, 0.03, d), Vector3(0.0, -0.005, 0.0), 0.0)
	for sz: float in [-1.0, 1.0]:
		_add_box(parts, "metal", Vector3(w, bar_h, 0.1), Vector3(0.0, bar_h * 0.5, sz * (d * 0.5 - 0.05)), 0.01)
	for sx: float in [-1.0, 1.0]:
		_add_box(parts, "metal", Vector3(0.1, bar_h, d), Vector3(sx * (w * 0.5 - 0.05), bar_h * 0.5, 0.0), 0.01)
	var spacing := 0.1
	var count: int = int((w - 0.3) / spacing)
	for i in range(count):
		var x: float = -w * 0.5 + 0.15 + spacing * float(i) + spacing * 0.5
		_add_box(parts, "trim", Vector3(0.028, bar_h * 0.9, d - 0.2), Vector3(x, bar_h * 0.45, 0.0), 0.0)
	for k in range(int(d / 0.8)):
		var z: float = -d * 0.5 + 0.4 + 0.8 * float(k)
		_add_box(parts, "metal", Vector3(w - 0.2, bar_h * 0.7, 0.03), Vector3(0.0, bar_h * 0.35, z), 0.0)


func _kit_baffle(parts: Dictionary, size: Vector3) -> void:
	# origin = ceiling attach (y = 0); fins hang downward.
	var w: float = size.x
	var h: float = size.y
	var d: float = size.z
	var fins: int = maxi(int(w / 0.34), 3)
	for i in range(fins):
		var x: float = -w * 0.5 + (float(i) + 0.5) * (w / float(fins))
		_add_box(parts, "metal", Vector3(0.035, h, d), Vector3(x, -h * 0.5, 0.0), 0.006, Basis(Vector3.BACK, deg_to_rad(14.0)))
	for sz: float in [-1.0, 1.0]:
		_add_box(parts, "dark", Vector3(w + 0.1, 0.08, 0.1), Vector3(0.0, -0.04, sz * (d * 0.5 - 0.1)), 0.012)
		_add_box(parts, "trim", Vector3(w + 0.1, 0.025, 0.05), Vector3(0.0, -0.095, sz * (d * 0.5 - 0.1)), 0.006)


func _kit_trough(parts: Dictionary, size: Vector3, m: Dictionary, holder: Node3D) -> void:
	# origin = ceiling attach; housing hangs down, diffuser faces the floor.
	var w: float = size.x
	var h: float = size.y
	var d: float = size.z
	_add_box(parts, "metal", Vector3(w, 0.07, d), Vector3(0.0, -0.035, 0.0), 0.02)
	for sz: float in [-1.0, 1.0]:
		_add_box(parts, "metal", Vector3(w, h, 0.06), Vector3(0.0, -h * 0.5, sz * (d * 0.5 - 0.03)), 0.015)
		_add_box(parts, "trim", Vector3(w + 0.02, 0.022, 0.03), Vector3(0.0, -h + 0.011, sz * (d * 0.5 - 0.03)), 0.004)
	for sx: float in [-1.0, 1.0]:
		_add_box(parts, "metal", Vector3(0.07, h, d), Vector3(sx * (w * 0.5 - 0.035), -h * 0.5, 0.0), 0.015)
	_add_box(parts, "emissive", Vector3(w - 0.2, 0.02, d - 0.2), Vector3(0.0, -h + 0.05, 0.0), 0.0)
	_add_box(parts, "dark", Vector3(w - 0.16, 0.02, d - 0.14), Vector3(0.0, -h + 0.075, 0.0), 0.0)
	if bool(m.get("practical", true)) and holder != null:
		var wp: Vector3 = holder.position + Vector3(0.0, -h - 0.25, 0.0)
		_fixtures.append({
			"id": holder.name, "pos": wp, "role": "normal", "range": 6.0, "light_kind": "omni",
			"explicit": bool(m.get("explicit_light", false)),
		})


func _kit_conduit(parts: Dictionary, size: Vector3) -> void:
	var length: float = size.x
	var rot_x := Basis(Vector3.BACK, deg_to_rad(90.0))
	var radii: Array[float] = [0.075, 0.05, 0.05, 0.035]
	var offs: Array[Vector2] = [Vector2(0.0, 0.0), Vector2(0.14, 0.05), Vector2(-0.12, 0.07), Vector2(0.05, -0.12)]
	for i in range(radii.size()):
		_add_cylinder(parts, "metal" if i % 2 == 0 else "trim", radii[i], length, Vector3(0.0, offs[i].y, offs[i].x), 10, rot_x)
	var brackets: int = maxi(int(length / 1.1), 2)
	for k in range(brackets):
		var x: float = -length * 0.5 + length * (float(k) + 0.5) / float(brackets)
		_add_box(parts, "dark", Vector3(0.07, 0.38, 0.4), Vector3(x, 0.0, 0.0), 0.015)
		_add_box(parts, "trim", Vector3(0.075, 0.03, 0.42), Vector3(x, 0.19, 0.0), 0.005)
	_add_box(parts, "emissive_soft", Vector3(length * 0.6, 0.012, 0.012), Vector3(0.0, 0.0, 0.2), 0.0)


func _kit_viewport_window(parts: Dictionary, size: Vector3) -> void:
	# origin = base center on the wall plane; the opening spans y in [0, size.y]
	var w: float = size.x
	var h: float = size.y
	var d: float = size.z
	var fr := 0.2
	_add_box(parts, "metal", Vector3(w + fr * 2.0, fr, d), Vector3(0.0, -fr * 0.5, 0.0), 0.04)
	_add_box(parts, "metal", Vector3(w + fr * 2.0, fr, d), Vector3(0.0, h + fr * 0.5, 0.0), 0.04)
	for sx: float in [-1.0, 1.0]:
		_add_box(parts, "metal", Vector3(fr, h + fr * 2.0, d), Vector3(sx * (w * 0.5 + fr * 0.5), h * 0.5, 0.0), 0.04)
	var mullions: int = maxi(int(w / 2.6), 1)
	for i in range(1, mullions):
		var x: float = -w * 0.5 + w * float(i) / float(mullions)
		_add_box(parts, "trim", Vector3(0.1, h, 0.14), Vector3(x, h * 0.5, 0.0), 0.02)
	_add_box(parts, "plate", Vector3(w + fr * 2.0, 0.06, d + 0.3), Vector3(0.0, 0.03, 0.08), 0.015)
	_add_box(parts, "emissive_soft", Vector3(w * 0.7, 0.02, 0.02), Vector3(0.0, -fr + 0.02, d * 0.5 + 0.004), 0.0)


func _make_screen(parent: Node3D, label: String, size: Vector2, pos: Vector3, rot_deg: Vector3, kind: String) -> void:
	var mesh := QuadMesh.new()
	mesh.size = size
	var mi := MeshInstance3D.new()
	mi.name = label
	mi.mesh = mesh
	var effective: String = _screen_state
	if _alert and _screen_state == "normal":
		effective = "alert"
	var mat: StandardMaterial3D = _factory.make_screen_material(effective, kind)
	mi.material_override = mat
	mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	mi.position = pos
	mi.rotation_degrees = rot_deg
	parent.add_child(mi)
	_screens.append({"material": mat, "kind": kind})


func _kit_console(parts: Dictionary, size: Vector3, m: Dictionary, holder: Node3D) -> void:
	var w: float = size.x
	var h: float = size.y
	var d: float = size.z
	_add_box(parts, "dark", Vector3(w - 0.1, 0.12, d * 0.8), Vector3(0.0, 0.06, -d * 0.05), 0.02)
	_add_box(parts, "metal", Vector3(w, h * 0.7, d * 0.82), Vector3(0.0, 0.12 + h * 0.35, -d * 0.06), 0.045)
	for sx: float in [-1.0, 1.0]:
		_add_inset_panel(parts, Vector3(sx * w * 0.5, h * 0.42, -d * 0.06), Vector3(sx, 0.0, 0.0), d * 0.5, h * 0.35)
	_add_inset_panel(parts, Vector3(0.0, h * 0.4, d * 0.35), Vector3(0.0, 0.0, 1.0), w * 0.78, h * 0.34)
	# slanted work surface
	var tilt := Basis(Vector3.RIGHT, deg_to_rad(-14.0))
	_add_box(parts, "plate", Vector3(w + 0.08, 0.07, d * 0.62), Vector3(0.0, h * 0.78, d * 0.1), 0.02, tilt)
	_add_box(parts, "trim", Vector3(w + 0.1, 0.03, 0.05), Vector3(0.0, h * 0.75, d * 0.42), 0.008, tilt)
	_add_box(parts, "dark", Vector3(w * 0.55, 0.025, d * 0.22), Vector3(0.0, h * 0.82 + 0.01, d * 0.2), 0.006, tilt)
	for i in range(5):
		_add_box(parts, "emissive_soft", Vector3(0.06, 0.012, 0.035), Vector3(-w * 0.34 + 0.11 * float(i), h * 0.83 + 0.012, d * 0.3), 0.0, tilt)
	# raised monitor hood
	_add_box(parts, "metal", Vector3(w * 0.86, 0.5, 0.1), Vector3(0.0, h + 0.28, -d * 0.36), 0.03, Basis(Vector3.RIGHT, deg_to_rad(-10.0)))
	_add_box(parts, "dark", Vector3(0.1, 0.34, 0.12), Vector3(0.0, h + 0.1, -d * 0.4), 0.015)
	if holder != null:
		_make_screen(holder, "ScreenMain", Vector2(w * 0.74, 0.38), Vector3(0.0, h + 0.28, -d * 0.36 + 0.056), Vector3(-10.0, 0.0, 0.0), "console")
		if bool(m.get("side_screen", true)):
			_make_screen(holder, "ScreenSide", Vector2(0.3, 0.2), Vector3(w * 0.34, h * 0.84 + 0.08, d * 0.08), Vector3(-62.0, 0.0, 0.0), "graph")


func _kit_bed(parts: Dictionary, size: Vector3, holder: Node3D) -> void:
	var w: float = size.x
	var h: float = size.y
	var d: float = size.z
	for sx: float in [-1.0, 1.0]:
		for sz: float in [-1.0, 1.0]:
			_add_box(parts, "dark", Vector3(0.1, 0.16, 0.12), Vector3(sx * (w * 0.5 - 0.14), 0.08, sz * (d * 0.5 - 0.22)), 0.02)
	_add_box(parts, "metal", Vector3(w - 0.14, 0.12, d - 0.3), Vector3(0.0, 0.3, 0.0), 0.03)
	_add_box(parts, "trim", Vector3(0.14, 0.34, 0.14), Vector3(0.0, 0.2, 0.0), 0.02)
	_add_box(parts, "plate", Vector3(w - 0.08, 0.1, d - 0.18), Vector3(0.0, h - 0.2, 0.0), 0.035)
	_add_box(parts, "fabric", Vector3(w - 0.16, 0.12, d - 0.5), Vector3(0.0, h - 0.09, 0.05), 0.05)
	_add_box(parts, "fabric", Vector3(w - 0.3, 0.1, 0.34), Vector3(0.0, h + 0.0, -d * 0.5 + 0.34), 0.04, Basis(Vector3.RIGHT, deg_to_rad(-10.0)))
	for sx2: float in [-1.0, 1.0]:
		_add_box(parts, "trim", Vector3(0.035, 0.035, d * 0.62), Vector3(sx2 * (w * 0.5 - 0.02), h - 0.04, 0.1), 0.008)
	_add_box(parts, "metal", Vector3(w - 0.04, 0.5, 0.1), Vector3(0.0, h * 0.5 + 0.1, -d * 0.5 + 0.05), 0.03)
	_add_box(parts, "metal", Vector3(w - 0.04, 0.34, 0.08), Vector3(0.0, h * 0.5 - 0.1, d * 0.5 - 0.04), 0.03)
	_add_box(parts, "trim", Vector3(0.03, 1.1, 0.03), Vector3(w * 0.5 + 0.05, 0.55, -d * 0.5 + 0.2), 0.006)
	_add_box(parts, "dark", Vector3(0.22, 0.26, 0.1), Vector3(w * 0.5 + 0.05, 1.18, -d * 0.5 + 0.2), 0.02)
	_add_box(parts, "emissive_soft", Vector3(0.14, 0.012, 0.012), Vector3(w * 0.5 + 0.05, 0.9, -d * 0.5 + 0.255), 0.0)
	if holder != null:
		_make_screen(holder, "BioMonitor", Vector2(0.18, 0.15), Vector3(w * 0.5 + 0.05, 1.19, -d * 0.5 + 0.255), Vector3.ZERO, "graph")


func _kit_holo_table(parts: Dictionary, size: Vector3, holder: Node3D) -> void:
	var r: float = minf(size.x, size.z) * 0.5
	var h: float = size.y
	_add_cylinder(parts, "dark", r * 0.62, 0.1, Vector3(0.0, 0.05, 0.0), 12)
	_add_cylinder(parts, "metal", r * 0.28, h - 0.38, Vector3(0.0, 0.1 + (h - 0.38) * 0.5, 0.0), 10)
	_add_cylinder(parts, "trim", r * 0.34, 0.05, Vector3(0.0, 0.2, 0.0), 10)
	_add_cylinder(parts, "metal", r, 0.14, Vector3(0.0, h - 0.18, 0.0), 16)
	_add_cylinder(parts, "trim", r * 1.01, 0.03, Vector3(0.0, h - 0.255, 0.0), 16)
	_add_cylinder(parts, "emissive", r * 0.86, 0.012, Vector3(0.0, h - 0.105, 0.0), 16)
	_add_cylinder(parts, "dark", r * 0.78, 0.014, Vector3(0.0, h - 0.098, 0.0), 16)
	_add_gem(parts, "emissive_soft", 0.1, Vector3(0.0, h + 0.18, 0.0))
	if holder != null:
		_fixtures.append({"id": "holo_table_glow", "pos": holder.position + Vector3(0.0, h + 0.3, 0.0), "role": "state", "range": 3.4, "light_kind": "omni", "energy": 0.35, "explicit": false})


func _ring_mesh_parts(radius: float, thickness: float, segments: int) -> Dictionary:
	var rp: Dictionary = {}
	for i in range(segments):
		var a: float = TAU * (float(i) + 0.5) / float(segments)
		var basis := Basis(Vector3.UP, -a)
		var seg_len: float = TAU * radius / float(segments) * 1.02
		_add_box(rp, "emissive", Vector3(seg_len, thickness, thickness * 1.4), basis * Vector3(0.0, 0.0, radius) * 1.0 + Vector3.ZERO, 0.0, basis)
	return rp


func _kit_anomaly_core(parts: Dictionary, size: Vector3, _m: Dictionary, holder: Node3D) -> void:
	var r: float = minf(size.x, size.z) * 0.5
	var h: float = size.y
	_add_cylinder(parts, "dark", r, 0.12, Vector3(0.0, 0.06, 0.0), 16)
	_add_cylinder(parts, "metal", r * 0.86, 0.16, Vector3(0.0, 0.2, 0.0), 16)
	_add_cylinder(parts, "trim", r * 0.9, 0.03, Vector3(0.0, 0.295, 0.0), 16)
	_add_cylinder(parts, "emissive_soft", r * 0.62, 0.014, Vector3(0.0, 0.31, 0.0), 16)
	_add_cylinder(parts, "dark", r * 0.55, 0.016, Vector3(0.0, 0.312, 0.0), 16)
	for i in range(4):
		var a: float = TAU * float(i) / 4.0 + PI * 0.25
		var px: float = cos(a) * r * 0.72
		var pz: float = sin(a) * r * 0.72
		_add_box(parts, "metal", Vector3(0.16, h - 0.5, 0.16), Vector3(px, 0.3 + (h - 0.5) * 0.5, pz), 0.03)
		_add_box(parts, "trim", Vector3(0.05, h - 0.9, 0.02), Vector3(px * 0.985, h * 0.5, pz * 0.985), 0.0, Basis(Vector3.UP, -a))
		_add_box(parts, "dark", Vector3(0.2, 0.1, 0.2), Vector3(px, 0.35, pz), 0.02)
		_add_box(parts, "dark", Vector3(0.2, 0.1, 0.2), Vector3(px, h - 0.2, pz), 0.02)
	_add_cylinder(parts, "metal", r * 0.8, 0.12, Vector3(0.0, h - 0.14, 0.0), 16)
	_add_cylinder(parts, "emissive_soft", r * 0.3, 0.02, Vector3(0.0, h - 0.07, 0.0), 12)
	var core_y: float = h * 0.5 + 0.1
	_add_gem(parts, "emissive", 0.3, Vector3(0.0, core_y, 0.0))
	_add_box(parts, "trim", Vector3(0.1, core_y - 0.4, 0.1), Vector3(0.0, 0.3 + (core_y - 0.4) * 0.5, 0.0), 0.02)
	if holder != null:
		var ring_a := Node3D.new()
		ring_a.name = "CoreRingA"
		ring_a.position = Vector3(0.0, core_y, 0.0)
		holder.add_child(ring_a)
		var ring_b := Node3D.new()
		ring_b.name = "CoreRingB"
		ring_b.position = Vector3(0.0, core_y, 0.0)
		ring_b.rotation_degrees = Vector3(62.0, 0.0, 0.0)
		holder.add_child(ring_b)
		var old_floor: float = _ao_floor_y
		var old_ceil: float = _ao_ceil_y
		_ao_floor_y = -1000.0
		_ao_ceil_y = 1000.0
		var rpa: Dictionary = _ring_mesh_parts(r * 0.52, 0.035, 20)
		var rpb: Dictionary = _ring_mesh_parts(r * 0.4, 0.028, 16)
		var no_xforms: Array[Transform3D] = []
		_commit_parts(rpa, ring_a, "painted_metal", "ringA", no_xforms, false)
		_commit_parts(rpb, ring_b, "painted_metal", "ringB", no_xforms, false)
		_ao_floor_y = old_floor
		_ao_ceil_y = old_ceil
		_rotators.append({"node": ring_a, "axis": Vector3.UP, "speed": 0.55, "phase": 0.0, "base": Basis.IDENTITY})
		_rotators.append({"node": ring_b, "axis": Vector3.UP, "speed": -0.8, "phase": 1.3, "base": Basis(Vector3.RIGHT, deg_to_rad(62.0))})
		_fixtures.append({
			"id": "anomaly_glow", "pos": holder.position + Vector3(0.0, core_y + 0.2, 0.0), "role": "state",
			"range": 5.2, "light_kind": "omni", "energy": 0.55, "explicit": true,
		})


# ======================================================================== practical fixtures (visible + motivated)

func _build_fixture(fx: Dictionary) -> void:
	var id: String = str(fx.get("id", "fixture_%d" % _fixtures.size()))
	var kind: String = str(fx.get("kind", "strip")).to_lower()
	var pos: Vector3 = _vec3(fx.get("pos", fx.get("position", null)), Vector3((room_min.x + room_max.x) * 0.5, room_max.y - 0.2, (room_min.z + room_max.z) * 0.5))
	var default_size: Vector3 = Vector3(1.6, 0.06, 0.2)
	var default_dir: Vector3 = Vector3(0.0, -1.0, 0.0)
	match kind:
		"panel":
			default_size = Vector3(0.5, 0.32, 0.05)
			default_dir = Vector3(0.0, 0.0, 1.0)
		"beacon", "bulb":
			default_size = Vector3(0.2, 0.2, 0.2)
		"spot_can":
			default_size = Vector3(0.26, 0.1, 0.26)
		_:
			pass
	var size: Vector3 = _vec3(fx.get("size", null), default_size)
	var dir: Vector3 = _vec3(fx.get("dir", fx.get("normal", null)), default_dir).normalized()
	var role: String = str(fx.get("role", fx.get("color_role", "state")))
	var holder := Node3D.new()
	holder.name = "Fixture_%s" % id
	holder.position = pos
	add_child(holder)
	var parts: Dictionary = {}
	_set_ao_for(pos.y, 0.9, 0.9)
	var ax: int = 0
	var best: float = absf(dir.x)
	if absf(dir.y) > best:
		ax = 1
		best = absf(dir.y)
	if absf(dir.z) > best:
		ax = 2
	var sgn: float = signf(dir[ax])
	var housing: Vector3 = size + Vector3(0.07, 0.07, 0.07)
	_add_box(parts, "metal", housing, Vector3.ZERO, 0.015)
	var emitter_size: Vector3 = size - Vector3(0.02, 0.02, 0.02)
	var emitter_center := Vector3.ZERO
	emitter_size[ax] = 0.014
	emitter_center[ax] = sgn * (housing[ax] * 0.5 + 0.005)
	if kind == "beacon" or kind == "bulb":
		_add_gem(parts, "emissive", maxf(size.x, 0.1) * 0.55, Vector3.ZERO + dir * (housing[ax] * 0.25))
	else:
		_add_box(parts, "emissive", emitter_size, emitter_center, 0.0)
	var emissive_key: String = "emissive"
	if role == "normal":
		emissive_key = "emissive_normal"
	if emissive_key != "emissive" and parts.has("emissive"):
		parts["emissive_normal"] = parts["emissive"]
		parts.erase("emissive")
	_commit_parts(parts, holder, "painted_metal", id, [])
	var light_pos: Vector3 = pos + dir * (housing[ax] * 0.5 + 0.22)
	var energy_override: Variant = fx.get("energy", null)
	var entry: Dictionary = {
		"id": id,
		"pos": light_pos,
		"role": "state" if role == "state" or role == "alert" else "normal",
		"range": float(fx.get("range", 5.5)),
		"light_kind": "spot" if (kind == "spot_can" or str(fx.get("light_kind", "")) == "spot") else "omni",
		"dir": dir,
		"explicit": true,
		"shadow": bool(fx.get("shadow", false)),
	}
	if energy_override != null:
		entry["energy"] = float(energy_override)
	if fx.has("color"):
		entry["color"] = fx["color"]
	if fx.has("angle"):
		entry["angle"] = float(fx["angle"])
	if bool(fx.get("light", true)):
		_fixtures.append(entry)


# ======================================================================== backdrop

func _build_backdrop(bd: Dictionary) -> void:
	if not _has_front_window and bd.is_empty():
		return
	if bd.is_empty() and not _has_front_window:
		return
	var mode: String = str(bd.get("mode", bd.get("kind", "procedural"))).to_lower()
	var cx: float = _window_rect.position.x + _window_rect.size.x * 0.5
	var horizon_y: float = float(bd.get("horizon_y", 1.45))
	var root := Node3D.new()
	root.name = "Backdrop"
	add_child(root)
	var shader := Shader.new()
	shader.code = BACKDROP_SHADER
	var mat := ShaderMaterial.new()
	mat.shader = shader
	var pal: Dictionary = _dict(bd.get("palette", {}))
	var primary: Color = _factory.palette_color("primary", Color("#141D29"))
	var secondary: Color = _factory.palette_color("secondary", Color("#344554"))
	mat.set_shader_parameter("top_color", Color.from_string(str(bd.get("sky_top", pal.get("sky_top", "")) ), primary.darkened(0.45)))
	mat.set_shader_parameter("horizon_color", Color.from_string(str(bd.get("horizon_color", "")), secondary.lerp(_factory.accent_color(false), 0.12)))
	mat.set_shader_parameter("bottom_color", primary.lightened(0.04))
	mat.set_shader_parameter("star_density", float(bd.get("star_density", 0.006)))
	var image_path: String = str(bd.get("image", ""))
	var tex: Texture2D = _load_texture(image_path) if image_path != "" else null
	var mesh_inst := MeshInstance3D.new()
	mesh_inst.name = "BackdropSurface"
	mesh_inst.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	if mode == "cyclorama" and tex != null:
		mat.set_shader_parameter("image_tex", tex)
		mat.set_shader_parameter("use_image", true)
		mesh_inst.mesh = _arc_mesh(float(bd.get("radius", 60.0)), deg_to_rad(float(bd.get("arc_deg", 140.0))), tex, float(bd.get("horizon_v", 0.85)), horizon_y)
		mesh_inst.position = Vector3(cx, 0.0, room_min.z + 4.0)
	else:
		if tex != null:
			mat.set_shader_parameter("image_tex", tex)
			mat.set_shader_parameter("use_image", true)
		var quad := QuadMesh.new()
		quad.size = Vector2(60.0, 26.0)
		mesh_inst.mesh = quad
		var hor: float = clampf(float(bd.get("horizon", 0.58)), 0.2, 0.9)
		# world y of the painted horizon line == horizon_y
		mesh_inst.position = Vector3(cx, horizon_y - 13.0 + 26.0 * hor, room_min.z - float(bd.get("distance", 14.0)))
		mat.set_shader_parameter("horizon", hor)
	mesh_inst.material_override = mat
	root.add_child(mesh_inst)
	if bool(bd.get("planet", mode != "cyclorama")):
		var sphere := SphereMesh.new()
		sphere.radius = float(bd.get("planet_radius", 6.0))
		sphere.height = sphere.radius * 2.0
		sphere.radial_segments = 24
		sphere.rings = 12
		var pm := StandardMaterial3D.new()
		pm.albedo_color = _factory.palette_color("neutral_mid", Color("#79858F")).darkened(0.35)
		pm.emission_enabled = true
		pm.emission = _factory.palette_color("neutral_mid", Color("#79858F")).darkened(0.55)
		pm.emission_energy_multiplier = 0.6
		pm.roughness = 1.0
		pm.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
		pm.albedo_color = _factory.palette_color("neutral_mid", Color("#79858F")).darkened(0.5)
		pm.set_meta("m7_calibrated", true)
		var planet := MeshInstance3D.new()
		planet.name = "BackdropPlanet"
		planet.mesh = sphere
		planet.material_override = pm
		planet.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		planet.position = Vector3(cx - 11.0, horizon_y + 7.5, room_min.z - float(bd.get("distance", 14.0)) + 1.0)
		root.add_child(planet)


func _arc_mesh(radius: float, arc: float, tex: Texture2D, horizon_v: float, horizon_y: float) -> ArrayMesh:
	var segs := 36
	var arc_len: float = radius * arc
	var aspect: float = float(tex.get_height()) / maxf(float(tex.get_width()), 1.0)
	var height: float = arc_len * aspect
	var bottom: float = horizon_y - horizon_v * height
	var st := SurfaceTool.new()
	st.begin(Mesh.PRIMITIVE_TRIANGLES)
	for i in range(segs):
		var u0: float = float(i) / float(segs)
		var u1: float = float(i + 1) / float(segs)
		var a0: float = (u0 - 0.5) * arc
		var a1: float = (u1 - 0.5) * arc
		var p00 := Vector3(sin(a0) * radius, bottom, -cos(a0) * radius)
		var p10 := Vector3(sin(a1) * radius, bottom, -cos(a1) * radius)
		var p11 := Vector3(sin(a1) * radius, bottom + height, -cos(a1) * radius)
		var p01 := Vector3(sin(a0) * radius, bottom + height, -cos(a0) * radius)
		st.set_uv(Vector2(u0, 1.0))
		st.add_vertex(p00)
		st.set_uv(Vector2(u1, 1.0))
		st.add_vertex(p10)
		st.set_uv(Vector2(u1, 0.0))
		st.add_vertex(p11)
		st.set_uv(Vector2(u0, 1.0))
		st.add_vertex(p00)
		st.set_uv(Vector2(u1, 0.0))
		st.add_vertex(p11)
		st.set_uv(Vector2(u0, 0.0))
		st.add_vertex(p01)
	return st.commit()
