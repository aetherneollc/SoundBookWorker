class_name CinematicMaterialFactory
extends RefCounted

## M7 cinematic material factory for the gl_compatibility (OpenGL3 / llvmpipe) renderer.
##
## Reads a `style_bible` dictionary (`palette`, `material_rules`, `shader_mode`,
## `vfx_style.outline`) and produces calibrated materials:
##   - stylized_pbr   : StandardMaterial3D (vertex-color AO as albedo) or an AO-multiply shader
##   - faceted_surface: ShaderMaterial, dFdx/dFdy flat facet normals blended with smooth normals
##   - cel_shading    : ShaderMaterial, 2-3 band light() stepping + soft rim + shadow tint
##   - emissive_accent: glow driven strictly by palette.accent_normal / palette.accent_alert
##   - optional inverted-hull outline (only when outline.enabled == true)
##
## `normalize_node_materials()` walks any imported GLB (prop / module / character) and rewrites raw
## third-party materials so green walls, yellow hazard stripes, blown skin and pure black uniforms
## never reach the render. Everything here avoids Forward+-only features (no SSAO / SSR / SDFGI / DoF).

const META_CALIBRATED := "m7_calibrated"
const META_CATEGORY := "m7_category"
const META_SKIP := "m7_skip"

const MODE_STYLIZED_PBR := "stylized_pbr"
const MODE_FACETED := "faceted_surface"
const MODE_CEL := "cel_shading"
const MODE_EMISSIVE := "emissive_accent"
const SHADER_MODES: Array[String] = [MODE_STYLIZED_PBR, MODE_FACETED, MODE_CEL, MODE_EMISSIVE]

const DEFAULT_DARK_FLOOR := "#141D29"
const MAX_SKIN_LUMINANCE := 0.78
const SKIN_SPECULAR := 0.25
const SKIN_MIN_ROUGHNESS := 0.55

const DEFAULT_PALETTE := {
	"primary": "#141D29",
	"secondary": "#344554",
	"neutral_mid": "#79858F",
	"neutral_light": "#C6D6DC",
	"accent_normal": "#44C8E2",
	"accent_alert": "#EF4237",
}

const DEFAULT_RULES := {
	"matte_plastic": {"color": "#344554", "roughness": 0.72, "metallic": 0.0, "normal_strength": 0.22, "emissive_strength": 0.0},
	"painted_metal": {"color": "#3E5160", "roughness": 0.45, "metallic": 0.62, "normal_strength": 0.32, "emissive_strength": 0.0},
	"bare_metal": {"color": "#79858F", "roughness": 0.32, "metallic": 1.0, "normal_strength": 0.4, "emissive_strength": 0.0},
	"fabric": {"color": "#243240", "roughness": 0.88, "metallic": 0.0, "normal_strength": 0.18, "emissive_strength": 0.0},
	"rubber": {"color": "#1E2A34", "roughness": 0.92, "metallic": 0.0, "normal_strength": 0.12, "emissive_strength": 0.0},
	"skin": {"color": "#C4A394", "roughness": 0.58, "metallic": 0.0, "normal_strength": 0.28, "emissive_strength": 0.0},
	"glass": {"color": "#C6D6DC", "roughness": 0.08, "metallic": 0.0, "normal_strength": 0.04, "emissive_strength": 0.0},
	"stone": {"color": "#5C6B76", "roughness": 0.9, "metallic": 0.0, "normal_strength": 0.45, "emissive_strength": 0.0},
	"wood": {"color": "#6A5E54", "roughness": 0.8, "metallic": 0.0, "normal_strength": 0.35, "emissive_strength": 0.0},
	"emissive": {"color": "#44C8E2", "roughness": 0.42, "metallic": 0.0, "normal_strength": 0.0, "emissive_strength": 1.2},
}

# gl_compatibility safe: no hint_screen_texture / depth_texture, no SDFGI, no uniform arrays.
const FACETED_SHADER := """
shader_type spatial;
render_mode cull_back, diffuse_burley, specular_schlick_ggx;

uniform vec4 albedo : source_color = vec4(0.24, 0.32, 0.38, 1.0);
uniform sampler2D albedo_tex : source_color, filter_linear_mipmap, repeat_enable;
uniform bool use_albedo_tex = false;
uniform float roughness : hint_range(0.0, 1.0) = 0.55;
uniform float metallic : hint_range(0.0, 1.0) = 0.2;
uniform float specular : hint_range(0.0, 1.0) = 0.4;
uniform float facet_blend : hint_range(0.0, 1.0) = 0.75;
uniform float facet_shade : hint_range(0.0, 0.6) = 0.14;
uniform vec4 rim_color : source_color = vec4(0.56, 0.82, 0.88, 1.0);
uniform float rim_amount : hint_range(0.0, 1.0) = 0.35;
uniform float ao_strength : hint_range(0.0, 1.0) = 0.85;
uniform float ao_floor : hint_range(0.0, 1.0) = 0.4;
uniform vec4 emission_color : source_color = vec4(0.0, 0.0, 0.0, 1.0);
uniform float emission_energy = 0.0;

void fragment() {
	vec3 flat_n = normalize(cross(dFdx(VERTEX), dFdy(VERTEX)));
	if (dot(flat_n, VERTEX) > 0.0) {
		flat_n = -flat_n;
	}
	vec3 smooth_n = normalize(NORMAL);
	NORMAL = normalize(mix(smooth_n, flat_n, facet_blend));
	vec3 world_flat = normalize((INV_VIEW_MATRIX * vec4(flat_n, 0.0)).xyz);
	float tone = dot(world_flat, normalize(vec3(0.25, 0.9, 0.35)));
	float ao = mix(1.0, clamp(COLOR.r, ao_floor, 1.0), ao_strength);
	vec3 base = albedo.rgb;
	if (use_albedo_tex) {
		base *= texture(albedo_tex, UV).rgb;
	}
	ALBEDO = base * ao * (1.0 + facet_shade * (tone - 0.3));
	ROUGHNESS = roughness;
	METALLIC = metallic;
	SPECULAR = specular;
	RIM = rim_amount;
	RIM_TINT = 0.35;
	EMISSION = emission_color.rgb * emission_energy;
}
"""

