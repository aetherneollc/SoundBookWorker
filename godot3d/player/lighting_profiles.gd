class_name LightingProfile
extends RefCounted

## Reusable lighting & stylized semi-realistic rendering profiles for Godot 4.
##
## Presets:
##   - day_bay        : cool lunar sunlight key + warm overhead strips + clean rim + ACES + subtle glow
##   - night_alert    : dim cool ambient + pulsing red/amber alerts + readable character key fill
##   - storm_exterior : high-contrast moody cyan-slate rim + stronger fog + subtle strobe/wind feel
##   - warm_interior  : cozy tungsten overhead + soft neutral bounce + gentle shadows
##   - dim_corridor   : overhead pool lights along corridor + cool shadows + crisp rim light
##   - med_lab        : clean bright clinical daylight-white + teal console accents + soft fill
##
## Safely configures WorldEnvironment, soft shadows, and optional CameraAttributesPractical
## DoF blur with explicit guards for GL Compatibility vs Forward+/Mobile.

const DEFAULT_PROFILE := "day_bay"

const PRESETS: Dictionary = {
	"day_bay": {
		"description": "Cool lunar sunlight key, warm interior overhead strips, clean rim light.",
		"ambient_color": "#a2b4cc",
		"ambient_energy": 0.58,
		"sun_color": "#d6e4ff",
		"sun_energy": 1.10,
		"sun_dir": [-0.38, -0.52, 0.76],
		"rim_color": "#c8e2ff",
		"rim_energy": 0.40,
		"rim_dir": [0.46, -0.34, -0.82],
		"lamp_color": "#ffeedb",
		"lamp_energy": 0.68,
		"lamp_range": 6.5,
		"lamp_attenuation": 1.2,
		"lamp_layout": "grid",
		"exposure": 1.04,
		"tonemap_white": 6.0,
		"shadow_blur": 1.6,
		"shadow_opacity": 0.82,
		"glow_enabled": true,
		"glow_intensity": 0.34,
		"glow_strength": 0.68,
		"glow_bloom": 0.07,
		"glow_hdr_threshold": 1.05,
		"fog_enabled": false,
		"fog_color": "#8aa4c2",
		"fog_density": 0.005,
		"pulse_mode": "none",
		"dof_enabled": false,
		"dof_focus_distance": 2.4,
		"dof_blur_amount": 0.08,
		"accent_fills": [],
	},
	"night_alert": {
		"description": "Dim cool ambient, pulsing red/amber alert accents, crisp character key fill.",
		"ambient_color": "#3a4f70",
		"ambient_energy": 0.42,
		"sun_color": "#cfe0ff",
		"sun_energy": 0.82,
		"sun_dir": [-0.32, -0.58, 0.75],
		"rim_color": "#74b0ff",
		"rim_energy": 0.48,
		"rim_dir": [0.52, -0.30, -0.80],
		"lamp_color": "#ffd6b0",
		"lamp_energy": 0.38,
		"lamp_range": 5.2,
		"lamp_attenuation": 1.45,
		"lamp_layout": "grid",
		"exposure": 1.06,
		"tonemap_white": 5.5,
		"shadow_blur": 1.8,
		"shadow_opacity": 0.86,
		"glow_enabled": true,
		"glow_intensity": 0.48,
		"glow_strength": 0.78,
		"glow_bloom": 0.12,
		"glow_hdr_threshold": 0.95,
		"fog_enabled": true,
		"fog_color": "#1a2234",
		"fog_density": 0.012,
		"pulse_mode": "alert",
		"pulse_hz": 1.15,
		"alert_primary_color": "#ff2e1c",
		"alert_secondary_color": "#ff7a20",
		"alert_energy_min": 0.55,
		"alert_energy_max": 2.35,
		"face_fill_color": "#ffe9d4",
		"face_fill_energy": 0.62,
		"dof_enabled": false,
		"dof_focus_distance": 2.0,
		"dof_blur_amount": 0.09,
		"accent_fills": [],
	},
	"storm_exterior": {
		"description": "High-contrast moody cyan-slate rim, stronger atmospheric fog, subtle wind strobe.",
		"ambient_color": "#4b647e",
		"ambient_energy": 0.44,
		"sun_color": "#9dc6e2",
		"sun_energy": 0.92,
		"sun_dir": [-0.52, -0.44, 0.73],
		"rim_color": "#6cd6f5",
		"rim_energy": 0.76,
		"rim_dir": [0.58, -0.26, -0.77],
		"lamp_color": "#b4d6ea",
		"lamp_energy": 0.45,
		"lamp_range": 5.8,
		"lamp_attenuation": 1.35,
		"lamp_layout": "grid",
		"exposure": 1.02,
		"tonemap_white": 5.5,
		"shadow_blur": 1.4,
		"shadow_opacity": 0.90,
		"glow_enabled": true,
		"glow_intensity": 0.42,
		"glow_strength": 0.74,
		"glow_bloom": 0.10,
		"glow_hdr_threshold": 1.0,
		"fog_enabled": true,
		"fog_color": "#4b6880",
		"fog_density": 0.030,
		"pulse_mode": "storm",
		"pulse_hz": 0.65,
		"strobe_color": "#c8ecff",
		"strobe_energy_min": 0.08,
		"strobe_energy_max": 0.95,
		"dof_enabled": false,
		"dof_focus_distance": 3.0,
		"dof_blur_amount": 0.08,
		"accent_fills": [],
	},
	"warm_interior": {
		"description": "Cozy tungsten overhead, soft neutral bounce, gentle shadows for offices/quarters.",
		"ambient_color": "#c4b7a6",
		"ambient_energy": 0.62,
		"sun_color": "#ffe6c2",
		"sun_energy": 0.88,
		"sun_dir": [-0.26, -0.68, 0.68],
		"rim_color": "#e6edf8",
		"rim_energy": 0.28,
		"rim_dir": [0.42, -0.40, -0.81],
		"lamp_color": "#ffd9a8",
		"lamp_energy": 0.78,
		"lamp_range": 6.5,
		"lamp_attenuation": 1.15,
		"lamp_layout": "grid",
		"exposure": 1.02,
		"tonemap_white": 6.0,
		"shadow_blur": 2.2,
		"shadow_opacity": 0.72,
		"glow_enabled": true,
		"glow_intensity": 0.28,
		"glow_strength": 0.60,
		"glow_bloom": 0.06,
		"glow_hdr_threshold": 1.1,
		"fog_enabled": false,
		"fog_color": "#b0a292",
		"fog_density": 0.004,
		"pulse_mode": "none",
		"dof_enabled": false,
		"dof_focus_distance": 2.2,
		"dof_blur_amount": 0.07,
		"accent_fills": [],
	},
	"dim_corridor": {
		"description": "Dim stained industrial hall. Overhead pools stay low, but faces, floor, and door frames remain readable.",
		"ambient_color": "#2a3648",
		"ambient_energy": 0.56,
		"sun_color": "#b7c6d6",
		"sun_energy": 0.52,
		"sun_dir": [-0.24, -0.74, 0.62],
		"rim_color": "#e0a07a",
		"rim_energy": 0.72,
		"rim_dir": [0.22, -0.28, -0.93],
		"lamp_color": "#e7eef6",
		"lamp_energy": 0.95,
		"lamp_range": 4.6,
		"lamp_attenuation": 1.35,
		"lamp_layout": "corridor_pools",
		"exposure": 1.08,
		"camera_exposure_multiplier": 1.05,
		"tonemap_white": 4.0,
		"shadow_blur": 1.8,
		"shadow_opacity": 0.9,
		"glow_enabled": true,
		"glow_intensity": 0.18,
		"glow_strength": 0.36,
		"glow_bloom": 0.03,
		"glow_hdr_threshold": 1.45,
		"fog_enabled": true,
		"fog_color": "#1a2230",
		"fog_density": 0.006,
		"fog_energy": 0.12,
		"pulse_mode": "none",
		"dof_enabled": false,
		"dof_focus_distance": 2.4,
		"dof_blur_amount": 0.08,
		"accent_fills": [],
	},
	"med_lab": {
		"description": "Clinical daylight-white with directional contrast, contact shadow depth, and teal task glow.",
		"ambient_color": "#8eaec4",
		"ambient_energy": 0.44,
		"sun_color": "#f6fbff",
		"sun_energy": 0.94,
		"sun_dir": [-0.42, -0.62, 0.66],
		"rim_color": "#8cebe4",
		"rim_energy": 0.46,
		"rim_dir": [0.44, -0.32, -0.84],
		"lamp_color": "#edf6ff",
		"lamp_energy": 0.56,
		"lamp_range": 6.4,
		"lamp_attenuation": 1.25,
		"lamp_layout": "grid",
		"exposure": 0.98,
		"tonemap_white": 6.0,
		"shadow_blur": 1.5,
		"shadow_opacity": 0.84,
		"glow_enabled": true,
		"glow_intensity": 0.24,
		"glow_strength": 0.54,
		"glow_bloom": 0.05,
		"glow_hdr_threshold": 1.12,
		"fog_enabled": false,
		"fog_color": "#b4d0dc",
		"fog_density": 0.004,
		"pulse_mode": "none",
		"teal_accent_color": "#38dcd0",
		"teal_accent_energy": 0.62,
		"dof_enabled": false,
		"dof_focus_distance": 2.0,
		"dof_blur_amount": 0.07,
		"accent_fills": [],
	},
}


