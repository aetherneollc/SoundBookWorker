class_name CinematicVfxLibrary
extends Node3D

## CPU-side cinematic VFX for Godot 4.7 gl_compatibility / llvmpipe.
##
## Plans come from renderer/m7/vfx_director.py. Particles are CPUParticles3D with
## hard caps. Nothing emits until a motivated plan says so — a default shot is
## not a blizzard. Equipment states (normal, anomaly, damaged, alert) switch
## the emissive (#44C8E2 -> #EF4237), the flicker, the screen, and the SFX cue
## in one call.

const ACCENT_NORMAL := "#44C8E2"
const ACCENT_ALERT := "#EF4237"
const STATES: Array[String] = ["normal", "anomaly", "damaged", "alert"]

const CAP_AIR_DUST := 16
const CAP_SPARKS := 12
const CAP_SMOKE := 10
const CAP_WEATHER := 36
const CAP_ARC := 8
const CAP_FOG := 14
const GLOBAL_CAP := 64

const TELEMETRY_SHADER := """
shader_type spatial;
render_mode unshaded, cull_disabled, shadows_disabled;

uniform vec4 color_normal : source_color = vec4(0.267, 0.784, 0.886, 1.0);
uniform vec4 color_alert : source_color = vec4(0.937, 0.259, 0.216, 1.0);
uniform float alert = 0.0;
uniform float pulse = 0.0;
uniform sampler2D telemetry_tex : source_color, filter_linear;

void fragment() {
	float cols = 16.0;
	float rows = 6.0;
	float col = floor(UV.x * cols);
	float row = floor(UV.y * rows);
	float wave = 0.5 + 0.5 * sin(TIME * 2.5 + col * 0.65 + row);
	float bar = step(fract(UV.y * rows), 0.18 + wave * 0.75);
	vec3 ink = mix(color_normal.rgb, color_alert.rgb, clamp(alert, 0.0, 1.0));
	vec3 proc = ink * (0.15 + 0.85 * bar) * (0.75 + 0.25 * pulse);
	vec3 stamped = texture(telemetry_tex, UV).rgb;
	ALBEDO = max(proc, stamped * 0.85);
	EMISSION = ALBEDO;
}
"""

var state := "normal"
var _time := 0.0
var _built := false
var _motion_enabled := false
var _flicker_enabled := false
var _flicker_rate := 0.0
var _flicker_depth := 0.0
var _screen_enabled := false
var _fog_density := 0.0

var _air_dust: CPUParticles3D
var _low_fog: CPUParticles3D
var _sparks: CPUParticles3D
var _smoke: CPUParticles3D
var _weather: CPUParticles3D
var _arc: CPUParticles3D
var _flicker_light: OmniLight3D
var _screen: MeshInstance3D
var _screen_mat: ShaderMaterial
var _core: MeshInstance3D
var _core_mat: StandardMaterial3D
var _door: Node3D
var _ring: Node3D
var _fan: Node3D
var _canvas: CanvasTexture


func _ready() -> void:
	setup_rig()


func setup_rig() -> void:
	if _built:
		return
	_built = true
	_air_dust = _make_dust()
	_low_fog = _make_fog()
	_sparks = _make_sparks()
	_smoke = _make_smoke()
	_weather = _make_weather()
	_arc = _make_arc()
	_build_core()
	_build_screen()
	_build_flicker()
	_build_mechanisms()
	_apply_emissive(ACCENT_NORMAL, 1.0)


func transition_equipment(next_state: String, frame_index: int = 0, reason: String = "") -> Dictionary:
	var key := next_state.strip_edges().to_lower()
	if not (key in STATES):
		push_error("CinematicVfxLibrary: unknown equipment state %s" % next_state)
		key = "normal"
	var previous := state
	state = key
	var cue := _cue(key, previous, frame_index, reason)
	_apply_cue(cue)
	return cue