const CEL_SHADER := """
shader_type spatial;
render_mode cull_back, diffuse_lambert, specular_disabled;

uniform vec4 albedo : source_color = vec4(0.24, 0.32, 0.38, 1.0);
uniform sampler2D albedo_tex : source_color, filter_linear_mipmap, repeat_enable;
uniform bool use_albedo_tex = false;
uniform float bands : hint_range(2.0, 3.0) = 3.0;
uniform float band_softness : hint_range(0.01, 0.3) = 0.08;
uniform vec4 shadow_tint : source_color = vec4(0.12, 0.2, 0.3, 1.0);
uniform float shadow_tint_amount : hint_range(0.0, 1.0) = 0.35;
uniform vec4 rim_color : source_color = vec4(0.56, 0.82, 0.88, 1.0);
uniform float rim_power : hint_range(0.5, 8.0) = 3.0;
uniform float rim_amount : hint_range(0.0, 1.5) = 0.45;
uniform float ao_strength : hint_range(0.0, 1.0) = 0.8;
uniform float ao_floor : hint_range(0.0, 1.0) = 0.4;
uniform vec4 emission_color : source_color = vec4(0.0, 0.0, 0.0, 1.0);
uniform float emission_energy = 0.0;

void fragment() {
	float ao = mix(1.0, clamp(COLOR.r, ao_floor, 1.0), ao_strength);
	vec3 base = albedo.rgb;
	if (use_albedo_tex) {
		base *= texture(albedo_tex, UV).rgb;
	}
	ALBEDO = base * ao;
	ROUGHNESS = 1.0;
	EMISSION = emission_color.rgb * emission_energy;
}

void light() {
	float ndl = clamp(dot(NORMAL, LIGHT), 0.0, 1.0);
	float lit = ndl * ATTENUATION;
	float x = lit * bands;
	float stepped = (floor(x) + smoothstep(1.0 - 2.0 * band_softness, 1.0, fract(x))) / bands;
	stepped = clamp(stepped, 0.0, 1.0);
	DIFFUSE_LIGHT += LIGHT_COLOR * stepped / PI;
	DIFFUSE_LIGHT += shadow_tint.rgb * LIGHT_COLOR * (1.0 - stepped) * shadow_tint_amount * 0.12 / PI;
	float rim = pow(1.0 - clamp(dot(NORMAL, VIEW), 0.0, 1.0), rim_power);
	rim *= smoothstep(0.0, 0.35, ndl) * ATTENUATION;
	SPECULAR_LIGHT += rim_color.rgb * LIGHT_COLOR * rim * rim_amount / PI;
}
"""

const AO_SHADER := """
shader_type spatial;
render_mode cull_back, diffuse_burley, specular_schlick_ggx;

uniform vec4 albedo : source_color = vec4(0.24, 0.32, 0.38, 1.0);
uniform sampler2D albedo_tex : source_color, filter_linear_mipmap, repeat_enable;
uniform bool use_albedo_tex = false;
uniform float roughness : hint_range(0.0, 1.0) = 0.55;
uniform float metallic : hint_range(0.0, 1.0) = 0.2;
uniform float specular : hint_range(0.0, 1.0) = 0.4;
uniform float ao_strength : hint_range(0.0, 1.0) = 0.85;
uniform float ao_floor : hint_range(0.0, 1.0) = 0.4;

void fragment() {
	float ao = mix(1.0, clamp(COLOR.r, ao_floor, 1.0), ao_strength);
	vec3 base = albedo.rgb;
	if (use_albedo_tex) {
		base *= texture(albedo_tex, UV).rgb;
	}
	ALBEDO = base * ao;
	ROUGHNESS = roughness;
	METALLIC = metallic;
	SPECULAR = specular;
}
"""

const OUTLINE_SHADER := """
shader_type spatial;
render_mode cull_front, unshaded, depth_draw_opaque;

uniform vec4 outline_color : source_color = vec4(0.08, 0.11, 0.16, 1.0);
uniform float outline_width = 0.01;

void vertex() {
	VERTEX += NORMAL * outline_width;
}

void fragment() {
	ALBEDO = outline_color.rgb;
}
"""

static var _faceted_shader: Shader
static var _cel_shader: Shader
static var _ao_shader: Shader
static var _outline_shader: Shader
static var _shared: RefCounted
static var _shared_hash: int = 0

var style_bible: Dictionary = {}

var _palette: Dictionary = {}
var _rules: Dictionary = {}
var _shader_mode: String = MODE_STYLIZED_PBR
var _outline_cfg: Dictionary = {}
var _alert_active := false
var _alert_pulse := 0.0
var _state_emissives: Array[Dictionary] = []
var _cache: Dictionary = {}
var _tex_cache: Dictionary = {}
var _screen_cache: Dictionary = {}
var _recolor_cache: Dictionary = {}
var _shader_uniform_cache: Dictionary = {}


func _init(bible: Dictionary = {}) -> void:
	set_style_bible(bible)


# ------------------------------------------------------------------ configuration

func set_style_bible(bible: Dictionary) -> void:
	style_bible = bible.duplicate(true)
	_palette = DEFAULT_PALETTE.duplicate(true)
	var pal_v: Variant = style_bible.get("palette", {})
	if pal_v is Dictionary:
		for key: Variant in (pal_v as Dictionary).keys():
			var val: Variant = (pal_v as Dictionary)[key]
			if val is String:
				_palette[str(key)] = val
	_rules = DEFAULT_RULES.duplicate(true)
	var rules_v: Variant = style_bible.get("material_rules", {})
	if rules_v is Dictionary:
		for cat: Variant in (rules_v as Dictionary).keys():
			var rule_v: Variant = (rules_v as Dictionary)[cat]
			if not rule_v is Dictionary:
				continue
			var merged: Dictionary = {}
			if _rules.has(str(cat)):
				merged = (_rules[str(cat)] as Dictionary).duplicate(true)
			for rk: Variant in (rule_v as Dictionary).keys():
				merged[str(rk)] = (rule_v as Dictionary)[rk]
			_rules[str(cat)] = merged
	var mode: String = str(style_bible.get("shader_mode", MODE_STYLIZED_PBR)).strip_edges().to_lower()
	_shader_mode = mode if SHADER_MODES.has(mode) else MODE_STYLIZED_PBR
	_outline_cfg = {}
	var vfx_v: Variant = style_bible.get("vfx_style", {})
	if vfx_v is Dictionary and (vfx_v as Dictionary).get("outline", null) is Dictionary:
		_outline_cfg = ((vfx_v as Dictionary)["outline"] as Dictionary).duplicate(true)
	elif style_bible.get("outline", null) is Dictionary:
		_outline_cfg = (style_bible["outline"] as Dictionary).duplicate(true)
	_cache.clear()
	_tex_cache.clear()
	_screen_cache.clear()
	_recolor_cache.clear()
	_state_emissives.clear()