## M7 cinematic presets (mirror of configs/lighting/*.json; the JSON files override these at runtime when found).
## Role-structured: ambient / key / fill / rim / background_light / accent_light / practical_defaults / fog / tonemap / grade.
## Ambient energy stays inside 0.12-0.25 so shadows sculpt forms instead of washing them flat.
const CINEMATIC_PRESETS: Dictionary = {
	"cold_industrial": {
		"label": "Cool industrial interior",
		"ambient": {"color": "#1A2834", "energy": 0.18},
		"key": {"color": "#E4EEF2", "energy": 1.15, "dir": [-0.4529, -0.785, 0.4227], "shadow_blur": 1.15, "shadow_opacity": 0.78},
		"fill": {"color": "#3D5160", "energy": 0.22, "dir": [0.8104, -0.366, -0.4575]},
		"rim": {"color": "#8FD0DC", "energy": 0.48, "dir": [0.2681, -0.1931, -0.9438]},
		"practical_defaults": [{"id": "ceiling_strip", "color": "#C6D6DC", "energy": 0.55}, {"id": "console_cyan", "color": "#44C8E2", "energy": 0.62}],
		"background_light": {"color": "#2A3A48", "energy": 0.28, "dir": [0.0, -0.1483, -0.9889]},
		"accent_light": {"color": "#44C8E2", "energy": 0.35, "dir": [-0.2408, -0.4815, 0.8427]},
		"fog": {"enabled": true, "color": "#141D29", "density": 0.012, "energy": 0.16},
		"tonemap": {"mode": "aces", "exposure": 0.92, "white": 6.0},
		"grade": {"contrast": 1.08, "saturation": 0.78},
	},
	"low_key_suspense": {
		"label": "Low-key suspense",
		"ambient": {"color": "#121820", "energy": 0.12},
		"key": {"color": "#C9D5DC", "energy": 0.85, "dir": [-0.7722, -0.5899, 0.236], "shadow_blur": 0.45, "shadow_opacity": 0.92},
		"fill": {"color": "#24303A", "energy": 0.12, "dir": [0.7759, -0.2821, 0.5643]},
		"rim": {"color": "#8FB8C4", "energy": 0.62, "dir": [0.3703, -0.2328, -0.8993]},
		"practical_defaults": [{"id": "single_practical", "color": "#44C8E2", "energy": 0.32}],
		"background_light": {"color": "#1A2430", "energy": 0.12, "dir": [0.099, -0.099, -0.9901]},
		"accent_light": {"color": "#44C8E2", "energy": 0.22, "dir": [0.5482, -0.4796, 0.6852]},
		"fog": {"enabled": true, "color": "#101820", "density": 0.02, "energy": 0.12},
		"tonemap": {"mode": "aces", "exposure": 0.84, "white": 5.5},
		"grade": {"contrast": 1.18, "saturation": 0.7},
	},
	"soft_dialogue": {
		"label": "Soft dialogue",
		"ambient": {"color": "#243240", "energy": 0.22},
		"key": {"color": "#F2F6F8", "energy": 0.95, "dir": [-0.389, -0.6891, 0.6113], "shadow_blur": 2.6, "shadow_opacity": 0.55},
		"fill": {"color": "#A9BCC6", "energy": 0.38, "dir": [0.9094, -0.3248, -0.2598]},
		"rim": {"color": "#D5E4EA", "energy": 0.28, "dir": [0.1606, -0.2141, -0.9635]},
		"practical_defaults": [{"id": "bounce_panel", "color": "#C6D6DC", "energy": 0.4}],
		"background_light": {"color": "#344554", "energy": 0.32, "dir": [0.0, -0.1961, -0.9806]},
		"accent_light": {"color": "#44C8E2", "energy": 0.12, "dir": [-0.3586, -0.5976, 0.7171]},
		"fog": {"enabled": false, "color": "#243240", "density": 0.004, "energy": 0.0},
		"tonemap": {"mode": "aces", "exposure": 1.0, "white": 6.5},
		"grade": {"contrast": 1.02, "saturation": 0.84},
	},
	"high_contrast_drama": {
		"label": "High-contrast drama",
		"ambient": {"color": "#161E28", "energy": 0.14},
		"key": {"color": "#F3E6D4", "energy": 0.96, "dir": [-0.2036, -0.9366, 0.2851], "shadow_blur": 0.55, "shadow_opacity": 0.9},
		"fill": {"color": "#1E2A36", "energy": 0.10, "dir": [0.8758, -0.2569, 0.4087]},
		"rim": {"color": "#C9D7E0", "energy": 0.46, "dir": [0.4474, -0.1917, -0.8735]},
		"practical_defaults": [{"id": "edge_fixture", "color": "#C6D6DC", "energy": 0.22}],
		"background_light": {"color": "#121820", "energy": 0.18, "dir": [0.0, -0.2425, -0.9701]},
		"accent_light": {"color": "#44C8E2", "energy": 0.18, "dir": [0.2337, -0.5258, 0.8179]},
		"fog": {"enabled": true, "color": "#141C24", "density": 0.01, "energy": 0.1},
		"tonemap": {"mode": "aces", "exposure": 0.78, "white": 4.8},
		"grade": {"contrast": 1.24, "saturation": 0.8},
	},
	"red_alert": {
		"label": "Red alert",
		"ambient": {"color": "#1A1216", "energy": 0.13},
		"key": {"color": "#D5DEE6", "energy": 1.05, "dir": [-0.4258, -0.7984, 0.4258], "shadow_blur": 0.9, "shadow_opacity": 0.84},
		"fill": {"color": "#3A2428", "energy": 0.16, "dir": [0.8381, -0.3492, -0.4191]},
		"rim": {"color": "#EF4237", "energy": 0.55, "dir": [0.3249, -0.2166, -0.9206]},
		"practical_defaults": [{"id": "alert_beacon", "color": "#EF4237", "energy": 1.05}, {"id": "status_remain", "color": "#44C8E2", "energy": 0.18}],
		"background_light": {"color": "#2A181C", "energy": 0.22, "dir": [0.0494, -0.1482, -0.9877]},
		"accent_light": {"color": "#EF4237", "energy": 0.7, "dir": [0.1735, -0.6361, 0.7518]},
		"fog": {"enabled": true, "color": "#2A1418", "density": 0.016, "energy": 0.18},
		"tonemap": {"mode": "aces", "exposure": 0.88, "white": 5.2},
		"grade": {"contrast": 1.16, "saturation": 0.9},
	},
	"night_exterior": {
		"label": "Night exterior",
		"ambient": {"color": "#101820", "energy": 0.12},
		"key": {"color": "#C5D4E8", "energy": 0.72, "dir": [-0.2704, -0.757, 0.5948], "shadow_blur": 1.4, "shadow_opacity": 0.8},
		"fill": {"color": "#1A2838", "energy": 0.14, "dir": [0.7093, -0.3152, -0.6305]},
		"rim": {"color": "#E8EEF6", "energy": 0.7, "dir": [0.1043, -0.2608, -0.9597]},
		"practical_defaults": [{"id": "distant_window", "color": "#44C8E2", "energy": 0.4}],
		"background_light": {"color": "#141D29", "energy": 0.2, "dir": [0.0, -0.0499, -0.9988]},
		"accent_light": {"color": "#C6D6DC", "energy": 0.25, "dir": [-0.3841, -0.5121, 0.7682]},
		"fog": {"enabled": true, "color": "#1A2836", "density": 0.028, "energy": 0.22},
		"tonemap": {"mode": "aces", "exposure": 0.86, "white": 6.2},
		"grade": {"contrast": 1.1, "saturation": 0.72},
	},
	"daylight_natural": {
		"label": "Natural daylight",
		"ambient": {"color": "#C5D0D6", "energy": 0.25},
		"key": {"color": "#F4F7F8", "energy": 1.25, "dir": [-0.3582, -0.8391, 0.4093], "shadow_blur": 1.8, "shadow_opacity": 0.62},
		"fill": {"color": "#B7C6CE", "energy": 0.4, "dir": [0.7994, -0.3197, -0.5087]},
		"rim": {"color": "#F7FBFC", "energy": 0.22, "dir": [0.2141, -0.1606, -0.9635]},
		"practical_defaults": [{"id": "sky_opening", "color": "#E7EEF1", "energy": 0.35}],
		"background_light": {"color": "#D5E0E6", "energy": 0.5, "dir": [0.0, -0.0995, -0.995]},
		"accent_light": {"color": "#C6D6DC", "energy": 0.08, "dir": [-0.2182, -0.4364, 0.8729]},
		"fog": {"enabled": true, "color": "#D5E0E6", "density": 0.006, "energy": 0.2},
		"tonemap": {"mode": "aces", "exposure": 1.02, "white": 7.0},
		"grade": {"contrast": 1.04, "saturation": 0.9},
	},
	"warm_interior": {
		"label": "Warm interior",
		"ambient": {"color": "#3A2E26", "energy": 0.24},
		"key": {"color": "#FFD7B0", "energy": 1.05, "dir": [-0.3268, -0.8496, 0.4139], "shadow_blur": 2.2, "shadow_opacity": 0.6},
		"fill": {"color": "#C4A48A", "energy": 0.32, "dir": [0.89, -0.3012, -0.3423]},
		"rim": {"color": "#F3E2CC", "energy": 0.36, "dir": [0.2173, -0.1956, -0.9563]},
		"practical_defaults": [{"id": "room_lamp", "color": "#FFC48A", "energy": 0.8}],
		"background_light": {"color": "#4A3A30", "energy": 0.3, "dir": [0.0, -0.1961, -0.9806]},
		"accent_light": {"color": "#E7B48A", "energy": 0.22, "dir": [0.4576, -0.523, 0.7191]},
		"fog": {"enabled": false, "color": "#4A3A30", "density": 0.004, "energy": 0.0},
		"tonemap": {"mode": "aces", "exposure": 0.98, "white": 5.8},
		"grade": {"contrast": 1.06, "saturation": 0.92},
	},
	"backlit_silhouette": {
		"label": "Backlit silhouette",
		"ambient": {"color": "#141C24", "energy": 0.13},
		"key": {"color": "#F2F6F8", "energy": 1.55, "dir": [0.0498, -0.3485, -0.936], "shadow_blur": 0.7, "shadow_opacity": 0.88},
		"fill": {"color": "#2A3844", "energy": 0.16, "dir": [0.1013, -0.2532, 0.9621]},
		"rim": {"color": "#F7FBFC", "energy": 1.05, "dir": [0.0, -0.1961, -0.9806]},
		"practical_defaults": [{"id": "bright_opening", "color": "#C6D6DC", "energy": 0.9}],
		"background_light": {"color": "#D5E2E8", "energy": 0.7, "dir": [0.0, -0.0499, -0.9988]},
		"accent_light": {"color": "#44C8E2", "energy": 0.18, "dir": [0.3119, -0.3743, 0.8733]},
		"fog": {"enabled": true, "color": "#1A242C", "density": 0.014, "energy": 0.14},
		"tonemap": {"mode": "aces", "exposure": 0.9, "white": 5.0},
		"grade": {"contrast": 1.2, "saturation": 0.75},
	},
}

const CINEMATIC_DEFAULT_PRESET := "cold_industrial"
const CINEMATIC_AMBIENT_MIN := 0.12
const CINEMATIC_AMBIENT_MAX := 0.25
const CINEMATIC_MAX_PRACTICALS := 4

static var _preset_file_cache: Dictionary = {}


static func list_profiles() -> Array[String]:
	var names: Array[String] = []
	for key: Variant in PRESETS.keys():
		names.append(str(key))
	for ckey: Variant in CINEMATIC_PRESETS.keys():
		if not names.has(str(ckey)):
			names.append(str(ckey))
	names.sort()
	return names


static func has_profile(profile_name: String) -> bool:
	return PRESETS.has(profile_name) or CINEMATIC_PRESETS.has(profile_name)


static func get_preset(profile_name: String, overrides: Dictionary = {}) -> Dictionary:
	var is_cinematic: bool = not PRESETS.has(profile_name) and CINEMATIC_PRESETS.has(profile_name)
	var key: String = profile_name if (PRESETS.has(profile_name) or is_cinematic) else DEFAULT_PROFILE
	var merged: Dictionary = {}
	if is_cinematic:
		merged = _legacy_from_cinematic(key)
	else:
		merged = (PRESETS[key] as Dictionary).duplicate(true)
	merged["profile_name"] = key
	if not overrides.is_empty():
		# Support both canonical keys and legacy bay.gd lighting keys.
		var legacy_map := {
			"ambient": "ambient_color",
			"sun_color": "sun_color",
			"sun_energy": "sun_energy",
			"sun_dir": "sun_dir",
			"ambient_energy": "ambient_energy",
			"lamp_energy": "lamp_energy",
			"lamp_color": "lamp_color",
			"exposure": "exposure",
		}
		for k: Variant in overrides.keys():
			var ks: String = str(k)
			var target_k: String = str(legacy_map.get(ks, ks))
			merged[target_k] = overrides[k]
	return merged


static func get_rendering_method() -> String:
	var method: String = str(RenderingServer.get_current_rendering_method())
	if method == "":
		method = str(ProjectSettings.get_setting("rendering/renderer/rendering_method", "gl_compatibility"))
	return method.to_lower()


static func is_gl_compatibility() -> bool:
	return get_rendering_method() == "gl_compatibility"


static func is_dof_supported() -> bool:
	# Depth-of-field blur on CameraAttributesPractical is supported on Forward+ and Mobile.
	# On GL Compatibility we keep CameraAttributesPractical safely configured with DoF disabled
	# unless explicitly forced, avoiding driver artifacts or warnings.
	return not is_gl_compatibility()


static func create_camera_attributes(cfg: Dictionary) -> CameraAttributesPractical:
	var attrs := CameraAttributesPractical.new()
	attrs.exposure_multiplier = clampf(float(cfg.get("camera_exposure_multiplier", 1.0)), 0.25, 4.0)
	var requested_dof: bool = bool(cfg.get("dof_enabled", false))
	var force_dof: bool = bool(cfg.get("dof_force", false))
	var enable_dof: bool = requested_dof and (is_dof_supported() or force_dof)
	var focus_dist: float = maxf(float(cfg.get("dof_focus_distance", 2.2)), 0.35)
	var far_transition: float = maxf(float(cfg.get("dof_far_transition", 2.5)), 0.4)
	var near_transition: float = maxf(float(cfg.get("dof_near_transition", 0.6)), 0.2)
	var blur_amount: float = clampf(float(cfg.get("dof_blur_amount", 0.08)), 0.0, 0.35)
	attrs.dof_blur_far_enabled = enable_dof
	attrs.dof_blur_far_distance = focus_dist + maxf(float(cfg.get("dof_focus_span", 1.2)), 0.35)
	attrs.dof_blur_far_transition = far_transition
	attrs.dof_blur_near_enabled = enable_dof and bool(cfg.get("dof_near_enabled", false))
	attrs.dof_blur_near_distance = maxf(focus_dist - 0.7, 0.2)
	attrs.dof_blur_near_transition = near_transition
	attrs.dof_blur_amount = blur_amount
	return attrs


static func configure_world_environment(cfg: Dictionary, backdrop_opts: Dictionary = {}) -> WorldEnvironment:
	var env := Environment.new()
	var use_cyclorama: bool = bool(backdrop_opts.get("cyclorama", false))
	if use_cyclorama:
		env.background_mode = Environment.BG_COLOR
		var sky_c: Variant = backdrop_opts.get("sky_color", Color("#1d3f86"))
		env.background_color = sky_c as Color if sky_c is Color else Color(str(sky_c))
	else:
		env.background_mode = Environment.BG_SKY
		var palette_v: Variant = backdrop_opts.get("palette", {})
		var palette: Dictionary = palette_v as Dictionary if palette_v is Dictionary else {}
		var sky := Sky.new()
		var sky_mat := ProceduralSkyMaterial.new()
		sky_mat.sky_top_color = Color(str(palette.get("sky_top", "#3f7fc6")))
		sky_mat.sky_horizon_color = Color(str(palette.get("horizon", "#c4dcee")))
		sky_mat.sky_curve = 0.12
		sky_mat.ground_bottom_color = Color(str(palette.get("rock", "#9fb0c2")))
		sky_mat.ground_horizon_color = Color(str(palette.get("horizon", "#c4dcee")))
		sky.sky_material = sky_mat
		env.sky = sky

	env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	env.ambient_light_color = Color(str(cfg.get("ambient_color", "#a2b4cc")))
	env.ambient_light_energy = clampf(float(cfg.get("ambient_energy", 0.58)), 0.05, 2.5)

	# Stylized semi-realistic ACES Filmic tonemapping.
	var tonemap_name: String = str(cfg.get("tonemap_mode", "aces")).to_lower()
	match tonemap_name:
		"linear":
			env.tonemap_mode = Environment.TONE_MAPPER_LINEAR
		"reinhard":
			env.tonemap_mode = Environment.TONE_MAPPER_REINHARDT
		"filmic":
			env.tonemap_mode = Environment.TONE_MAPPER_FILMIC
		_:
			env.tonemap_mode = Environment.TONE_MAPPER_ACES
	env.tonemap_exposure = clampf(float(cfg.get("exposure", 1.04)), 0.2, 3.0)
	env.tonemap_white = clampf(float(cfg.get("tonemap_white", 6.0)), 1.0, 16.0)

	# Subtle glow (safe on both GL Compatibility and Forward+; avoid heavy SDFGI/SSAO/SSIL).
	var glow_on: bool = bool(cfg.get("glow_enabled", true))
	env.glow_enabled = glow_on
	if glow_on:
		env.glow_intensity = clampf(float(cfg.get("glow_intensity", 0.34)), 0.0, 1.5)
		env.glow_strength = clampf(float(cfg.get("glow_strength", 0.68)), 0.0, 1.5)
		env.glow_bloom = clampf(float(cfg.get("glow_bloom", 0.07)), 0.0, 0.4)
		env.glow_hdr_threshold = clampf(float(cfg.get("glow_hdr_threshold", 1.05)), 0.5, 4.0)
		env.glow_blend_mode = Environment.GLOW_BLEND_MODE_SOFTLIGHT

	# Atmospheric exponential fog (supported on GL Compatibility & Forward+).
	var fog_on: bool = bool(cfg.get("fog_enabled", false))
	env.fog_enabled = fog_on
	if fog_on:
		env.fog_mode = Environment.FOG_MODE_EXPONENTIAL
		env.fog_light_color = Color(str(cfg.get("fog_color", "#4b6880")))
		env.fog_light_energy = clampf(float(cfg.get("fog_energy", 0.85)), 0.0, 2.0)
		env.fog_density = clampf(float(cfg.get("fog_density", 0.015)), 0.0, 0.25)
		env.fog_sky_affect = clampf(float(cfg.get("fog_sky_affect", 0.35)), 0.0, 1.0)

	if bool(cfg.get("adjustment_enabled", false)):
		env.adjustment_enabled = true
		env.adjustment_brightness = clampf(float(cfg.get("adjustment_brightness", 1.0)), 0.4, 2.0)
		env.adjustment_contrast = clampf(float(cfg.get("adjustment_contrast", 1.0)), 0.5, 2.0)
		env.adjustment_saturation = clampf(float(cfg.get("adjustment_saturation", 1.0)), 0.0, 2.0)

	var world := WorldEnvironment.new()
	world.name = "WorldEnvironment"
	world.environment = env
	world.camera_attributes = create_camera_attributes(cfg)
	return world