func apply_plan(plan: Dictionary) -> void:
	setup_rig()
	if plan.has("equipment_state"):
		var requested := str(plan.get("equipment_state", "normal"))
		if requested != state:
			transition_equipment(requested, int(plan.get("frame", 0)))
	elif plan.has("cue") and plan["cue"] is Dictionary:
		_apply_cue(plan["cue"])
	var effects: Dictionary = plan.get("effects", {}) as Dictionary
	_set_particles(_air_dust, _spec(effects, "air_dust"), CAP_AIR_DUST)
	_set_particles(_low_fog, _spec(effects, "low_fog"), CAP_FOG)
	_set_particles(_sparks, _spec(effects, "contact_sparks"), CAP_SPARKS)
	_set_particles(_smoke, _spec(effects, "smoke_steam"), CAP_SMOKE)
	_set_particles(_weather, _spec(effects, "rain_snow"), CAP_WEATHER)
	_set_particles(_arc, _spec(effects, "energy_arc"), CAP_ARC)
	_enforce_global_cap()
	var weather: Dictionary = _spec(effects, "rain_snow")
	if str(weather.get("weather", "rain")) == "snow":
		_weather.gravity = Vector3(0.15, -1.1, 0.0)
		_weather.initial_velocity_min = 0.4
		_weather.initial_velocity_max = 0.9
	else:
		_weather.gravity = Vector3(0.0, -6.0, 0.0)
		_weather.initial_velocity_min = 3.0
		_weather.initial_velocity_max = 5.0
	var fog: Dictionary = _spec(effects, "low_fog")
	_fog_density = clampf(float(fog.get("density", 0.0)), 0.0, 0.02)
	var flicker: Dictionary = _spec(effects, "light_flicker")
	_flicker_enabled = bool(flicker.get("enabled", false)) and bool(flicker.get("motivated", true))
	_flicker_rate = float(flicker.get("rate_hz", 0.0))
	_flicker_depth = float(flicker.get("depth", 0.0))
	_flicker_light.visible = _flicker_enabled
	var screen: Dictionary = _spec(effects, "dynamic_screen")
	_screen_enabled = bool(screen.get("enabled", false)) and bool(screen.get("motivated", true))
	_screen.visible = _screen_enabled
	if _screen_enabled:
		_refresh_canvas(str(screen.get("mode", "nominal")))
	var motion: Dictionary = _spec(effects, "mechanical_motion")
	_motion_enabled = bool(motion.get("enabled", false)) and bool(motion.get("motivated", true))
	_door.visible = _motion_enabled
	_ring.visible = _motion_enabled
	_fan.visible = _motion_enabled
	var arc: Dictionary = _spec(effects, "energy_arc")
	_core.visible = bool(arc.get("enabled", false))
	if arc.has("emissive"):
		_apply_emissive(str(arc.get("emissive")), 1.2 if bool(arc.get("enabled", false)) else 0.0)


func advance(delta: float) -> void:
	_time += maxf(delta, 0.0)
	if _motion_enabled:
		var spin := 1.1
		if state == "alert":
			spin = 2.2
		elif state == "damaged":
			spin = 0.35 if int(_time * 6.0) % 4 == 0 else 1.3
		elif state == "anomaly":
			spin = 1.5 + 0.4 * sin(_time * 3.0)
		_fan.rotation.z += spin * delta
		var ring_speed := 0.1 if state == "damaged" else 0.35
		_ring.rotation.y += ring_speed * delta
		var door_target := 0.12 if state == "alert" else 0.02
		_door.rotation.y = lerpf(_door.rotation.y, sin(_time * 0.7) * door_target, clampf(delta * 2.0, 0.0, 1.0))
	if _flicker_light != null and _flicker_enabled:
		_flicker_light.light_energy = _flicker_energy()
	if _screen_enabled and _screen_mat != null:
		_screen_mat.set_shader_parameter("alert", 1.0 if state == "alert" else 0.0)
		_screen_mat.set_shader_parameter("pulse", 0.5 + 0.5 * sin(_time * (6.0 if state == "anomaly" else 1.6)))
	if _core_mat != null and _core.visible:
		var pulse := 0.85 + 0.15 * sin(_time * (8.0 if state == "alert" else 3.0))
		_core_mat.emission_energy_multiplier = pulse * (1.6 if state == "alert" else 1.15)