## Shared factory for callers that only have a style bible dictionary.
static func get_shared(bible: Dictionary) -> RefCounted:
	var h: int = bible.hash()
	if _shared == null or _shared_hash != h:
		var script: GDScript = load("res://player/cinematic/material_factory.gd") as GDScript
		_shared = script.new(bible) as RefCounted
		_shared_hash = h
	return _shared


func get_shader_mode() -> String:
	return _shader_mode


func is_outline_enabled() -> bool:
	return bool(_outline_cfg.get("enabled", false))


func palette_color(key: String, fallback: Color = Color.WHITE) -> Color:
	return Color.from_string(str(_palette.get(key, "")), fallback)


func dark_floor() -> Color:
	return palette_color("primary", Color.from_string(DEFAULT_DARK_FLOOR, Color(0.08, 0.11, 0.16)))


func accent_color(alert: bool) -> Color:
	if alert:
		return palette_color("accent_alert", Color("#EF4237"))
	return palette_color("accent_normal", Color("#44C8E2"))


func get_rule(category: String) -> Dictionary:
	if _rules.has(category):
		return _rules[category] as Dictionary
	return _rules["painted_metal"] as Dictionary


func rule_color(category: String) -> Color:
	return Color.from_string(str(get_rule(category).get("color", "#3E5160")), Color("#3E5160"))


# ------------------------------------------------------------------ color helpers

static func luminance(c: Color) -> float:
	return c.r * 0.2126 + c.g * 0.7152 + c.b * 0.0722


## Clamp albedo luminance to at least the dark floor (#141D29) while keeping hue where possible.
func lift_dark(c: Color) -> Color:
	var floor_c: Color = dark_floor()
	var floor_lum: float = luminance(floor_c)
	var lum: float = luminance(c)
	if lum >= floor_lum:
		return c
	var d: float = floor_lum - lum
	var lifted := Color(
		clampf(c.r + floor_c.r * d / floor_lum, 0.0, 1.0),
		clampf(c.g + floor_c.g * d / floor_lum, 0.0, 1.0),
		clampf(c.b + floor_c.b * d / floor_lum, 0.0, 1.0),
		c.a
	)
	return lifted


func cap_luminance(c: Color, max_lum: float) -> Color:
	var lum: float = luminance(c)
	if lum <= max_lum or lum < 0.0001:
		return c
	var k: float = max_lum / lum
	return Color(c.r * k, c.g * k, c.b * k, c.a)


func _is_forbidden_green(c: Color) -> bool:
	return c.s > 0.28 and c.v > 0.12 and c.h > 0.22 and c.h < 0.46


func _is_forbidden_yellow(c: Color) -> bool:
	# Amber through yellow, including dim hazard panels. Red (h < 0.03) stays available for alert.
	return c.s > 0.38 and c.v > 0.32 and c.h >= 0.03 and c.h <= 0.20


## 0 keep, 1 glowing screen -> cyan #44C8E2, 2 panel -> blue-gray #344554.
func _accent_remap_kind(c: Color) -> int:
	var amber: bool = _is_forbidden_yellow(c)
	var green: bool = _is_forbidden_green(c)
	if not amber and not green:
		return 0
	var screen: bool = c.v >= 0.55 and c.s >= 0.42 and (not amber or c.h >= 0.08)
	return 1 if screen else 2


func _remap_accent_pixel(c: Color) -> Color:
	var kind: int = _accent_remap_kind(c)
	if kind == 0:
		return c
	var target: Color = Color("#44C8E2") if kind == 1 else Color("#344554")
	return Color(target.r, target.g, target.b, c.a)


## Duplicate a Kenney atlas and repaint yellow / amber / green texels. Shared meshes are not mutated.
func _recolor_forbidden_texture(tex: Texture2D) -> Texture2D:
	if tex == null:
		return tex
	var key: int = tex.get_instance_id()
	if _recolor_cache.has(key):
		return _recolor_cache[key] as Texture2D
	var img: Image = tex.get_image()
	if img == null or img.is_empty():
		_recolor_cache[key] = tex
		return tex
	var work: Image = img.duplicate() as Image
	if work.is_compressed() and work.decompress() != OK:
		_recolor_cache[key] = tex
		return tex
	work.convert(Image.FORMAT_RGBA8)
	var changed := false
	var width: int = work.get_width()
	var height: int = work.get_height()
	for y in range(height):
		for x in range(width):
			var pixel: Color = work.get_pixel(x, y)
			if _accent_remap_kind(pixel) == 0:
				continue
			work.set_pixel(x, y, _remap_accent_pixel(pixel))
			changed = true
	if not changed:
		_recolor_cache[key] = tex
		return tex
	var painted := ImageTexture.create_from_image(work)
	_recolor_cache[key] = painted
	return painted


func _is_forbidden_blue_screen(c: Color) -> bool:
	return c.s > 0.8 and c.v > 0.6 and c.h > 0.58 and c.h < 0.70


## Replace palette-forbidden colors (green walls, yellow hazard, blue screens, pure black).
func sanitize_color(c: Color, category: String) -> Color:
	var out: Color = c
	var target: Color = rule_color(category)
	if _is_forbidden_green(out) or _is_forbidden_yellow(out) or _is_forbidden_blue_screen(out):
		var lum: float = luminance(out)
		var tl: float = maxf(luminance(target), 0.02)
		var k: float = clampf(lum / tl, 0.7, 1.4)
		out = Color(clampf(target.r * k, 0.0, 1.0), clampf(target.g * k, 0.0, 1.0), clampf(target.b * k, 0.0, 1.0), c.a)
	if category == "skin":
		out = cap_luminance(out, MAX_SKIN_LUMINANCE)
	return lift_dark(out)