static func apply_profile(
	parent: Node3D,
	profile_name: String,
	room_min: Vector3,
	room_max: Vector3,
	overrides: Dictionary = {},
	backdrop_opts: Dictionary = {}
) -> Node3D:
	var cfg: Dictionary = get_preset(profile_name, overrides)
	var rig := Node3D.new()
	rig.name = "LightingRig"
	parent.add_child(rig)
	var tracked: Array = []

	var world: WorldEnvironment = configure_world_environment(cfg, backdrop_opts)
	rig.add_child(world)

	var room_center: Vector3 = (room_min + room_max) * 0.5
	var room_size: Vector3 = room_max - room_min

	# Primary key directional light with soft shadows (SHADOW_ORTHOGONAL is clean & cheap).
	var key := DirectionalLight3D.new()
	key.name = "KeyLight"
	var key_dir: Vector3 = _vec3(cfg.get("sun_dir", null), Vector3(-0.38, -0.52, 0.76)).normalized()
	key.transform.basis = Basis.looking_at(key_dir, Vector3.UP)
	key.light_energy = float(cfg.get("sun_energy", 1.10))
	key.light_color = Color(str(cfg.get("sun_color", "#d6e4ff")))
	key.sky_mode = DirectionalLight3D.SKY_MODE_LIGHT_ONLY
	key.shadow_enabled = bool(cfg.get("shadows_enabled", true))
	key.shadow_blur = clampf(float(cfg.get("shadow_blur", 1.6)), 0.2, 4.0)
	key.shadow_bias = 0.04
	key.shadow_normal_bias = 1.2
	key.shadow_opacity = clampf(float(cfg.get("shadow_opacity", 0.82)), 0.2, 1.0)
	key.directional_shadow_mode = DirectionalLight3D.SHADOW_ORTHOGONAL
	key.directional_shadow_max_distance = maxf(room_size.length() * 2.0, 26.0)
	rig.add_child(key)
	tracked.append({"light": key, "base": key.light_energy, "group": "key"})

	# Clean backlight / rim directional light (shadowless for crisp actor silhouettes).
	var rim_energy: float = float(cfg.get("rim_energy", 0.35))
	if rim_energy > 0.01:
		var rim := DirectionalLight3D.new()
		rim.name = "RimLight"
		var rim_dir: Vector3 = _vec3(cfg.get("rim_dir", null), Vector3(0.46, -0.34, -0.82)).normalized()
		rim.transform.basis = Basis.looking_at(rim_dir, Vector3.UP)
		rim.light_energy = rim_energy
		rim.light_color = Color(str(cfg.get("rim_color", "#c8e2ff")))
		rim.sky_mode = DirectionalLight3D.SKY_MODE_LIGHT_ONLY
		rim.shadow_enabled = false
		rig.add_child(rim)
		tracked.append({"light": rim, "base": rim.light_energy, "group": "rim"})

	# Overhead interior lights adapted to room dimensions.
	var lamp_layout: String = str(cfg.get("lamp_layout", "grid"))
	var lamp_color := Color(str(cfg.get("lamp_color", "#ffeedb")))
	var lamp_energy: float = float(cfg.get("lamp_energy", 0.68))
	var lamp_range: float = float(cfg.get("lamp_range", 6.5))
	var lamp_atten: float = float(cfg.get("lamp_attenuation", 1.2))
	var lamp_y: float = room_max.y - 0.42

	if lamp_layout == "corridor_pools":
		var along_z: bool = room_size.z >= room_size.x
		var span: float = room_size.z if along_z else room_size.x
		var count: int = clampi(int(round(span / 3.4)), 2, 7)
		for i in count:
			var t: float = (float(i) + 0.5) / float(count)
			var pos := Vector3(
				room_center.x if along_z else lerpf(room_min.x + 0.9, room_max.x - 0.9, t),
				lamp_y,
				lerpf(room_min.z + 0.9, room_max.z - 0.9, t) if along_z else room_center.z
			)
			var pool := SpotLight3D.new()
			pool.name = "CorridorPool_%d" % i
			pool.position = pos
			pool.rotation_degrees = Vector3(-90.0, 0.0, 0.0)
			pool.spot_range = maxf(lamp_range, room_size.y + 1.4)
			pool.spot_angle = 54.0
			pool.spot_angle_attenuation = 0.65
			pool.spot_attenuation = lamp_atten
			pool.light_energy = lamp_energy * 1.45
			pool.light_color = lamp_color
			pool.shadow_enabled = false
			rig.add_child(pool)
			tracked.append({"light": pool, "base": pool.light_energy, "group": "overhead"})
	else:
		var cols: int = 1 if room_size.x < 5.5 else 2
		var rows: int = clampi(int(round(room_size.z / 3.4)), 2, 4)
		for ix in cols:
			var lx: float = room_center.x if cols == 1 else lerpf(room_min.x + room_size.x * 0.26, room_max.x - room_size.x * 0.26, float(ix))
			for iz in rows:
				var tz: float = (float(iz) + 0.5) / float(rows)
				var lz: float = lerpf(room_min.z + 0.9, room_max.z - 0.9, tz)
				var lamp := OmniLight3D.new()
				lamp.name = "OverheadLamp_%d_%d" % [ix, iz]
				lamp.position = Vector3(lx, lamp_y, lz)
				lamp.omni_range = lamp_range
				lamp.omni_attenuation = lamp_atten
				lamp.light_energy = lamp_energy
				lamp.light_color = lamp_color
				lamp.shadow_enabled = false
				rig.add_child(lamp)
				tracked.append({"light": lamp, "base": lamp.light_energy, "group": "overhead"})

	# Profile-specific accent & dynamic lights.
	var dynamic_lights: Array[Dictionary] = []
	var pulse_mode: String = str(cfg.get("pulse_mode", "none"))
	if pulse_mode == "alert":
		var alert_a := OmniLight3D.new()
		alert_a.name = "AlertAccent_L"
		alert_a.position = Vector3(room_min.x + 0.7, room_max.y - 0.55, room_center.z)
		alert_a.omni_range = maxf(room_size.x * 0.75, 5.5)
		alert_a.omni_attenuation = 1.3
		alert_a.light_color = Color(str(cfg.get("alert_primary_color", "#ff3b24")))
		alert_a.light_energy = float(cfg.get("alert_energy_max", 1.25)) * 0.65
		alert_a.shadow_enabled = false
		rig.add_child(alert_a)
		dynamic_lights.append({
			"light": alert_a,
			"mode": "alert",
			"phase": 0.0,
			"hz": float(cfg.get("pulse_hz", 1.15)),
			"min": float(cfg.get("alert_energy_min", 0.25)),
			"max": float(cfg.get("alert_energy_max", 1.25)),
		})

		var alert_b := OmniLight3D.new()
		alert_b.name = "AlertAccent_R"
		alert_b.position = Vector3(room_max.x - 0.7, room_max.y - 0.55, room_center.z)
		alert_b.omni_range = maxf(room_size.x * 0.75, 5.5)
		alert_b.omni_attenuation = 1.3
		alert_b.light_color = Color(str(cfg.get("alert_secondary_color", "#ff9e2c")))
		alert_b.light_energy = float(cfg.get("alert_energy_max", 1.25)) * 0.55
		alert_b.shadow_enabled = false
		rig.add_child(alert_b)
		dynamic_lights.append({
			"light": alert_b,
			"mode": "alert",
			"phase": PI,
			"hz": float(cfg.get("pulse_hz", 1.15)),
			"min": float(cfg.get("alert_energy_min", 0.25)),
			"max": float(cfg.get("alert_energy_max", 1.15)),
		})

		# Readable warm-neutral center character fill so faces stay clear under alert tint.
		var face_fill := OmniLight3D.new()
		face_fill.name = "AlertFaceKeyFill"
		face_fill.position = Vector3(room_center.x, minf(room_max.y - 0.9, 2.1), room_center.z)
		face_fill.omni_range = maxf(room_size.length() * 0.65, 6.0)
		face_fill.omni_attenuation = 1.0
		face_fill.light_color = Color(str(cfg.get("face_fill_color", "#ffe9d4")))
		face_fill.light_energy = float(cfg.get("face_fill_energy", 0.55))
		face_fill.shadow_enabled = false
		rig.add_child(face_fill)
	elif pulse_mode == "storm":
		var strobe := DirectionalLight3D.new()
		strobe.name = "StormStrobe"
		strobe.transform.basis = Basis.looking_at(Vector3(0.35, -0.55, 0.75).normalized(), Vector3.UP)
		strobe.light_color = Color(str(cfg.get("strobe_color", "#c8ecff")))
		strobe.light_energy = float(cfg.get("strobe_energy_min", 0.08))
		strobe.sky_mode = DirectionalLight3D.SKY_MODE_LIGHT_ONLY
		strobe.shadow_enabled = false
		rig.add_child(strobe)
		dynamic_lights.append({
			"light": strobe,
			"mode": "storm",
			"phase": 0.0,
			"hz": float(cfg.get("pulse_hz", 0.65)),
			"min": float(cfg.get("strobe_energy_min", 0.08)),
			"max": float(cfg.get("strobe_energy_max", 0.95)),
		})

	if cfg.has("teal_accent_color") and float(cfg.get("teal_accent_energy", 0.0)) > 0.0:
		var teal := OmniLight3D.new()
		teal.name = "MedLabTealAccent"
		teal.position = Vector3(room_min.x + 1.2, 1.55, room_min.z + 1.4)
		teal.omni_range = 4.8
		teal.omni_attenuation = 1.2
		teal.light_color = Color(str(cfg["teal_accent_color"]))
		teal.light_energy = float(cfg["teal_accent_energy"])
		teal.shadow_enabled = false
		rig.add_child(teal)

	# Custom fill lights from overrides (e.g. ConsoleGlow, FaceFill, WindowSpill).
	var fills_value: Variant = cfg.get("fills", [])
	if fills_value is Array:
		for fill_value: Variant in fills_value as Array:
			if not fill_value is Dictionary:
				continue
			var fill: Dictionary = fill_value as Dictionary
			var light := OmniLight3D.new()
			light.name = str(fill.get("id", "Fill"))
			light.position = _vec3(fill.get("pos", null), Vector3(room_center.x, 1.8, room_center.z))
			light.omni_range = float(fill.get("range", 4.0))
			light.omni_attenuation = float(fill.get("attenuation", 1.2))
			light.light_energy = float(fill.get("energy", 0.6))
			light.light_color = Color(str(fill.get("color", "#ffffff")))
			light.shadow_enabled = false
			rig.add_child(light)

	# Dedicated close-up & dark-scene character face exposure light (BUG-005 / BUG-013).
	var char_face_fill := OmniLight3D.new()
	char_face_fill.name = "CharacterFaceFill"
	char_face_fill.position = Vector3(room_center.x, 1.75, room_center.z)
	char_face_fill.omni_range = 2.8
	char_face_fill.omni_attenuation = 1.6
	char_face_fill.light_color = Color("#fff2e2")
	char_face_fill.light_energy = 0.0
	char_face_fill.shadow_enabled = false
	rig.add_child(char_face_fill)

	# Dedicated event-driven tactical alert wash (BUG-012).
	var event_alert := OmniLight3D.new()
	event_alert.name = "EventAlertWash"
	event_alert.position = Vector3(room_center.x, maxf(room_max.y - 0.32, 2.2), room_center.z)
	event_alert.omni_range = maxf(room_max.x - room_min.x, room_max.z - room_min.z) * 1.15
	event_alert.omni_attenuation = 1.1
	event_alert.light_color = Color("#ff2a1a")
	event_alert.light_energy = 0.0
	event_alert.shadow_enabled = false
	rig.add_child(event_alert)

	var emergency := OmniLight3D.new()
	emergency.name = "EventEmergencyWash"
	emergency.position = Vector3(room_center.x, maxf(room_max.y - 0.28, 2.15), room_center.z)
	emergency.omni_range = maxf(room_size.x, room_size.z) * 1.25
	emergency.omni_attenuation = 1.05
	emergency.light_color = Color("#ff5a18")
	emergency.light_energy = 0.0
	emergency.shadow_enabled = false
	rig.add_child(emergency)

	var lightning := DirectionalLight3D.new()
	lightning.name = "EventLightningKick"
	# Window-only bolt: shines in from outside the front glass, never a room-filling omni.
	lightning.transform.basis = Basis.looking_at(Vector3(0.08, -0.36, 1.0).normalized(), Vector3.UP)
	lightning.light_color = Color("#d5e6f4")
	lightning.light_energy = 0.0
	lightning.shadow_enabled = false
	lightning.sky_mode = DirectionalLight3D.SKY_MODE_LIGHT_ONLY
	rig.add_child(lightning)

	var array_lock := OmniLight3D.new()
	array_lock.name = "EventArrayLockSpill"
	array_lock.position = Vector3(room_center.x, 1.65, room_min.z + minf(1.1, room_size.z * 0.2))
	array_lock.omni_range = maxf(room_size.z * 0.85, 5.5)
	array_lock.omni_attenuation = 1.15
	array_lock.light_color = Color("#39ffc0")
	array_lock.light_energy = 0.0
	array_lock.shadow_enabled = false
	rig.add_child(array_lock)

	rig.set_meta("profile_name", str(cfg.get("profile_name", DEFAULT_PROFILE)))
	rig.set_meta("world_env", world)
	rig.set_meta("dynamic_lights", dynamic_lights)
	rig.set_meta("tracked_lights", tracked)
	rig.set_meta("char_face_fill", char_face_fill)
	rig.set_meta("event_alert", event_alert)
	rig.set_meta("event_emergency", emergency)
	rig.set_meta("event_lightning", lightning)
	rig.set_meta("event_array_lock", array_lock)
	rig.set_meta("room_min", room_min)
	rig.set_meta("room_max", room_max)
	rig.set_meta("base_ambient_energy", float(cfg.get("ambient_energy", 0.55)))
	rig.set_meta("base_exposure", float(cfg.get("exposure", 1.0)))
	rig.set_meta("array_lock_held", false)
	return rig