func apply_environment_fog(env: Environment) -> void:
	if env == null:
		return
	var enabled := _low_fog != null and _low_fog.emitting and _fog_density > 0.0
	env.fog_enabled = enabled
	env.fog_mode = Environment.FOG_MODE_EXPONENTIAL
	env.fog_density = _fog_density
	env.fog_aerial_perspective = 0.0
	env.fog_light_color = Color("#141D29")
	env.fog_light_energy = 0.15
	env.volumetric_fog_enabled = false


func active_particle_amount() -> int:
	var total := 0
	for node in [_air_dust, _low_fog, _sparks, _smoke, _weather, _arc]:
		if node != null and node.emitting:
			total += node.amount
	return total


func _process(delta: float) -> void:
	if _motion_enabled or _flicker_enabled or _screen_enabled or (_core != null and _core.visible):
		advance(delta)


func _cue(key: String, previous: String, frame_index: int, reason: String) -> Dictionary:
	var emissive := ACCENT_ALERT if key == "alert" else ACCENT_NORMAL
	var energy := 1.0
	var animation := "equip_idle"
	var screen_mode := "nominal"
	var mechanical := "idle"
	var flicker_on := false
	var rate := 0.0
	var depth := 0.0
	var sfx: Array = _sfx_for(key)
	match key:
		"anomaly":
			energy = 1.35
			animation = "equip_anomaly_pulse"
			screen_mode = "anomaly"
			mechanical = "unstable"
			flicker_on = true
			rate = 2.0
			depth = 0.18
		"damaged":
			energy = 0.42
			animation = "equip_damaged_fault"
			screen_mode = "fault"
			mechanical = "jammed"
			flicker_on = true
			rate = 7.5
			depth = 0.65
		"alert":
			energy = 1.6
			animation = "equip_alert"
			screen_mode = "red_alert"
			mechanical = "alert_cycle"
			flicker_on = true
			rate = 9.0
			depth = 0.72
	return {
		"state": key,
		"previous": previous,
		"frame": frame_index,
		"reason": reason,
		"emissive": emissive,
		"emissive_hex": emissive,
		"emissive_energy": energy,
		"animation": animation,
		"light_flicker": {"enabled": flicker_on, "rate_hz": rate, "depth": depth},
		"sfx": sfx,
		"screen_mode": screen_mode,
		"mechanical": mechanical,
	}


func _sfx_for(key: String) -> Array:
	match key:
		"anomaly":
			return ["energy_arc"]
		"damaged":
			return ["contact_sparks", "console_error"]
		"alert":
			return ["alarm_klaxon", "energy_arc"]
	return []


func _apply_cue(cue: Dictionary) -> void:
	state = str(cue.get("state", state))
	_apply_emissive(str(cue.get("emissive", ACCENT_NORMAL)), float(cue.get("emissive_energy", 1.0)))
	var flicker: Dictionary = cue.get("light_flicker", {}) as Dictionary
	if not flicker.is_empty():
		_flicker_enabled = bool(flicker.get("enabled", false))
		_flicker_rate = float(flicker.get("rate_hz", 0.0))
		_flicker_depth = float(flicker.get("depth", 0.0))
		if _flicker_light != null:
			_flicker_light.visible = _flicker_enabled
	if _screen_enabled or str(cue.get("screen_mode", "")) != "nominal":
		_screen_enabled = true
		if _screen != null:
			_screen.visible = true
		_refresh_canvas(str(cue.get("screen_mode", "nominal")))
	if _screen_mat != null:
		_screen_mat.set_shader_parameter("alert", 1.0 if state == "alert" else 0.0)