func _tint_toward_rule(c: Color, category: String, amount: float) -> Color:
	if amount <= 0.0:
		return c
	var target: Color = rule_color(category)
	var lum: float = luminance(c)
	var tl: float = maxf(luminance(target), 0.02)
	var k: float = clampf(lum / tl, 0.6, 1.6)
	var scaled := Color(clampf(target.r * k, 0.0, 1.0), clampf(target.g * k, 0.0, 1.0), clampf(target.b * k, 0.0, 1.0), c.a)
	return c.lerp(scaled, clampf(amount, 0.0, 1.0))


func _color_from_opt(value: Variant, fallback: Color) -> Color:
	if value is Color:
		return value as Color
	if value is String:
		return Color.from_string(value as String, fallback)
	return fallback


# ------------------------------------------------------------------ make_* API

## Main entry. `opts` may override: shader_mode, color, roughness, metallic, ao, ao_strength, texture,
## facet_blend, rim_color, bands, emission_energy, cull_mode.
func make_material(category: String, opts: Dictionary = {}) -> Material:
	var mode: String = str(opts.get("shader_mode", _shader_mode)).to_lower()
	match mode:
		MODE_FACETED:
			return make_faceted(category, opts)
		MODE_CEL:
			return make_cel(category, opts)
		MODE_EMISSIVE:
			return make_emissive(str(opts.get("role", "state")), opts)
		_:
			return make_stylized_pbr(category, opts)


func _cache_key(prefix: String, category: String, opts: Dictionary) -> String:
	for v: Variant in opts.values():
		if v is Object:
			return ""
	return "%s|%s|%s" % [prefix, category, var_to_str(opts)]


func make_stylized_pbr(category: String, opts: Dictionary = {}) -> Material:
	var key: String = _cache_key("pbr", category, opts)
	if key != "" and _cache.has(key):
		return _cache[key] as Material
	var rule: Dictionary = get_rule(category)
	var color: Color = sanitize_color(_color_from_opt(opts.get("color", null), rule_color(category)), category)
	var roughness: float = float(opts.get("roughness", rule.get("roughness", 0.6)))
	var metallic: float = float(opts.get("metallic", rule.get("metallic", 0.0)))
	var specular: float = 0.5
	if category == "skin":
		metallic = 0.0
		specular = SKIN_SPECULAR
		roughness = maxf(roughness, SKIN_MIN_ROUGHNESS)
	var tex: Texture2D = opts.get("texture", null) as Texture2D
	var ao_on: bool = bool(opts.get("ao", false))
	var mat: Material
	if ao_on and opts.has("ao_strength"):
		var sm := ShaderMaterial.new()
		sm.shader = _get_ao_shader()
		sm.set_shader_parameter("albedo", color)
		sm.set_shader_parameter("roughness", clampf(roughness, 0.04, 1.0))
		sm.set_shader_parameter("metallic", clampf(metallic, 0.0, 1.0))
		sm.set_shader_parameter("specular", specular)
		sm.set_shader_parameter("ao_strength", clampf(float(opts["ao_strength"]), 0.0, 1.0))
		if tex != null:
			sm.set_shader_parameter("albedo_tex", tex)
			sm.set_shader_parameter("use_albedo_tex", true)
		mat = sm
	else:
		var sm3 := StandardMaterial3D.new()
		sm3.albedo_color = color
		sm3.roughness = clampf(roughness, 0.04, 1.0)
		sm3.metallic = clampf(metallic, 0.0, 1.0)
		sm3.metallic_specular = specular
		sm3.vertex_color_use_as_albedo = ao_on
		if tex != null:
			sm3.albedo_texture = tex
		var emissive_strength: float = float(opts.get("emission_energy", rule.get("emissive_strength", 0.0)))
		if emissive_strength > 0.0 and category != "emissive":
			sm3.emission_enabled = true
			sm3.emission = color
			sm3.emission_energy_multiplier = emissive_strength
		if category == "glass":
			sm3.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
			sm3.albedo_color = Color(color.r, color.g, color.b, float(opts.get("alpha", 0.28)))
		if bool(opts.get("double_sided", false)):
			sm3.cull_mode = BaseMaterial3D.CULL_DISABLED
		mat = sm3
	_tag(mat, category)
	if key != "":
		_cache[key] = mat
	return mat


func make_faceted(category: String, opts: Dictionary = {}) -> Material:
	var key: String = _cache_key("facet", category, opts)
	if key != "" and _cache.has(key):
		return _cache[key] as Material
	var rule: Dictionary = get_rule(category)
	var color: Color = sanitize_color(_color_from_opt(opts.get("color", null), rule_color(category)), category)
	var sm := ShaderMaterial.new()
	sm.shader = _get_faceted_shader()
	sm.set_shader_parameter("albedo", color)
	sm.set_shader_parameter("roughness", clampf(float(opts.get("roughness", rule.get("roughness", 0.55))), 0.04, 1.0))
	sm.set_shader_parameter("metallic", clampf(float(opts.get("metallic", rule.get("metallic", 0.2))), 0.0, 1.0))
	sm.set_shader_parameter("specular", SKIN_SPECULAR if category == "skin" else 0.4)
	sm.set_shader_parameter("facet_blend", clampf(float(opts.get("facet_blend", 0.75)), 0.0, 1.0))
	sm.set_shader_parameter("facet_shade", clampf(float(opts.get("facet_shade", 0.14)), 0.0, 0.6))
	sm.set_shader_parameter("rim_color", _color_from_opt(opts.get("rim_color", null), palette_color("neutral_light", Color("#C6D6DC")).lerp(accent_color(false), 0.25)))
	sm.set_shader_parameter("rim_amount", clampf(float(opts.get("rim_amount", 0.35)), 0.0, 1.0))
	sm.set_shader_parameter("ao_strength", clampf(float(opts.get("ao_strength", 0.85)), 0.0, 1.0))
	var tex: Texture2D = opts.get("texture", null) as Texture2D
	if tex != null:
		sm.set_shader_parameter("albedo_tex", tex)
		sm.set_shader_parameter("use_albedo_tex", true)
	var em: float = float(opts.get("emission_energy", 0.0))
	if em > 0.0:
		sm.set_shader_parameter("emission_color", color)
		sm.set_shader_parameter("emission_energy", em)
	_tag(sm, category)
	if key != "":
		_cache[key] = sm
	return sm