## Extra practicals for a resolved RetroArtProfile. Neutral profiles no-op.
static func apply_art_profile(rig: Node3D, profile: Dictionary) -> void:
	if rig == null or not bool(profile.get("enabled", false)):
		return
	if bool(rig.get_meta("art_decorated", false)):
		return
	var preset := str(profile.get("preset", ""))
	var room_min: Vector3 = rig.get_meta("room_min", Vector3(-7.0, 0.0, -5.0)) as Vector3
	var room_max: Vector3 = rig.get_meta("room_max", Vector3(7.0, 3.4, 5.0)) as Vector3
	var center: Vector3 = (room_min + room_max) * 0.5
	match preset:
		"ps2_urban":
			_add_fill(rig, "RetroFillMagenta", Vector3(room_min.x + 1.1, 1.7, center.z), Color("#c45cff"), 0.42, 7.5)
			_add_fill(rig, "RetroFillTeal", Vector3(room_max.x - 1.1, 1.35, center.z + 0.4), Color("#14b8b0"), 0.48, 7.2)
			_add_fill(rig, "RetroShadowFill", Vector3(center.x, 0.42, center.z), Color("#6d8c96"), 0.34, maxf(room_max.x - room_min.x, 8.0))
			_lift_retro_ambient(rig)
		"retro_industrial_scifi":
			_add_fill(rig, "RetroSlateFill", Vector3(center.x, 1.85, room_max.z - 1.15), Color("#7d92a4"), 0.22, 6.4)
			_add_fill(rig, "RetroCoolRimFill", Vector3(room_min.x + 1.3, 1.55, center.z), Color("#9eb4c6"), 0.18, 5.6)
			_add_fill(rig, "RetroShadowFill", Vector3(center.x, 0.42, center.z), Color("#6d8c96"), 0.32, maxf(room_max.x - room_min.x, 8.0))
			_lift_retro_ambient(rig)
			_apply_industrial_grade(rig)
		"retro_horror":
			var spot := SpotLight3D.new()
			spot.name = "RetroHorrorCone"
			spot.position = Vector3(center.x, room_max.y - 0.18, center.z)
			spot.rotation_degrees = Vector3(-78.0, 18.0, 0.0)
			spot.spot_range = maxf(room_max.y + 1.5, 4.5)
			spot.spot_angle = 24.0
			spot.spot_angle_attenuation = 0.45
			spot.light_color = Color("#d5e6f5")
			spot.light_energy = 2.6
			spot.shadow_enabled = false
			rig.add_child(spot)
		"retro_military":
			var top := SpotLight3D.new()
			top.name = "RetroBunkerTop"
			top.position = Vector3(center.x, room_max.y - 0.16, center.z)
			top.rotation_degrees = Vector3(-90.0, 0.0, 0.0)
			top.spot_range = maxf(room_max.y + 0.8, 4.0)
			top.spot_angle = 42.0
			top.light_color = Color("#e4e0d2")
			top.light_energy = 1.35
			top.shadow_enabled = false
			rig.add_child(top)
			_add_fill(rig, "RetroBunkerFill", Vector3(center.x, 1.15, room_max.z - 1.0), Color("#6d7464"), 0.28, 6.0)
		_:
			pass
	rig.set_meta("art_preset", preset)
	_clamp_named_face_lights(rig)
	rig.set_meta("art_decorated", true)


static func _lift_retro_ambient(rig: Node3D) -> void:
	if not rig.has_meta("world_env"):
		return
	var world: WorldEnvironment = rig.get_meta("world_env") as WorldEnvironment
	if world == null or world.environment == null:
		return
	var env := world.environment
	env.ambient_light_energy = maxf(env.ambient_light_energy, 0.64)
	env.ambient_light_color = env.ambient_light_color.lerp(Color("#8ea4b0"), 0.22)
	env.tonemap_exposure = clampf(env.tonemap_exposure, 0.92, 1.08)
	rig.set_meta("base_ambient_energy", env.ambient_light_energy)
	rig.set_meta("base_exposure", env.tonemap_exposure)


static func _apply_industrial_grade(rig: Node3D) -> void:
	if rig.has_meta("world_env"):
		var world: WorldEnvironment = rig.get_meta("world_env") as WorldEnvironment
		if world != null and world.environment != null:
			var env := world.environment
			env.ambient_light_color = Color("#7d92a4")
			env.ambient_light_energy = clampf(env.ambient_light_energy, 0.50, 0.68)
			env.tonemap_exposure = minf(env.tonemap_exposure, 1.0)
			if env.glow_enabled:
				env.glow_intensity = minf(env.glow_intensity, 0.18)
				env.glow_hdr_threshold = maxf(env.glow_hdr_threshold, 1.3)
			if env.sky != null and env.sky.sky_material is ProceduralSkyMaterial:
				var sky_mat := env.sky.sky_material as ProceduralSkyMaterial
				sky_mat.sky_top_color = Color("#1a222c")
				sky_mat.sky_horizon_color = Color("#3a4652")
				sky_mat.ground_bottom_color = Color("#141a16")
				sky_mat.ground_horizon_color = Color("#2a3330")
				sky_mat.sky_curve = 0.18
			rig.set_meta("base_ambient_energy", env.ambient_light_energy)
			rig.set_meta("base_exposure", env.tonemap_exposure)
	if rig.has_meta("tracked_lights"):
		var tracked: Variant = rig.get_meta("tracked_lights")
		if tracked is Array:
			for item: Variant in tracked as Array:
				if not item is Dictionary:
					continue
				var entry: Dictionary = item as Dictionary
				var light: Light3D = entry.get("light", null) as Light3D
				if light == null:
					continue
				if str(light.name) == "KeyLight":
					light.light_color = Color("#f2e9dc")
					light.light_energy = minf(light.light_energy, 0.85)
					entry["base"] = light.light_energy
				elif str(light.name) == "RimLight":
					light.light_color = Color("#b7c9d8")
					entry["base"] = light.light_energy
				elif str(entry.get("group", "")) == "overhead":
					light.light_color = Color("#d5e0ea")
	if rig.has_meta("char_face_fill"):
		var face: OmniLight3D = rig.get_meta("char_face_fill") as OmniLight3D
		if face != null:
			face.light_color = Color("#f2e9dc")


static func _clamp_named_face_lights(rig: Node3D) -> void:
	for child: Node in rig.get_children():
		if not child is OmniLight3D:
			continue
		var light := child as OmniLight3D
		var node_name := str(light.name).to_lower()
		if node_name.contains("face"):
			light.light_energy = minf(light.light_energy, 0.32)
			if str(rig.get_meta("art_preset", "")) == "retro_industrial_scifi":
				light.light_color = Color("#f2e9dc")
			elif light.light_color.r > 0.92 and light.light_color.g > 0.84:
				light.light_color = Color("#f0ddc8")


static func _apply_storm_sky(rig: Node3D, env: Environment, storm_c: float) -> void:
	if not rig.has_meta("clear_bg"):
		rig.set_meta("clear_bg", env.background_color)
		rig.set_meta("clear_fog", env.fog_enabled)
		rig.set_meta("clear_fog_density", env.fog_density)
		rig.set_meta("clear_fog_color", env.fog_light_color)
		if env.sky != null and env.sky.sky_material is ProceduralSkyMaterial:
			var sky_mat := env.sky.sky_material as ProceduralSkyMaterial
			rig.set_meta("clear_sky_top", sky_mat.sky_top_color)
			rig.set_meta("clear_sky_horizon", sky_mat.sky_horizon_color)
			rig.set_meta("clear_ground_horizon", sky_mat.ground_horizon_color)
	var bg0: Color = rig.get_meta("clear_bg") as Color
	var u := 0.0
	if storm_c > 0.1:
		u = clampf((storm_c - 0.1) / 0.9, 0.0, 1.0)
	env.background_color = bg0.lerp(Color("#121820"), u)
	if env.sky != null and env.sky.sky_material is ProceduralSkyMaterial and rig.has_meta("clear_sky_top"):
		var sky_mat2 := env.sky.sky_material as ProceduralSkyMaterial
		var top0: Color = rig.get_meta("clear_sky_top") as Color
		var hor0: Color = rig.get_meta("clear_sky_horizon") as Color
		var gnd0: Color = rig.get_meta("clear_ground_horizon") as Color
		sky_mat2.sky_top_color = top0.lerp(Color("#141c24"), u)
		sky_mat2.sky_horizon_color = hor0.lerp(Color("#3d4a56"), u)
		sky_mat2.ground_horizon_color = gnd0.lerp(Color("#1a221c"), u)
		sky_mat2.sky_curve = lerpf(0.12, 0.22, u)
	if u > 0.02:
		env.fog_enabled = true
		env.fog_light_color = Color("#2a3338")
		env.fog_density = lerpf(float(rig.get_meta("clear_fog_density", 0.0)), 0.012, u)
		env.fog_sky_affect = maxf(env.fog_sky_affect, 0.8)
	else:
		env.fog_enabled = bool(rig.get_meta("clear_fog", false))
		env.fog_density = float(rig.get_meta("clear_fog_density", env.fog_density))
		env.fog_light_color = rig.get_meta("clear_fog_color", env.fog_light_color) as Color


static func _add_fill(rig: Node3D, node_name: String, pos: Vector3, color: Color, energy: float, range_m: float) -> void:
	var light := OmniLight3D.new()
	light.name = node_name
	light.position = pos
	light.omni_range = range_m
	light.omni_attenuation = 1.25
	light.light_color = color
	light.light_energy = energy
	light.shadow_enabled = false
	rig.add_child(light)


## Deterministic storm bolt: one primary flash and a short secondary flicker per 2.4s.
static func storm_flash_amount(time_sec: float, storm_intensity: float) -> float:
	if storm_intensity < 0.02:
		return 0.0
	var cycle: float = fmod(maxf(time_sec, 0.0), 2.4)
	var bolt := 0.0
	if cycle < 0.055:
		bolt = 1.0 - cycle / 0.055
	elif cycle > 1.05 and cycle < 1.12:
		bolt = 0.55 * (1.0 - (cycle - 1.05) / 0.07)
	return bolt * clampf(storm_intensity, 0.0, 1.0)


## Overhead blackout stutter. Returns 1.0 when flicker is off.
static func power_stutter_mul(time_sec: float, flicker: float) -> float:
	var amount: float = clampf(flicker, 0.0, 1.0)
	if amount < 0.01:
		return 1.0
	var pattern: Array[float] = [0.18, 0.30, 0.16, 0.26, 0.22, 0.32, 0.17]
	var idx: int = int(floor(maxf(time_sec, 0.0) * 14.0)) % pattern.size()
	return lerpf(1.0, pattern[idx], amount)