func _apply_emissive(hex_color: String, energy: float) -> void:
	var color := Color(hex_color)
	if _core_mat != null:
		_core_mat.emission_enabled = energy > 0.01
		_core_mat.emission = color
		_core_mat.emission_energy_multiplier = energy
	if _flicker_light != null:
		_flicker_light.light_color = color
	if _screen_mat != null:
		_screen_mat.set_shader_parameter("color_normal", Color(ACCENT_NORMAL))
		_screen_mat.set_shader_parameter("color_alert", Color(ACCENT_ALERT))
		_screen_mat.set_shader_parameter("alert", 1.0 if hex_color.to_upper() == ACCENT_ALERT else 0.0)
	if _arc != null:
		_arc.color = color


func _flicker_energy() -> float:
	if not _flicker_enabled:
		return 0.0
	var base := 0.55
	var wave := 0.5 + 0.5 * sin(_time * TAU * maxf(_flicker_rate, 0.5))
	var gate := 1.0 - _flicker_depth * (1.0 - wave)
	if state == "damaged" or state == "alert":
		var bucket := int(_time * maxf(_flicker_rate, 1.0))
		if bucket % 7 == 0:
			gate = 0.22
		elif bucket % 4 == 0:
			gate = 0.55
	return base * clampf(gate, 0.0, 1.5)


func _spec(effects: Dictionary, kind: String) -> Dictionary:
	var raw: Variant = effects.get(kind, {})
	if raw is Dictionary:
		return raw
	return {}


func _effect_enabled(spec: Dictionary) -> bool:
	if not bool(spec.get("enabled", false)):
		return false
	if spec.has("motivated") and not bool(spec.get("motivated", false)):
		return false
	return true


func _set_particles(node: CPUParticles3D, spec: Dictionary, cap: int) -> void:
	if node == null:
		return
	var enabled := _effect_enabled(spec)
	var amount := int(spec.get("amount", 0))
	if amount <= 0:
		enabled = false
	node.emitting = enabled
	node.visible = enabled
	if enabled:
		node.amount = clampi(amount, 1, cap)
	if bool(spec.get("one_shot", false)):
		node.one_shot = true
		if enabled:
			node.restart()


func _enforce_global_cap() -> void:
	var guard := 0
	while active_particle_amount() > GLOBAL_CAP and guard < 8:
		guard += 1
		var largest: CPUParticles3D = null
		for node in [_weather, _air_dust, _smoke, _sparks, _low_fog, _arc]:
			if node != null and node.emitting and (largest == null or node.amount > largest.amount):
				largest = node
		if largest == null:
			return
		if largest.amount <= 1:
			largest.emitting = false
			largest.visible = false
		else:
			largest.amount -= 1


func _quiet(particles: CPUParticles3D) -> void:
	particles.emitting = false
	particles.local_coords = true
	particles.use_fixed_seed = true
	particles.seed = 11
	particles.explosiveness = 0.0
	particles.randomness = 0.35
	particles.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	particles.visibility_aabb = AABB(Vector3(-2.0, -2.0, -2.0), Vector3(4.0, 4.0, 4.0))
	var quad := QuadMesh.new()
	quad.size = Vector2(0.03, 0.03)
	particles.mesh = quad
	add_child(particles)


func _make_dust() -> CPUParticles3D:
	var particles := CPUParticles3D.new()
	particles.name = "air_dust"
	_quiet(particles)
	particles.amount = 12
	particles.lifetime = 2.6
	particles.emission_shape = CPUParticles3D.EMISSION_SHAPE_BOX
	particles.emission_box_extents = Vector3(0.12, 0.9, 0.12)
	particles.direction = Vector3(0.05, -0.12, -1.0)
	particles.spread = 6.0
	particles.gravity = Vector3(0.0, 0.02, 0.0)
	particles.initial_velocity_min = 0.02
	particles.initial_velocity_max = 0.07
	particles.scale_amount_min = 0.25
	particles.scale_amount_max = 0.6
	particles.color = Color(0.78, 0.84, 0.88, 0.35)
	particles.position = Vector3(0.2, 2.1, 0.0)
	return particles