func make_cel(category: String, opts: Dictionary = {}) -> Material:
	var key: String = _cache_key("cel", category, opts)
	if key != "" and _cache.has(key):
		return _cache[key] as Material
	var color: Color = sanitize_color(_color_from_opt(opts.get("color", null), rule_color(category)), category)
	var sm := ShaderMaterial.new()
	sm.shader = _get_cel_shader()
	sm.set_shader_parameter("albedo", color)
	sm.set_shader_parameter("bands", clampf(float(opts.get("bands", 3.0)), 2.0, 3.0))
	sm.set_shader_parameter("band_softness", clampf(float(opts.get("band_softness", 0.08)), 0.01, 0.3))
	var shadow: Color = _color_from_opt(opts.get("shadow_tint", null), palette_color("primary", Color("#141D29")).lerp(accent_color(false), 0.18))
	sm.set_shader_parameter("shadow_tint", shadow)
	sm.set_shader_parameter("rim_color", _color_from_opt(opts.get("rim_color", null), palette_color("neutral_light", Color("#C6D6DC"))))
	sm.set_shader_parameter("rim_amount", clampf(float(opts.get("rim_amount", 0.45)), 0.0, 1.5))
	sm.set_shader_parameter("ao_strength", clampf(float(opts.get("ao_strength", 0.8)), 0.0, 1.0))
	var tex: Texture2D = opts.get("texture", null) as Texture2D
	if tex != null:
		sm.set_shader_parameter("albedo_tex", tex)
		sm.set_shader_parameter("use_albedo_tex", true)
	var em: float = float(opts.get("emission_energy", 0.0))
	if em > 0.0:
		sm.set_shader_parameter("emission_color", color)
		sm.set_shader_parameter("emission_energy", em)
	_tag(sm, category)
	if key != "":
		_cache[key] = sm
	return sm


## Glowing accent material driven only by palette.accent_normal / palette.accent_alert.
## role: "state" (switches with set_alert_state), "normal" (always cyan) or "alert" (always red).
func make_emissive(role: String = "state", opts: Dictionary = {}) -> StandardMaterial3D:
	var energy: float = float(opts.get("energy", get_rule("emissive").get("emissive_strength", 1.2)))
	var roughness: float = float(get_rule("emissive").get("roughness", 0.42))
	var mat := StandardMaterial3D.new()
	mat.roughness = roughness
	mat.metallic = 0.0
	mat.emission_enabled = true
	mat.set_meta("m7_emissive_role", role)
	mat.set_meta("m7_emissive_energy", energy)
	var tex: Texture2D = opts.get("texture", null) as Texture2D
	if tex != null:
		mat.albedo_texture = tex
		mat.emission_texture = tex
	_tag(mat, "emissive")
	var entry := {"material": mat, "energy": energy, "role": role}
	if role == "state":
		_state_emissives.append(entry)
	_apply_emissive_entry(entry)
	return mat


func _apply_emissive_entry(entry: Dictionary) -> void:
	var mat: StandardMaterial3D = entry.get("material", null) as StandardMaterial3D
	if mat == null or not is_instance_valid(mat):
		return
	var role: String = str(entry.get("role", "state"))
	var alert: bool = _alert_active if role == "state" else (role == "alert")
	var c: Color = accent_color(alert)
	var energy: float = float(entry.get("energy", 1.2))
	if alert and role == "state":
		energy *= 1.15 + 0.65 * _alert_pulse
	var has_tex: bool = mat.emission_texture != null
	mat.albedo_color = Color(1, 1, 1, 1) if has_tex else Color(c.r * 0.3, c.g * 0.3, c.b * 0.3, 1.0)
	# Godot's ADD emission operator is (emission + emission_texture) * energy, so textured screens use a black
	# base and let the texture carry the accent color (normal cyan / alert red variants).
	mat.emission = Color.BLACK if has_tex else c
	mat.emission_energy_multiplier = energy


## Live normal/alert switch for every state-driven emissive created or adopted by this factory.
func set_alert_state(active: bool) -> void:
	_alert_active = active
	_refresh_state_emissives()


func set_alert_pulse(pulse: float) -> void:
	var p: float = clampf(pulse, 0.0, 1.0)
	if absf(p - _alert_pulse) < 0.003:
		return
	_alert_pulse = p
	if _alert_active:
		_refresh_state_emissives()


func is_alert_state() -> bool:
	return _alert_active


func _refresh_state_emissives() -> void:
	var keep: Array[Dictionary] = []
	for entry: Dictionary in _state_emissives:
		var mat: Object = entry.get("material", null) as Object
		if mat == null or not is_instance_valid(mat):
			continue
		keep.append(entry)
		_apply_emissive_entry(entry)
	_state_emissives = keep


func state_emissive_count() -> int:
	return _state_emissives.size()


## Adopt an existing StandardMaterial3D as a state-driven emissive.
func adopt_state_emissive(mat: StandardMaterial3D, energy: float = 1.2) -> void:
	mat.emission_enabled = true
	mat.set_meta("m7_emissive_role", "state")
	var entry := {"material": mat, "energy": energy, "role": "state"}
	_state_emissives.append(entry)
	_apply_emissive_entry(entry)


## Optional subtle inverted-hull outline. Returns null unless outline.enabled == true.
func make_outline_material() -> ShaderMaterial:
	if not is_outline_enabled():
		return null
	var sm := ShaderMaterial.new()
	if _outline_shader == null:
		_outline_shader = Shader.new()
		_outline_shader.code = OUTLINE_SHADER
	sm.shader = _outline_shader
	var c: Color = Color.from_string(str(_outline_cfg.get("color", DEFAULT_DARK_FLOOR)), dark_floor())
	sm.set_shader_parameter("outline_color", lift_dark(c))
	var width_px: float = float(_outline_cfg.get("width_px", 1.0))
	sm.set_shader_parameter("outline_width", clampf(float(_outline_cfg.get("width_m", width_px * 0.004)), 0.001, 0.03))
	sm.set_meta(META_CALIBRATED, true)
	return sm