## Automatically illuminates primary subject's face during close-ups & dark scenes
## without washing out surrounding walls (BUG-005 / BUG-013).
static func update_subject_fill(rig: Node3D, cam_pos: Vector3, subject_head: Vector3, shot_type: String) -> void:
	if rig == null or not rig.has_meta("char_face_fill"):
		return
	var fill: OmniLight3D = rig.get_meta("char_face_fill") as OmniLight3D
	if fill == null or not is_instance_valid(fill):
		return
	if subject_head == Vector3.ZERO:
		fill.light_energy = 0.0
		return
	var prof: String = str(rig.get_meta("profile_name", "day_bay"))
	var to_cam: Vector3 = (cam_pos - subject_head)
	var dist: float = to_cam.length()
	if dist < 0.05:
		fill.light_energy = 0.0
		return
	var dir_c: Vector3 = to_cam / dist
	if bool(rig.get_meta("shot_rig", false)):
		# Cinematic rig: small face-readability fill, scaled by shot size, off for silhouettes.
		fill.position = subject_head + dir_c * minf(0.9, dist * 0.55) + Vector3(0.0, 0.2, 0.0)
		var st_name: String = shot_type.to_lower()
		# Close-up face fill used to sit at 0.34 and, with the drama key, chalked skin (mean luma ~124).
		var amount := 0.05
		if st_name in ["close_up", "closeup", "extreme_close_up", "reaction"]:
			amount = 0.07
		elif st_name == "insert":
			amount = 0.04
		elif st_name in ["over_the_shoulder", "over_shoulder", "medium", "two_shot", "rover_medium"]:
			amount = 0.09
		if prof == "backlit_silhouette":
			amount = 0.09
		elif prof == "high_contrast_drama":
			# Warm camera-side fill. The cool #D7E2EA fill plus bay cyan read as green skin.
			amount = 0.12
		if prof == "high_contrast_drama" or prof == "backlit_silhouette":
			fill.light_color = Color("#F4E0C4")
		else:
			fill.light_color = Color("#E7D7C8")
		fill.omni_range = 2.2
		fill.light_energy = amount
		return
	# Place soft key fill 0.85m in front & slightly above eye line toward camera.
	fill.position = subject_head + dir_c * minf(0.85, dist * 0.55) + Vector3(0.0, 0.22, 0.0)
	var is_closeup: bool = shot_type in ["close_up", "closeup", "extreme_close_up", "reaction", "over_the_shoulder", "over_shoulder"]
	var is_dark: bool = prof in ["dim_corridor", "night_alert", "storm_exterior"]
	# Same fill on wide and close shots so a cut does not pop the exposure.
	if is_dark:
		fill.light_energy = 0.4
		fill.omni_range = 3.4
	elif is_closeup and prof != "med_lab":
		fill.light_energy = 0.08
		fill.omni_range = 2.2
	else:
		fill.light_energy = 0.0
	if prof == "high_contrast_drama" or is_closeup:
		fill.light_energy = minf(fill.light_energy, 0.05 if prof == "high_contrast_drama" else 0.12)
	else:
		fill.light_energy = minf(fill.light_energy, 0.32)
	if str(rig.get_meta("art_preset", "")) == "retro_industrial_scifi":
		fill.light_color = Color("#f2e9dc")
	else:
		fill.light_color = Color("#f0ddc8")


## Modulates scene lighting in response to SceneEventController events.
## `event_state` carries power_flicker, array_restore, and storm timing.
## Calling it with an empty state preserves the original alert/storm exposure path.
static func apply_event_feedback(rig: Node3D, alert_pulse: float, storm_intensity: float, signal_lost: bool, time_sec: float, event_state: Dictionary = {}) -> void:
	if rig == null:
		return
	if rig.has_meta("event_alert"):
		var alert_l: OmniLight3D = rig.get_meta("event_alert") as OmniLight3D
		if alert_l != null and is_instance_valid(alert_l):
			alert_l.light_energy = 1.65 * clampf(alert_pulse, 0.0, 1.0)

	var flicker: float = clampf(float(event_state.get("power_flicker", 0.0)), 0.0, 1.0)
	var stutter: float = power_stutter_mul(time_sec, flicker)
	var flash: float = storm_flash_amount(time_sec, storm_intensity)
	var storm_c: float = clampf(storm_intensity, 0.0, 1.0)
	if rig.has_meta("tracked_lights"):
		var tracked: Variant = rig.get_meta("tracked_lights")
		if tracked is Array:
			for item: Variant in tracked as Array:
				if not item is Dictionary:
					continue
				var entry: Dictionary = item as Dictionary
				var light: Light3D = entry.get("light", null) as Light3D
				if light == null or not is_instance_valid(light):
					continue
				var base_e: float = float(entry.get("base", light.light_energy))
				var group: String = str(entry.get("group", ""))
				if group == "overhead":
					light.light_energy = base_e * stutter
				elif group == "key":
					var key_mul := 1.0
					if flicker > 0.01:
						key_mul = lerpf(1.0, clampf(stutter, 0.15, 0.35), flicker)
					light.light_energy = base_e * key_mul
				elif group == "rim":
					light.light_energy = base_e * lerpf(1.0, 0.75, flicker)

	if rig.has_meta("event_emergency"):
		var emerg: OmniLight3D = rig.get_meta("event_emergency") as OmniLight3D
		if emerg != null and is_instance_valid(emerg):
			if flicker > 0.01:
				var dip := clampf(stutter, 0.15, 0.35)
				emerg.light_energy = lerpf(0.06, 0.28, 1.0 - dip) * flicker
				emerg.light_color = Color("#9a2a18") if dip < 0.24 else Color("#c46a22")
			else:
				emerg.light_energy = 0.0

	if rig.has_meta("event_lightning"):
		var bolt: Light3D = rig.get_meta("event_lightning") as Light3D
		if bolt != null and is_instance_valid(bolt):
			bolt.light_energy = minf(flash * 1.6, 1.8)

	var restore_amt: float = clampf(float(event_state.get("array_restore", 0.0)), 0.0, 1.5)
	var restore_u: float = clampf(float(event_state.get("array_restore_u", 0.0)), 0.0, 1.0)
	var fault: bool = bool(event_state.get("array_fault", signal_lost))
	if restore_amt > 0.1 and restore_u > 0.75:
		rig.set_meta("array_lock_held", true)
	if fault and restore_amt < 0.05:
		rig.set_meta("array_lock_held", false)
	var held_lock: bool = bool(rig.get_meta("array_lock_held", false))
	if rig.has_meta("event_array_lock"):
		var lock_l: OmniLight3D = rig.get_meta("event_array_lock") as OmniLight3D
		if lock_l != null and is_instance_valid(lock_l):
			if restore_amt > 0.05:
				lock_l.light_color = Color("#ff2a18").lerp(Color("#39ffc0"), restore_u)
				lock_l.light_energy = 1.35 * restore_u * minf(restore_amt, 1.0)
			elif held_lock and not fault:
				lock_l.light_color = Color("#39ffc0")
				lock_l.light_energy = 0.55
			elif fault or signal_lost:
				lock_l.light_color = Color("#ff3a22")
				lock_l.light_energy = 0.34
			else:
				lock_l.light_energy = 0.0

	if rig.has_meta("world_env"):
		var world: WorldEnvironment = rig.get_meta("world_env") as WorldEnvironment
		if world != null and world.environment != null:
			var base_exp: float = float(rig.get_meta("base_exposure", 1.0))
			var base_amb: float = float(rig.get_meta("base_ambient_energy", 0.55))
			var exposure := base_exp * (1.0 - 0.04 * storm_c)
			var amb := base_amb * (1.0 - 0.04 * storm_c)
			if flicker > 0.01:
				exposure *= lerpf(1.0, 0.86, flicker)
				amb *= lerpf(1.0, 0.78, flicker)
			if flicker > 0.01 or flash > 0.01:
				exposure = minf(exposure, minf(base_exp, 1.0))
				amb = minf(amb, minf(base_amb, 1.0))
			world.environment.tonemap_exposure = exposure
			world.environment.ambient_light_energy = amb
			_apply_storm_sky(rig, world.environment, storm_c)


static func update_time(rig: Node3D, time_sec: float) -> void:
	if rig == null or not rig.has_meta("dynamic_lights"):
		return
	var entries: Variant = rig.get_meta("dynamic_lights")
	if not entries is Array:
		return
	for item: Variant in entries as Array:
		if not item is Dictionary:
			continue
		var entry: Dictionary = item as Dictionary
		var light: Light3D = entry.get("light", null) as Light3D
		if light == null or not is_instance_valid(light):
			continue
		var mode: String = str(entry.get("mode", ""))
		var hz: float = float(entry.get("hz", 1.0))
		var phase: float = float(entry.get("phase", 0.0))
		var lo: float = float(entry.get("min", 0.1))
		var hi: float = float(entry.get("max", 1.0))
		if mode == "alert":
			var wave: float = 0.5 + 0.5 * sin(time_sec * TAU * hz + phase)
			var shaped: float = wave * wave
			light.light_energy = lerpf(lo, hi, shaped)
		elif mode == "storm":
			var wind_wave: float = 0.5 + 0.5 * sin(time_sec * TAU * hz + phase)
			var flash: float = pow(maxf(0.0, sin(time_sec * TAU * (hz * 0.41) + 0.7)), 14.0)
			light.light_energy = lerpf(lo, hi, clampf(wind_wave * 0.25 + flash * 0.85, 0.0, 1.0))


static func set_dof_focus(rig: Node3D, focus_distance: float, enabled: bool, blur_amount: float = 0.08) -> void:
	if rig == null or not rig.has_meta("world_env"):
		return
	var world: WorldEnvironment = rig.get_meta("world_env") as WorldEnvironment
	if world == null or not is_instance_valid(world):
		return
	var attrs: CameraAttributesPractical = world.camera_attributes as CameraAttributesPractical
	if attrs == null:
		attrs = CameraAttributesPractical.new()
		world.camera_attributes = attrs
	var allow: bool = enabled and is_dof_supported()
	attrs.dof_blur_far_enabled = allow
	attrs.dof_blur_far_distance = maxf(focus_distance, 0.4) + 1.1
	attrs.dof_blur_far_transition = 2.2
	attrs.dof_blur_amount = clampf(blur_amount, 0.0, 0.35)


static func _vec3(value: Variant, fallback: Vector3) -> Vector3:
	if value is Array and (value as Array).size() >= 3:
		var a: Array = value as Array
		return Vector3(float(a[0]), float(a[1]), float(a[2]))
	return fallback


# ====================================================================================
# M7 cinematic shot rig (gl_compatibility safe: no SDFGI / SSR / SSAO / volumetric fog / DoF)
#
# Six light roles, each one node (practicals: one node per architectural fixture):
#   KeyLight         DirectionalLight3D, soft orthogonal shadow, direction locked per scene
#   FillLight        DirectionalLight3D, shadowless, cool + low energy
#   RimLight         DirectionalLight3D (default) or SpotLight3D, aimed from behind subject toward camera
#   PracticalLights  OmniLight3D / SpotLight3D exactly at fixture positions (max 4 to respect GL limits)
#   BackgroundLight  SpotLight3D sculpting architectural depth behind the subject
#   AccentLight      SpotLight3D on the hero prop / anomaly device (off when no target)
# ====================================================================================

static func get_cinematic_preset(preset_name: String, overrides: Dictionary = {}) -> Dictionary:
	var key: String = preset_name.strip_edges().to_lower()
	if not CINEMATIC_PRESETS.has(key):
		key = CINEMATIC_DEFAULT_PRESET
	var cfg: Dictionary = (CINEMATIC_PRESETS[key] as Dictionary).duplicate(true)
	var from_file: Dictionary = _load_preset_file(key)
	if not from_file.is_empty():
		cfg = _merge_dict(cfg, from_file)
	if not overrides.is_empty():
		cfg = _merge_dict(cfg, overrides)
	cfg["preset_id"] = key
	return cfg


static func _load_preset_file(preset_id: String) -> Dictionary:
	if _preset_file_cache.has(preset_id):
		return _preset_file_cache[preset_id] as Dictionary
	var out: Dictionary = {}
	var project_dir: String = ProjectSettings.globalize_path("res://").simplify_path()
	var candidates: Array[String] = [
		project_dir.get_base_dir().path_join("configs/lighting/%s.json" % preset_id),
		project_dir.path_join("configs/lighting/%s.json" % preset_id),
	]
	for path: String in candidates:
		if not FileAccess.file_exists(path):
			continue
		var parser := JSON.new()
		if parser.parse(FileAccess.get_file_as_string(path)) == OK and parser.data is Dictionary:
			out = parser.data as Dictionary
			break
	_preset_file_cache[preset_id] = out
	return out


static func _merge_dict(base: Dictionary, over: Dictionary) -> Dictionary:
	var out: Dictionary = base.duplicate(true)
	for k: Variant in over.keys():
		var v: Variant = over[k]
		if v is Dictionary and out.get(k, null) is Dictionary:
			out[k] = _merge_dict(out[k] as Dictionary, v as Dictionary)
		else:
			out[k] = v
	return out


static func _legacy_from_cinematic(preset_name: String) -> Dictionary:
	var c: Dictionary = get_cinematic_preset(preset_name)
	var amb: Dictionary = c.get("ambient", {}) as Dictionary
	var key: Dictionary = c.get("key", {}) as Dictionary
	var rim: Dictionary = c.get("rim", {}) as Dictionary
	var fog: Dictionary = c.get("fog", {}) as Dictionary
	var tm: Dictionary = c.get("tonemap", {}) as Dictionary
	var practicals: Array = c.get("practical_defaults", []) as Array
	var lamp: Dictionary = practicals[0] as Dictionary if not practicals.is_empty() and practicals[0] is Dictionary else {}
	var out: Dictionary = {
		"description": str(c.get("label", preset_name)),
		"ambient_color": str(amb.get("color", "#1A2834")),
		"ambient_energy": clampf(float(amb.get("energy", 0.18)), CINEMATIC_AMBIENT_MIN, CINEMATIC_AMBIENT_MAX),
		"sun_color": str(key.get("color", "#E4EEF2")),
		"sun_energy": float(key.get("energy", 1.0)),
		"sun_dir": key.get("dir", [-0.4, -0.78, 0.42]),
		"rim_color": str(rim.get("color", "#8FD0DC")),
		"rim_energy": float(rim.get("energy", 0.4)),
		"rim_dir": rim.get("dir", [0.27, -0.19, -0.94]),
		"lamp_color": str(lamp.get("color", "#C6D6DC")),
		"lamp_energy": float(lamp.get("energy", 0.5)) * 0.7,
		"lamp_range": 5.6,
		"lamp_attenuation": 1.7,
		"lamp_layout": "grid",
		"exposure": float(tm.get("exposure", 0.92)),
		"tonemap_white": float(tm.get("white", 6.0)),
		"shadow_blur": float(key.get("shadow_blur", 1.2)),
		"shadow_opacity": float(key.get("shadow_opacity", 0.8)),
		"glow_enabled": true,
		"glow_intensity": 0.22,
		"glow_strength": 0.55,
		"glow_bloom": 0.0,
		"glow_hdr_threshold": 1.15,
		"fog_enabled": bool(fog.get("enabled", false)),
		"fog_color": str(fog.get("color", "#141D29")),
		"fog_density": float(fog.get("density", 0.01)),
		"fog_energy": float(fog.get("energy", 0.15)),
		"pulse_mode": "alert" if preset_name == "red_alert" else "none",
		"dof_enabled": false,
		"dof_focus_distance": 2.4,
		"dof_blur_amount": 0.08,
		"accent_fills": [],
	}
	if preset_name == "red_alert":
		out["pulse_hz"] = 1.1
		out["alert_primary_color"] = "#EF4237"
		out["alert_secondary_color"] = "#EF4237"
		out["alert_energy_min"] = 0.25
		out["alert_energy_max"] = 1.2
	return out