func _make_fog() -> CPUParticles3D:
	var particles := CPUParticles3D.new()
	particles.name = "low_fog"
	_quiet(particles)
	particles.amount = 10
	particles.lifetime = 4.0
	particles.emission_shape = CPUParticles3D.EMISSION_SHAPE_BOX
	particles.emission_box_extents = Vector3(2.4, 0.06, 2.4)
	particles.direction = Vector3(0.0, 0.2, 0.0)
	particles.spread = 18.0
	particles.gravity = Vector3.ZERO
	particles.initial_velocity_min = 0.01
	particles.initial_velocity_max = 0.05
	particles.scale_amount_min = 2.0
	particles.scale_amount_max = 3.5
	particles.color = Color(0.45, 0.55, 0.62, 0.08)
	particles.position = Vector3(0.0, 0.12, 0.0)
	return particles


func _make_sparks() -> CPUParticles3D:
	var particles := CPUParticles3D.new()
	particles.name = "contact_sparks"
	_quiet(particles)
	particles.amount = 8
	particles.lifetime = 0.22
	particles.one_shot = true
	particles.explosiveness = 0.92
	particles.emission_shape = CPUParticles3D.EMISSION_SHAPE_POINT
	particles.direction = Vector3(0.0, 1.0, 0.0)
	particles.spread = 58.0
	particles.gravity = Vector3(0.0, -2.6, 0.0)
	particles.initial_velocity_min = 0.6
	particles.initial_velocity_max = 1.4
	particles.color = Color(ACCENT_NORMAL)
	return particles


func _make_smoke() -> CPUParticles3D:
	var particles := CPUParticles3D.new()
	particles.name = "smoke_steam"
	_quiet(particles)
	particles.amount = 8
	particles.lifetime = 1.3
	particles.emission_shape = CPUParticles3D.EMISSION_SHAPE_BOX
	particles.emission_box_extents = Vector3(0.08, 0.04, 0.08)
	particles.direction = Vector3(0.0, 1.0, 0.0)
	particles.spread = 12.0
	particles.gravity = Vector3(0.0, 0.04, 0.0)
	particles.initial_velocity_min = 0.12
	particles.initial_velocity_max = 0.32
	particles.scale_amount_min = 0.8
	particles.scale_amount_max = 1.6
	particles.color = Color(0.7, 0.75, 0.78, 0.28)
	return particles


func _make_weather() -> CPUParticles3D:
	var particles := CPUParticles3D.new()
	particles.name = "rain_snow"
	_quiet(particles)
	particles.amount = 28
	particles.lifetime = 1.1
	particles.preprocess = 0.0
	particles.emission_shape = CPUParticles3D.EMISSION_SHAPE_BOX
	particles.emission_box_extents = Vector3(3.5, 0.15, 3.5)
	particles.direction = Vector3(0.0, -1.0, 0.0)
	particles.spread = 4.0
	particles.gravity = Vector3(0.0, -6.0, 0.0)
	particles.initial_velocity_min = 3.0
	particles.initial_velocity_max = 5.0
	particles.color = Color(0.75, 0.82, 0.88, 0.45)
	particles.position = Vector3(0.0, 4.2, 0.0)
	return particles


func _make_arc() -> CPUParticles3D:
	var particles := CPUParticles3D.new()
	particles.name = "energy_arc"
	_quiet(particles)
	particles.amount = 6
	particles.lifetime = 0.35
	particles.explosiveness = 0.2
	particles.emission_shape = CPUParticles3D.EMISSION_SHAPE_SPHERE
	particles.emission_sphere_radius = 0.16
	particles.direction = Vector3(0.0, 1.0, 0.0)
	particles.spread = 180.0
	particles.gravity = Vector3.ZERO
	particles.initial_velocity_min = 0.2
	particles.initial_velocity_max = 0.8
	particles.color = Color(ACCENT_NORMAL)
	return particles