func apply_outline(root: Node) -> int:
	var mat: ShaderMaterial = make_outline_material()
	if mat == null or root == null:
		return 0
	var meshes: Array[MeshInstance3D] = []
	_collect_meshes(root, meshes)
	var n := 0
	for mi: MeshInstance3D in meshes:
		if mi.mesh != null and mi.material_overlay == null and not mi.has_meta(META_SKIP):
			mi.material_overlay = mat
			n += 1
	return n


func _get_faceted_shader() -> Shader:
	if _faceted_shader == null:
		_faceted_shader = Shader.new()
		_faceted_shader.code = FACETED_SHADER
	return _faceted_shader


func _get_cel_shader() -> Shader:
	if _cel_shader == null:
		_cel_shader = Shader.new()
		_cel_shader.code = CEL_SHADER
	return _cel_shader


func _get_ao_shader() -> Shader:
	if _ao_shader == null:
		_ao_shader = Shader.new()
		_ao_shader.code = AO_SHADER
	return _ao_shader


func _tag(mat: Material, category: String) -> void:
	mat.set_meta(META_CALIBRATED, true)
	mat.set_meta(META_CATEGORY, category)


# ------------------------------------------------------------------ screens

## Procedural UI texture for emissive screens. state: normal | alert | offline.
func get_screen_texture(state: String, kind: String = "console") -> ImageTexture:
	var key: String = "%s:%s" % [kind, state]
	if _screen_cache.has(key):
		return _screen_cache[key] as ImageTexture
	var w := 256
	var h := 144
	var img := Image.create(w, h, false, Image.FORMAT_RGBA8)
	var bg: Color = Color(0.035, 0.055, 0.08, 1.0)
	img.fill(bg)
	var accent: Color = accent_color(state == "alert")
	if state == "offline":
		accent = palette_color("neutral_mid", Color("#79858F")).darkened(0.55)
	var dim: Color = accent.darkened(0.55)
	img.fill_rect(Rect2i(0, 0, w, 14), dim)
	img.fill_rect(Rect2i(6, 4, 60, 6), accent)
	var seed_v: int = kind.hash() % 97
	for row in range(7):
		var y: int = 22 + row * 14
		var length: int = 40 + ((seed_v * (row + 3) * 37) % 150)
		if state == "offline":
			length = 18 + ((row * 29) % 40)
		img.fill_rect(Rect2i(8, y, length, 5), dim)
		img.fill_rect(Rect2i(8, y, mini(length, 14 + ((row * 23 + seed_v) % 30)), 5), accent)
	if kind == "graph" or kind == "console":
		var px: int = 150
		var last_y: int = 100
		for i in range(0, 96, 3):
			var wave: float = sin(float(i + seed_v) * 0.21) * 16.0 + sin(float(i) * 0.53) * 6.0
			var ny: int = 100 + int(wave)
			if state == "alert":
				ny = 100 + int(wave * (1.0 + float(i) / 70.0))
			img.fill_rect(Rect2i(px + i, mini(last_y, ny), 3, absi(ny - last_y) + 2), accent)
			last_y = ny
	img.fill_rect(Rect2i(0, h - 3, w, 3), dim)
	var tex := ImageTexture.create_from_image(img)
	_screen_cache[key] = tex
	return tex


## Screen material whose texture follows `state`. Returns a state-driven emissive; call
## `apply_screen_state(mat, state, kind)` to switch.
func make_screen_material(state: String = "normal", kind: String = "console") -> StandardMaterial3D:
	var mat: StandardMaterial3D = make_emissive("normal", {"energy": 1.0, "texture": get_screen_texture(state, kind)})
	mat.set_meta("m7_screen_kind", kind)
	return mat


func apply_screen_state(mat: StandardMaterial3D, state: String) -> void:
	if mat == null or not is_instance_valid(mat):
		return
	var kind: String = str(mat.get_meta("m7_screen_kind", "console"))
	var tex: ImageTexture = get_screen_texture(state, kind)
	mat.albedo_texture = tex
	mat.emission_texture = tex
	var energy: float = float(mat.get_meta("m7_emissive_energy", 1.0))
	mat.emission_energy_multiplier = energy * (0.35 if state == "offline" else (1.25 if state == "alert" else 1.0))


# ------------------------------------------------------------------ normalization

## Static convenience wrapper: normalize an imported GLB (prop, module, or character) with the shared factory.
static func normalize_node_materials(root: Node, bible: Dictionary, default_category: String = "painted_metal") -> int:
	var f: RefCounted = get_shared(bible)
	return int(f.call("normalize_root", root, default_category, {}))


## Soft character pass: lifts crushed darks, caps skin specular, never touches skinning/blendshapes.
static func normalize_character_materials(root: Node, bible: Dictionary) -> int:
	var f: RefCounted = get_shared(bible)
	return int(f.call("normalize_root", root, "fabric", {"soft": true}))


func _collect_meshes(root: Node, out: Array[MeshInstance3D]) -> void:
	var stack: Array[Node] = [root]
	while not stack.is_empty():
		var node: Node = stack.pop_back()
		if node != root and node.has_meta(META_SKIP):
			continue
		if node is MeshInstance3D:
			out.append(node as MeshInstance3D)
		for child: Node in node.get_children():
			stack.append(child)


## Walks every MeshInstance3D below `root`, skips materials already tagged `m7_calibrated`, and writes
## calibrated duplicates as surface overrides (shared mesh resources are never mutated).
## opts: soft (bool, characters), tint_strength (float), keep_textures (bool).
func normalize_root(root: Node, default_category: String = "painted_metal", opts: Dictionary = {}) -> int:
	if root == null:
		return 0
	var soft: bool = bool(opts.get("soft", false))
	var meshes: Array[MeshInstance3D] = []
	_collect_meshes(root, meshes)
	var replaced: Dictionary = {}
	var count := 0
	for mi: MeshInstance3D in meshes:
		if mi.mesh == null:
			continue
		var override_all: bool = mi.material_override != null
		if override_all:
			var res_ov: Material = _normalize_one(mi.material_override, str(mi.name), default_category, opts, replaced, soft)
			if res_ov != null and res_ov != mi.material_override:
				mi.material_override = res_ov
				count += 1
		else:
			for s in range(mi.mesh.get_surface_count()):
				var src: Material = mi.get_active_material(s)
				var hint: String = str(mi.name)
				if mi.mesh.surface_get_material(s) != null:
					hint += " " + str(mi.mesh.surface_get_material(s).resource_name)
				var res: Material = _normalize_one(src, hint, default_category, opts, replaced, soft)
				if res != null and res != src:
					mi.set_surface_override_material(s, res)
					count += 1
		if is_outline_enabled() and not soft:
			apply_outline(mi)
	return count