static func _dir_basis(dir: Vector3) -> Basis:
	var d: Vector3 = dir.normalized()
	if d.length_squared() < 0.5:
		d = Vector3(0.0, -1.0, -0.2).normalized()
	var up: Vector3 = Vector3.UP if absf(d.y) < 0.98 else Vector3.FORWARD
	return Basis.looking_at(d, up)


static func _col(value: Variant, fallback: Color) -> Color:
	if value is Color:
		return value as Color
	if value is String:
		return Color.from_string(value as String, fallback)
	return fallback


static func _bible_color(bible: Dictionary, key: String, fallback: String) -> Color:
	var pal: Variant = bible.get("palette", {})
	if pal is Dictionary and (pal as Dictionary).get(key, null) is String:
		return Color.from_string(str((pal as Dictionary)[key]), Color.from_string(fallback, Color.WHITE))
	return Color.from_string(fallback, Color.WHITE)


static func _light_state(light: Light3D) -> Dictionary:
	var st: Dictionary = {
		"color": light.light_color,
		"energy": light.light_energy,
		"q": Quaternion(light.transform.basis.orthonormalized()),
		"pos": light.position,
		"range": 0.0,
		"angle": 0.0,
	}
	if light is OmniLight3D:
		st["range"] = (light as OmniLight3D).omni_range
	elif light is SpotLight3D:
		st["range"] = (light as SpotLight3D).spot_range
		st["angle"] = (light as SpotLight3D).spot_angle
	return st


static func _make_state(color: Color, energy: float, dir: Vector3, pos: Vector3, range_m: float = 0.0, angle: float = 0.0) -> Dictionary:
	return {
		"color": color,
		"energy": maxf(energy, 0.0),
		"q": Quaternion(_dir_basis(dir)),
		"pos": pos,
		"range": range_m,
		"angle": angle,
	}


static func _blend_state(a: Dictionary, b: Dictionary, u: float) -> Dictionary:
	var qa: Quaternion = a.get("q", Quaternion.IDENTITY)
	var qb: Quaternion = b.get("q", Quaternion.IDENTITY)
	return {
		"color": (a.get("color", Color.WHITE) as Color).lerp(b.get("color", Color.WHITE) as Color, u),
		"energy": lerpf(float(a.get("energy", 0.0)), float(b.get("energy", 0.0)), u),
		"q": qa.slerp(qb, u),
		"pos": (a.get("pos", Vector3.ZERO) as Vector3).lerp(b.get("pos", Vector3.ZERO) as Vector3, u),
		"range": lerpf(float(a.get("range", 0.0)), float(b.get("range", 0.0)), u),
		"angle": lerpf(float(a.get("angle", 0.0)), float(b.get("angle", 0.0)), u),
	}


static func _apply_light_state(light: Light3D, st: Dictionary, rig: Node3D) -> void:
	if light == null or not is_instance_valid(light):
		return
	var q: Quaternion = st.get("q", Quaternion.IDENTITY)
	var energy: float = float(st.get("energy", 0.0))
	light.light_color = st.get("color", Color.WHITE) as Color
	light.light_energy = energy
	light.transform = Transform3D(Basis(q), st.get("pos", Vector3.ZERO) as Vector3)
	if light is OmniLight3D:
		var range_o: float = float(st.get("range", 0.0))
		if range_o > 0.1:
			(light as OmniLight3D).omni_range = range_o
	elif light is SpotLight3D:
		var range_s: float = float(st.get("range", 0.0))
		if range_s > 0.1:
			(light as SpotLight3D).spot_range = range_s
		var angle_s: float = float(st.get("angle", 0.0))
		if angle_s > 1.0:
			(light as SpotLight3D).spot_angle = angle_s
	light.visible = energy > 0.003
	# Keep SceneEvent feedback (power stutter / flicker) multiplying the new base energy.
	if rig.has_meta("tracked_lights"):
		for item: Variant in rig.get_meta("tracked_lights") as Array:
			if item is Dictionary and (item as Dictionary).get("light", null) == light:
				(item as Dictionary)["base"] = energy


static func _env_of(rig: Node3D) -> Environment:
	if not rig.has_meta("world_env"):
		return null
	var world: WorldEnvironment = rig.get_meta("world_env") as WorldEnvironment
	if world == null or not is_instance_valid(world):
		return null
	return world.environment


static func _tonemapper(mode: String) -> Environment.ToneMapper:
	match mode.to_lower():
		"linear":
			return Environment.TONE_MAPPER_LINEAR
		"reinhard":
			return Environment.TONE_MAPPER_REINHARDT
		"filmic":
			return Environment.TONE_MAPPER_FILMIC
		_:
			return Environment.TONE_MAPPER_ACES


static func _make_cinematic_world(cfg: Dictionary, bible: Dictionary) -> WorldEnvironment:
	var env := Environment.new()
	env.background_mode = Environment.BG_COLOR
	env.background_color = _bible_color(bible, "primary", "#141D29")
	env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	var tm: Dictionary = cfg.get("tonemap", {}) as Dictionary
	env.tonemap_mode = _tonemapper(str(tm.get("mode", "aces")))
	# Restrained softlight glow: only bright emissives (>= threshold) bloom.
	env.glow_enabled = true
	env.glow_blend_mode = Environment.GLOW_BLEND_MODE_SOFTLIGHT
	env.glow_intensity = 0.22
	env.glow_strength = 0.55
	env.glow_bloom = 0.0
	env.glow_hdr_threshold = 1.15
	env.fog_mode = Environment.FOG_MODE_EXPONENTIAL
	env.fog_sky_affect = 0.0
	env.adjustment_enabled = true
	var world := WorldEnvironment.new()
	world.name = "WorldEnvironment"
	world.environment = env
	world.camera_attributes = create_camera_attributes({"camera_exposure_multiplier": 1.0, "dof_enabled": false})
	return world


static func _env_targets(cfg: Dictionary, close_up: bool) -> Dictionary:
	var amb: Dictionary = cfg.get("ambient", {}) as Dictionary
	var tm: Dictionary = cfg.get("tonemap", {}) as Dictionary
	var fog: Dictionary = cfg.get("fog", {}) as Dictionary
	var grade: Dictionary = cfg.get("grade", {}) as Dictionary
	var fog_on: bool = bool(fog.get("enabled", false))
	if cfg.has("fog_enabled"):
		fog_on = bool(cfg["fog_enabled"])
	elif close_up and bool(cfg.get("fog_close_up_off", true)):
		fog_on = false
	return {
		"amb_color": _col(amb.get("color", "#1A2834"), Color("#1A2834")),
		"amb_energy": clampf(float(amb.get("energy", 0.18)), CINEMATIC_AMBIENT_MIN, CINEMATIC_AMBIENT_MAX),
		"exposure": clampf(float(tm.get("exposure", 0.92)), 0.3, 2.0),
		"white": clampf(float(tm.get("white", 6.0)), 1.0, 16.0),
		"fog_on": fog_on,
		"fog_color": _col(fog.get("color", "#141D29"), Color("#141D29")),
		"fog_density": clampf(float(fog.get("density", 0.012)), 0.0, 0.08),
		"fog_energy": clampf(float(fog.get("energy", 0.16)), 0.0, 1.0),
		"contrast": clampf(float(grade.get("contrast", 1.05)), 0.8, 1.4),
		"saturation": clampf(float(grade.get("saturation", 0.85)), 0.4, 1.2),
	}


static func _blend_env(a: Dictionary, b: Dictionary, u: float) -> Dictionary:
	if a.is_empty():
		return b
	return {
		"amb_color": (a["amb_color"] as Color).lerp(b["amb_color"] as Color, u),
		"amb_energy": lerpf(float(a["amb_energy"]), float(b["amb_energy"]), u),
		"exposure": lerpf(float(a["exposure"]), float(b["exposure"]), u),
		"white": lerpf(float(a["white"]), float(b["white"]), u),
		"fog_on": bool(b["fog_on"]) if u >= 0.5 else bool(a["fog_on"]),
		"fog_color": (a["fog_color"] as Color).lerp(b["fog_color"] as Color, u),
		"fog_density": lerpf(float(a["fog_density"]), float(b["fog_density"]), u),
		"fog_energy": lerpf(float(a["fog_energy"]), float(b["fog_energy"]), u),
		"contrast": lerpf(float(a["contrast"]), float(b["contrast"]), u),
		"saturation": lerpf(float(a["saturation"]), float(b["saturation"]), u),
	}


static func _apply_env_state(rig: Node3D, st: Dictionary) -> void:
	var env: Environment = _env_of(rig)
	if env == null or st.is_empty():
		return
	env.ambient_light_color = st["amb_color"] as Color
	env.ambient_light_energy = float(st["amb_energy"])
	env.tonemap_exposure = float(st["exposure"])
	env.tonemap_white = float(st["white"])
	env.fog_enabled = bool(st["fog_on"])
	env.fog_light_color = st["fog_color"] as Color
	env.fog_density = float(st["fog_density"])
	env.fog_light_energy = float(st["fog_energy"])
	env.adjustment_contrast = float(st["contrast"])
	env.adjustment_saturation = float(st["saturation"])
	# apply_event_feedback() re-derives exposure/ambient/fog from these metas every frame.
	rig.set_meta("base_exposure", float(st["exposure"]))
	rig.set_meta("base_ambient_energy", float(st["amb_energy"]))
	rig.set_meta("clear_bg", env.background_color)
	rig.set_meta("clear_fog", bool(st["fog_on"]))
	rig.set_meta("clear_fog_density", float(st["fog_density"]))
	rig.set_meta("clear_fog_color", st["fog_color"] as Color)


static func _fixture_defaults(cfg: Dictionary, index: int) -> Dictionary:
	var arr: Array = cfg.get("practical_defaults", []) as Array
	if arr.is_empty():
		return {"color": "#C6D6DC", "energy": 0.5}
	var item: Variant = arr[index % arr.size()]
	return item as Dictionary if item is Dictionary else {"color": "#C6D6DC", "energy": 0.5}