func _build_core() -> void:
	_core = MeshInstance3D.new()
	_core.name = "energy_core"
	var mesh := SphereMesh.new()
	mesh.radius = 0.08
	mesh.height = 0.16
	_core.mesh = mesh
	_core_mat = StandardMaterial3D.new()
	_core_mat.shading_mode = BaseMaterial3D.SHADING_MODE_PER_PIXEL
	_core_mat.albedo_color = Color("#1A2834")
	_core_mat.roughness = 0.42
	_core_mat.emission_enabled = true
	_core_mat.emission = Color(ACCENT_NORMAL)
	_core_mat.emission_energy_multiplier = 1.2
	_core.material_override = _core_mat
	_core.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	_core.visible = false
	add_child(_core)


func _build_screen() -> void:
	_screen = MeshInstance3D.new()
	_screen.name = "dynamic_screen"
	var quad := QuadMesh.new()
	quad.size = Vector2(0.42, 0.24)
	_screen.mesh = quad
	_screen.position = Vector3(0.0, 1.35, -0.4)
	_screen_mat = ShaderMaterial.new()
	var shader := Shader.new()
	shader.code = TELEMETRY_SHADER
	_screen_mat.shader = shader
	_refresh_canvas("nominal")
	_screen.material_override = _screen_mat
	_screen.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	_screen.visible = false
	add_child(_screen)


func _build_flicker() -> void:
	_flicker_light = OmniLight3D.new()
	_flicker_light.name = "light_flicker"
	_flicker_light.shadow_enabled = false
	_flicker_light.omni_range = 2.4
	_flicker_light.light_energy = 0.0
	_flicker_light.light_color = Color(ACCENT_NORMAL)
	_flicker_light.position = Vector3(0.0, 2.4, 0.0)
	_flicker_light.visible = false
	add_child(_flicker_light)


func _build_mechanisms() -> void:
	_door = Node3D.new()
	_door.name = "mechanical_door"
	var door_mesh := MeshInstance3D.new()
	var slab := BoxMesh.new()
	slab.size = Vector3(0.08, 2.0, 0.9)
	door_mesh.mesh = slab
	door_mesh.position = Vector3(0.45, 1.0, 0.0)
	door_mesh.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	_door.add_child(door_mesh)
	_door.visible = false
	add_child(_door)

	_ring = MeshInstance3D.new()
	_ring.name = "mechanical_ring"
	var torus := TorusMesh.new()
	torus.outer_radius = 0.34
	torus.inner_radius = 0.28
	_ring.mesh = torus
	_ring.position = Vector3(0.0, 1.4, -0.2)
	_ring.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	_ring.visible = false
	add_child(_ring)

	_fan = Node3D.new()
	_fan.name = "mechanical_fan"
	_fan.position = Vector3(-0.8, 2.3, 0.0)
	for index in 3:
		var blade := MeshInstance3D.new()
		var box := BoxMesh.new()
		box.size = Vector3(0.06, 0.28, 0.04)
		blade.mesh = box
		blade.position = Vector3(0.0, 0.16, 0.0)
		blade.rotation.z = float(index) * TAU / 3.0
		blade.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		_fan.add_child(blade)
	_fan.visible = false
	add_child(_fan)


func _refresh_canvas(mode: String) -> void:
	_canvas = _make_canvas(mode, _time)
	if _screen_mat != null:
		_screen_mat.set_shader_parameter("telemetry_tex", _canvas)


func _make_canvas(mode: String, phase: float) -> CanvasTexture:
	var image := Image.create_empty(96, 48, false, Image.FORMAT_RGBA8)
	image.fill(Color(0.07, 0.1, 0.14, 1.0))
	var alert := mode == "alert" or mode == "red_alert" or mode == "fault"
	var accent := Color(ACCENT_ALERT) if alert else Color(ACCENT_NORMAL)
	for x in 96:
		var height := int(6.0 + 28.0 * (0.5 + 0.5 * sin(float(x) * 0.33 + phase)))
		for y in height:
			image.set_pixel(x, 47 - y, accent)
	var diffuse := ImageTexture.create_from_image(image)
	var canvas := CanvasTexture.new()
	canvas.diffuse_texture = diffuse
	return canvas