func _normalize_one(src: Material, hint: String, default_category: String, opts: Dictionary, replaced: Dictionary, soft: bool) -> Material:
	var category: String = default_category
	if src == null:
		return make_material(default_category, {}) if not soft else make_stylized_pbr(default_category, {})
	if src.has_meta(META_CALIBRATED):
		return src
	var sid: int = src.get_instance_id()
	if replaced.has(sid):
		return replaced[sid] as Material
	var result: Material = src
	if src is BaseMaterial3D:
		var base: BaseMaterial3D = src as BaseMaterial3D
		category = _classify(base, hint, default_category)
		result = _calibrate_base(base, hint, category, soft, opts)
	elif src is ShaderMaterial:
		_soften_shader_material(src as ShaderMaterial, hint)
		result = src
	replaced[sid] = result
	return result


func _classify(mat: BaseMaterial3D, hint: String, default_category: String) -> String:
	var h: String = (hint + " " + mat.resource_name).to_lower()
	if mat.emission_enabled and luminance(mat.emission) > 0.05 and mat.emission_energy_multiplier > 0.2:
		return "emissive"
	var skin_words: Array[String] = ["skin", "face", "head", "hand", "arm", "flesh", "neck", "ear", "body_skin"]
	for w: String in skin_words:
		if h.contains(w) and not h.contains("helmet") and not h.contains("armor"):
			return "skin"
	if h.contains("glass") or h.contains("visor") or h.contains("window") or h.contains("lens"):
		return "glass"
	if h.contains("rubber") or h.contains("tire") or h.contains("boot") or h.contains("seal") or h.contains("grip"):
		return "rubber"
	var cloth_words: Array[String] = ["cloth", "fabric", "uniform", "suit", "coat", "shirt", "pants", "jacket", "hair", "trouser", "sleeve", "vest"]
	for w2: String in cloth_words:
		if h.contains(w2):
			return "fabric"
	if h.contains("wood"):
		return "wood"
	if h.contains("stone") or h.contains("concrete") or h.contains("rock"):
		return "stone"
	if mat.metallic > 0.75:
		return "bare_metal" if mat.roughness < 0.45 else "painted_metal"
	if mat.metallic > 0.4:
		return "painted_metal"
	return default_category


func _texture_stats(tex: Texture2D) -> Dictionary:
	var key: int = tex.get_instance_id()
	if _tex_cache.has(key):
		return _tex_cache[key] as Dictionary
	var stats := {"valid": false, "lum": 0.5, "green": 0.0, "yellow": 0.0, "blue": 0.0}
	var img: Image = tex.get_image()
	if img != null and not img.is_empty():
		var small: Image = img.duplicate() as Image
		var ok := true
		if small.is_compressed():
			ok = small.decompress() == OK
		if ok:
			small.convert(Image.FORMAT_RGBA8)
			small.resize(8, 8, Image.INTERPOLATE_BILINEAR)
			var lum_sum := 0.0
			var green := 0
			var yellow := 0
			var blue := 0
			for y in range(8):
				for x in range(8):
					var p: Color = small.get_pixel(x, y)
					lum_sum += luminance(p)
					if _is_forbidden_green(p):
						green += 1
					if _is_forbidden_yellow(p):
						yellow += 1
					if _is_forbidden_blue_screen(p):
						blue += 1
			stats = {"valid": true, "lum": lum_sum / 64.0, "green": float(green) / 64.0, "yellow": float(yellow) / 64.0, "blue": float(blue) / 64.0}
	_tex_cache[key] = stats
	return stats