## Builds the six-role shot rig under `parent`. `rig_spec` keys:
##   preset / profile : cinematic preset id (default cold_industrial)
##   key / fill / rim / ambient / fog / tonemap / grade ... : per-scene overrides of the preset
##   practicals : [{id, pos, color, energy, range, kind: omni|spot, dir, angle, shadow, role: state|normal|alert}]
##   subject / camera / accent_target : optional world points for rim / background / accent aiming
##   rim_mode ("directional"|"spot"), shadows (bool), max_practicals (int)
static func apply_shot_rig(parent: Node3D, rig_spec: Dictionary, room_min: Vector3, room_max: Vector3, style_bible: Dictionary = {}) -> Node3D:
	var preset_id: String = str(rig_spec.get("preset", rig_spec.get("profile", CINEMATIC_DEFAULT_PRESET))).strip_edges().to_lower()
	var overrides: Dictionary = rig_spec.duplicate(true)
	for structural: String in ["preset", "profile", "practicals", "subject", "camera", "accent_target", "rim_mode", "shadows", "max_practicals", "practical_gain"]:
		overrides.erase(structural)
	var cfg: Dictionary = get_cinematic_preset(preset_id, overrides)
	preset_id = str(cfg.get("preset_id", CINEMATIC_DEFAULT_PRESET))

	var rig := Node3D.new()
	rig.name = "LightingRig"
	parent.add_child(rig)
	var tracked: Array = []
	var center: Vector3 = (room_min + room_max) * 0.5
	var size: Vector3 = room_max - room_min

	var world: WorldEnvironment = _make_cinematic_world(cfg, style_bible)
	rig.add_child(world)

	# 1. Key: soft orthogonal shadow, direction locked per scene for spatial continuity.
	var key_cfg: Dictionary = cfg.get("key", {}) as Dictionary
	var key := DirectionalLight3D.new()
	key.name = "KeyLight"
	var key_dir: Vector3 = _vec3(key_cfg.get("dir", null), Vector3(-0.45, -0.78, 0.42)).normalized()
	key.transform.basis = _dir_basis(key_dir)
	key.light_color = _col(key_cfg.get("color", "#E4EEF2"), Color("#E4EEF2"))
	key.light_energy = float(key_cfg.get("energy", 1.0))
	key.sky_mode = DirectionalLight3D.SKY_MODE_LIGHT_ONLY
	key.shadow_enabled = bool(rig_spec.get("shadows", true))
	key.shadow_blur = clampf(float(key_cfg.get("shadow_blur", 1.2)), 0.2, 4.0)
	key.shadow_opacity = clampf(float(key_cfg.get("shadow_opacity", 0.8)), 0.2, 1.0)
	key.shadow_bias = 0.04
	key.shadow_normal_bias = 1.0
	key.directional_shadow_mode = DirectionalLight3D.SHADOW_ORTHOGONAL
	key.directional_shadow_blend_splits = false
	key.directional_shadow_max_distance = clampf(size.length() * 1.15, 14.0, 42.0)
	rig.add_child(key)
	tracked.append({"light": key, "base": key.light_energy, "group": "key"})

	# 2. Fill: cool, soft, shadowless. Keeps dark clothing readable.
	var fill_cfg: Dictionary = cfg.get("fill", {}) as Dictionary
	var fill := DirectionalLight3D.new()
	fill.name = "FillLight"
	fill.transform.basis = _dir_basis(_vec3(fill_cfg.get("dir", null), Vector3(0.8, -0.36, -0.45)))
	fill.light_color = _col(fill_cfg.get("color", "#3D5160"), Color("#3D5160"))
	fill.light_energy = float(fill_cfg.get("energy", 0.2))
	fill.sky_mode = DirectionalLight3D.SKY_MODE_LIGHT_ONLY
	fill.shadow_enabled = false
	rig.add_child(fill)

	# 3. Rim: aimed from behind the subject toward the camera (retargeted per shot).
	var rim_cfg: Dictionary = cfg.get("rim", {}) as Dictionary
	var rim_spot: bool = str(rig_spec.get("rim_mode", "directional")).to_lower() == "spot"
	var rim: Light3D
	if rim_spot:
		var rs := SpotLight3D.new()
		rs.spot_range = 9.0
		rs.spot_angle = 34.0
		rs.spot_angle_attenuation = 0.8
		rs.spot_attenuation = 1.1
		rs.shadow_enabled = false
		rim = rs
	else:
		var rd := DirectionalLight3D.new()
		rd.sky_mode = DirectionalLight3D.SKY_MODE_LIGHT_ONLY
		rd.shadow_enabled = false
		rim = rd
	rim.name = "RimLight"
	rim.transform.basis = _dir_basis(_vec3(rim_cfg.get("dir", null), Vector3(0.27, -0.19, -0.94)))
	rim.light_color = _col(rim_cfg.get("color", "#8FD0DC"), Color("#8FD0DC"))
	rim.light_energy = float(rim_cfg.get("energy", 0.45)) * (3.0 if rim_spot else 1.0)
	rig.add_child(rim)
	tracked.append({"light": rim, "base": rim.light_energy, "group": "rim"})

	# 4. Practicals: only at architectural fixture positions.
	var practical_root := Node3D.new()
	practical_root.name = "PracticalLights"
	rig.add_child(practical_root)
	var practicals: Array = []
	var max_prac: int = clampi(int(rig_spec.get("max_practicals", CINEMATIC_MAX_PRACTICALS)), 0, 6)
	var practical_gain: float = clampf(float(rig_spec.get("practical_gain", 3.5)), 0.5, 10.0)
	var accent_normal: Color = _bible_color(style_bible, "accent_normal", "#44C8E2")
	var accent_alert: Color = _bible_color(style_bible, "accent_alert", "#EF4237")
	var fixtures: Array = rig_spec.get("practicals", []) as Array if rig_spec.get("practicals", []) is Array else []
	var made := 0
	for i in range(fixtures.size()):
		if made >= max_prac:
			break
		if not fixtures[i] is Dictionary:
			continue
		var fx: Dictionary = fixtures[i] as Dictionary
		var defaults: Dictionary = _fixture_defaults(cfg, made)
		var fx_id: String = str(fx.get("id", "fx_%d" % i))
		var role: String = str(fx.get("role", "normal"))
		var fx_color: Color = _col(fx.get("color", defaults.get("color", "#C6D6DC")), Color("#C6D6DC"))
		if role == "state":
			fx_color = accent_normal
		elif role == "alert":
			fx_color = accent_alert
		# Preset energies are relative levels; omni/spot units need a gain to read as real room fixtures.
		var fx_energy: float = float(fx.get("energy", defaults.get("energy", 0.5))) * practical_gain
		var fx_pos: Vector3 = _vec3(fx.get("pos", fx.get("position", null)), Vector3(center.x, room_max.y - 0.35, center.z))
		var fx_range: float = float(fx.get("range", 5.5))
		var spot: bool = str(fx.get("kind", "omni")).to_lower() == "spot"
		var plight: Light3D
		if spot:
			var sp := SpotLight3D.new()
			sp.spot_range = fx_range
			sp.spot_angle = float(fx.get("angle", 52.0))
			sp.spot_angle_attenuation = 0.7
			sp.spot_attenuation = 1.6
			sp.transform.basis = _dir_basis(_vec3(fx.get("dir", null), Vector3(0.0, -1.0, 0.0)))
			plight = sp
		else:
			var om := OmniLight3D.new()
			om.omni_range = fx_range
			om.omni_attenuation = float(fx.get("attenuation", 1.5))
			plight = om
		plight.name = "Practical_%s" % fx_id
		plight.position = fx_pos
		plight.light_color = fx_color
		plight.light_energy = fx_energy
		plight.shadow_enabled = bool(fx.get("shadow", false))
		practical_root.add_child(plight)
		tracked.append({"light": plight, "base": fx_energy, "group": "overhead"})
		practicals.append({"id": fx_id, "light": plight, "base_energy": fx_energy, "base_color": fx_color, "role": role})
		made += 1

	# 5. Background light: sculpts depth behind the subject.
	var bg_cfg: Dictionary = cfg.get("background_light", {}) as Dictionary
	var bg := SpotLight3D.new()
	bg.name = "BackgroundLight"
	bg.spot_range = 11.0
	bg.spot_angle = 42.0
	bg.spot_angle_attenuation = 0.75
	bg.spot_attenuation = 1.15
	bg.shadow_enabled = false
	bg.light_color = _col(bg_cfg.get("color", "#2A3A48"), Color("#2A3A48"))
	bg.light_energy = float(bg_cfg.get("energy", 0.25)) * 3.0
	rig.add_child(bg)

	# 6. Accent: highlights the hero prop / anomaly device / story beat.
	var ac_cfg: Dictionary = cfg.get("accent_light", {}) as Dictionary
	var accent := SpotLight3D.new()
	accent.name = "AccentLight"
	accent.spot_range = 7.0
	accent.spot_angle = 24.0
	accent.spot_angle_attenuation = 0.6
	accent.spot_attenuation = 1.3
	accent.shadow_enabled = bool(ac_cfg.get("shadow", false))
	accent.light_color = _col(ac_cfg.get("color", "#44C8E2"), Color("#44C8E2"))
	accent.light_energy = 0.0
	accent.visible = false
	rig.add_child(accent)

	# Soft face-exposure fill driven by update_subject_fill(); starts dark and never becomes a wash.
	var face_fill := OmniLight3D.new()
	face_fill.name = "CharacterFaceFill"
	face_fill.position = Vector3(center.x, 1.75, center.z)
	face_fill.omni_range = 2.6
	face_fill.omni_attenuation = 1.5
	face_fill.light_color = Color("#D5E0E6")
	face_fill.light_energy = 0.0
	face_fill.shadow_enabled = false
	rig.add_child(face_fill)
	rig.set_meta("char_face_fill", face_fill)

	rig.set_meta("shot_rig", true)
	rig.set_meta("profile_name", preset_id)
	rig.set_meta("preset_id", preset_id)
	rig.set_meta("world_env", world)
	rig.set_meta("tracked_lights", tracked)
	rig.set_meta("dynamic_lights", [])
	rig.set_meta("practicals", practicals)
	rig.set_meta("rig_overrides", overrides)
	rig.set_meta("key_dir", key_dir)
	rig.set_meta("room_min", room_min)
	rig.set_meta("room_max", room_max)
	rig.set_meta("accent_normal", accent_normal)
	rig.set_meta("accent_alert", accent_alert)
	rig.set_meta("alert_active", false)
	rig.set_meta("array_lock_held", false)
	if rig_spec.get("accent_target", null) is Array:
		rig.set_meta("accent_target", rig_spec["accent_target"])
	rig.set_meta("rim_spot", rim_spot)

	var targets: Dictionary = _compute_shot_targets(rig, cfg, rig_spec)
	_commit_targets(rig, targets)
	return rig


## Resolves the per-light target state for the given cfg + context (subject / camera / accent target).
static func _compute_shot_targets(rig: Node3D, cfg: Dictionary, ctx: Dictionary) -> Dictionary:
	var room_min: Vector3 = rig.get_meta("room_min", Vector3(-7.0, 0.0, -5.0)) as Vector3
	var room_max: Vector3 = rig.get_meta("room_max", Vector3(7.0, 3.4, 5.0)) as Vector3
	var center: Vector3 = (room_min + room_max) * 0.5
	var key_cfg: Dictionary = cfg.get("key", {}) as Dictionary
	var fill_cfg: Dictionary = cfg.get("fill", {}) as Dictionary
	var rim_cfg: Dictionary = cfg.get("rim", {}) as Dictionary
	var preset_id: String = str(cfg.get("preset_id", rig.get_meta("preset_id", ""))).to_lower()
	var shot_kind: String = str(ctx.get("shot_type", "")).to_lower()
	var drama_close: bool = preset_id == "high_contrast_drama" and shot_kind in ["close_up", "closeup", "extreme_close_up", "reaction"]
	if drama_close:
		# JSON presets still carry the old 1.45 key. Keep the face sculpted, but do not
		# crush fill / ambient / background below the cinematic shadow floor. Those three
		# stay inside [0.16, 0.25] so corridor walls hold blue-slate instead of #000000.
		cfg = cfg.duplicate(true)
		key_cfg = (cfg.get("key", {}) as Dictionary).duplicate(true)
		key_cfg["energy"] = minf(float(key_cfg.get("energy", 1.0)), 0.98)
		cfg["key"] = key_cfg
		rim_cfg = (cfg.get("rim", {}) as Dictionary).duplicate(true)
		rim_cfg["energy"] = minf(float(rim_cfg.get("energy", 0.45)), 0.55)
		cfg["rim"] = rim_cfg
		fill_cfg = (cfg.get("fill", {}) as Dictionary).duplicate(true)
		fill_cfg["energy"] = clampf(float(fill_cfg.get("energy", 0.20)), 0.16, 0.25)
		cfg["fill"] = fill_cfg
		var amb_cfg: Dictionary = (cfg.get("ambient", {}) as Dictionary).duplicate(true)
		amb_cfg["energy"] = clampf(float(amb_cfg.get("energy", 0.20)), 0.16, 0.25)
		cfg["ambient"] = amb_cfg
		var bg_close: Dictionary = (cfg.get("background_light", {}) as Dictionary).duplicate(true)
		bg_close["energy"] = clampf(float(bg_close.get("energy", 0.22)), 0.16, 0.25)
		cfg["background_light"] = bg_close
		var tone: Dictionary = (cfg.get("tonemap", {}) as Dictionary).duplicate(true)
		tone["exposure"] = clampf(float(tone.get("exposure", 0.90)), 0.84, 1.25)
		cfg["tonemap"] = tone
	var bg_cfg: Dictionary = cfg.get("background_light", {}) as Dictionary
	var ac_cfg: Dictionary = cfg.get("accent_light", {}) as Dictionary

	var has_subject: bool = ctx.get("subject", null) is Array or ctx.get("subject_pos", null) is Array
	var subject: Vector3 = _vec3(ctx.get("subject", ctx.get("subject_pos", null)), Vector3(center.x, 1.3, center.z))
	var has_cam: bool = ctx.get("camera", null) is Array or ctx.get("camera_pos", null) is Array
	var cam: Vector3 = _vec3(ctx.get("camera", ctx.get("camera_pos", null)), subject + Vector3(0.0, 0.2, 4.0))
	var to_cam_h: Vector3 = Vector3(cam.x - subject.x, 0.0, cam.z - subject.z)
	var cam_dir_ok: bool = has_subject and has_cam and to_cam_h.length() > 0.2
	var view_h: Vector3 = (-to_cam_h).normalized() if cam_dir_ok else Vector3(0.0, 0.0, -1.0)

	var lights: Dictionary = {}

	# Key: locked direction unless the scene explicitly unlocks it.
	var key_dir: Vector3 = rig.get_meta("key_dir", Vector3(-0.45, -0.78, 0.42)) as Vector3
	if bool(ctx.get("key_unlock", false)) and key_cfg.get("dir", null) is Array:
		key_dir = _vec3(key_cfg.get("dir", null), key_dir).normalized()
		rig.set_meta("key_dir", key_dir)
	lights["KeyLight"] = _make_state(
		_col(key_cfg.get("color", "#E4EEF2"), Color("#E4EEF2")),
		float(key_cfg.get("energy", 1.0)), key_dir, Vector3.ZERO
	)

	var fill_dir: Vector3 = _vec3(fill_cfg.get("dir", null), Vector3(0.8, -0.36, -0.45)).normalized()
	if cam_dir_ok:
		# Fill leans toward the camera axis so the lens always sees some form on the shadow side.
		var cam_fill: Vector3 = Vector3(view_h.x, -0.25, view_h.z).normalized()
		fill_dir = fill_dir.lerp(cam_fill, clampf(float(ctx.get("fill_follow", 0.55)), 0.0, 1.0)).normalized()
	lights["FillLight"] = _make_state(
		_col(fill_cfg.get("color", "#3D5160"), Color("#3D5160")),
		float(fill_cfg.get("energy", 0.2)), fill_dir, Vector3.ZERO
	)

	# Rim: from behind the subject toward the camera, tilted slightly downward.
	var rim_dir: Vector3 = _vec3(rim_cfg.get("dir", null), Vector3(0.27, -0.19, -0.94)).normalized()
	if cam_dir_ok:
		var toward_cam: Vector3 = Vector3(to_cam_h.x, 0.0, to_cam_h.z).normalized()
		var cam_rim: Vector3 = Vector3(toward_cam.x, -0.2, toward_cam.z).normalized()
		rim_dir = rim_dir.lerp(cam_rim, clampf(float(ctx.get("rim_follow", 0.78)), 0.0, 1.0)).normalized()
	var rim_energy: float = float(rim_cfg.get("energy", 0.45))
	var rim_pos: Vector3 = Vector3.ZERO
	var rim_range: float = 0.0
	var rim_angle: float = 0.0
	if bool(rig.get_meta("rim_spot", false)):
		rim_pos = subject - Vector3(rim_dir.x, 0.0, rim_dir.z).normalized() * 2.6 + Vector3(0.0, 1.5, 0.0)
		rim_dir = ((subject + Vector3(0.0, 0.2, 0.0)) - rim_pos).normalized()
		rim_energy *= 3.0
		rim_range = 9.0
		rim_angle = 34.0
	lights["RimLight"] = _make_state(_col(rim_cfg.get("color", "#8FD0DC"), Color("#8FD0DC")), rim_energy, rim_dir, rim_pos, rim_range, rim_angle)

	# Background: spot behind the subject along the view axis, aimed with the preset direction.
	var bg_dir: Vector3 = _vec3(bg_cfg.get("dir", null), Vector3(0.0, -0.15, -0.99)).normalized()
	var bg_target: Vector3 = subject + view_h * 3.2
	bg_target.y = 1.5
	bg_target = Vector3(
		clampf(bg_target.x, room_min.x + 0.4, room_max.x - 0.4),
		bg_target.y,
		clampf(bg_target.z, room_min.z + 0.4, room_max.z - 0.4)
	)
	var bg_pos: Vector3 = bg_target - bg_dir * 4.4
	bg_pos = Vector3(
		clampf(bg_pos.x, room_min.x + 0.3, room_max.x - 0.3),
		clampf(bg_pos.y, room_min.y + 0.6, room_max.y - 0.25),
		clampf(bg_pos.z, room_min.z + 0.3, room_max.z - 0.3)
	)
	lights["BackgroundLight"] = _make_state(
		_col(bg_cfg.get("color", "#2A3A48"), Color("#2A3A48")),
		float(bg_cfg.get("energy", 0.25)) * 3.0, (bg_target - bg_pos).normalized(), bg_pos, 11.0, 42.0
	)

	# Accent: only when a hero prop / anomaly target is known.
	var accent_v: Variant = ctx.get("accent_target", null)
	if accent_v == null and rig.has_meta("accent_target"):
		accent_v = rig.get_meta("accent_target")
	var ac_dir: Vector3 = _vec3(ac_cfg.get("dir", null), Vector3(-0.24, -0.48, 0.84)).normalized()
	var ac_energy: float = 0.0
	var ac_pos: Vector3 = Vector3(center.x, room_max.y - 0.5, center.z)
	if accent_v is Array and (accent_v as Array).size() >= 3:
		var ac_target: Vector3 = _vec3(accent_v, center)
		ac_pos = ac_target - ac_dir * 2.6
		ac_pos = Vector3(
			clampf(ac_pos.x, room_min.x + 0.3, room_max.x - 0.3),
			clampf(ac_pos.y, room_min.y + 0.5, room_max.y - 0.25),
			clampf(ac_pos.z, room_min.z + 0.3, room_max.z - 0.3)
		)
		ac_dir = (ac_target - ac_pos).normalized()
		ac_energy = float(ac_cfg.get("energy", 0.3)) * 4.5
	lights["AccentLight"] = _make_state(_col(ac_cfg.get("color", "#44C8E2"), Color("#44C8E2")), ac_energy, ac_dir, ac_pos, 7.0, 24.0)

	# Practicals keep their architectural position; only energy / color follow the shot.
	var scale_all: float = float(ctx.get("practical_scale", 1.0))
	var per_id: Dictionary = {}
	var per_v: Variant = ctx.get("practicals", null)
	if per_v is Dictionary:
		per_id = per_v as Dictionary
	elif per_v is Array:
		for item: Variant in per_v as Array:
			if item is Dictionary and (item as Dictionary).has("id"):
				per_id[str((item as Dictionary)["id"])] = item
	var alert: bool = bool(rig.get_meta("alert_active", false))
	var a_norm: Color = rig.get_meta("accent_normal", Color("#44C8E2")) as Color
	var a_alert: Color = rig.get_meta("accent_alert", Color("#EF4237")) as Color
	for entry_v: Variant in rig.get_meta("practicals", []) as Array:
		var entry: Dictionary = entry_v as Dictionary
		var plight: Light3D = entry.get("light", null) as Light3D
		if plight == null or not is_instance_valid(plight):
			continue
		var pid: String = str(entry.get("id", ""))
		var scale_v: float = scale_all
		var color_v: Color = entry.get("base_color", Color.WHITE) as Color
		var p_on := true
		if per_id.has(pid):
			var spec_v: Variant = per_id[pid]
			if spec_v is Dictionary:
				scale_v *= float((spec_v as Dictionary).get("scale", 1.0))
				p_on = bool((spec_v as Dictionary).get("enabled", true))
				if (spec_v as Dictionary).has("color"):
					color_v = _col((spec_v as Dictionary)["color"], color_v)
			else:
				scale_v *= float(spec_v)
		if str(entry.get("role", "")) == "state":
			color_v = a_alert if alert else a_norm
		entry["scale"] = scale_v if p_on else 0.0
		var p_state: Dictionary = _light_state(plight)
		p_state["color"] = color_v
		p_state["energy"] = float(entry.get("base_energy", 0.5)) * scale_v * (1.0 if p_on else 0.0)
		lights[plight.name] = p_state

	var close_up: bool = str(ctx.get("shot_type", "")).to_lower() in ["close_up", "closeup", "extreme_close_up", "insert"]
	return {"lights": lights, "env": _env_targets(cfg, close_up)}