func _calibrate_base(src: BaseMaterial3D, hint: String, category: String, soft: bool, opts: Dictionary) -> Material:
	if category == "emissive" and bool(opts.get("inplace_emissive", false)):
		# Gameplay scripts (rover LED, prop indicators) hold references to these; recolor in place.
		if not soft and src.albedo_texture != null:
			src.albedo_texture = _recolor_forbidden_texture(src.albedo_texture)
		if not soft and src.emission_texture != null:
			src.emission_texture = _recolor_forbidden_texture(src.emission_texture)
		if not soft and _accent_remap_kind(src.albedo_color) != 0:
			src.albedo_color = _remap_accent_pixel(src.albedo_color)
		_adopt_imported_emissive(src)
		_tag(src, category)
		return src
	var m: BaseMaterial3D = src.duplicate() as BaseMaterial3D
	var rule: Dictionary = get_rule(category)
	var rule_c: Color = rule_color(category)
	var tint_amount: float = float(opts.get("tint_strength", 0.0 if soft else 0.5))
	var has_tex: bool = m.albedo_texture != null
	var floor_lum: float = luminance(dark_floor())

	# Kenney atlases keep a bright yellow/amber/green screen in a few texels. Repaint those
	# before emissive adoption, or the albedo texture survives as a yellow panel.
	if not soft:
		if m.albedo_texture != null:
			var painted_albedo: Texture2D = _recolor_forbidden_texture(m.albedo_texture)
			if m.emission_texture == m.albedo_texture:
				m.emission_texture = painted_albedo
			m.albedo_texture = painted_albedo
		if m.emission_texture != null:
			m.emission_texture = _recolor_forbidden_texture(m.emission_texture)
		if _accent_remap_kind(m.albedo_color) != 0:
			m.albedo_color = _remap_accent_pixel(m.albedo_color)
		if m.emission_enabled and _accent_remap_kind(m.emission) != 0:
			m.emission = _remap_accent_pixel(m.emission)
	has_tex = m.albedo_texture != null

	if category == "emissive":
		_adopt_imported_emissive(m)
		_tag(m, category)
		return m

	# Third-party vertex colors are not trusted on environment pieces.
	if not soft:
		m.vertex_color_use_as_albedo = false

	var tex_lum := 1.0
	if has_tex:
		var stats: Dictionary = _texture_stats(m.albedo_texture)
		if bool(stats.get("valid", false)):
			tex_lum = float(stats.get("lum", 0.5))
			var hazard: bool = float(stats.get("yellow", 0.0)) > 0.12 or float(stats.get("blue", 0.0)) > 0.4
			var green_wall: bool = float(stats.get("green", 0.0)) > (0.55 if soft else 0.25)
			if hazard or green_wall:
				m.albedo_texture = null
				has_tex = false
				m.albedo_color = rule_c
				tex_lum = 1.0

	var color: Color = m.albedo_color
	if has_tex:
		var tint: Color = Color(1, 1, 1, color.a)
		if tint_amount > 0.0 and not soft:
			var n: Color = rule_c
			var mx: float = maxf(maxf(n.r, n.g), maxf(n.b, 0.01))
			var norm := Color(n.r / mx, n.g / mx, n.b / mx, 1.0)
			tint = Color(1, 1, 1, color.a).lerp(Color(norm.r, norm.g, norm.b, color.a), tint_amount)
		var mult := Color(color.r * tint.r, color.g * tint.g, color.b * tint.b, color.a)
		if category == "skin":
			var skin_lum: float = tex_lum * luminance(mult)
			if skin_lum > MAX_SKIN_LUMINANCE:
				var k: float = MAX_SKIN_LUMINANCE / skin_lum
				mult = Color(mult.r * k, mult.g * k, mult.b * k, mult.a)
		m.albedo_color = mult
		# Dark textured cloth: add a faint floor-colored emission so it never crushes to #000000.
		var eff_lum: float = tex_lum * luminance(mult)
		if eff_lum < floor_lum and not m.emission_enabled:
			var need: float = clampf((floor_lum - eff_lum) / floor_lum, 0.0, 1.0)
			m.emission_enabled = true
			m.emission = dark_floor()
			m.emission_energy_multiplier = 0.55 * need
	else:
		var c: Color = sanitize_color(color, category)
		c = _tint_toward_rule(c, category, tint_amount)
		c = sanitize_color(c, category)
		c.a = color.a
		m.albedo_color = c

	# Surface response.
	var rough_blend: float = 0.7 if not soft else 0.25
	var metal_blend: float = 0.7 if not soft else 0.25
	m.roughness = clampf(lerpf(m.roughness, float(rule.get("roughness", 0.6)), rough_blend), 0.04, 1.0)
	m.metallic = clampf(lerpf(m.metallic, float(rule.get("metallic", 0.0)), metal_blend), 0.0, 1.0)
	if category == "skin":
		m.metallic = 0.0
		m.metallic_specular = SKIN_SPECULAR
		m.roughness = maxf(m.roughness, SKIN_MIN_ROUGHNESS)
	elif category in ["fabric", "rubber", "wood", "stone", "matte_plastic"]:
		m.metallic = minf(m.metallic, 0.15)
		m.roughness = maxf(m.roughness, 0.5)
		m.metallic_specular = minf(m.metallic_specular, 0.4)
	# gl_compatibility has no reflection probes: strongly metallic surfaces would only mirror the dark background.
	m.metallic = minf(m.metallic, 0.32)
	if m.normal_enabled:
		m.normal_scale = minf(m.normal_scale, maxf(0.15, float(rule.get("normal_strength", 0.3)) * 2.0))
	if soft and category != "skin":
		m.rim_enabled = false

	_tag(m, category)
	m.set_meta("m7_source_hint", hint)

	# Convert to the inline style shaders for environment pieces when the bible asks for it.
	var convertible: bool = not soft and category != "skin" and category != "glass" and m.transparency == BaseMaterial3D.TRANSPARENCY_DISABLED and not m.emission_enabled
	if convertible and (_shader_mode == MODE_FACETED or _shader_mode == MODE_CEL):
		var conv_opts := {"color": m.albedo_color, "roughness": m.roughness, "metallic": m.metallic}
		if m.albedo_texture != null:
			conv_opts["texture"] = m.albedo_texture
			conv_opts["color"] = Color(m.albedo_color.r, m.albedo_color.g, m.albedo_color.b, 1.0)
		var converted: Material = make_faceted(category, conv_opts) if _shader_mode == MODE_FACETED else make_cel(category, conv_opts)
		return converted
	return m


func _adopt_imported_emissive(m: BaseMaterial3D) -> void:
	var energy: float = clampf(m.emission_energy_multiplier, 0.6, 2.2)
	m.set_meta("m7_emissive_role", "state")
	m.set_meta("m7_emissive_energy", energy)
	m.emission_enabled = true
	# Emission must come only from palette.accent_normal / accent_alert: drop third-party emission maps.
	m.emission_texture = null
	var entry := {"material": m, "energy": energy, "role": "state"}
	_state_emissives.append(entry)
	_apply_emissive_entry(entry)


func _shader_has_uniform(shader: Shader, uniform_name: String) -> bool:
	if shader == null:
		return false
	var key: String = "%d:%s" % [shader.get_instance_id(), uniform_name]
	if _shader_uniform_cache.has(key):
		return bool(_shader_uniform_cache[key])
	var found := false
	for item: Dictionary in shader.get_shader_uniform_list():
		if str(item.get("name", "")) == uniform_name:
			found = true
			break
	_shader_uniform_cache[key] = found
	return found


## Character toon shaders: only the `base_color` tint is lifted / capped. Textures and skinning stay intact.
func _soften_shader_material(sm: ShaderMaterial, hint: String) -> void:
	if sm.has_meta(META_CALIBRATED):
		return
	if not _shader_has_uniform(sm.shader, "base_color"):
		return
	var value: Variant = sm.get_shader_parameter("base_color")
	if not value is Color:
		return
	var c: Color = value as Color
	var h: String = hint.to_lower()
	var skin := false
	for w: String in ["skin", "face", "head", "hand", "flesh"]:
		if h.contains(w):
			skin = true
	var out: Color = c
	if sm.get_shader_parameter("albedo_tex") == null or not bool(sm.get_shader_parameter("use_texture")):
		out = lift_dark(sanitize_color(c, "skin" if skin else "fabric"))
		out.a = c.a
	elif skin:
		out = cap_luminance(c, 0.92)
	sm.set_shader_parameter("base_color", out)
	sm.set_meta(META_CALIBRATED, true)