static func _commit_targets(rig: Node3D, targets: Dictionary) -> void:
	var lights: Dictionary = targets.get("lights", {}) as Dictionary
	for name_v: Variant in lights.keys():
		var node: Node = rig.find_child(str(name_v), true, false)
		if node is Light3D:
			_apply_light_state(node as Light3D, lights[name_v] as Dictionary, rig)
	_apply_env_state(rig, targets.get("env", {}) as Dictionary)
	rig.set_meta("shot_targets", targets)


static func _capture_current(rig: Node3D, target_names: Array) -> Dictionary:
	var lights: Dictionary = {}
	for name_v: Variant in target_names:
		var node: Node = rig.find_child(str(name_v), true, false)
		if node is Light3D:
			lights[str(name_v)] = _light_state(node as Light3D)
	var env_state: Dictionary = {}
	var env: Environment = _env_of(rig)
	if env != null:
		env_state = {
			"amb_color": env.ambient_light_color,
			"amb_energy": float(rig.get_meta("base_ambient_energy", env.ambient_light_energy)),
			"exposure": float(rig.get_meta("base_exposure", env.tonemap_exposure)),
			"white": env.tonemap_white,
			"fog_on": bool(rig.get_meta("clear_fog", env.fog_enabled)),
			"fog_color": env.fog_light_color,
			"fog_density": env.fog_density,
			"fog_energy": env.fog_light_energy,
			"contrast": env.adjustment_contrast,
			"saturation": env.adjustment_saturation,
		}
	return {"lights": lights, "env": env_state}


## Applies a per-shot lighting dictionary. `shot_lighting` keys:
##   preset            : cinematic preset id (default: the rig's scene preset)
##   key/fill/rim/...  : role overrides (key direction stays locked unless key_unlock = true)
##   subject, camera   : world points used to aim rim / background behind the subject
##   accent_target     : world point for the AccentLight (omitted -> accent off)
##   shot_type         : closeup-like types disable fog unless fog_enabled is explicit
##   fog_enabled       : explicit fog override; practical_scale / practicals : practical energy scaling
##   transition_s      : > 0 to blend smoothly (advance with tick_shot_rig); 0 / omitted = cut-synchronized
static func update_shot_rig(rig: Node3D, shot_lighting: Dictionary) -> void:
	if rig == null or not is_instance_valid(rig) or not bool(rig.get_meta("shot_rig", false)):
		return
	var scene_preset: String = str(rig.get_meta("preset_id", CINEMATIC_DEFAULT_PRESET))
	var preset_id: String = str(shot_lighting.get("preset", shot_lighting.get("profile", scene_preset))).strip_edges().to_lower()
	var base_over: Dictionary = {}
	if preset_id == scene_preset:
		base_over = rig.get_meta("rig_overrides", {}) as Dictionary
	var shot_over: Dictionary = shot_lighting.duplicate(true)
	for ctx_key: String in ["preset", "profile", "subject", "subject_pos", "camera", "camera_pos", "accent_target", "shot_type", "transition_s", "practical_scale", "practicals", "key_unlock", "rim_follow", "fill_follow"]:
		shot_over.erase(ctx_key)
	var cfg: Dictionary = get_cinematic_preset(preset_id, _merge_dict(base_over, shot_over))
	var targets: Dictionary = _compute_shot_targets(rig, cfg, shot_lighting)
	var duration: float = maxf(float(shot_lighting.get("transition_s", 0.0)), 0.0)
	var had_prev: bool = rig.has_meta("shot_targets")
	if duration <= 0.001 or not had_prev:
		rig.set_meta("shot_blend", null)
		_commit_targets(rig, targets)
		return
	var names: Array = (targets["lights"] as Dictionary).keys()
	var from_state: Dictionary = _capture_current(rig, names)
	# Fixed (non-blended) properties switch immediately on the key light.
	var key_cfg: Dictionary = cfg.get("key", {}) as Dictionary
	var key_node: Node = rig.find_child("KeyLight", true, false)
	if key_node is DirectionalLight3D:
		(key_node as DirectionalLight3D).shadow_blur = clampf(float(key_cfg.get("shadow_blur", 1.2)), 0.2, 4.0)
		(key_node as DirectionalLight3D).shadow_opacity = clampf(float(key_cfg.get("shadow_opacity", 0.8)), 0.2, 1.0)
	rig.set_meta("shot_blend", {"from": from_state, "to": targets, "t": 0.0, "dur": duration})
	rig.set_meta("shot_targets", targets)


## Advances a smooth shot-lighting transition started by update_shot_rig(transition_s > 0).
static func tick_shot_rig(rig: Node3D, delta: float) -> void:
	if rig == null or not is_instance_valid(rig) or not rig.has_meta("shot_blend"):
		return
	var blend_v: Variant = rig.get_meta("shot_blend")
	if not blend_v is Dictionary:
		return
	var blend: Dictionary = blend_v as Dictionary
	var t: float = float(blend.get("t", 0.0)) + maxf(delta, 0.0)
	var dur: float = maxf(float(blend.get("dur", 0.5)), 0.001)
	var raw: float = clampf(t / dur, 0.0, 1.0)
	var u: float = raw * raw * (3.0 - 2.0 * raw)
	blend["t"] = t
	var from_state: Dictionary = blend.get("from", {}) as Dictionary
	var to_state: Dictionary = blend.get("to", {}) as Dictionary
	var from_lights: Dictionary = from_state.get("lights", {}) as Dictionary
	var to_lights: Dictionary = to_state.get("lights", {}) as Dictionary
	for name_v: Variant in to_lights.keys():
		var node: Node = rig.find_child(str(name_v), true, false)
		if not node is Light3D:
			continue
		var b_state: Dictionary = to_lights[name_v] as Dictionary
		var a_state: Dictionary = from_lights.get(name_v, b_state) as Dictionary
		_apply_light_state(node as Light3D, _blend_state(a_state, b_state, u), rig)
	_apply_env_state(rig, _blend_env(from_state.get("env", {}) as Dictionary, to_state.get("env", {}) as Dictionary, u))
	if raw >= 1.0:
		rig.set_meta("shot_blend", null)
		_commit_targets(rig, to_state)


## Swaps state-driven practicals between accent_normal (#44C8E2) and accent_alert (#EF4237).
static func set_practical_alert(rig: Node3D, active: bool, pulse: float = 0.0) -> void:
	if rig == null or not is_instance_valid(rig) or not rig.has_meta("practicals"):
		return
	var was_active: bool = bool(rig.get_meta("alert_active", false))
	rig.set_meta("alert_active", active)
	if not active and not was_active:
		return
	var a_norm: Color = rig.get_meta("accent_normal", Color("#44C8E2")) as Color
	var a_alert: Color = rig.get_meta("accent_alert", Color("#EF4237")) as Color
	for entry_v: Variant in rig.get_meta("practicals", []) as Array:
		var entry: Dictionary = entry_v as Dictionary
		var light: Light3D = entry.get("light", null) as Light3D
		if light == null or not is_instance_valid(light):
			continue
		if str(entry.get("role", "")) != "state":
			continue
		light.light_color = a_alert if active else a_norm
		var base_e: float = float(entry.get("base_energy", 0.5)) * float(entry.get("scale", 1.0))
		var energy: float = base_e * (1.0 + 0.9 * clampf(pulse, 0.0, 1.0)) if active else base_e
		light.light_energy = energy
		if rig.has_meta("tracked_lights"):
			for item: Variant in rig.get_meta("tracked_lights") as Array:
				if item is Dictionary and (item as Dictionary).get("light", null) == light:
					(item as Dictionary)["base"] = energy


## QC helper: names of the six roles actually present and the practical count.
static func describe_shot_rig(rig: Node3D) -> Dictionary:
	if rig == null or not rig.has_meta("shot_rig"):
		return {}
	var roles: Array[String] = []
	for role_name: String in ["KeyLight", "FillLight", "RimLight", "PracticalLights", "BackgroundLight", "AccentLight"]:
		if rig.get_node_or_null(role_name) != null:
			roles.append(role_name)
	var env: Environment = _env_of(rig)
	return {
		"preset": str(rig.get_meta("preset_id", "")),
		"roles": roles,
		"practical_count": (rig.get_meta("practicals", []) as Array).size(),
		"ambient_energy": env.ambient_light_energy if env != null else 0.0,
		"fog": env.fog_enabled if env != null else false,
		"tonemap": "aces" if env != null and env.tonemap_mode == Environment.TONE_MAPPER_ACES else "other",
	}
